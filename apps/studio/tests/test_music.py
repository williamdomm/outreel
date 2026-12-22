"""Background music: picking a track from a folder and checking it with ffmpeg."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from outreel_studio.music import MusicError, check_track, list_tracks, pick_music

NAMES = ("a.wav", "b.WAV", "c.wav", "d.wav")
PRODUCTS = [f"Product {n}" for n in range(40)]


@pytest.fixture
def folder(tmp_path: Path, write_tone: Callable[[Path], Path]) -> Path:
    path = tmp_path / "music"
    path.mkdir()
    for name in NAMES:
        write_tone(path / name)
    (path / "licence.txt").write_text("notes", encoding="utf-8")
    (path / "._a.wav").write_bytes(b"macOS metadata")
    (path / "album.mp3").mkdir()
    return path


def test_only_audio_files_are_tracks(folder: Path) -> None:
    assert [p.name for p in list_tracks(folder)] == list(NAMES)


def test_picks_are_stable_and_varied(folder: Path, tmp_path: Path) -> None:
    picks = {name: pick_music(folder, name).name for name in PRODUCTS}
    assert set(picks.values()) == set(NAMES)
    # Pinned, so a change of the hash (which would swap clients' music) is noticed.
    assert [picks[name] for name in PRODUCTS[:4]] == ["b.WAV", "d.wav", "c.wav", "b.WAV"]
    moved = tmp_path / "elsewhere"
    shutil.copytree(folder, moved)
    assert {name: pick_music(moved, name).name for name in PRODUCTS} == picks


def test_a_new_track_only_changes_the_products_it_wins(
    folder: Path, write_tone: Callable[[Path], Path]
) -> None:
    before = {name: pick_music(folder, name).name for name in PRODUCTS}
    write_tone(folder / "e.wav")
    after = {name: pick_music(folder, name).name for name in PRODUCTS}
    changed = {name for name in PRODUCTS if after[name] != before[name]}
    assert changed == {name for name in PRODUCTS if after[name] == "e.wav"}
    assert 0 < len(changed) < len(PRODUCTS)


def test_a_file_is_used_as_it_is(folder: Path) -> None:
    assert pick_music(folder / "c.wav", "Bottle") == folder / "c.wav"


def test_missing_path_and_empty_folder(tmp_path: Path) -> None:
    with pytest.raises(MusicError, match=r"gone\.mp3 does not exist"):
        pick_music(tmp_path / "gone.mp3", "Bottle")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(MusicError, match="has no tracks"):
        pick_music(empty, "Bottle")


def test_unreadable_track_in_a_folder_is_named(tmp_path: Path) -> None:
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"not music")
    with pytest.raises(MusicError) as info:
        pick_music(tmp_path, "Bottle")
    assert str(info.value) == f"Music {bad} has no audio ffmpeg can read."


def test_a_track_without_sound_is_refused(
    tmp_path: Path, write_tone: Callable[[Path], Path]
) -> None:
    empty = write_tone(tmp_path / "empty.wav")
    empty.write_bytes(empty.read_bytes()[:78])  # the header only
    with pytest.raises(MusicError, match="no audio"):
        check_track(empty)
