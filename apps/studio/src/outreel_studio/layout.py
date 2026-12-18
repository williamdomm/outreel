"""Output aspect ratios and the frame geometry of each: canvas, product box and text bands.

Every frame has three horizontal bands so text never covers the product: the headline at
the top, the product in the middle and the subtitles at the bottom (see
``meta/03-design/video-style-guide.md``). The 9:16 values are the original ones; the 1:1
and 16:9 values keep the same bands on a shorter canvas with smaller text.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

LINE_HEIGHT = 1.15
"""Height of one line of outlined uppercase text, as a multiple of the font size."""


class Aspect(StrEnum):
    """Output aspect ratios, written as on the command line."""

    PORTRAIT = "9:16"
    SQUARE = "1:1"
    LANDSCAPE = "16:9"


@dataclass(frozen=True)
class TextStyle:
    """Size and placement of one kind of on-screen text, in canvas pixels.

    Attributes:
        size: Font size.
        outline: Black outline width.
        shadow: Shadow depth.
        margin_v: Distance from the top edge (headline) or bottom edge (subtitles).
    """

    size: int
    outline: int
    shadow: int
    margin_v: int

    @property
    def line_height(self) -> int:
        """Height of one line of this text."""
        return round(self.size * LINE_HEIGHT)


@dataclass(frozen=True)
class Layout:
    """Frame geometry for one aspect ratio.

    Attributes:
        width: Canvas width.
        height: Canvas height.
        product_max_width: Widest the product photo may be drawn.
        product_max_height: Tallest the product photo may be drawn.
        product_center_y: Vertical centre of the product photo.
        margin_h: Left and right text margin.
        subtitle: Subtitle text (bottom band).
        headline: Headline text (top band).
    """

    width: int
    height: int
    product_max_width: int
    product_max_height: int
    product_center_y: int
    margin_h: int
    subtitle: TextStyle
    headline: TextStyle

    @property
    def size(self) -> tuple[int, int]:
        """Canvas size as ``(width, height)``."""
        return self.width, self.height

    @property
    def headline_bottom(self) -> int:
        """Lowest pixel row a one-line headline reaches."""
        return self.headline.margin_v + self.headline.line_height

    @property
    def subtitle_top(self) -> int:
        """Highest pixel row a one-line subtitle reaches."""
        return self.height - self.subtitle.margin_v - self.subtitle.line_height

    @property
    def product_top(self) -> int:
        """Highest pixel row the tallest allowed product photo reaches."""
        return self.product_center_y - self.product_max_height // 2

    @property
    def product_bottom(self) -> int:
        """Lowest pixel row the tallest allowed product photo reaches."""
        return self.product_center_y + (self.product_max_height + 1) // 2


LAYOUTS: dict[Aspect, Layout] = {
    Aspect.PORTRAIT: Layout(
        width=1080,
        height=1920,
        product_max_width=1000,
        product_max_height=921,  # 48 % of the height
        product_center_y=768,  # 40 % of the height
        margin_h=60,
        subtitle=TextStyle(size=86, outline=7, shadow=3, margin_v=560),
        headline=TextStyle(size=96, outline=8, shadow=4, margin_v=120),
    ),
    Aspect.SQUARE: Layout(
        width=1080,
        height=1080,
        product_max_width=1000,
        product_max_height=700,
        product_center_y=535,
        margin_h=50,
        subtitle=TextStyle(size=68, outline=6, shadow=3, margin_v=60),
        headline=TextStyle(size=72, outline=6, shadow=3, margin_v=50),
    ),
    Aspect.LANDSCAPE: Layout(
        width=1920,
        height=1080,
        product_max_width=1600,
        product_max_height=700,
        product_center_y=535,
        margin_h=80,
        subtitle=TextStyle(size=68, outline=6, shadow=3, margin_v=60),
        headline=TextStyle(size=72, outline=6, shadow=3, margin_v=50),
    ),
}
"""Geometry per aspect ratio."""


def layout_for(aspect: Aspect) -> Layout:
    """Returns the frame geometry of an aspect ratio.

    Args:
        aspect: The output aspect ratio.

    Returns:
        Its layout.
    """
    return LAYOUTS[aspect]


DEFAULT_LAYOUT = LAYOUTS[Aspect.PORTRAIT]
"""The 9:16 layout, used when no aspect is given."""
