"""The AI label: its text, its place on the frame and its size, drawn by the bundled ffmpeg."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageChops

from outreel_studio import disclosure, subtitles, visuals
from outreel_studio.layout import Aspect, LogoCorner, layout_for
from outreel_studio.logo import Logo, place_logo
from outreel_studio.models import MAX_AI_LABEL, Product, check_ai_label
from outreel_studio.render import burn_filter
from outreel_studio.typeface import Typeface

LONGEST = "W" * MAX_AI_LABEL
"""The widest letter, as often as a label may hold it."""


def test_label_text() -> None:
    assert Product(name="a", description="b").ai_label == ""
    assert Product(name="a", description="b", ai_label=" Tạo bằng AI ").ai_label == "Tạo bằng AI"
    assert check_ai_label("  ") == ""


@pytest.mark.parametrize("text", ["W" * (MAX_AI_LABEL + 1), "a\nb", "{\\\\b1}AI", "AI\x07"])
def test_unusable_label_text(text: str) -> None:
    with pytest.raises(ValueError, match="an AI label"):
        check_ai_label(text)


@pytest.mark.parametrize("text", ["AI-generated", LONGEST])
@pytest.mark.parametrize("corner", [None, *LogoCorner])
@pytest.mark.parametrize("aspect", list(Aspect))
def test_label_is_clear_of_everything_else(
    aileron: Path, tmp_path: Path, aspect: Aspect, corner: LogoCorner | None, text: str
) -> None:
    """The pixels a label changes are below the subtitles, inside the margins, off the logo."""
    layout = layout_for(aspect)
    brand = tmp_path / "brand.png"
    Image.new("RGBA", (900, 100), (0, 0, 255, 255)).save(brand)  # as wide as a logo gets
    logo = place_logo(Logo(brand, corner), layout, tmp_path / "logo.png") if corner else None
    frame = tmp_path / "frame.png"
    Image.new("RGB", layout.size, (90, 90, 90)).save(frame)

    def draw(name: str, extra: str) -> Image.Image:
        subtitles.write_cover_ass("", tmp_path / f"{name}.ass", Typeface("Aileron"), layout, extra)
        burn = burn_filter(f"{name}.ass", aileron, logo)
        visuals.make_cover(frame, burn, tmp_path / f"{name}.jpg", cwd=tmp_path)
        with Image.open(tmp_path / f"{name}.jpg") as im:
            return im.convert("L")

    label = disclosure.place_label(text, layout, corner, "Aileron", aileron, tmp_path)
    changed = ImageChops.difference(draw("plain", ""), draw("label", label.event(10)))
    box = changed.point(lambda level: 255 if level > 40 else 0).getbbox()
    assert box is not None
    left, top, right, bottom = box
    assert layout.subtitle_bottom < layout.logo_bottom.top <= top
    assert bottom <= layout.logo_bottom.bottom
    assert left >= layout.margin_h - 2
    assert right <= layout.width - layout.margin_h + 2
    assert label.size >= 18  # still readable
    if logo is not None and corner is not None and not corner.is_top:
        with Image.open(logo.file) as im:
            assert (
                right <= logo.x if corner is LogoCorner.BOTTOM_RIGHT else left >= logo.x + im.width
            )


def test_a_label_no_font_can_draw_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A label that silently stays invisible would be worse than none."""

    def black(args: list[str], cwd: Path | None = None) -> None:
        Image.new("RGB", (10, 10)).save(args[-1])

    monkeypatch.setattr("outreel_studio.ffmpeg.run", black)
    layout = layout_for(Aspect.PORTRAIT)
    with pytest.raises(RuntimeError, match="no font can draw the AI label"):
        disclosure.place_label("AI", layout, None, "Aileron", tmp_path, tmp_path)
