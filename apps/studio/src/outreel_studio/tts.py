"""Voiceover with Edge TTS (free, no key), keeping per-word timings for subtitles."""

from __future__ import annotations

import asyncio
import logging
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import aiohttp
import edge_tts
from edge_tts.exceptions import EdgeTTSException

from . import ffmpeg
from .voicecache import VoiceCache

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44100
GAP_SECONDS = 0.25  # silence after each scene
ATTEMPTS = 4  # the service often drops a request that works when it is sent again
RETRY_SECONDS = 1.0


class VoiceoverError(RuntimeError):
    """Edge TTS could not speak a scene (service error, network failure or a file error)."""


@dataclass
class Word:
    """One spoken word and when it is said.

    Attributes:
        text: The word.
        start: Seconds from the start of the whole video.
        end: Seconds from the start of the whole video.
    """

    text: str
    start: float
    end: float


@dataclass
class SceneAudio:
    """Where one scene's voiceover sits in the full track.

    Attributes:
        start: Seconds from the start of the whole video.
        duration: Seconds, including the gap after the scene.
    """

    start: float
    duration: float


async def _speak(text: str, voice: str, rate: str, mp3: Path) -> list[tuple[str, float, float]]:
    words: list[tuple[str, float, float]] = []
    communicate = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    with mp3.open("wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7  # 100-ns ticks
                words.append((chunk["text"], start, start + chunk["duration"] / 1e7))
    return words


def _speak_scene(
    index: int, text: str, voice: str, rate: str, mp3: Path
) -> list[tuple[str, float, float]]:
    """Speaks one scene with Edge TTS, trying again when the service or connection fails.

    Args:
        index: The scene's position, from 0.
        text: What the voice says.
        voice: Edge TTS voice name.
        rate: Edge TTS speaking rate.
        mp3: Where the speech is written.

    Returns:
        Each spoken word with its start and end in seconds from the start of the scene.

    Raises:
        VoiceoverError: Edge TTS or the connection failed `ATTEMPTS` times, or the file
            could not be written.
    """
    attempt = 1
    while True:
        try:
            return asyncio.run(_speak(text, voice, rate, mp3))
        except (EdgeTTSException, aiohttp.ClientError, OSError) as e:
            reason = str(e).strip() or type(e).__name__
            passing = isinstance(e, (EdgeTTSException, aiohttp.ClientError))
            if not passing or attempt == ATTEMPTS:
                raise VoiceoverError(f"Voiceover for scene {index + 1} failed: {reason}") from e
            logger.warning(
                "Scene %d: the voice service failed (%s); trying again (%d of %d)",
                index + 1,
                type(e).__name__,
                attempt + 1,
                ATTEMPTS,
            )
        time.sleep(RETRY_SECONDS)
        attempt += 1


def _decode(mp3: Path, wav: Path) -> None:
    """Converts a scene's speech to 16-bit mono WAV at `SAMPLE_RATE`.

    Raises:
        RuntimeError: ffmpeg failed.
    """
    ffmpeg.run(
        ["-i", str(mp3), "-ac", "1", "-ar", str(SAMPLE_RATE), "-sample_fmt", "s16", str(wav)]
    )


def _wav_frames(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


def synthesize(
    texts: list[str],
    voice: str,
    rate: str,
    workdir: Path,
    cache: VoiceCache | None = None,
) -> tuple[Path, list[SceneAudio], list[Word]]:
    """Speaks each scene and joins them with short gaps.

    With a cache, a scene whose text, voice and rate were spoken before (by the same
    Edge TTS version) is taken from it instead of calling Edge TTS; a newly spoken scene
    is stored once its audio has been decoded. A cached voiceover that ffmpeg cannot
    decode is deleted from the cache and the scene is spoken again.

    Args:
        texts: What the voice says, one string per scene.
        voice: Edge TTS voice name.
        rate: Edge TTS speaking rate, e.g. ``"+8%"``.
        workdir: Folder for the per-scene and joined audio files.
        cache: Where to look up and store each scene's voiceover; ``None`` speaks every
            scene.

    Returns:
        The full voice track (``voice.wav``), each scene's timing, and every word's timing.

    Raises:
        VoiceoverError: Edge TTS could not speak a scene.
        RuntimeError: ffmpeg failed to convert a newly spoken scene's audio.
    """
    scenes: list[SceneAudio] = []
    words: list[Word] = []
    pcm = bytearray()
    gap = bytes(int(SAMPLE_RATE * GAP_SECONDS) * 2)  # 16-bit mono silence
    cursor = 0.0
    hits = 0

    for i, text in enumerate(texts):
        mp3 = workdir / f"voice_{i:02d}.mp3"
        wav = workdir / f"voice_{i:02d}.wav"
        cached = cache.get(text, voice, rate, mp3) if cache is not None else None
        if cached is not None and cache is not None:
            try:
                _decode(mp3, wav)
            except RuntimeError as e:
                logger.warning(
                    "Scene %d: cached voiceover cannot be decoded; speaking it again (%s)",
                    i + 1,
                    str(e).splitlines()[0],
                )
                cache.discard(text, voice, rate)
                cached = None
        if cached is not None:
            logger.debug("Scene %d: voiceover from the cache", i + 1)
            hits += 1
            scene_words = cached
        else:
            logger.debug("Scene %d: speaking %d characters", i + 1, len(text))
            scene_words = _speak_scene(i, text, voice, rate, mp3)
            _decode(mp3, wav)
            if cache is not None:
                cache.put(text, voice, rate, mp3, scene_words)
        frames = _wav_frames(wav)
        spoken = len(frames) / 2 / SAMPLE_RATE

        words += [Word(t, cursor + s, cursor + e) for t, s, e in scene_words]
        pcm += frames + gap
        scenes.append(SceneAudio(start=cursor, duration=spoken + GAP_SECONDS))
        cursor += spoken + GAP_SECONDS

    if cache is not None:
        logger.info("Voiceover: %d of %d scenes from the cache", hits, len(texts))
    track = workdir / "voice.wav"
    with wave.open(str(track), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(bytes(pcm))
    return track, scenes, words
