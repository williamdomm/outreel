"""Interface texts in English and Vietnamese.

Templates and routes use the English text as the key; ``locales/vi.json`` holds the
Vietnamese one. A text without a translation is shown in English. ``locales/en.json`` only holds
the names of values, such as ``state:new``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from functools import cache
from importlib.resources import files

LANGUAGES = {"vi": "Tiếng Việt", "en": "English"}
"""Languages of the interface by code."""

Translate = Callable[..., str]
"""``t("Hello {name}", name="An")``: the text in the reader's language."""


@cache
def catalogue(language: str) -> dict[str, str]:
    """The translations of a language by English text (for English: only the keys)."""
    text = (files("outreel_web") / "locales" / f"{language}.json").read_text(encoding="utf-8")
    entries: dict[str, str] = json.loads(text)
    return entries


def pick_language(cookie: str | None, accept: str | None) -> str:
    """The interface language: the reader's choice, else the browser's first known one.

    Args:
        cookie: The stored choice, if any.
        accept: The ``Accept-Language`` header, if any.

    Returns:
        A key of `LANGUAGES`; English when nothing matches.
    """
    if cookie in LANGUAGES:
        return cookie
    for part in (accept or "").split(","):
        code = part.split(";")[0].strip().lower().split("-")[0]
        if code in LANGUAGES:
            return code
    return "en"


def translator(language: str) -> Translate:
    """Returns the function that translates and fills in one text."""
    entries = catalogue(language)

    def translate(text: str, **values: object) -> str:
        found = entries.get(text, text)
        return found.format(**values) if values else found

    return translate
