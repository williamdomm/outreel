"""Honour ``robots.txt`` (RFC 9309) for requests made by a program rather than a person.

`RobotsGate.check` is a request hook: before each request, redirects included, it reads the
host's ``/robots.txt`` once and refuses paths that file disallows for the ``outreel`` user
agent. The rules are matched here because ``urllib.robotparser`` supports neither the ``*``
and ``$`` wildcards nor the longest-match rule, and so would allow paths that sites close.
"""

from __future__ import annotations

import logging
import re
import string
from urllib.parse import quote

import httpx2

from .fetcherrors import RobotsDisallowedError, TemporaryFetchError

logger = logging.getLogger(__name__)

MAX_ROBOTS_BYTES = 500 * 1024
"""How much of a ``robots.txt`` is read; RFC 9309 asks for at least 500 KiB."""

_PRODUCT_TOKEN = re.compile(r"\*|[a-z_-]+")


def _encode(value: str) -> str:
    """Percent-encodes what is not ASCII, so rules and request paths compare equal."""
    return quote(value, safe=string.punctuation)


def _matches(pattern: str, path: str) -> bool:
    """Whether a rule's path pattern (``*`` wildcards, ``$`` end anchor) matches ``path``."""
    anchored = pattern.endswith("$")
    first, *rest = pattern.removesuffix("$").split("*")
    if not path.startswith(first):
        return False
    position = len(first)
    if anchored:
        if not rest:
            return position == len(path)
        last = rest.pop()
    for part in rest:
        found = path.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return not anchored or (len(path) - len(last) >= position and path.endswith(last))


def is_allowed(robots: str, path: str, agent: str) -> bool:
    """Whether ``robots.txt`` text lets ``agent`` request ``path``.

    The groups naming the agent apply, else those for ``*``. The longest matching rule
    wins; between equally long ones, ``Allow`` does. No matching rule means allowed.

    Args:
        robots: Content of the ``robots.txt``.
        path: Path and query of the request, e.g. ``/shop?page=2``.
        agent: Product token of the user agent, e.g. ``outreel``.
    """
    groups: dict[str, list[tuple[bool, str]]] = {}
    agents: list[str] = []
    in_header = False
    for line in robots.lstrip("\ufeff").splitlines():
        key, _, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if not in_header:
                agents = []
            in_header = True
            token = _PRODUCT_TOKEN.match(value.lower())
            if token:
                agents.append(token.group())
                groups.setdefault(token.group(), [])
        elif key in ("allow", "disallow"):
            in_header = False
            if value:
                for name in agents:
                    groups[name].append((key == "allow", _encode(value)))
    target = _encode(path)
    matching = [
        (len(pattern), allow)
        for allow, pattern in groups.get(agent.lower(), groups.get("*", []))
        if _matches(pattern, target)
    ]
    return max(matching)[1] if matching else True


class RobotsGate:
    """Request hook that refuses what a host's ``robots.txt`` disallows.

    Each host's file is read once per gate. As in RFC 9309, a 4xx answer means there are no
    rules, and a file that cannot be read (network error, 429 or 5xx) means nothing may be
    fetched for now.

    Args:
        client: The client the hook is added to; it also fetches the ``robots.txt`` files.
        agent: Product token of the user agent.
    """

    def __init__(self, client: httpx2.Client, agent: str) -> None:
        """Creates a gate with no ``robots.txt`` read yet."""
        self._client = client
        self._agent = agent
        self._files: dict[httpx2.URL, str] = {}
        self._reading = False

    def check(self, request: httpx2.Request) -> None:
        """Checks one request.

        Raises:
            outreel_studio.fetcherrors.RobotsDisallowedError: The path is disallowed.
            outreel_studio.fetcherrors.TemporaryFetchError: The ``robots.txt`` cannot be read now.
        """
        if self._reading:  # the request for a robots.txt itself, or its redirect
            return
        location = request.url.join("/robots.txt")
        if location not in self._files:
            self._reading = True
            try:
                self._files[location] = self._read(location)
            finally:
                self._reading = False
        path = request.url.raw_path.decode("ascii")
        if not is_allowed(self._files[location], path, self._agent):
            raise RobotsDisallowedError(f"{request.url} is disallowed by {location}")

    def _read(self, location: httpx2.URL) -> str:
        """Downloads a ``robots.txt``; empty when the host has none."""
        try:
            with self._client.stream("GET", location) as response:
                status = response.status_code
                if status == 429 or status >= 500:
                    raise TemporaryFetchError(f"{location}: HTTP {status}")
                if status >= 400:
                    logger.debug("No robots.txt at %s (HTTP %d)", location, status)
                    return ""
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) >= MAX_ROBOTS_BYTES:
                        break
        except httpx2.HTTPError as e:
            raise TemporaryFetchError(f"{location}: {e}") from e
        return bytes(body[:MAX_ROBOTS_BYTES]).decode("utf-8", errors="replace")
