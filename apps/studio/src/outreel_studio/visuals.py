"""Turn product photos into moving 9:16 clips (blurred backdrop + slow zoom)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from . import ffmpeg

W, H = 1080, 1920
FPS = 30


def compose_frame(src: Path, out: Path) -> None:
    """Fit any product photo into a 1080x1920 frame without cropping the product."""
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")

    backdrop = ImageOps.fit(img, (W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(40))
    backdrop = ImageEnhance.Brightness(backdrop).enhance(0.55)

    # Keep the product between the headline band (top ~230px) and the subtitle band (from ~1270px).
    product = ImageOps.contain(img, (W - 80, int(H * 0.48)), Image.LANCZOS)
    x = (W - product.width) // 2
    y = int(H * 0.40) - product.height // 2
    backdrop.paste(product, (x, y))
    backdrop.save(out, quality=95)


def make_clip(frame: Path, seconds: float, out: Path, zoom_in: bool) -> None:
    frames = max(1, round(seconds * FPS))
    z = f"1+0.08*on/{frames}" if zoom_in else f"1.08-0.08*on/{frames}"
    vf = (
        f"scale={W * 2}:{H * 2},"
        f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS},"
        "scale=out_range=tv,format=yuv420p"
    )
    ffmpeg.run([
        "-i", str(frame), "-vf", vf, "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS), str(out),
    ])
