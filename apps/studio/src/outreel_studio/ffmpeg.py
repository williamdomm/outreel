"""Thin wrapper around the ffmpeg binary bundled with imageio-ffmpeg (no system install needed)."""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from pathlib import Path

import imageio_ffmpeg

logger = logging.getLogger(__name__)

FFMPEG: str = imageio_ffmpeg.get_ffmpeg_exe()


def filter_value(value: str) -> str:
    r"""Escapes a filter option value for use inside an ``-vf`` / ``-filter_complex`` string.

    Applies both levels of ffmpeg's filtergraph escaping: ``\``, ``'`` and ``:`` inside the
    option value, then ``\``, ``'``, ``[``, ``]``, ``,`` and ``;`` for the graph, so a
    Windows path such as ``C:/Windows/Fonts`` survives.

    Args:
        value: The raw option value, e.g. a folder path.

    Returns:
        The escaped value.
    """
    for char in "\\':":
        value = value.replace(char, "\\" + char)
    for char in "\\'[],;":
        value = value.replace(char, "\\" + char)
    return value


def run(args: list[str], cwd: Path | None = None) -> None:
    """Runs ffmpeg quietly, overwriting outputs.

    Args:
        args: ffmpeg arguments after the global options.
        cwd: Working directory for relative paths in ``args``.

    Raises:
        RuntimeError: ffmpeg exited with a non-zero status; the message holds its stderr,
            decoded as UTF-8 with undecodable bytes replaced.
    """
    _call(args, "error", cwd)


def report(args: list[str]) -> str:
    """Runs ffmpeg and returns what it prints, for filters that report measurements.

    Args:
        args: ffmpeg arguments after the global options.

    Returns:
        The log at level ``info``.

    Raises:
        RuntimeError: ffmpeg exited with a non-zero status, as for :func:`run`.
    """
    return _call(["-nostats", *args], "info", None)


def _call(args: list[str], level: str, cwd: Path | None) -> str:
    """Runs ffmpeg at a log level and returns its stderr; raises as :func:`run`."""
    cmd = [FFMPEG, "-hide_banner", "-loglevel", level, "-y", *args]
    logger.debug("ffmpeg %s", " ".join(args))
    # ffmpeg writes UTF-8 (file names, metadata) whatever the locale; a byte that is not
    # UTF-8 is replaced so it cannot hide the real error behind a UnicodeDecodeError.
    result = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({result.returncode}):\n{result.stderr.strip()}")
    return result.stderr


@dataclass(frozen=True)
class VideoInfo:
    """What a video's header says.

    Attributes:
        size: ``(width, height)``.
        seconds: Length of the file: that of its longest stream, which may be the sound.
    """

    size: tuple[int, int]
    seconds: float


def video_info(path: Path) -> VideoInfo | None:
    """Reads the frame size and length of a video from its header, without decoding frames.

    Args:
        path: The video file.

    Returns:
        The header values, or ``None`` when ffmpeg cannot read the file (missing, empty,
        truncated or not a video).
    """
    try:
        frames = imageio_ffmpeg.read_frames(str(path))
        try:
            meta = next(frames)
        finally:
            frames.close()
        width, height = meta["source_size"]
        seconds = float(meta["duration"])
    except (OSError, RuntimeError, StopIteration, KeyError, TypeError, ValueError) as e:
        logger.debug("Cannot read the header of %s: %s", path, e)
        return None
    return VideoInfo((int(width), int(height)), seconds)


def video_size(path: Path) -> tuple[int, int] | None:
    """The frame size of a video, or ``None`` when :func:`video_info` cannot read it."""
    info = video_info(path)
    return info.size if info is not None else None


def video_stream_seconds(path: Path) -> float | None:
    """Measures the video stream of a file, whose sound may be longer, without decoding it.

    Args:
        path: The video file; read to its end.

    Returns:
        The time from the first frame's start to the last frame's end, or ``None`` when
        ffmpeg cannot read the file or it holds no frames.
    """
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(path)]
    cmd += ["-map", "0:v:0", "-c", "copy", "-f", "framecrc", "-"]
    result = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    if result.returncode != 0:
        logger.debug("Cannot measure %s: %s", path, result.stderr.strip())
        return None
    base = Fraction(0)
    spans: list[tuple[int, int]] = []
    for line in result.stdout.splitlines():
        if line.startswith("#tb 0:"):
            base = Fraction(line.removeprefix("#tb 0:").strip())
        elif not line.startswith("#"):
            _stream, _dts, pts, length, *_rest = line.split(",")
            spans.append((int(pts), int(pts) + int(length)))
    if not spans:
        return None
    return float((max(end for _, end in spans) - min(start for start, _ in spans)) * base)


@cache
def has_filters(*names: str) -> bool:
    """Whether the bundled ffmpeg was built with every one of the named filters."""
    result = subprocess.run(
        [FFMPEG, "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    lines = (line.split() for line in result.stdout.splitlines())
    known = {fields[1] for fields in lines if len(fields) > 1}
    return known.issuperset(names)


_COLOURS = re.compile(
    r"^ *Stream #0:\d+.*?: Video: .*?([\w-]+)/([\w-]+)/([\w-]+)[,)]", re.MULTILINE
)


def video_colours(path: Path) -> tuple[str, str, str] | None:
    """Reads the colour tags of a video's first picture stream.

    Args:
        path: The video file.

    Returns:
        ffmpeg's names of the matrix, primaries and transfer function, such as
        ``("bt2020nc", "bt2020", "arib-std-b67")``, each ``"unknown"`` when not tagged;
        ``None`` when ffmpeg prints no such triple (it shortens it when all are the same)
        or cannot read the file.
    """
    try:
        text = report(
            ["-i", str(path), "-map", "0:v:0", "-c", "copy", "-t", "0", "-f", "null", "-"]
        )
    except RuntimeError as e:
        logger.debug("Cannot read the colours of %s: %s", path, e)
        return None
    match = _COLOURS.search(text.partition("\nOutput #0")[0])
    return (match.group(1), match.group(2), match.group(3)) if match else None


def video_comment(path: Path) -> str | None:
    """Reads the ``comment`` metadata of a video.

    Args:
        path: The video file.

    Returns:
        The comment, or ``None`` when there is none or ffmpeg cannot read the file.
    """
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "ffmetadata", "-"]
    result = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    for line in result.stdout.splitlines():
        if line.startswith("comment="):
            return line.removeprefix("comment=")
    return None
