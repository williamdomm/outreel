"""The brand logo drawn in a corner of the video and its cover.

The logo comes from the brief (``logo``, ``logo_corner``, ``logo_opacity``) or from the
``--logo*`` options, which win. It is scaled into the strip above the headline or the one
below the subtitles (``Layout.logo_top`` / ``logo_bottom``), so it never covers text or
the product, and it does not move with the zoom.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from .images import ImageCheckError, check_images
from .layout import Layout, LogoCorner
from .models import Product

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Logo:
    """A logo to draw.

    Attributes:
        path: The image file, normally a PNG with a transparent background.
        corner: Corner of the frame.
        opacity: 1 draws the logo as it is; lower values let the video show through.
    """

    path: Path
    corner: LogoCorner = LogoCorner.TOP_RIGHT
    opacity: float = 0.85

    def fingerprint(self) -> str:
        """A short hash of the file's content, the corner and the opacity.

        It is stored in the video's metadata, so ``batch`` can tell when a video was made
        with another logo.

        Raises:
            OSError: The file cannot be read.
        """
        digest = hashlib.sha256(self.path.read_bytes())
        digest.update(f"|{self.corner.value}|{self.opacity:.4f}".encode())
        return f"outreel-logo:{digest.hexdigest()[:16]}"


@dataclass(frozen=True)
class LogoOptions:
    """The logo options of one run; ``None`` keeps the brief's value.

    Attributes:
        path: ``--logo``, instead of the brief's logo.
        corner: ``--logo-corner``.
        opacity: ``--logo-opacity``.
        off: ``--no-logo``: use no logo, whatever the brief names.
    """

    path: Path | None = None
    corner: LogoCorner | None = None
    opacity: float | None = None
    off: bool = False

    def resolve(self, product: Product, folder: Path) -> Logo | None:
        """The logo to use for a product.

        Args:
            product: The brief.
            folder: The brief's folder; the brief's ``logo`` path is relative to it.

        Returns:
            The logo, or ``None`` when it is turned off or neither the options nor the
            brief name one.
        """
        if self.off:
            return None
        if self.path is not None:
            path = self.path.resolve()
        elif product.logo:
            path = (folder / product.logo).resolve()
        else:
            return None
        return Logo(
            path,
            product.logo_corner if self.corner is None else self.corner,
            product.logo_opacity if self.opacity is None else self.opacity,
        )


@dataclass(frozen=True)
class PlacedLogo:
    """A logo scaled for one canvas.

    Attributes:
        file: PNG with the opacity applied.
        x: Left edge on the canvas.
        y: Top edge on the canvas.
    """

    file: Path
    x: int
    y: int


def _load(path: Path) -> Image.Image:
    """Opens the logo as RGBA, cropped to its visible part.

    Raises:
        ImageCheckError: Every pixel is transparent.
    """
    with Image.open(path) as im:
        upright = ImageOps.exif_transpose(im)
        if not upright.has_transparency_data:
            return upright.convert("RGB").convert("RGBA")
        rgba = upright.convert("RGBA")
    box = rgba.getchannel("A").getbbox()
    if box is None:
        raise ImageCheckError([f"{path}: every pixel is transparent"], "Logo")
    return rgba.crop(box)


def check_logo(path: Path) -> list[str]:
    """Checks that a logo can be used, with the same checks as the product photos.

    Args:
        path: The logo file.

    Returns:
        A warning when the image has no transparency, because it then shows as a box.

    Raises:
        ImageCheckError: The file is missing, not an image Pillow can read, or fully
            transparent (a ``ValueError``).
    """
    check_images([path], min_side=1, what="Logo")
    _load(path)
    with Image.open(path) as im:
        opaque = (
            not im.has_transparency_data
            or im.convert("RGBA").getchannel("A").getextrema()[0] == 255
        )
    if opaque:
        return [f"Logo {path} has no transparent background; it will show as a box."]
    return []


def place_logo(logo: Logo, layout: Layout, out: Path) -> PlacedLogo:
    """Scales a logo into its corner's strip and applies the opacity.

    Transparent borders are cut off first, so padding in the file does not shrink the
    logo. The aspect ratio is kept.

    Args:
        logo: The logo.
        layout: Canvas size and logo strips.
        out: Destination PNG.

    Returns:
        The written file and its place on the canvas.

    Raises:
        ImageCheckError: The logo cannot be used.
    """
    check_images([logo.path], min_side=1, what="Logo")
    image = _load(logo.path)
    band = layout.logo_top if logo.corner.is_top else layout.logo_bottom
    scaled = ImageOps.contain(image, (layout.logo_max_width, band.height), Image.Resampling.LANCZOS)
    if scaled.height > image.height:
        logger.warning(
            "Logo %s is only %dx%d px; it is scaled up and may look blurry.",
            logo.path,
            *image.size,
        )
    scaled.putalpha(scaled.getchannel("A").point(lambda a: round(a * logo.opacity)))
    scaled.save(out)
    x = layout.margin_h if logo.corner.is_left else layout.width - layout.margin_h - scaled.width
    y = band.top + (band.height - scaled.height) // 2
    logger.debug("Logo %s: %dx%d at %d,%d", logo.path, *scaled.size, x, y)
    return PlacedLogo(out, x, y)
