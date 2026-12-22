"""Turn product photos into moving clips (blurred backdrop + slow zoom) at any output aspect."""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from . import ffmpeg
from .layout import DEFAULT_LAYOUT, Layout

logger = logging.getLogger(__name__)

FPS = 30

BACKDROP_RGB = (255, 255, 255)
"""Colour behind the transparent parts of a product photo."""


def compose_frame(src: Path, out: Path, layout: Layout = DEFAULT_LAYOUT) -> None:
    """Fits any product photo into a frame of the layout's size without cropping the product.

    Args:
        src: The product photo.
        out: Destination JPEG.
        layout: Canvas size and product box; 9:16 by default.

    A photo with transparency (RGBA, LA, PA, or a palette or other image with a
    `transparency` entry) is first placed on white, so its transparent parts show
    as white in both the blurred backdrop and the product instead of black.
    """
    with Image.open(src) as im:
        img = _flatten(ImageOps.exif_transpose(im))

    backdrop = ImageOps.fit(img, layout.size, Image.Resampling.LANCZOS).filter(
        ImageFilter.GaussianBlur(40)
    )
    backdrop = ImageEnhance.Brightness(backdrop).enhance(0.55)

    # Keep the product between the headline band and the subtitle band.
    product = ImageOps.contain(
        img, (layout.product_max_width, layout.product_max_height), Image.Resampling.LANCZOS
    )
    x = (layout.width - product.width) // 2
    y = layout.product_center_y - product.height // 2
    backdrop.paste(product, (x, y))
    backdrop.save(out, quality=95)
    logger.debug("Frame %s -> %s", src.name, out)


def _flatten(im: Image.Image) -> Image.Image:
    """Returns an RGB copy of the image with any transparency composited onto white."""
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        rgba = im.convert("RGBA")
        canvas = Image.new("RGBA", rgba.size, (*BACKDROP_RGB, 255))
        return Image.alpha_composite(canvas, rgba).convert("RGB")
    return im.convert("RGB")


def make_clip(
    frame: Path, seconds: float, out: Path, zoom_in: bool, layout: Layout = DEFAULT_LAYOUT
) -> None:
    """Turns a still frame into an H.264 clip with a slow zoom.

    Args:
        frame: The frame composed by `compose_frame` with the same layout.
        seconds: Clip length.
        out: Destination MP4.
        zoom_in: Zoom in when true, out when false.
        layout: Canvas size of the clip; 9:16 by default.

    Raises:
        RuntimeError: ffmpeg failed.
    """
    frames = max(1, round(seconds * FPS))
    z = f"1+0.08*on/{frames}" if zoom_in else f"1.08-0.08*on/{frames}"
    w, h = layout.size
    vf = (
        f"scale={w * 2}:{h * 2},"
        f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={w}x{h}:fps={FPS},"
        "scale=out_range=tv,format=yuv420p"
    )
    ffmpeg.run(
        [
            "-i",
            str(frame),
            "-vf",
            vf,
            "-frames:v",
            str(frames),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-r",
            str(FPS),
            str(out),
        ]
    )


def make_cover(frame: Path, burn: str, out: Path, cwd: Path) -> None:
    """Draws the headline on a still frame and saves it as a JPEG of the same size.

    Args:
        frame: The first scene's frame composed by `compose_frame`.
        burn: ffmpeg filter that draws the text, as used for the video.
        out: Destination JPEG.
        cwd: Folder that relative paths in ``burn`` refer to.

    Raises:
        RuntimeError: ffmpeg failed.
    """
    # libass draws limited-range colours, so white would come out grey on a full-range
    # JPEG frame: draw in limited range, as in the video, then expand it for the JPEG.
    vf = f"scale=out_range=tv,format=yuv420p,{burn},scale=out_range=pc,format=yuvj420p"
    ffmpeg.run(
        [
            "-i",
            str(frame.resolve()),
            "-vf",
            vf,
            "-frames:v",
            "1",
            "-q:v",
            "2",
            "-f",
            "image2",
            "-update",
            "1",
            str(out.resolve()),
        ],
        cwd=cwd,
    )
