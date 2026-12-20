"""Per-scene voiceover cache: keys, entries, settings and `tts.synthesize` reuse.

Edge TTS is replaced by a fake that writes a short sine-tone MP3 with the bundled ffmpeg
and counts its calls, so no test needs network.
"""

from __future__ import annotations

from pathlib import Path

import edge_tts
import pytest

from outreel_studio import ffmpeg, tts, voicecache
from outreel_studio.settings import StudioSettings
from outreel_studio.voicecache import VoiceCache, cache_key, default_cache_dir

VOICE = "en-US-AndrewMultilingualNeural"
WORD_SECONDS = 0.2


@pytest.fixture
def spoken(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replaces `tts._speak`; each spoken text is recorded."""
    calls: list[str] = []

    async def fake_speak(
        text: str, voice: str, rate: str, mp3: Path
    ) -> list[tuple[str, float, float]]:
        calls.append(text)
        words = text.split()
        ffmpeg.run(
            [
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={len(words) * WORD_SECONDS:.2f}",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "64k",
                str(mp3),
            ]
        )
        return [(w, i * WORD_SECONDS, (i + 1) * WORD_SECONDS) for i, w in enumerate(words)]

    monkeypatch.setattr(tts, "_speak", fake_speak)
    return calls


def _workdir(tmp_path: Path, name: str) -> Path:
    work = tmp_path / name
    work.mkdir()
    return work


def test_key_depends_on_every_input(monkeypatch: pytest.MonkeyPatch) -> None:
    base = cache_key("Hello there", VOICE, "+0%")
    assert base == cache_key("Hello there", VOICE, "+0%")
    assert len(base) == 64
    assert cache_key("Hello there!", VOICE, "+0%") != base
    assert cache_key("Hello there", "en-GB-SoniaNeural", "+0%") != base
    assert cache_key("Hello there", VOICE, "+8%") != base
    monkeypatch.setattr(edge_tts, "__version__", "0.0.1")
    assert cache_key("Hello there", VOICE, "+0%") != base


def test_put_then_get(tmp_path: Path) -> None:
    cache = VoiceCache(tmp_path / "cache")
    mp3 = tmp_path / "in.mp3"
    mp3.write_bytes(b"ID3 audio")
    words = [("Hello", 0.0, 0.4), ("there", 0.4, 0.9)]
    cache.put("Hello there", VOICE, "+0%", mp3, words)

    out = tmp_path / "out.mp3"
    assert cache.get("Hello there", VOICE, "+0%", out) == words
    assert out.read_bytes() == b"ID3 audio"
    assert mp3.exists()
    assert cache.get("Hello there", VOICE, "+5%", tmp_path / "other.mp3") is None
    assert not (tmp_path / "other.mp3").exists()
    assert not list((tmp_path / "cache").glob(".tmp-*"))


def test_get_on_missing_folder_is_a_miss(tmp_path: Path) -> None:
    cache = VoiceCache(tmp_path / "nowhere")
    assert cache.get("Hi", VOICE, "+0%", tmp_path / "out.mp3") is None


def test_invalid_entries_are_misses(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    folder = tmp_path / "cache"
    folder.mkdir()
    cache = VoiceCache(folder)
    key = cache_key("Hi", VOICE, "+0%")
    out = tmp_path / "out.mp3"

    (folder / f"{key}.json").write_text("not json")
    (folder / f"{key}.mp3").write_bytes(b"audio")
    assert cache.get("Hi", VOICE, "+0%", out) is None
    assert "Ignoring unreadable voiceover cache entry" in caplog.text

    (folder / f"{key}.json").write_text('[["Hi", 0.0, 0.3]]')
    (folder / f"{key}.mp3").write_bytes(b"")
    assert cache.get("Hi", VOICE, "+0%", out) is None

    (folder / f"{key}.mp3").unlink()
    assert cache.get("Hi", VOICE, "+0%", out) is None
    assert not out.exists()


def test_put_failure_is_a_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("")
    cache = VoiceCache(blocker / "cache")  # a folder under a file cannot be made
    mp3 = tmp_path / "in.mp3"
    mp3.write_bytes(b"audio")
    cache.put("Hi", VOICE, "+0%", mp3, [("Hi", 0.0, 0.3)])
    assert "Could not write the voiceover cache" in caplog.text


def test_default_cache_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        voicecache, "user_cache_path", lambda appname, appauthor: tmp_path / appname
    )
    assert default_cache_dir() == tmp_path / "outreel" / "tts"


def test_settings_cache_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OUTREEL_CACHE_DIR", str(tmp_path / "mine"))
    assert StudioSettings().resolved_cache_dir() == tmp_path / "mine"
    monkeypatch.delenv("OUTREEL_CACHE_DIR")
    settings = StudioSettings()
    assert settings.cache_dir is None
    assert settings.resolved_cache_dir() == default_cache_dir()


@pytest.mark.render
def test_unchanged_scene_is_not_spoken_again(tmp_path: Path, spoken: list[str]) -> None:
    cache = VoiceCache(tmp_path / "cache")
    texts = ["Cold all day", "Hot all night long"]

    _, first_scenes, first_words = tts.synthesize(
        texts, VOICE, "+0%", _workdir(tmp_path, "w1"), cache=cache
    )
    assert spoken == texts

    _, scenes, words = tts.synthesize(texts, VOICE, "+0%", _workdir(tmp_path, "w2"), cache=cache)
    assert spoken == texts  # no new TTS call
    assert scenes == first_scenes
    assert words == first_words


@pytest.mark.render
def test_changed_text_is_spoken_again(tmp_path: Path, spoken: list[str]) -> None:
    cache = VoiceCache(tmp_path / "cache")
    tts.synthesize(["Cold all day", "Buy now"], VOICE, "+0%", _workdir(tmp_path, "w1"), cache=cache)
    spoken.clear()

    _, _, words = tts.synthesize(
        ["Cold all day", "Buy it today"], VOICE, "+0%", _workdir(tmp_path, "w2"), cache=cache
    )

    assert spoken == ["Buy it today"]
    assert [w.text for w in words] == ["Cold", "all", "day", "Buy", "it", "today"]


@pytest.mark.render
def test_changed_rate_is_spoken_again(tmp_path: Path, spoken: list[str]) -> None:
    cache = VoiceCache(tmp_path / "cache")
    tts.synthesize(["Cold all day"], VOICE, "+0%", _workdir(tmp_path, "w1"), cache=cache)
    tts.synthesize(["Cold all day"], VOICE, "+8%", _workdir(tmp_path, "w2"), cache=cache)
    assert spoken == ["Cold all day", "Cold all day"]


@pytest.mark.render
def test_without_cache_every_scene_is_spoken(tmp_path: Path, spoken: list[str]) -> None:
    tts.synthesize(["Cold all day"], VOICE, "+0%", _workdir(tmp_path, "w1"))
    tts.synthesize(["Cold all day"], VOICE, "+0%", _workdir(tmp_path, "w2"))
    assert spoken == ["Cold all day", "Cold all day"]


@pytest.mark.render
def test_failed_speech_is_not_cached(
    tmp_path: Path, spoken: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(text: str, voice: str, rate: str, mp3: Path) -> list[tuple[str, float, float]]:
        mp3.write_bytes(b"partial")
        raise edge_tts.exceptions.NoAudioReceived("no audio")

    monkeypatch.setattr(tts, "_speak", broken)
    cache = VoiceCache(tmp_path / "cache")
    with pytest.raises(tts.VoiceoverError, match="scene 1 failed: no audio") as raised:
        tts.synthesize(["Cold all day"], VOICE, "+0%", _workdir(tmp_path, "w1"), cache=cache)
    assert isinstance(raised.value.__cause__, edge_tts.exceptions.NoAudioReceived)
    assert not (tmp_path / "cache").exists()


@pytest.mark.render
def test_undecodable_speech_is_not_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def garbage(
        text: str, voice: str, rate: str, mp3: Path
    ) -> list[tuple[str, float, float]]:
        mp3.write_bytes(b"not an mp3")
        return [("Cold", 0.0, 0.2)]

    monkeypatch.setattr(tts, "_speak", garbage)
    cache = VoiceCache(tmp_path / "cache")
    with pytest.raises(RuntimeError):
        tts.synthesize(["Cold"], VOICE, "+0%", _workdir(tmp_path, "w1"), cache=cache)
    assert not (tmp_path / "cache").exists()


@pytest.mark.render
def test_corrupt_cached_speech_is_spoken_again(
    tmp_path: Path, spoken: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    cache = VoiceCache(tmp_path / "cache")
    tts.synthesize(["Cold all day"], VOICE, "+0%", _workdir(tmp_path, "w1"), cache=cache)
    entry = tmp_path / "cache" / f"{cache_key('Cold all day', VOICE, '+0%')}.mp3"
    entry.write_bytes(b"truncated, not an mp3")  # a disk-full or tampered entry

    _, _, words = tts.synthesize(
        ["Cold all day"], VOICE, "+0%", _workdir(tmp_path, "w2"), cache=cache
    )

    assert spoken == ["Cold all day", "Cold all day"]
    assert [w.text for w in words] == ["Cold", "all", "day"]
    assert "cannot be decoded; speaking it again" in caplog.text
    assert entry.read_bytes() != b"truncated, not an mp3"  # replaced by the new speech
    spoken.clear()
    tts.synthesize(["Cold all day"], VOICE, "+0%", _workdir(tmp_path, "w3"), cache=cache)
    assert spoken == []


def test_discard(tmp_path: Path) -> None:
    cache = VoiceCache(tmp_path)
    mp3 = tmp_path / "in.mp3"
    mp3.write_bytes(b"speech")
    cache.put("Hi", VOICE, "+0%", mp3, [("Hi", 0.0, 0.2)])
    cache.discard("Hi", VOICE, "+0%")
    assert cache.get("Hi", VOICE, "+0%", tmp_path / "out.mp3") is None
    cache.discard("Hi", VOICE, "+0%")  # a missing entry is ignored
