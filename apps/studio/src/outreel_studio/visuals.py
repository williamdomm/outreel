"""Turn product photos and client footage into scene clips at any output aspect.

A photo gets a slow zoom; footage keeps its own motion and is laid over the same frame a
photo would get, made from one of its own pictures.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from . import ffmpeg
from .layout import DEFAULT_LAYOUT, Layout

logger = logging.getLogger(__name__)

FPS = 30

BACKDROP_RGB = (255, 255, 255)
"""Colour behind the transparent parts of a product photo."""


STILL_MAX_SIDE = 1920
"""Longest side of the still taken from a clip."""


@dataclass(frozen=True)
class Box:
    """Where the product sits on a composed frame, in pixels."""

    x: int
    y: int
    width: int
    height: int


def compose_frame(src: Path, out: Path, layout: Layout = DEFAULT_LAYOUT) -> Box:
    """Fits any product photo into a frame of the layout's size without cropping the product.

    Args:
        src: The product photo.
        out: Destination JPEG.
        layout: Canvas size and product box; 9:16 by default.

    Returns:
        The place of the product on the frame.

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
    return Box(x, y, product.width, product.height)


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


def extract_still(clip: Path, out: Path, tone_map: str = "") -> None:
    """Saves a picture that represents a clip, upright and with square pixels.

    ffmpeg's ``thumbnail`` filter picks the most typical of the first 30 frames, so a
    black or half-faded first frame is normally avoided.

    Args:
        clip: The footage.
        out: Destination PNG.
        tone_map: Filters from `footage.tone_map`, empty for an SDR clip.

    Raises:
        RuntimeError: ffmpeg failed.
    """
    side = STILL_MAX_SIDE
    vf = (
        "scale=iw*sar:ih,setsar=1,"
        f"scale='min({side},iw)':'min({side},ih)':force_original_aspect_ratio=decrease,"
        "thumbnail=30"
    )
    if tone_map:
        vf += f",{tone_map}"
    args = ["-i", str(clip), "-map", "0:v:0", "-vf", vf, "-frames:v", "1", "-pix_fmt", "rgb24"]
    ffmpeg.run([*args, "-update", "1", str(out)])


def make_footage_clip(
    footage: Path, frame: Path, box: Box, seconds: float, out: Path, tone_map: str = ""
) -> None:
    """Plays footage, muted, over its composed frame for exactly the scene's length.

    Footage longer than the scene is cut off at the end; shorter footage starts again.

    Args:
        footage: The client's video clip.
        frame: The frame `compose_frame` made from the clip's still.
        box: The product's place on that frame, which the footage covers.
        seconds: Clip length.
        out: Destination MP4, encoded like the clips of `make_clip`.
        tone_map: Filters from `footage.tone_map`, empty for an SDR clip.

    Raises:
        RuntimeError: ffmpeg failed.
    """
    frames = max(1, round(seconds * FPS))
    # The colours are converted to what JPEG frames give, so every scene clip has the same
    # colour matrix and the concatenated video does not change it halfway. The overlay runs
    # in 4:4:4 because 4:2:0 cannot place a box at odd coordinates.
    size = f"{box.width}:{box.height}"
    to_sdr = f"scale={size},{tone_map}," if tone_map else ""  # scaled first: less to convert
    graph = (
        "[0:v]scale=out_range=tv,format=yuv444p[back];"
        f"[1:v:0]setpts=PTS-STARTPTS,fps={FPS},{to_sdr}"
        f"scale={size}:out_range=tv:out_color_matrix=bt470bg,"
        "setsar=1,format=yuv444p[front];"
        f"[back][front]overlay={box.x}:{box.y}:format=yuv444,format=yuv420p,"
        "setparams=range=tv:colorspace=bt470bg:color_primaries=unknown:color_trc=unknown[v]"
    )
    args = ["-loop", "1", "-framerate", str(FPS), "-i", str(frame)]
    args += ["-an", "-stream_loop", "-1", "-i", str(footage)]
    args += ["-filter_complex", graph, "-map", "[v]", "-frames:v", str(frames)]
    args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS), str(out)]
    ffmpeg.run(args)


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
