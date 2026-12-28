"""Text stays inside the frame, and is drawn with a font that has its letters."""

from __future__ import annotations

from pathlib import Path

import pytest

from outreel_studio import typeface
from outreel_studio.settings import find_font
from outreel_studio.typeface import Typeface, choose_typeface


@pytest.fixture
def aileron_face(aileron: Path) -> Typeface:
    return Typeface("Aileron", find_font(aileron, "Aileron"))


def test_short_text_is_untouched(aileron_face: Typeface) -> None:
    assert aileron_face.fit(["COLD"], 96, 900) == (["COLD"], 96)
    assert Typeface("Unknown").fit(["COLD"], 96, 900) == (["COLD"], 96)


def test_own_line_breaks_are_kept(aileron_face: Typeface) -> None:
    lines = ["ONE LONG LINE OF WORDS THAT GOES ON", "SHORT"]
    kept, size = aileron_face.fit(lines, 96, 500)
    assert kept == lines
    assert size < 96


def test_another_font_is_used_when_letters_are_missing(
    monkeypatch: pytest.MonkeyPatch, aileron: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    monkeypatch.setattr(
        typeface, "_lacks", lambda path, letters: int("Ữ" in letters and path.name != "other.ttf")
    )
    real = find_font
    monkeypatch.setattr(
        typeface,
        "find_font",
        lambda folder, name: Path("other.ttf") if name == "Noto Sans Bold" else real(folder, name),
    )
    assert choose_typeface(aileron, "Aileron", ["giữ"]).name == "Noto Sans Bold"
    assert "lacks letters" in caplog.text
    assert choose_typeface(aileron, "Aileron", ["cold"]).name == "Aileron"


def test_missing_letters_are_counted(aileron: Path) -> None:
    path = find_font(aileron, "Aileron")
    assert path is not None
    assert typeface._lacks(path, "ABC") == 0
    assert typeface._lacks(path, "A漢字") == 2
