"""Read a public product page: its text and candidate product photos (FR-S10).

Only public pages are fetched: the URL must be ``http`` or ``https`` with no user name or
password, and every request (redirects included) must go to a host whose addresses are
all public (`is_public_address`), so private, loopback and link-local addresses are
refused, also when they are embedded in NAT64 (``64:ff9b::/96``) or IPv4-compatible
(``::/96``) IPv6 addresses. The check runs twice: a request hook checks every URL, and
the network backend of `open_client` resolves the host again when it opens a
connection, checks those addresses and connects to one of them, never to a name. A
host that answers DNS with a public address for the check and a private one for the
connection (DNS rebinding) is therefore still refused. Cookies are neither stored nor
sent, and no credentials are sent. Each response has a size limit and every request a
timeout.

Photo candidates come from ``og:image`` / ``twitter:image`` meta tags, the ``image`` of a
``Product`` in JSON-LD, then ``<img>`` tags not declared smaller than `MIN_SIDE`. Each
downloaded photo goes through `check_images`; unreadable or small ones are dropped.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from http.cookiejar import CookieJar, DefaultCookiePolicy
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpcore2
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
# IPv6 ranges whose last 32 bits are an IPv4 address that `is_global` does not look at
# on Python 3.11: NAT64 (RFC 6052) and the deprecated IPv4-compatible addresses.
_IPV4_EMBEDDING = (ipaddress.IPv6Network("64:ff9b::/96"), ipaddress.IPv6Network("::/96"))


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


def is_public_address(address: str) -> bool:
    """Whether an IP address is public, looking into IPv6 addresses that embed an IPv4 one.

    Args:
        address: An IPv4 or IPv6 address, optionally with an IPv6 zone (``%en0``).

    Returns:
        ``True`` when the address is global and, for an IPv4-mapped, 6to4, NAT64
        (``64:ff9b::/96``) or IPv4-compatible (``::/96``) address, so is the IPv4
        address inside it.
    """
    ip = ipaddress.ip_address(address.split("%")[0])
    if not ip.is_global:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is None and any(ip in network for network in _IPV4_EMBEDDING):
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None and not embedded.is_global:
            return False
    return True


def _public_addresses(host: str) -> list[str]:
    """Resolves ``host`` and returns its addresses if every one of them is public.

    Raises:
        FetchError: The host cannot be resolved or one of its addresses is not public.
    """
    try:
        addresses = [host] if _is_ip(host) else _resolve(host)
    except OSError as e:
        raise FetchError(f"Cannot resolve {host}: {e}") from e
    if not addresses:
        raise FetchError(f"Cannot resolve {host}: no addresses.")
    for address in addresses:
        if not is_public_address(address):
            raise FetchError(
                f"{host} is not a public address ({address}); only public pages are fetched."
            )
    return addresses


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
    _public_addresses(host)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _guard(request: httpx2.Request) -> None:
    """Event hook run before every request, redirects included."""
    check_public_url(str(request.url))


class PublicOnlyBackend(httpcore2.NetworkBackend):
    """Network backend that connects only to public addresses it has just checked.

    The host name of each new connection is resolved here, every address is checked
    with `is_public_address`, and the TCP connection goes to one of those addresses,
    so a second DNS answer cannot send it elsewhere. TLS still verifies the
    certificate against the host name of the URL.
    """

    def __init__(self, inner: httpcore2.NetworkBackend | None = None) -> None:
        """Wraps ``inner``.

        Args:
            inner: Backend that opens the sockets; ``httpcore2.SyncBackend`` when
                ``None``.
        """
        self._inner = inner if inner is not None else httpcore2.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.NetworkStream:
        """Connects to the first reachable checked address of ``host``.

        Raises:
            FetchError: The host cannot be resolved or has a non-public address.
            httpcore2.ConnectError: No address accepts the connection.
        """
        addresses = _public_addresses(host)
        for address in addresses[:-1]:
            try:
                return self._inner.connect_tcp(
                    address, port, timeout, local_address, socket_options
                )
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout):
                logger.debug("Cannot connect to %s (%s); trying the next address", host, address)
        return self._inner.connect_tcp(addresses[-1], port, timeout, local_address, socket_options)

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.NetworkStream:
        """Refuses Unix sockets: only public network addresses are fetched."""
        raise FetchError("Unix sockets are not fetched.")

    def sleep(self, seconds: float) -> None:
        """Sleeps with the inner backend (used between connection retries)."""
        self._inner.sleep(seconds)


def _public_transport() -> httpx2.HTTPTransport:
    """An ``HTTPTransport`` whose connection pool uses `PublicOnlyBackend`."""
    transport = httpx2.HTTPTransport()
    # HTTPTransport has no network_backend argument; its pool is replaced with one
    # built from the same defaults (verified TLS, HTTP/1.1, the default limits) and the
    # checking backend.
    transport._pool = httpcore2.ConnectionPool(
        ssl_context=httpx2.create_ssl_context(),
        max_connections=100,
        max_keepalive_connections=20,
        keepalive_expiry=5.0,
        network_backend=PublicOnlyBackend(),
    )
    return transport


def open_client(transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    """Builds the HTTP client used for pages and photos.

    Args:
        transport: Transport to send requests with; when ``None``, the network through
            `PublicOnlyBackend`. Tests pass an ``httpx2.MockTransport``.

    Returns:
        A client with the ``outreel`` user agent, a timeout, at most `MAX_REDIRECTS`
        redirects, the public-address check on every request and a cookie jar that
        accepts no cookies. Proxy settings from the environment are not used, so the
        address check applies to the connection itself.
    """
    return httpx2.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT_SECONDS,
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        event_hooks={"request": [_guard]},
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
        transport=transport if transport is not None else _public_transport(),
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


def photo_paths(folder: Path, limit: int = MAX_IMAGES) -> list[Path]:
    """Lists the files in ``folder`` that `download_images` could write.

    Args:
        folder: The output folder.
        limit: Most photos `download_images` keeps.

    Returns:
        Existing ``img_1.jpg`` … ``img_<limit>.webp`` files (any of the JPEG, PNG and
        WebP extensions), sorted by name.
    """
    names = {f"img_{n}{ext}" for n in range(1, limit + 1) for ext in _FORMATS.values()}
    return sorted(folder / name for name in names if (folder / name).exists())


def _save_image(body: bytes, folder: Path, number: int) -> Path | None:
    """Writes one downloaded photo to a temporary name if Pillow reads it as JPEG, PNG or WebP.

    Returns:
        The temporary file (``img_<number><ext>.part``), or ``None`` when the bytes are
        not such an image.
    """
    try:
        with Image.open(BytesIO(body)) as img:
            extension = _FORMATS.get(img.format or "")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return None
    if extension is None:
        return None
    path = folder / f"img_{number}{extension}.part"
    path.write_bytes(body)
    return path


def download_images(
    urls: Sequence[str], folder: Path, client: httpx2.Client, limit: int = MAX_IMAGES
) -> list[Path]:
    """Downloads photos until ``limit`` usable ones are saved.

    A photo is kept only if it passes `check_images` with no warning, so unreadable
    files and photos under `MIN_SIDE` pixels on the shorter side are dropped (logged at
    INFO). At most `MAX_CANDIDATES` URLs are tried. Each photo is written to a
    temporary ``.part`` file first and renamed to ``img_<n><ext>`` only once it passes,
    so a rejected download never replaces or deletes an existing file. A kept photo
    does replace an existing file of the same name; callers that must not overwrite
    check `photo_paths` first.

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
        part = _save_image(body, folder, len(saved) + 1)
        if part is None:
            logger.info("Skipping photo %s: not a JPEG, PNG or WebP image", url)
            continue
        try:
            warnings = check_images([part])
        except ImageCheckError as e:
            warnings = e.problems
        if warnings:
            part.unlink()
            logger.info("Skipping photo %s: %s", url, warnings[0])
            continue
        path = part.replace(part.with_suffix(""))
        logger.debug("Saved %s as %s", url, path.name)
        saved.append(path)
    return saved
