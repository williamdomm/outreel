"""Thin wrapper around the ffmpeg binary bundled with imageio-ffmpeg (no system install needed)."""

from __future__ import annotations

import logging
import subprocess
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
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args]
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


def video_size(path: Path) -> tuple[int, int] | None:
    """Reads the frame size of a video from its header, without decoding frames.

    Args:
        path: The video file.

    Returns:
        ``(width, height)``, or ``None`` when ffmpeg cannot read the file (missing,
        empty, truncated or not a video).
    """
    try:
        frames = imageio_ffmpeg.read_frames(str(path))
        try:
            meta = next(frames)
        finally:
            frames.close()
        width, height = meta["source_size"]
    except (OSError, RuntimeError, StopIteration, KeyError, TypeError, ValueError) as e:
        logger.debug("Cannot read the size of %s: %s", path, e)
        return None
    return int(width), int(height)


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
