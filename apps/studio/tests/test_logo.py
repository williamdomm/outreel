"""The brand logo: file checks, placement clear of every band, and brief or option values."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from pydantic import ValidationError

from outreel_studio.images import ImageCheckError
from outreel_studio.layout import Aspect, LogoCorner, layout_for
from outreel_studio.logo import Logo, LogoOptions, check_logo, place_logo
from outreel_studio.models import Product


def _logo(path: Path, size: tuple[int, int] = (400, 200), pad: int = 50) -> Path:
    """An opaque blue box with a transparent border."""
    im = Image.new("RGBA", (size[0] + 2 * pad, size[1] + 2 * pad), (0, 0, 0, 0))
    im.paste((0, 0, 255, 255), (pad, pad, pad + size[0], pad + size[1]))
    im.save(path)
    return path


@pytest.mark.parametrize("size", [(400, 200), (2000, 100), (100, 900)])
@pytest.mark.parametrize("corner", list(LogoCorner))
@pytest.mark.parametrize("aspect", list(Aspect))
def test_logo_is_clear_of_every_band(
    tmp_path: Path, aspect: Aspect, corner: LogoCorner, size: tuple[int, int]
) -> None:
    layout = layout_for(aspect)
    logo = Logo(_logo(tmp_path / "logo.png", size), corner)
    placed = place_logo(logo, layout, tmp_path / "out.png")
    with Image.open(placed.file) as im:
        width, height = im.size
    assert abs(width / height / (size[0] / size[1]) - 1) < 0.15  # rounding of small sizes
    if corner.is_top:
        assert placed.y > 0
        assert placed.y + height < layout.headline.margin_v
    else:
        assert placed.y > layout.subtitle_bottom
        assert placed.y + height < layout.height
    if corner.is_left:
        assert placed.x == layout.margin_h
    else:
        assert placed.x + width == layout.width - layout.margin_h
    assert width <= layout.logo_max_width


def test_opacity_scales_the_alpha(tmp_path: Path) -> None:
    logo = Logo(_logo(tmp_path / "logo.png"), opacity=0.5)
    placed = place_logo(logo, layout_for(Aspect.PORTRAIT), tmp_path / "out.png")
    with Image.open(placed.file) as im:
        assert im.getchannel("A").getextrema() == (128, 128)


def test_check_logo(tmp_path: Path) -> None:
    assert check_logo(_logo(tmp_path / "logo.png", (30, 30))) == []

    opaque = tmp_path / "opaque.jpg"
    Image.new("RGB", (100, 100)).save(opaque)
    (warning,) = check_logo(opaque)
    assert "no transparent background" in warning

    empty = tmp_path / "empty.png"
    Image.new("RGBA", (100, 100), (0, 0, 0, 0)).save(empty)
    with pytest.raises(ImageCheckError, match="every pixel is transparent"):
        check_logo(empty)

    text = tmp_path / "text.png"
    text.write_text("not an image", encoding="utf-8")
    with pytest.raises(ImageCheckError, match="Logo cannot be used:"):
        check_logo(text)
    with pytest.raises(ImageCheckError, match="does not exist"):
        check_logo(tmp_path / "missing.png")


def test_a_tiny_logo_is_scaled_up_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    logo = Logo(_logo(tmp_path / "logo.png", (20, 10)))
    place_logo(logo, layout_for(Aspect.PORTRAIT), tmp_path / "out.png")
    assert "is only 20x10 px" in caplog.text


def test_options_win_over_the_brief(tmp_path: Path) -> None:
    plain = Product(name="n", description="d")
    assert LogoOptions().resolve(plain, tmp_path) is None
    assert LogoOptions(corner=LogoCorner.TOP_LEFT).resolve(plain, tmp_path) is None

    brief = plain.model_copy(update={"logo": "l.png", "logo_corner": LogoCorner.BOTTOM_LEFT})
    folder = tmp_path.resolve()
    assert LogoOptions().resolve(brief, folder) == Logo(
        folder / "l.png", LogoCorner.BOTTOM_LEFT, 0.85
    )
    other = folder / "other.png"
    assert LogoOptions(other, LogoCorner.TOP_LEFT, 0.4).resolve(brief, folder) == Logo(
        other, LogoCorner.TOP_LEFT, 0.4
    )


def test_fingerprint_changes_with_content_corner_and_opacity(tmp_path: Path) -> None:
    path = _logo(tmp_path / "logo.png")
    prints = {
        Logo(path).fingerprint(),
        Logo(path, LogoCorner.TOP_LEFT).fingerprint(),
        Logo(path, opacity=0.5).fingerprint(),
    }
    _logo(path, (10, 10))
    prints.add(Logo(path).fingerprint())
    assert len(prints) == 4


@pytest.mark.parametrize("opacity", [0, 1.5])
def test_brief_opacity_range(opacity: float) -> None:
    with pytest.raises(ValidationError, match="logo_opacity"):
        Product(name="n", description="d", logo_opacity=opacity)
