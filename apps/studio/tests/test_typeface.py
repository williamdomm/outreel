"""Text stays inside the frame, and is drawn with a font that has its letters."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from outreel_studio import subtitles, typeface, visuals
from outreel_studio.layout import Aspect, layout_for
from outreel_studio.render import burn_filter
from outreel_studio.settings import find_font
from outreel_studio.tts import SceneAudio, Word
from outreel_studio.typeface import Typeface, choose_typeface


@pytest.fixture
def aileron_face(aileron: Path) -> Typeface:
    return Typeface("Aileron", find_font(aileron, "Aileron"))


@pytest.mark.parametrize("aspect", list(Aspect))
@pytest.mark.parametrize(
    "headline",
    [
        "Bottle for the whole working day",
        "One bottle that keeps your water cold for the whole working day",
        "W" * 40,
    ],
)
def test_long_headline_stays_inside_the_frame(
    aileron: Path, aileron_face: Typeface, tmp_path: Path, aspect: Aspect, headline: str
) -> None:
    """Measured on the pixels that the bundled ffmpeg draws."""
    layout = layout_for(aspect)
    frame = tmp_path / "frame.png"
    Image.new("RGB", layout.size, (90, 90, 90)).save(frame)
    subtitles.write_cover_ass(headline, tmp_path / "a.ass", aileron_face, layout)
    visuals.make_cover(frame, burn_filter("a.ass", aileron, None), tmp_path / "a.jpg", cwd=tmp_path)
    with Image.open(tmp_path / "a.jpg") as im:
        changed = ImageChops.difference(im.convert("L"), Image.new("L", layout.size, 90))
    box = changed.point(lambda level: 255 if level > 40 else 0).getbbox()
    assert box is not None
    left, _, right, bottom = box
    assert left >= layout.margin_h - 4
    assert right <= layout.width - layout.margin_h + 4
    assert right - left > (layout.width - 2 * layout.margin_h) * 0.5  # not needlessly small
    assert bottom <= layout.headline_bottom


def test_width_is_measured_without_kerning(aileron_face: Typeface) -> None:
    """The renderer does not kern; Pillow may, depending on how it was built."""
    pair = aileron_face.width("A", 100) + aileron_face.width("V", 100)
    assert aileron_face.width("AV" * 10, 100) == pytest.approx(10 * pair)


def test_short_text_is_untouched(aileron_face: Typeface) -> None:
    assert aileron_face.fit(["COLD"], 96, 900) == (["COLD"], 96)
    assert Typeface("Unknown").fit(["COLD"], 96, 900) == (["COLD"], 96)


def test_own_line_breaks_are_kept(aileron_face: Typeface) -> None:
    lines = ["ONE LONG LINE OF WORDS THAT GOES ON", "SHORT"]
    kept, size = aileron_face.fit(lines, 96, 500)
    assert kept == lines
    assert size < 96


def test_wide_spoken_words_are_drawn_smaller(aileron_face: Typeface, tmp_path: Path) -> None:
    words = [Word("internationalisation", i, i + 1) for i in range(3)]
    out = tmp_path / "a.ass"
    subtitles.write_ass(words, [SceneAudio(0, 3)], [""], out, aileron_face)
    assert len(re.findall(r"\{\\fs\d+\}", out.read_text("utf-8"))) == 3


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
