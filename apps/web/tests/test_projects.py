"""Project folders."""

from __future__ import annotations

from pathlib import Path

from outreel_web.projects import Projects


def test_same_name_gets_its_own_folder(tmp_path: Path) -> None:
    store = Projects(tmp_path)
    keys = [store.new("Bình Đẹp!").key, store.new("binh dep").key, store.new("漢字").key]
    assert keys[0] == "binh-dep"
    assert len(set(keys)) == 3
