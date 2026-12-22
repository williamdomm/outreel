"""Errors of the page fetcher, kept apart so `webpage` and `robots` can both raise them."""

from __future__ import annotations


class FetchError(Exception):
    """A page or photo cannot be fetched, or the URL is not allowed."""


class TemporaryFetchError(FetchError):
    """The host cannot be reached now (DNS, connection, timeout, HTTP 429 or 5xx)."""


class RobotsDisallowedError(FetchError):
    """The host's ``robots.txt`` disallows the URL."""
