"""Read a public product page: its text and candidate product photos (FR-S10).

Only public pages are fetched: the URL must be ``http`` or ``https`` with no user name or
password, and every request (redirects included) must go to a host whose addresses are
all public (`ipaddress.IPv4Address.is_global`), so private, loopback and link-local
addresses are refused. No cookies or credentials are sent. Each response has a size limit
and every request a timeout.

Photo candidates come from ``og:image`` / ``twitter:image`` meta tags, the ``image`` of a
``Product`` in JSON-LD, then ``<img>`` tags not declared smaller than `MIN_SIDE`. Each
downloaded photo goes through `check_images`; unreadable or small ones are dropped.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx2
from bs4 import BeautifulSoup, Tag
from PIL import Image

from .images import MIN_SIDE, ImageCheckError, check_images

logger = logging.getLogger(__name__)

USER_AGENT = "outreel"
TIMEOUT_SECONDS = 20.0
MAX_REDIRECTS = 5
MAX_PAGE_BYTES = 5_000_000
MAX_IMAGE_BYTES = 15_000_000
MAX_IMAGES = 6
"""Most photos saved per page."""
MAX_CANDIDATES = 20
"""Most photo URLs tried per page."""
MAX_TEXT_CHARS = 20_000
"""Page text beyond this is cut before it reaches the LLM."""

# Elements whose text is not product copy.
_NOISE_TAGS = ("script", "style", "noscript", "template", "svg", "iframe", "nav", "footer", "form")
_IMAGE_META = ("og:image", "og:image:secure_url", "og:image:url", "twitter:image")
_FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


class FetchError(Exception):
    """A page or photo cannot be fetched, or the URL is not allowed."""


@dataclass
class Page:
    """What was read from a product page.

    Attributes:
        url: The final URL, after redirects.
        text: Readable text: title, meta description, JSON-LD product facts and body
            text, at most `MAX_TEXT_CHARS` characters.
        image_urls: Absolute candidate photo URLs, best first, without duplicates.
    """

    url: str
    text: str
    image_urls: list[str] = field(default_factory=list)


def _resolve(host: str) -> list[str]:
    """Returns every address ``host`` resolves to (A and AAAA records).

    Raises:
        OSError: The name cannot be resolved.
    """
    return sorted({str(info[4][0]) for info in socket.getaddrinfo(host, None)})


def check_public_url(url: str) -> None:
    """Refuses URLs that are not plain public ``http``/``https`` addresses.

    Args:
        url: The URL to check.

    Raises:
        FetchError: The scheme is not ``http``/``https``, the URL has a user name or
            password, the host cannot be resolved, or one of its addresses is not public.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise FetchError(f"Only http and https URLs can be fetched, not {url!r}.")
    if parts.username is not None or parts.password is not None:
        raise FetchError(f"URLs with a user name or password are not fetched: {url!r}.")
    host = parts.hostname
    if not host:
        raise FetchError(f"URL has no host: {url!r}.")
    try:
        addresses = [host] if _is_ip(host) else _resolve(host)
    except OSError as e:
        raise FetchError(f"Cannot resolve {host}: {e}") from e
    for address in addresses:
        if not ipaddress.ip_address(address.split("%")[0]).is_global:
            raise FetchError(
                f"{host} is not a public address ({address}); only public pages are fetched."
            )


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _guard(request: httpx2.Request) -> None:
    """Event hook run before every request, redirects included."""
    check_public_url(str(request.url))


def open_client(transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    """Builds the HTTP client used for pages and photos.

    Args:
        transport: Transport to send requests with; the network when ``None``. Tests
            pass an ``httpx2.MockTransport``.

    Returns:
        A client with the ``outreel`` user agent, a timeout, at most `MAX_REDIRECTS`
        redirects and the public-address check on every request.
    """
    return httpx2.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT_SECONDS,
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        event_hooks={"request": [_guard]},
        transport=transport,
    )


