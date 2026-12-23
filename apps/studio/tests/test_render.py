"""`outreel_studio.render.render` with every stage stubbed: no ffmpeg, TTS or images work."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from outreel_studio import ffmpeg, loudness, render, subtitles, tts, visuals
from outreel_studio.models import Scene, Script
from outreel_studio.settings import StudioSettings
from outreel_studio.tts import SceneAudio, Word


@pytest.fixture
def images(tmp_path: Path) -> list[Path]:
    path = tmp_path / "img.png"
    Image.new("RGB", (600, 600), "#d0402b").save(path)
    return [path]


@pytest.fixture
def script() -> Script:
    return Script(title="Bottle", scenes=[Scene(text="Cold all day", image=0)])


@pytest.fixture
def settings(tmp_path: Path) -> StudioSettings:
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    return StudioSettings(fonts_dir=fonts, cache_dir=tmp_path / "cache")


@pytest.fixture
def ffmpeg_calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Stubs the voiceover, frames, clips and ffmpeg; the final encode writes its output."""
    calls: list[list[str]] = []

    def fake_synthesize(
        texts: list[str], voice: str, rate: str, workdir: Path, cache: Any = None
    ) -> tuple[Path, list[SceneAudio], list[Word]]:
        voice_wav = workdir / "voice.wav"
        voice_wav.write_bytes(b"wav")
        return voice_wav, [SceneAudio(start=0.0, duration=1.0) for _ in texts], []

    def fake_run(args: list[str], cwd: Path | None = None) -> None:
        calls.append(args)
        Path(args[-1]).write_bytes(b"video")

    monkeypatch.setattr(tts, "synthesize", fake_synthesize)
    monkeypatch.setattr(visuals, "compose_frame", lambda src, dst, layout: dst.write_bytes(b""))
    monkeypatch.setattr(visuals, "make_clip", lambda *a, **k: None)
    monkeypatch.setattr(subtitles, "write_ass", lambda *a, **k: None)
    monkeypatch.setattr(ffmpeg, "run", fake_run)
    monkeypatch.setattr(loudness, "leveling_filter", lambda path: "anull")
    return calls


def test_out_without_suffix_is_mp4(
    tmp_path: Path,
    images: list[Path],
    script: Script,
    settings: StudioSettings,
    ffmpeg_calls: list[list[str]],
) -> None:
    out = tmp_path / "promo"
    assert render.render(script, images, out, settings=settings) == out
    cover_args, _mix, args = ffmpeg_calls
    assert Path(cover_args[-1]).name == "cover.jpg"
    assert args[-3:-1] == ["-f", "mp4"]
    assert out.read_bytes() == b"video"
    assert not (tmp_path / "promo.part").exists()
    assert not (tmp_path / "promo_work").exists()


def _fail_subtitles(*args: object, **kwargs: object) -> None:
    raise RuntimeError("subtitles broke")


def test_failure_removes_the_work_folder(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    images: list[Path],
    script: Script,
    settings: StudioSettings,
    ffmpeg_calls: list[list[str]],
) -> None:
    monkeypatch.setattr(subtitles, "write_ass", _fail_subtitles)
    with pytest.raises(RuntimeError, match="subtitles broke"):
        render.render(script, images, tmp_path / "video.mp4", settings=settings)
    assert not (tmp_path / "video_work").exists()
    assert not (tmp_path / "video.mp4").exists()
    assert not ffmpeg_calls


def test_failure_with_keep_work_keeps_and_logs_the_folder(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    images: list[Path],
    script: Script,
    settings: StudioSettings,
    ffmpeg_calls: list[list[str]],
) -> None:
    monkeypatch.setattr(subtitles, "write_ass", _fail_subtitles)
    caplog.set_level("INFO", logger="outreel_studio.render")
    with pytest.raises(RuntimeError, match="subtitles broke"):
        render.render(script, images, tmp_path / "video.mp4", keep_work=True, settings=settings)
    work = tmp_path / "video_work"
    assert (work / "voice.wav").exists()
    assert str(work) in caplog.text


def test_success_writes_the_srt_next_to_the_video(
    tmp_path: Path,
    images: list[Path],
    script: Script,
    settings: StudioSettings,
    ffmpeg_calls: list[list[str]],
) -> None:
    out = tmp_path / "video.v1.mp4"
    render.render(script, images, out, settings=settings)
    assert render.srt_path(out) == tmp_path / "video.v1.srt"
    assert (tmp_path / "video.v1.srt").is_file()
    assert not (tmp_path / "video.v1.part.srt").exists()


def test_success_writes_the_cover_next_to_the_video(
    tmp_path: Path,
    images: list[Path],
    script: Script,
    settings: StudioSettings,
    ffmpeg_calls: list[list[str]],
) -> None:
    out = tmp_path / "video.v1.mp4"
    render.render(script, images, out, settings=settings)
    assert render.cover_path(out) == tmp_path / "video.v1.cover.jpg"
    assert render.cover_path(out).is_file()


def test_failed_encode_leaves_no_srt_or_cover(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    images: list[Path],
    script: Script,
    settings: StudioSettings,
    ffmpeg_calls: list[list[str]],
) -> None:
    def fail(args: list[str], cwd: Path | None = None) -> None:
        if args[-1].endswith("cover.jpg"):
            Path(args[-1]).write_bytes(b"cover")
            return
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(ffmpeg, "run", fail)
    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        render.render(script, images, tmp_path / "video.mp4", settings=settings)
    assert not (tmp_path / "video.srt").exists()
    assert not (tmp_path / "video.part.srt").exists()
    assert not (tmp_path / "video.cover.jpg").exists()
    assert not (tmp_path / "video.mp4").exists()
