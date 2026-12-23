"""The optional AI disclosure: a small label on the video, its cover and the preview.

The operator writes the text and decides whether a label is needed; nothing here knows the
rules of a platform or a country. The label stands in the strip below the subtitles, on
the left unless the logo is there, and is made smaller when it is too long for the space,
so it never covers text, the product or the logo.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import ffmpeg
from .layout import Layout, LogoCorner
from .subtitles import event, header

logger = logging.getLogger(__name__)

MAX_SIZE = 40
"""Largest font size; a low strip makes it smaller."""

OUTLINE = 2
GAP = 24
"""Pixels kept free between the label and the logo."""

_PROBE_SIZE = 14
"""Font size the text is measured at, small enough for the longest label to fit."""


def fingerprint(text: str) -> str:
    """A short hash of the label, stored in the video's metadata for ``batch``."""
    return f"outreel-label:{hashlib.sha256(text.encode()).hexdigest()[:16]}"


@dataclass(frozen=True)
class PlacedLabel:
    """A label sized and placed for one canvas.

    Attributes:
        text: The words, drawn as written.
        x: Edge the text starts from: its left one, or its right one when ``right``.
        y: Vertical centre.
        size: Font size.
        right: Whether the label is on the right.
    """

    text: str
    x: int
    y: int
    size: int
    right: bool

    def event(self, seconds: float) -> str:
        """The ASS event that shows the label from the start for ``seconds``."""
        tags = rf"\an{6 if self.right else 4}\pos({self.x},{self.y})"
        return event(0, seconds, rf"{{{tags}\fs{self.size}\bord{OUTLINE}\shad0}}{self.text}")


def _text_width(text: str, layout: Layout, font: str, fonts_dir: Path, work: Path) -> int:
    """Draws the text at `_PROBE_SIZE` as libass will, and measures it in pixels.

    Raises:
        RuntimeError: ffmpeg failed, or no font on this machine can draw the text.
    """
    probe, picture = work / "label.ass", work / "label.png"
    label = PlacedLabel(text, 0, layout.height // 2, _PROBE_SIZE, right=False)
    plain = label.event(10).replace(rf"\bord{OUTLINE}", r"\bord0")
    probe.write_text(header(font, layout) + plain, encoding="utf-8")
    draw = f"ass={probe.name}:fontsdir={ffmpeg.filter_value(fonts_dir.as_posix())}"
    args = ["-f", "lavfi", "-i", f"color=black:s={layout.width}x{layout.height}", "-vf", draw]
    ffmpeg.run([*args, "-frames:v", "1", "-update", "1", str(picture.resolve())], cwd=work)
    with Image.open(picture) as im:
        box = im.convert("L").point(lambda level: 255 if level > 40 else 0).getbbox()
    if box is None:
        raise RuntimeError(f"no font can draw the AI label {text!r}; set OUTREEL_SUBTITLE_FONT")
    return box[2]


def place_label(
    text: str, layout: Layout, corner: LogoCorner | None, font: str, fonts_dir: Path, work: Path
) -> PlacedLabel:
    """Sizes a label and finds its place clear of everything else on the frame.

    Args:
        text: The words; one line without braces or backslashes (`models.check_ai_label`).
        layout: Frame geometry.
        corner: The logo's corner, or ``None`` without a logo.
        font: Font family.
        fonts_dir: Folder libass searches for fonts.
        work: Folder for the measuring files.

    Returns:
        The label, in the strip below the subtitles.

    Raises:
        RuntimeError: ffmpeg failed, or no font can draw the text.
    """
    strip = layout.logo_bottom
    width = layout.width - 2 * layout.margin_h
    if corner is not None and not corner.is_top:
        width -= layout.logo_max_width + GAP
    size = min(MAX_SIZE, strip.height - 4 * OUTLINE)
    natural = _text_width(text, layout, font, fonts_dir, work) * size / _PROBE_SIZE
    room = width - 2 * OUTLINE
    if natural > room:
        size = int(size * room / natural)
        logger.info("The AI label is long; it is drawn at %d px to fit", size)
    right = corner is LogoCorner.BOTTOM_LEFT
    x = layout.width - layout.margin_h - OUTLINE if right else layout.margin_h + OUTLINE
    return PlacedLabel(text, x, (strip.top + strip.bottom) // 2, size, right)
