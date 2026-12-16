"""Thin wrapper around the ffmpeg binary bundled with imageio-ffmpeg (no system install needed)."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import imageio_ffmpeg

logger = logging.getLogger(__name__)

FFMPEG: str = imageio_ffmpeg.get_ffmpeg_exe()


def run(args: list[str], cwd: Path | None = None) -> None:
    """Runs ffmpeg quietly, overwriting outputs.

    Args:
        args: ffmpeg arguments after the global options.
        cwd: Working directory for relative paths in ``args``.

    Raises:
        RuntimeError: ffmpeg exited with a non-zero status; the message holds its stderr.
    """
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args]
    logger.debug("ffmpeg %s", " ".join(args))
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({result.returncode}):\n{result.stderr.strip()}")
