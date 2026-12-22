"""``robots.txt`` rules and the request hook that applies them, without network."""

from __future__ import annotations

from collections.abc import Callable

import httpx2
import pytest

from outreel_studio import webpage
from outreel_studio.robots import is_allowed
from outreel_studio.webpage import (
    RobotsDisallowedError,
    TemporaryFetchError,
    fetch_page,
    open_client,
)

HTML = httpx2.Response(200, html="<title>Shop</title>")


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(webpage, "_resolve", lambda host: ["93.184.215.14"])


@pytest.mark.parametrize(
    ("robots", "path", "allowed"),
    [
        ("", "/", True),
        ("User-agent: *\nDisallow: /", "/", False),
        ("User-agent: *\nDisallow:", "/", True),
        ("User-agent: *\nDisallow: /*", "/", False),
        ("User-agent: *\nDisallow: /cart", "/", True),
        ("User-agent: *\nAllow: /\nDisallow: /shop", "/shop/a", False),
        ("User-agent: *\nDisallow: /\nAllow: /$", "/", True),
        ("User-agent: *\nDisallow: /\nAllow: /$", "/a", False),
        ("User-agent: *\nDisallow: /*.json$", "/a.json", False),
        ("User-agent: *\nDisallow: /*.json$", "/a.json?x", True),
        ("User-agent: *\nDisallow: /a\nAllow: /a", "/a", True),
        ("User-agent: *\nDisallow: /caf\u00e9", "/caf%C3%A9", False),
        ("User-agent: *\nDisallow: /\n\nUser-agent: Outreel/1.0\nDisallow: /x", "/", True),
        ("User-agent: other\nUser-agent: outreel\nDisallow: / # all", "/", False),
        ("User-agent: other\nDisallow: /", "/", True),
        ("Disallow: /", "/", True),
    ],
)
def test_is_allowed(robots: str, path: str, allowed: bool) -> None:
    assert is_allowed(robots, path, "outreel") is allowed


def _client(
    robots: Callable[[], httpx2.Response], seen: list[str], redirect: str = ""
) -> httpx2.Client:
    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(str(request.url))
        if request.url.path == "/robots.txt":
            return robots()
        if redirect and request.url.path == "/":
            return httpx2.Response(302, headers={"Location": redirect})
        return HTML

    return open_client(httpx2.MockTransport(handle), honour_robots=True)


def test_gate_reads_robots_once_and_refuses() -> None:
    seen: list[str] = []
    with _client(lambda: httpx2.Response(200, text="User-agent: *\nDisallow: /no"), seen) as client:
        assert fetch_page("https://shop.example/a", client).title == "Shop"
        with pytest.raises(RobotsDisallowedError, match="disallowed by"):
            fetch_page("https://shop.example/no", client)
    assert seen == ["https://shop.example/robots.txt", "https://shop.example/a"]


def test_gate_checks_redirect_targets() -> None:
    seen: list[str] = []
    with (
        _client(
            lambda: httpx2.Response(200, text="User-agent: *\nDisallow: /no"),
            seen,
            "https://other.example/no",
        ) as client,
        pytest.raises(RobotsDisallowedError),
    ):
        fetch_page("https://shop.example/", client)
    assert "https://other.example/robots.txt" in seen
    assert "https://other.example/no" not in seen


def test_missing_robots_allows_and_server_error_refuses() -> None:
    with _client(lambda: httpx2.Response(404), []) as client:
        assert fetch_page("https://shop.example/", client).title == "Shop"
    with (
        _client(lambda: httpx2.Response(503), []) as client,
        pytest.raises(TemporaryFetchError, match="HTTP 503"),
    ):
        fetch_page("https://shop.example/", client)
