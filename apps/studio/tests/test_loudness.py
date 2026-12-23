"""Mixing and loudness, measured with the bundled ffmpeg."""

from __future__ import annotations

from pathlib import Path

import pytest

from outreel_studio import ffmpeg, loudness


def _sound(path: Path, source: str) -> Path:
    ffmpeg.run(["-f", "lavfi", "-i", source, str(path)])
    return path


def test_peaks_stay_under_the_ceiling(tmp_path: Path) -> None:
    """A quiet tone with short loud clicks needs a gain that its peaks have no room for."""
    clicks = "aevalsrc=0.04*sin(2*PI*440*t)+0.6*sin(2*PI*3000*t)*lt(mod(t\\,0.5)\\,0.004):d=6"
    voice = _sound(tmp_path / "voice.wav", clicks)
    mixed, out = tmp_path / "mix.wav", tmp_path / "out.wav"
    loudness.mix(voice, None, 6.0, mixed)
    level, peak = loudness.measure(mixed)
    assert peak + (loudness.TARGET_LUFS - level) > 3  # the gain alone would clip
    ffmpeg.run(["-i", str(mixed), "-af", loudness.leveling_filter(mixed), str(out)])
    level, peak = loudness.measure(out)
    assert peak < loudness.TRUE_PEAK_DB + 0.5
    assert level == pytest.approx(loudness.TARGET_LUFS, abs=1.5)


def test_music_sits_under_the_voice_and_repeats(tmp_path: Path) -> None:
    """1 s of music lasts the whole 3 s, and the mix is as long as the voice."""
    silence = _sound(tmp_path / "voice.wav", "anullsrc=r=44100:cl=mono:d=3")
    music = _sound(tmp_path / "music.wav", "sine=frequency=500:duration=1")
    mixed = tmp_path / "mix.wav"
    loudness.mix(silence, music, 3.0, mixed)
    middle = tmp_path / "middle.wav"
    ffmpeg.run(["-ss", "1.1", "-t", "0.4", "-i", str(mixed), str(middle)])
    _level, peak = loudness.measure(middle)
    _level, full = loudness.measure(music)
    # 0.12 is -18.4 dB; one channel spread over two is another -3 dB each.
    assert peak - full == pytest.approx(-21.4, abs=1)
    info = ffmpeg.report(["-i", str(mixed), "-f", "null", "-"])
    assert "Duration: 00:00:03.0" in info
    assert "48000 Hz, stereo" in info


def test_silence_is_left_alone(tmp_path: Path) -> None:
    silence = _sound(tmp_path / "voice.wav", "anullsrc=r=44100:cl=mono:d=1")
    assert loudness.leveling_filter(silence) == "anull"


def test_measure_needs_sound(tmp_path: Path) -> None:
    text = tmp_path / "text.wav"
    text.write_text("no sound", encoding="utf-8")
    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        loudness.measure(text)
