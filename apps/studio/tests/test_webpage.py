"""Reading product pages and photos, with every request served by ``httpx2.MockTransport``."""

from __future__ import annotations

import json
from collections.abc import Callable
from io import BytesIO
from pathlib import Path

import httpcore2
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


@pytest.mark.parametrize(
    ("address", "public"),
    [
        (PUBLIC_IP, True),
        ("2606:4700::1111", True),
        ("64:ff9b::5db8:d70e", True),  # NAT64 of a public IPv4 address
        ("127.0.0.1", False),
        ("::ffff:127.0.0.1", False),
        ("64:ff9b::7f00:1", False),  # NAT64 of 127.0.0.1
        ("64:ff9b::a9fe:a9fe", False),  # NAT64 of 169.254.169.254
        ("::a9fe:a9fe", False),  # IPv4-compatible 169.254.169.254
        ("2002:7f00:1::", False),  # 6to4 of 127.0.0.1
        ("fe80::1%en0", False),
    ],
)
def test_is_public_address(address: str, public: bool) -> None:
    assert webpage.is_public_address(address) is public


class RecordingBackend(httpcore2.NetworkBackend):
    """Opens no socket; records where a connection would go."""

    def __init__(self, refuse: set[str] | None = None) -> None:
        self.hosts: list[str] = []
        self.refuse = refuse or set()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: object = None,
    ) -> httpcore2.NetworkStream:
        self.hosts.append(host)
        if host in self.refuse:
            raise httpcore2.ConnectError(f"refused by {host}")
        return httpcore2.MockStream([b"HTTP/1.1 204 No Content\r\n\r\n"])


def test_backend_connects_to_checked_address(public_dns: dict[str, list[str]]) -> None:
    public_dns["shop.example"] = ["93.184.215.15", PUBLIC_IP]
    inner = RecordingBackend(refuse={"93.184.215.15"})
    webpage.PublicOnlyBackend(inner).connect_tcp("shop.example", 443)
    assert inner.hosts == ["93.184.215.15", PUBLIC_IP]  # an address, never the name


def test_backend_refuses_non_public_address(public_dns: dict[str, list[str]]) -> None:
    public_dns["rebind.example"] = ["169.254.169.254"]
    inner = RecordingBackend()
    with pytest.raises(FetchError, match="not a public address"):
        webpage.PublicOnlyBackend(inner).connect_tcp("rebind.example", 80)
    assert inner.hosts == []
    with pytest.raises(FetchError, match="Unix sockets"):
        webpage.PublicOnlyBackend(inner).connect_unix_socket("/var/run/docker.sock")


def test_open_client_refuses_dns_rebinding(monkeypatch: pytest.MonkeyPatch) -> None:
    """The request hook sees a public address, the connection a private one."""
    answers = iter([[PUBLIC_IP], ["127.0.0.1"]])
    monkeypatch.setattr(webpage, "_resolve", lambda host: next(answers))
    with open_client() as client, pytest.raises(FetchError, match=r"127\.0\.0\.1"):
        fetch_page("http://rebind.example/", client)


def test_open_client_keeps_no_cookies() -> None:
    seen: list[httpx2.Request] = []
    routes = {
        BASE: httpx2.Response(200, headers={"Set-Cookie": "session=abc; Path=/"}, html=PAGE),
        "https://shop.example/img/og.jpg": httpx2.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=jpeg()
        ),
    }
    with client_for(routes, seen) as client:
        fetch_page(BASE, client)
        client.get("https://shop.example/img/og.jpg")
        assert len(client.cookies) == 0
    assert "cookie" not in seen[-1].headers


def test_download_images_keeps_existing_file_when_photo_is_rejected(tmp_path: Path) -> None:
    folder = tmp_path / "photos"
    folder.mkdir()
    own = folder / "img_1.jpg"
    own.write_bytes(b"my own photo")
    routes = {
        "https://cdn.example/small.jpg": httpx2.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=jpeg((100, 100))
        ),
    }
    with client_for(routes, []) as client:
        saved = download_images(["https://cdn.example/small.jpg"], folder, client)
    assert saved == []
    assert own.read_bytes() == b"my own photo"
    assert sorted(p.name for p in folder.iterdir()) == ["img_1.jpg"]


def test_photo_paths(tmp_path: Path) -> None:
    for name in ("img_1.jpg", "img_2.webp", "img_7.jpg", "img_1.gif", "photo.jpg"):
        (tmp_path / name).write_bytes(b"x")
    assert [p.name for p in webpage.photo_paths(tmp_path)] == ["img_1.jpg", "img_2.webp"]
    assert webpage.photo_paths(tmp_path / "missing") == []


def test_parse_page_structured_fields() -> None:
    html = PAGE.replace(
        "<footer>Copyright</footer>",
        '<img src="http://[broken"><footer>Write to INFO@shop.example. '
        '<a href="mailto:hello%40shop.example?subject=Hi">Mail</a></footer>',
    )
    page = parse_page(html, BASE)
    assert page.title == "Frost Bottle | Shop"
    assert page.description == "A bottle that keeps drinks cold for 24 hours."
    assert page.body.splitlines()[0] == "Frost Bottle"
    assert page.emails == ["hello@shop.example", "info@shop.example"]
    (product,) = page.products
    assert (product.name, product.brand, product.price) == ("Frost Bottle", "Frost", "24.99 USD")
    assert product.image_urls == ("https://cdn.example/a.jpg", "https://cdn.example/b.jpg")


@pytest.mark.parametrize(("status", "temporary"), [(404, False), (429, True), (503, True)])
def test_temporary_errors(status: int, temporary: bool) -> None:
    with (
        client_for({BASE: httpx2.Response(status)}, []) as client,
        pytest.raises(FetchError) as caught,
    ):
        fetch_page(BASE, client)
    assert isinstance(caught.value, webpage.TemporaryFetchError) is temporary
