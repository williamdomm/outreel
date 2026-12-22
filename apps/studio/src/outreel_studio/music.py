"""Pick the background music for a video: one file, or one track from a folder.

A folder always gives the same product the same track, so every render and hook variant
of a product sounds alike. The operator needs the rights to every track; nothing here
checks licences.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from . import ffmpeg

logger = logging.getLogger(__name__)

TRACK_SUFFIXES = frozenset({".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav"})
"""File types picked from a music folder (any letter case)."""


class MusicError(ValueError):
    """The background music cannot be used; the message is one line."""


def list_tracks(folder: Path) -> list[Path]:
    """Lists the audio files directly in a folder, by name; hidden files are left out.

    Args:
        folder: The music folder.

    Returns:
        The tracks, chosen by file suffix (`TRACK_SUFFIXES`); they are not opened.

    Raises:
        OSError: The folder cannot be read.
    """
    return sorted(
        path
        for path in folder.iterdir()
        if path.suffix.lower() in TRACK_SUFFIXES
        and not path.name.startswith(".")
        and path.is_file()
    )


def _rank(product: str, track: Path) -> bytes:
    """A stable score for a product and a track's file name."""
    return hashlib.sha256(f"{product}\0{track.name}".encode()).digest()


def check_track(path: Path) -> None:
    """Checks that ffmpeg can decode the start of a track.

    Args:
        path: The audio file.

    Raises:
        MusicError: The file is missing, or ffmpeg finds no audio it can decode in it.
    """
    if not path.is_file():
        raise MusicError(f"Music {path} does not exist or is not a file.")
    # Without empty_output, ffmpeg would accept a file whose audio stream holds no sound.
    args = ["-t", "5", "-i", str(path.resolve()), "-map", "0:a:0"]
    try:
        ffmpeg.run([*args, "-abort_on", "empty_output", "-f", "null", "-"])
    except RuntimeError as e:
        logger.debug("Music check of %s: %s", path, e)
        raise MusicError(f"Music {path} has no audio ffmpeg can read.") from e


def pick_music(music: Path, product: str) -> Path:
    """Returns the track to use for a product and checks that it can be read.

    From a folder, the track with the lowest hash of product name and file name wins.
    The choice does not depend on where the folder is or on its other files' order, and
    adding or removing a track changes it only for the products that track wins.

    Args:
        music: An audio file, or a folder of them (subfolders are not searched).
        product: The product's name.

    Returns:
        The audio file.

    Raises:
        MusicError: The path does not exist, the folder has no tracks, or the chosen
            track cannot be read.
    """
    track = music
    if music.is_dir():
        try:
            tracks = list_tracks(music)
        except OSError as e:
            raise MusicError(f"Music folder {music} cannot be read: {e}") from e
        if not tracks:
            kinds = ", ".join(sorted(TRACK_SUFFIXES))
            raise MusicError(f"Music folder {music} has no tracks ({kinds}).")
        track = min(tracks, key=lambda path: _rank(product, path))
        logger.info("Music for %s: %s (1 of %d tracks)", product, track, len(tracks))
    check_track(track)
    return track
