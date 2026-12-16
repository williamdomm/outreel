"""Turn product photos into moving 9:16 clips (blurred backdrop + slow zoom)."""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from . import ffmpeg

logger = logging.getLogger(__name__)

W, H = 1080, 1920
FPS = 30


def compose_frame(src: Path, out: Path) -> None:
    """Fits any product photo into a 1080x1920 frame without cropping the product.

    Args:
        src: The product photo.
        out: Destination JPEG.
    """
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")

    backdrop = ImageOps.fit(img, (W, H), Image.Resampling.LANCZOS).filter(
        ImageFilter.GaussianBlur(40)
    )
    backdrop = ImageEnhance.Brightness(backdrop).enhance(0.55)

    # Keep the product between the headline band (top ~230px) and the subtitle band
    # (from ~1270px).
    product = ImageOps.contain(img, (W - 80, int(H * 0.48)), Image.Resampling.LANCZOS)
    x = (W - product.width) // 2
    y = int(H * 0.40) - product.height // 2
    backdrop.paste(product, (x, y))
    backdrop.save(out, quality=95)
    logger.debug("Frame %s -> %s", src.name, out)


def make_clip(frame: Path, seconds: float, out: Path, zoom_in: bool) -> None:
    """Turns a still frame into an H.264 clip with a slow zoom.

    Args:
        frame: The composed 1080x1920 frame.
        seconds: Clip length.
        out: Destination MP4.
        zoom_in: Zoom in when true, out when false.

    Raises:
        RuntimeError: ffmpeg failed.
    """
    frames = max(1, round(seconds * FPS))
    z = f"1+0.08*on/{frames}" if zoom_in else f"1.08-0.08*on/{frames}"
    vf = (
        f"scale={W * 2}:{H * 2},"
        f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={W}x{H}:fps={FPS},"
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
