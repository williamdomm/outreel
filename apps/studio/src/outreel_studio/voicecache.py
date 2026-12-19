"""On-disk cache of each scene's voiceover, so re-rendering skips unchanged scenes.

An entry is two files named by a SHA-256 key of the scene text, the voice, the rate and
the Edge TTS version: ``<key>.mp3`` (the speech) and ``<key>.json`` (word timings in
seconds from the start of the scene). The JSON file is written last and both files are
moved into place atomically, so a half-written entry is never read. A missing, unreadable
or invalid entry is a cache miss. The MP3 is only checked for being non-empty here; a
cached MP3 that ffmpeg then cannot decode is dropped with `VoiceCache.discard` by
`outreel_studio.tts.synthesize`, which speaks the scene again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import edge_tts
from platformdirs import user_cache_path
from pydantic import TypeAdapter, ValidationError

logger = logging.getLogger(__name__)

APP_NAME = "outreel"
"""Folder name under the user cache folder."""

FORMAT_VERSION = 1
"""Bumped when the entry layout changes, so old entries are never read."""

Timings = list[tuple[str, float, float]]
"""Words and their start and end in seconds from the start of the scene."""

_TIMINGS = TypeAdapter(Timings)


def default_cache_dir() -> Path:
    """Returns the voiceover cache folder used when ``OUTREEL_CACHE_DIR`` is unset.

    Returns:
        ``tts`` inside the platform's user cache folder for ``outreel``, e.g.
        ``~/Library/Caches/outreel/tts`` on macOS or ``~/.cache/outreel/tts`` on Linux.
    """
    return user_cache_path(APP_NAME, appauthor=False) / "tts"


def cache_key(text: str, voice: str, rate: str) -> str:
    """Returns the key of a scene's voiceover.

    Args:
        text: What the voice says.
        voice: Edge TTS voice name.
        rate: Edge TTS speaking rate, e.g. ``"+8%"``.

    Returns:
        A hex SHA-256 digest of the inputs, the Edge TTS version and `FORMAT_VERSION`.
    """
    payload = json.dumps(
        {
            "format": FORMAT_VERSION,
            "edge_tts": edge_tts.__version__,
            "text": text,
            "voice": voice,
            "rate": rate,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _write_atomic(dst: Path, data: bytes) -> None:
    """Writes ``data`` to a temporary file in ``dst``'s folder, then renames it to ``dst``."""
    fd, name = tempfile.mkstemp(dir=dst.parent, prefix=".tmp-")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        tmp.replace(dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class VoiceCache:
    """Scene voiceovers stored in a folder.

    Attributes:
        folder: Where the entries live; created on the first `put`.
    """

    folder: Path

    def _paths(self, key: str) -> tuple[Path, Path]:
        return self.folder / f"{key}.mp3", self.folder / f"{key}.json"

    def get(self, text: str, voice: str, rate: str, mp3: Path) -> Timings | None:
        """Copies a cached voiceover to ``mp3`` and returns its word timings.

        Args:
            text: What the voice says.
            voice: Edge TTS voice name.
            rate: Edge TTS speaking rate.
            mp3: Where to copy the cached speech.

        Returns:
            The word timings, or ``None`` when there is no valid entry (``mp3`` is then
            not written).
        """
        audio, timings = self._paths(cache_key(text, voice, rate))
        try:
            words = _TIMINGS.validate_json(timings.read_bytes())
            if audio.stat().st_size == 0:
                return None
            shutil.copyfile(audio, mp3)
        except FileNotFoundError:
            return None
        except (OSError, ValidationError) as e:
            logger.warning("Ignoring unreadable voiceover cache entry %s: %s", timings.name, e)
            return None
        return words

    def discard(self, text: str, voice: str, rate: str) -> None:
        """Deletes an entry, for example one whose speech cannot be decoded.

        A missing entry is ignored; a failure to delete is logged as a warning.

        Args:
            text: What the voice says.
            voice: Edge TTS voice name.
            rate: Edge TTS speaking rate.
        """
        audio, timings = self._paths(cache_key(text, voice, rate))
        try:
            timings.unlink(missing_ok=True)  # first, so the entry is a miss from now on
            audio.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Could not delete voiceover cache entry %s: %s", timings.name, e)

    def put(self, text: str, voice: str, rate: str, mp3: Path, words: Timings) -> None:
        """Stores a scene's voiceover. Call it only after the speech was made and decoded.

        A failure to write is logged as a warning and otherwise ignored: the render goes
        on without caching.

        Args:
            text: What the voice says.
            voice: Edge TTS voice name.
            rate: Edge TTS speaking rate.
            mp3: The speech file to store; left in place.
            words: Its word timings in seconds from the start of the scene.
        """
        audio, timings = self._paths(cache_key(text, voice, rate))
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            _write_atomic(audio, mp3.read_bytes())
            _write_atomic(timings, _TIMINGS.dump_json(words))
        except OSError as e:
            logger.warning("Could not write the voiceover cache in %s: %s", self.folder, e)
