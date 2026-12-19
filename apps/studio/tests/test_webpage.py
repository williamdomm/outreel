"""Reading product pages and photos, with every request served by ``httpx2.MockTransport``."""

from __future__ import annotations

import json
from collections.abc import Callable
from io import BytesIO
from pathlib import Path

import httpx2
import pytest
from PIL import Image

from outreel_studio import webpage
from outreel_studio.webpage import (
    MAX_TEXT_CHARS,
    FetchError,
    check_public_url,
    download_images,
    fetch_page,
    open_client,
    parse_page,
    read_text,
)

PUBLIC_IP = "93.184.215.14"
BASE = "https://shop.example/p/bottle"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """Resolves every host to a public address, unless a test sets another one."""
    table: dict[str, list[str]] = {}
    monkeypatch.setattr(webpage, "_resolve", lambda host: table.get(host, [PUBLIC_IP]))
    return table


def jpeg(size: tuple[int, int] = (800, 600)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, (200, 60, 40)).save(buffer, format="JPEG")
    return buffer.getvalue()


Handler = Callable[[httpx2.Request], httpx2.Response]


def client_for(routes: dict[str, httpx2.Response], seen: list[httpx2.Request]) -> httpx2.Client:
    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return routes.get(str(request.url), httpx2.Response(404))

    return open_client(transport=httpx2.MockTransport(handle))


PAGE = f"""<!doctype html>
<html><head>
<title>Frost Bottle | Shop</title>
<meta name="description" content="A bottle that keeps drinks cold for 24 hours.">
<meta property="og:image" content="/img/og.jpg">
<script type="application/ld+json">{
    json.dumps(
        {
            "@context": "https://schema.org",
            "@graph": [
                {
                    "@type": "Product",
                    "name": "Frost Bottle",
                    "brand": {"@type": "Brand", "name": "Frost"},
                    "image": ["https://cdn.example/a.jpg", {"url": "https://cdn.example/b.jpg"}],
                    "offers": {"@type": "Offer", "price": "24.99", "priceCurrency": "USD"},
                }
            ],
        }
    )
}</script>
<script>var tracking = "do not read";</script>
<style>body {{ color: red }}</style>
</head><body>
<nav>Home | Cart</nav>
<h1>Frost Bottle</h1>
<p>Keeps drinks cold for 24 hours.</p>
<img src="/img/icon.png" width="32" height="32">
<img src="https://cdn.example/a.jpg">
<img data-src="/img/lazy.jpg">
<img src="data:image/png;base64,AAAA">
<img src="/img/logo.svg">
<footer>Copyright</footer>
</body></html>"""


def test_parse_page_text_and_candidates() -> None:
    page = parse_page(PAGE, BASE)
    assert page.text.splitlines()[:7] == [
        "Title: Frost Bottle | Shop",
        "Meta description: A bottle that keeps drinks cold for 24 hours.",
        "Structured product data:",
        "  name: Frost Bottle",
        "  brand: Frost",
        "  price: 24.99 USD",
        "Page text:",
    ]
    assert "Keeps drinks cold for 24 hours." in page.text
    for noise in ("tracking", "color: red", "Home | Cart", "Copyright"):
        assert noise not in page.text
    assert page.image_urls == [
        "https://shop.example/img/og.jpg",
        "https://cdn.example/a.jpg",
        "https://cdn.example/b.jpg",
        "https://shop.example/img/lazy.jpg",
    ]


def test_parse_page_skips_bad_json_ld_and_clips_text() -> None:
    html = (
        '<html><body><script type="application/ld+json">{not json</script>'
        f"<p>{'word ' * (MAX_TEXT_CHARS // 2)}</p></body></html>"
    )
    page = parse_page(html, BASE)
    assert len(page.text) == MAX_TEXT_CHARS
    assert page.image_urls == []


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://shop.example/x", "Only http and https"),
        ("file:///etc/passwd", "Only http and https"),
        ("https://someone@shop.example/", "user name or password"),
        ("https:///path", "no host"),
        ("http://127.0.0.1/admin", "not a public address"),
        ("http://[::1]/", "not a public address"),
        ("http://192.168.1.10/", "not a public address"),
        ("http://169.254.169.254/latest/meta-data", "not a public address"),
        ("http://intranet.example/", "not a public address"),
    ],
)
def test_check_public_url_refuses(url: str, message: str, public_dns: dict[str, list[str]]) -> None:
    public_dns["intranet.example"] = [PUBLIC_IP, "10.0.0.5"]
    with pytest.raises(FetchError, match=message):
        check_public_url(url)