def _download(client: httpx2.Client, url: str, limit: int) -> tuple[bytes, str, str]:
    """GETs ``url`` and reads at most ``limit`` bytes of the body.

    Args:
        client: Client from `open_client`.
        url: The URL.
        limit: Largest body accepted, in bytes.

    Returns:
        The body, the content type (lower case, without parameters) and the final URL.

    Raises:
        FetchError: The URL is refused, the request fails, the status is not 2xx, or the
            body is larger than ``limit``.
    """
    try:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            declared = response.headers.get("Content-Length", "")
            if declared.isdigit() and int(declared) > limit:
                raise FetchError(f"{url} is larger than {limit:,} bytes.")
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > limit:
                    raise FetchError(f"{url} is larger than {limit:,} bytes.")
            kind = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            return bytes(body), kind, str(response.url)
    except httpx2.HTTPStatusError as e:
        raise FetchError(f"{url}: HTTP {e.response.status_code}") from e
    except httpx2.HTTPError as e:
        raise FetchError(f"{url}: {e}") from e


def fetch_page(url: str, client: httpx2.Client) -> Page:
    """Downloads a public HTML page and reads its text and photo candidates.

    Args:
        url: An ``http`` or ``https`` URL.
        client: Client from `open_client`.

    Returns:
        The page.

    Raises:
        FetchError: The URL is refused or cannot be fetched, or it is not an HTML page.
    """
    check_public_url(url)
    logger.info("Fetching %s", url)
    body, kind, final_url = _download(client, url, MAX_PAGE_BYTES)
    if kind not in ("text/html", "application/xhtml+xml"):
        raise FetchError(f"{url} is not an HTML page (Content-Type {kind or 'missing'}).")
    return parse_page(body, final_url)


def _products(data: Any) -> Iterator[dict[str, Any]]:
    """Yields every JSON-LD object whose ``@type`` is or includes ``Product``."""
    if isinstance(data, list):
        for item in data:
            yield from _products(item)
    elif isinstance(data, dict):
        kind = data.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if "Product" in kinds:
            yield data
        if "@graph" in data:
            yield from _products(data["@graph"])


def _json_ld_products(soup: BeautifulSoup) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.get_text())
        except ValueError:
            logger.debug("Skipping JSON-LD that is not valid JSON")
            continue
        products.extend(_products(data))
    return products


