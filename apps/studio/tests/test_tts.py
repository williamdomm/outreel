"""Speaking a scene again when the voice service fails."""

from __future__ import annotations

from pathlib import Path

import pytest
from edge_tts.exceptions import NoAudioReceived

from outreel_studio import tts


def _failing(monkeypatch: pytest.MonkeyPatch, errors: list[Exception]) -> list[str]:
    """Makes `tts._speak` raise each error in turn, then work; returns the texts it was given."""
    asked: list[str] = []

    async def speak(text: str, voice: str, rate: str, mp3: Path) -> list[tuple[str, float, float]]:
        asked.append(text)
        if len(asked) <= len(errors):
            raise errors[len(asked) - 1]
        return [("Cold", 0.0, 0.4)]

    monkeypatch.setattr(tts, "_speak", speak)
    monkeypatch.setattr(tts, "RETRY_SECONDS", 0)
    return asked


def test_a_dropped_request_is_sent_again(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    asked = _failing(monkeypatch, [NoAudioReceived("dropped")] * (tts.ATTEMPTS - 1))
    words = tts._speak_scene(0, "Cold", "voice", "+0%", tmp_path / "a.mp3")
    assert words == [("Cold", 0.0, 0.4)]
    assert len(asked) == tts.ATTEMPTS


def test_it_gives_up_in_the_end(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    asked = _failing(monkeypatch, [NoAudioReceived("dropped")] * 9)
    with pytest.raises(tts.VoiceoverError, match="scene 2 failed: dropped"):
        tts._speak_scene(1, "Cold", "voice", "+0%", tmp_path / "a.mp3")
    assert len(asked) == tts.ATTEMPTS


def test_a_full_disk_is_not_tried_again(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    asked = _failing(monkeypatch, [OSError("no space left")] * 9)
    with pytest.raises(tts.VoiceoverError, match="no space left"):
        tts._speak_scene(0, "Cold", "voice", "+0%", tmp_path / "a.mp3")
    assert len(asked) == 1
