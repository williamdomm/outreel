"""Voiceover with Edge TTS (free, no key), keeping per-word timings for subtitles."""

from __future__ import annotations

import asyncio
import wave
from dataclasses import dataclass
from pathlib import Path

import edge_tts

from . import ffmpeg

SAMPLE_RATE = 44100
GAP_SECONDS = 0.25  # silence after each scene


@dataclass
class Word:
    text: str
    start: float  # seconds from the start of the whole video
    end: float


@dataclass
class SceneAudio:
    start: float
    duration: float  # includes the gap after the scene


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


def _wav_frames(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


def synthesize(texts: list[str], voice: str, rate: str, workdir: Path) -> tuple[Path, list[SceneAudio], list[Word]]:
    """Speak each scene, join them with short gaps, and return the full track plus timings."""
    scenes: list[SceneAudio] = []
    words: list[Word] = []
    pcm = bytearray()
    gap = bytes(int(SAMPLE_RATE * GAP_SECONDS) * 2)  # 16-bit mono silence
    cursor = 0.0

    for i, text in enumerate(texts):
        mp3 = workdir / f"voice_{i:02d}.mp3"
        wav = workdir / f"voice_{i:02d}.wav"
        scene_words = asyncio.run(_speak(text, voice, rate, mp3))
        ffmpeg.run(["-i", str(mp3), "-ac", "1", "-ar", str(SAMPLE_RATE), "-sample_fmt", "s16", str(wav)])
        frames = _wav_frames(wav)
        spoken = len(frames) / 2 / SAMPLE_RATE

        words += [Word(t, cursor + s, cursor + e) for t, s, e in scene_words]
        pcm += frames + gap
        scenes.append(SceneAudio(start=cursor, duration=spoken + GAP_SECONDS))
        cursor += spoken + GAP_SECONDS

    track = workdir / "voice.wav"
    with wave.open(str(track), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(bytes(pcm))
    return track, scenes, words