def test_check_public_url_unresolvable(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(host: str) -> list[str]:
        raise OSError("no such host")

    monkeypatch.setattr(webpage, "_resolve", fail)
    with pytest.raises(FetchError, match=r"Cannot resolve shop\.example"):
        check_public_url(BASE)


def test_check_public_url_accepts_public() -> None:
    check_public_url(BASE)
    check_public_url(f"http://{PUBLIC_IP}/")


def test_fetch_page_sends_user_agent() -> None:
    seen: list[httpx2.Request] = []
    routes = {BASE: httpx2.Response(200, html=PAGE)}
    with client_for(routes, seen) as client:
        page = fetch_page(BASE, client)
    assert page.url == BASE
    assert page.text.startswith("Title: Frost Bottle")
    (request,) = seen
    assert request.headers["User-Agent"] == "outreel"
    assert "Cookie" not in request.headers


def test_fetch_page_refuses_redirect_to_private_address() -> None:
    seen: list[httpx2.Request] = []
    routes = {BASE: httpx2.Response(302, headers={"Location": "http://127.0.0.1/secret"})}
    with client_for(routes, seen) as client, pytest.raises(FetchError, match="not a public"):
        fetch_page(BASE, client)
    assert [str(r.url) for r in seen] == [BASE]


def test_fetch_page_follows_public_redirect() -> None:
    seen: list[httpx2.Request] = []
    final = "https://shop.example/p/bottle-2"
    routes = {
        BASE: httpx2.Response(301, headers={"Location": final}),
        final: httpx2.Response(200, html="<title>Moved</title>"),
    }
    with client_for(routes, seen) as client:
        page = fetch_page(BASE, client)
    assert page.url == final


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx2.Response(404), "HTTP 404"),
        (httpx2.Response(200, json={}), "not an HTML page"),
        (
            httpx2.Response(200, headers={"Content-Type": "text/html"}, content=b"x" * 10),
            "larger than",
        ),
        (
            httpx2.Response(
                200, headers={"Content-Type": "text/html", "Content-Length": "99999999"}
            ),
            "larger than",
        ),
    ],
)
def test_fetch_page_errors(
    response: httpx2.Response, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(webpage, "MAX_PAGE_BYTES", 5)
    with client_for({BASE: response}, []) as client, pytest.raises(FetchError, match=message):
        fetch_page(BASE, client)


def test_fetch_page_network_error() -> None:
    def broken(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    with (
        open_client(transport=httpx2.MockTransport(broken)) as client,
        pytest.raises(FetchError, match="refused"),
    ):
        fetch_page(BASE, client)


def test_download_images_keeps_large_valid_photos(tmp_path: Path) -> None:
    folder = tmp_path / "photos"
    folder.mkdir()
    png = BytesIO()
    Image.new("RGB", (500, 500)).save(png, format="PNG")
    gif = BytesIO()
    Image.new("RGB", (500, 500)).save(gif, format="GIF")
    routes = {
        "https://cdn.example/1.jpg": httpx2.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=jpeg()
        ),
        "https://cdn.example/small.jpg": httpx2.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=jpeg((100, 100))
        ),
        "https://cdn.example/fake.jpg": httpx2.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=b"not an image"
        ),
        "https://cdn.example/page.jpg": httpx2.Response(200, html="<p>hi</p>"),
        "https://cdn.example/anim.gif": httpx2.Response(
            200, headers={"Content-Type": "image/gif"}, content=gif.getvalue()
        ),
        "https://cdn.example/2.png": httpx2.Response(
            200, headers={"Content-Type": "image/png"}, content=png.getvalue()
        ),
        "https://cdn.example/3.jpg": httpx2.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=jpeg()
        ),
    }
    urls = [
        "https://cdn.example/1.jpg",
        "https://cdn.example/missing.jpg",
        "https://cdn.example/small.jpg",
        "https://cdn.example/fake.jpg",
        "https://cdn.example/page.jpg",
        "https://cdn.example/anim.gif",
        "https://cdn.example/2.png",
        "https://cdn.example/3.jpg",
    ]
    seen: list[httpx2.Request] = []
    with client_for(routes, seen) as client:
        saved = download_images(urls, folder, client, limit=2)
    assert [p.name for p in saved] == ["img_1.jpg", "img_2.png"]
    assert sorted(p.name for p in folder.iterdir()) == ["img_1.jpg", "img_2.png"]
    assert str(seen[-1].url) == "https://cdn.example/2.png"  # stops at the limit


def test_read_text(tmp_path: Path) -> None:
    path = tmp_path / "pasted.txt"
    path.write_text("  Frost Bottle keeps drinks cold.\n\n", encoding="utf-8")
    assert read_text(path) == "Frost Bottle keeps drinks cold."
