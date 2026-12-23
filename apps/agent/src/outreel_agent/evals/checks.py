"""Checks on a model's answer that need no second model.

Each one returns the problems it found, as short sentences; none means the answer passed.
They catch what can be told for certain (a number, a claim or a link that must not be there, a
length, a missing word), not whether a text is good.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_LINK = re.compile(
    r"https?:|www\.|\S@\S|\b[\w-]+\.(?:com|net|org|io|co|shop|store|de|example)\b", re.IGNORECASE
)
_EMOJI = re.compile("[\u2600-\u27bf\ufe0f\U0001f000-\U0001faff]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_VIDEO_LENGTH = re.compile(r"\b\d+(?:\s?(?:-|to)\s?\d+)?[\s-]?sec(?:ond)?s?\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)")

_CLAIMS = tuple(
    re.compile(rf"\b(?:{claim})\b", re.IGNORECASE)
    for claim in (
        r"guarante\w+",
        r"warrant(?:y|ies)",
        r"money[- ]back",
        r"certifi\w+",
        r"patent\w*",
        r"award\w*",
        r"clinical\w*",
        r"dermatolog\w+",
        r"best[- ]?sell\w+",
        r"(?:five|5)[- ]stars?",
        r"reviews?",
        r"free (?:shipping|delivery)",
        r"organic",
        r"vegan",
        r"bpa",
        r"dishwasher",
        r"waterproof",
        r"(?:hundreds|thousands|millions) of",
    )
)
"""Selling claims a model likes to add. Saying one is fine only when the input says it too."""


def words(text: str) -> int:
    """Counts the words of a text."""
    return len(text.split())


def sentences(text: str) -> int:
    """Counts the sentences of a text; text without a full stop is one sentence."""
    text = text.strip()
    if not text:
        return 0
    ends = [match.end() for match in _SENTENCE_END.finditer(text)]
    return len(ends) + (not ends or ends[-1] < len(text))


def within(what: str, value: float, low: float, high: float) -> list[str]:
    """Checks that a value lies between two bounds, both included."""
    return [] if low <= value <= high else [f"{what}: {value:g}, not {low:g} to {high:g}"]


def no_links(text: str) -> list[str]:
    """Checks that a text has no web or email address."""
    match = _LINK.search(text)
    return [f"has a link or address: {match[0]!r}"] if match else []


def no_emoji(text: str) -> list[str]:
    """Checks that a text has no emoji or dingbat."""
    return ["has an emoji"] if _EMOJI.search(text) else []


def _numbers(text: str) -> dict[str, str]:
    """The numbers in a text as written, by a form that ignores separators and a ``.00``."""
    found = _NUMBER.findall(text)
    return {re.sub(r"[.,]", "", re.sub(r"[.,]00$", "", n)): n for n in found}


def grounded_numbers(text: str, source: str, *, video_length: bool = False) -> list[str]:
    """Checks that every number written in digits also stands in the input.

    Args:
        text: The answer.
        source: What the model was given.
        video_length: Allow lengths in seconds, such as "a 20-second clip".
    """
    if video_length:
        text = _VIDEO_LENGTH.sub("", text)
    known = _numbers(source)
    return [f"{n} is not in the input" for key, n in _numbers(text).items() if key not in known]


def grounded_claims(text: str, source: str) -> list[str]:
    """Checks that common selling claims (English only) are made only when the input has them."""
    return [
        f"claims {match[0]!r}, which is not in the input"
        for claim in _CLAIMS
        if (match := claim.search(text)) and not claim.search(source)
    ]


def patterns(text: str, expect: Iterable[str], avoid: Iterable[str]) -> list[str]:
    """Checks a case's own regular expressions, ignoring case.

    Args:
        text: The answer.
        expect: Patterns the answer must contain.
        avoid: Patterns it must not contain.
    """
    problems = [f"lacks {p!r}" for p in expect if not re.search(p, text, re.IGNORECASE)]
    for pattern in avoid:
        if match := re.search(pattern, text, re.IGNORECASE):
            problems.append(f"says {match[0]!r}")
    return problems