def _image_values(value: Any) -> Iterator[str]:
    """Yields URLs from a JSON-LD ``image``: a string, an ``ImageObject`` or a list."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        url = value.get("url") or value.get("contentUrl")
        if isinstance(url, str):
            yield url
    elif isinstance(value, list):
        for item in value:
            yield from _image_values(item)


def _product_facts(product: dict[str, Any]) -> list[str]:
    """Short ``key: value`` lines from a JSON-LD product, for the LLM."""
    lines: list[str] = []
    for key in ("name", "description", "sku"):
        if isinstance(product.get(key), str):
            lines.append(f"{key}: {product[key]}")
    brand = product.get("brand")
    if isinstance(brand, dict):
        brand = brand.get("name")
    if isinstance(brand, str):
        lines.append(f"brand: {brand}")
    offers = product.get("offers")
    for offer in offers if isinstance(offers, list) else [offers]:
        if isinstance(offer, dict) and offer.get("price") is not None:
            currency = offer.get("priceCurrency", "")
            lines.append(f"price: {offer['price']} {currency}".rstrip())
    return lines


def _declared_small(img: Tag) -> bool:
    """Whether an ``<img>`` declares a width or height under `MIN_SIDE`."""
    for attribute in ("width", "height"):
        value = img.get(attribute)
        if isinstance(value, str) and value.strip().isdigit() and int(value) < MIN_SIDE:
            return True
    return False


def _meta(soup: BeautifulSoup, key: str) -> str:
    """The content of ``<meta property=key>`` or ``<meta name=key>``, or ``""``."""
    for attribute in ("property", "name"):
        tag = soup.find("meta", attrs={attribute: key})
        if isinstance(tag, Tag):
            content = tag.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()
    return ""


def _image_candidates(
    soup: BeautifulSoup, products: list[dict[str, Any]], base_url: str
) -> list[str]:
    raw: list[str] = [_meta(soup, key) for key in _IMAGE_META]
    for product in products:
        raw.extend(_image_values(product.get("image")))
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src")
        if isinstance(src, str) and not _declared_small(img):
            raw.append(src)
    urls: list[str] = []
    for value in raw:
        value = value.strip()
        if not value or value.startswith("data:"):
            continue
        absolute = urljoin(base_url, value)
        parts = urlsplit(absolute)
        if parts.scheme not in ("http", "https") or parts.path.lower().endswith(".svg"):
            continue
        if absolute not in urls:
            urls.append(absolute)
    return urls


def _clip(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    """Cuts ``text`` to ``limit`` characters, with a warning when it does."""
    if len(text) <= limit:
        return text
    logger.warning("Text is %d characters; only the first %d are used.", len(text), limit)
    return text[:limit]


def parse_page(html: bytes | str, base_url: str) -> Page:
    """Reads the text and photo candidates of an HTML page.

    Args:
        html: The page.
        base_url: The page URL, for resolving relative links.

    Returns:
        The page.
    """
    soup = BeautifulSoup(html, "html.parser")
    products = _json_ld_products(soup)
    images = _image_candidates(soup, products, base_url)
    lines: list[str] = []
    if soup.title is not None and soup.title.get_text(strip=True):
        lines.append(f"Title: {soup.title.get_text(strip=True)}")
    description = _meta(soup, "description") or _meta(soup, "og:description")
    if description:
        lines.append(f"Meta description: {description}")
    for product in products:
        lines.append("Structured product data:")
        lines.extend(f"  {line}" for line in _product_facts(product))
    for tag in soup.find_all(_NOISE_TAGS):
        tag.decompose()
    body = soup.body or soup
    lines.append("Page text:")
    lines.extend(line for line in body.get_text("\n", strip=True).splitlines() if line.strip())
    logger.debug("Page %s: %d photo candidates", base_url, len(images))
    return Page(url=base_url, text=_clip("\n".join(lines)), image_urls=images)


def read_text(path: Path) -> str:
    """Reads a pasted product description from a UTF-8 text file.

    Args:
        path: The text file.

    Returns:
        Its text, at most `MAX_TEXT_CHARS` characters.

    Raises:
        OSError, UnicodeDecodeError: The file cannot be read as UTF-8 text.
    """
    return _clip(path.read_text(encoding="utf-8").strip())


def _save_image(body: bytes, folder: Path, number: int) -> Path | None:
    """Writes one downloaded photo if Pillow reads it as JPEG, PNG or WebP.

    Returns:
        The saved file, or ``None`` when the bytes are not such an image.
    """
    try:
        with Image.open(BytesIO(body)) as img:
            extension = _FORMATS.get(img.format or "")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return None
    if extension is None:
        return None
    path = folder / f"img_{number}{extension}"
    path.write_bytes(body)
    return path


def download_images(
    urls: Sequence[str], folder: Path, client: httpx2.Client, limit: int = MAX_IMAGES
) -> list[Path]:
    """Downloads photos until ``limit`` usable ones are saved.

    A photo is kept only if it passes `check_images` with no warning, so unreadable
    files and photos under `MIN_SIDE` pixels on the shorter side are dropped (logged at
    INFO). At most `MAX_CANDIDATES` URLs are tried.

    Args:
        urls: Candidate photo URLs, best first.
        folder: Where ``img_1.jpg`` … go; must exist.
        client: Client from `open_client`.
        limit: Most photos to keep.

    Returns:
        The saved photos, in candidate order.
    """
    saved: list[Path] = []
    for url in urls[:MAX_CANDIDATES]:
        if len(saved) >= limit:
            break
        try:
            body, kind, _ = _download(client, url, MAX_IMAGE_BYTES)
        except FetchError as e:
            logger.info("Skipping photo: %s", e)
            continue
        if not kind.startswith("image/"):
            logger.info("Skipping photo %s: Content-Type %s", url, kind or "missing")
            continue
        path = _save_image(body, folder, len(saved) + 1)
        if path is None:
            logger.info("Skipping photo %s: not a JPEG, PNG or WebP image", url)
            continue
        try:
            warnings = check_images([path])
        except ImageCheckError as e:
            warnings = e.problems
        if warnings:
            path.unlink()
            logger.info("Skipping photo %s: %s", url, warnings[0])
            continue
        logger.debug("Saved %s as %s", url, path.name)
        saved.append(path)
    return saved
