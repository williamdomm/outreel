"""The font a video's text is drawn with: whether it has every letter, and how wide text is.

libass takes a letter that the chosen font lacks from another font, which shows: "Arial
Black" has no Vietnamese letters such as "Ữ". `choose_typeface` then takes a bold font that
can draw all of the text. `Typeface.fit` keeps long text inside the frame.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from .settings import check_font, find_font

logger = logging.getLogger(__name__)

FALLBACKS = ("Arial Bold", "Noto Sans Bold", "DejaVu Sans Bold", "Liberation Sans Bold")
"""Fonts to use, in this order, when the chosen one lacks letters of the text."""

_PROBE_SIZE = 200
_MEASURE_SIZE = 1000
_WIDE_LETTER = 0.62
"""Width of an upper-case letter as a share of the ASS font size, for a font not found."""
_MIN_ONE_LINE = 0.6
"""Smallest share of its size a text is shrunk to before it is split into two lines."""


@lru_cache(maxsize=16)
def _load(path: Path, size: int) -> ImageFont.FreeTypeFont | None:
    try:
        # The basic engine is in every Pillow build, so all computers get the same result.
        return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC)
    except (OSError, ValueError):
        return None


def _lacks(path: Path, letters: str) -> int:
    """How many of the letters a font file has no glyph for; 0 if it cannot be read."""
    font = _load(path, _PROBE_SIZE)
    if font is None:
        return 0
    missing = bytes(font.getmask("\U0010fffe"))
    return sum(bytes(font.getmask(letter)) == missing for letter in letters)


@dataclass(frozen=True)
class Typeface:
    """A font by name, with its file when it was found.

    Attributes:
        name: Family or full name, as libass looks it up.
        path: The font file, or ``None`` if unknown; widths are then estimated.
    """

    name: str
    path: Path | None = None

    def width(self, text: str, size: float) -> float:
        """Width in pixels of one line of text at an ASS font size."""
        font = _load(self.path, _MEASURE_SIZE) if self.path is not None else None
        if font is None:
            return len(text) * _WIDE_LETTER * size
        # An ASS font size is the height from ascent to descent, not the em square.
        # Letter by letter, because libass does not move pairs such as "AV" together.
        length = sum(font.getlength(letter) for letter in text)
        return length * size / sum(font.getmetrics())

    def fit(self, lines: list[str], size: int, room: int) -> tuple[list[str], int]:
        """Makes text fit a width: smaller, or on two lines if it would get too small.

        Two lines are at most half as high each, so they take no more height than one.

        Args:
            lines: The lines of the text.
            size: ASS font size to use if the text fits.
            room: Largest width in pixels.

        Returns:
            The lines to draw and their font size.
        """
        widest = max((self.width(line, size) for line in lines), default=0)
        if widest <= room:
            return lines, size
        shrunk = int(size * room / widest)
        words = lines[0].split()
        if len(lines) > 1 or len(words) < 2 or shrunk >= size * _MIN_ONE_LINE:
            return lines, shrunk
        splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
        best = min(splits, key=lambda pair: max(self.width(line, size) for line in pair))
        halves = max(self.width(line, size) for line in best)
        two_lines = min(size // 2, int(size * room / halves))
        return (list(best), two_lines) if two_lines > shrunk else (lines, shrunk)


def choose_typeface(fonts_dir: Path, family: str, texts: list[str]) -> Typeface:
    """Finds the font for a video's text.

    Args:
        fonts_dir: Folder libass searches for fonts.
        family: The wanted font; a warning is logged if it is not in the folder.
        texts: Everything that will be drawn, in any case.

    Returns:
        The wanted font, or the one of `FALLBACKS` that lacks fewer letters of the text.
    """
    path = check_font(fonts_dir, family)
    if path is None:
        return Typeface(family)
    letters = "".join(sorted({c for text in texts for c in text.upper() if not c.isspace()}))
    lacking = _lacks(path, letters)
    best = Typeface(family, path)
    for name in FALLBACKS:
        if lacking == 0:
            break
        other = find_font(fonts_dir, name)
        if other is not None and (fewer := _lacks(other, letters)) < lacking:
            best, lacking = Typeface(name, other), fewer
    if best.name != family:
        logger.info("%s lacks letters of this text; %s is used instead", family, best.name)
    return best
