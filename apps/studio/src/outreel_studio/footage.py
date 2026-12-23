"""Client footage: video clips in the brief's ``images`` list, next to the photos.

An entry is a clip when its suffix is in `CLIP_SUFFIXES`; everything else is a photo. A
clip is always shown without its own sound and starts from its beginning in every scene
that uses it.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

from . import ffmpeg
from .images import MIN_SIDE, ImageCheckError, check_images

logger = logging.getLogger(__name__)

CLIP_SUFFIXES = frozenset({".mp4", ".mov", ".webm"})
"""File types treated as video clips (any letter case)."""


def is_clip(path: Path) -> bool:
    """Whether an entry of the brief's ``images`` is a video clip rather than a photo."""
    return path.suffix.lower() in CLIP_SUFFIXES


def _check_clip(path: Path) -> list[str]:
    """Checks that ffmpeg can decode a clip's first frame.

    Args:
        path: The clip.

    Returns:
        A warning when the clip is small.

    Raises:
        ImageCheckError: The clip is missing, not a file, or not a video ffmpeg can read.
    """
    if not path.exists():
        raise ImageCheckError([f"{path}: file does not exist"])
    if not path.is_file():
        raise ImageCheckError([f"{path}: not a file"])
    info = ffmpeg.video_info(path)
    args = ["-i", str(path), "-map", "0:v:0", "-frames:v", "1"]
    try:
        # Without empty_output, ffmpeg would accept a video that has no frames.
        ffmpeg.run([*args, "-abort_on", "empty_output", "-f", "null", "-"])
    except RuntimeError as e:
        logger.debug("Clip check of %s: %s", path, e)
        info = None
    if info is None:
        raise ImageCheckError([f"{path}: not a video ffmpeg can read"])
    width, height = info.size
    logger.debug("Clip %s: %dx%d, %.1f s", path, width, height, info.seconds)
    if min(width, height) < MIN_SIDE:
        return [
            f"{path} is only {width}x{height} px (shorter side under {MIN_SIDE} px); "
            "it will be scaled up and may look blurry."
        ]
    return []


def check_media(paths: Sequence[Path]) -> list[str]:
    """Checks every photo and clip of a brief, so one error lists all the problems.

    Args:
        paths: The brief's ``images``; photos go through `images.check_images`.

    Returns:
        Warnings for files that are usable but small.

    Raises:
        ImageCheckError: A file is missing, or not a photo Pillow or a clip ffmpeg can
            read (a ``ValueError``).
    """
    problems: list[str] = []
    warnings: list[str] = []
    for path in paths:
        try:
            warnings += _check_clip(path) if is_clip(path) else check_images([path])
        except ImageCheckError as e:
            problems += e.problems
    if problems:
        raise ImageCheckError(problems)
    return warnings


HDR_TRANSFERS = frozenset({"arib-std-b67", "smpte2084"})
"""ffmpeg's names for the HLG and PQ transfer functions."""

SDR_WHITE_NITS = 203
"""Brightness of white paper in an HDR picture (ITU-R BT.2408); it becomes near-white."""

HDR_PEAK_NITS = 1000
"""Brightness mapped to full white: the nominal peak of HLG and a common one for PQ."""


def tone_map(path: Path) -> str:
    """The ffmpeg filters that turn an HDR clip into SDR BT.709.

    Mid-tones keep the brightness they would have in an SDR video and only highlights are
    compressed (the ``mobius`` curve).

    Args:
        path: The clip.

    Returns:
        Filters for pictures that still have the clip's own colours; ``""`` for an SDR
        clip, and, with a warning, when this ffmpeg cannot tone-map.
    """
    matrix, primaries, transfer = ffmpeg.video_colours(path) or ("", "", "")
    if transfer not in HDR_TRANSFERS:
        return ""
    if not ffmpeg.has_filters("zscale", "tonemap"):
        logger.warning(
            "%s is HDR, but this ffmpeg has no zscale and tonemap filters; it is used as it is "
            "and may look flat. Export it as SDR.",
            path,
        )
        return ""
    logger.info("%s is HDR (%s); converting it to SDR", path, transfer)
    # zscale refuses 4:2:0 pictures of an odd width or height, which scaling to a box can make
    # (RGB is 4:4:4 already, and turning it into YUV here would contradict its matrix tag).
    full_chroma = "" if matrix == "gbr" else "format=yuv444p10le,"
    # It also refuses a clip that leaves its matrix or primaries open; HDR means BT.2020.
    tags = f"color_trc={transfer}"
    tags += ":colorspace=bt2020nc" if matrix == "unknown" else ""
    tags += ":color_primaries=bt2020" if primaries == "unknown" else ""
    return (
        f"{full_chroma}setparams={tags},zscale=t=linear:npl={SDR_WHITE_NITS},"
        "format=gbrpf32le,zscale=p=bt709,"
        f"tonemap=mobius:desat=0:peak={HDR_PEAK_NITS / SDR_WHITE_NITS:.3f},"
        "zscale=t=bt709:m=bt709:r=tv,format=yuv444p"
    )


def describe_clip(path: Path, seconds: float) -> str:
    """How a clip fills a scene, for the dry-run table.

    Args:
        path: The clip.
        seconds: Estimated length of the scene.

    Returns:
        E.g. ``"clip, 2.0 s, looped"`` or ``"clip, 9.5 s, trimmed"``; just ``"clip"``
        when its length cannot be read. The length is that of the picture: a scene drops
        the clip's sound, so longer sound does not count.
    """
    length = ffmpeg.video_stream_seconds(path)
    if not length:
        return "clip"
    return f"clip, {length:.1f} s, {'looped' if length < seconds else 'trimmed'}"
