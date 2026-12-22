"""Frame geometry per aspect ratio: canvas sizes and text bands clear of the product."""

from __future__ import annotations

import pytest

from outreel_studio.layout import DEFAULT_LAYOUT, LAYOUTS, Aspect, Layout, layout_for

SIZES = {
    Aspect.PORTRAIT: (1080, 1920),
    Aspect.SQUARE: (1080, 1080),
    Aspect.LANDSCAPE: (1920, 1080),
}


def test_every_aspect_has_a_layout() -> None:
    assert set(LAYOUTS) == set(Aspect)
    assert [a.value for a in Aspect] == ["9:16", "1:1", "16:9"]


@pytest.mark.parametrize("aspect", list(Aspect))
def test_canvas_size(aspect: Aspect) -> None:
    layout = layout_for(aspect)
    assert layout.size == SIZES[aspect]
    w, h = (int(n) for n in aspect.value.split(":"))
    assert layout.width * h == layout.height * w


@pytest.mark.parametrize("aspect", list(Aspect))
def test_bands_do_not_overlap(aspect: Aspect) -> None:
    layout = layout_for(aspect)
    assert 0 < layout.headline_bottom < layout.product_top
    assert layout.product_top < layout.product_bottom < layout.subtitle_top
    assert layout.subtitle_top < layout.height
    # At least 40 px of air between the product and each text band.
    assert layout.product_top - layout.headline_bottom >= 40
    assert layout.subtitle_top - layout.product_bottom >= 30


@pytest.mark.parametrize("aspect", list(Aspect))
def test_product_and_text_fit_the_width(aspect: Aspect) -> None:
    layout = layout_for(aspect)
    assert layout.product_max_width <= layout.width - 80
    assert 0 < layout.margin_h < layout.width // 10


@pytest.mark.parametrize("aspect", [Aspect.SQUARE, Aspect.LANDSCAPE])
def test_text_scales_down_on_shorter_canvases(aspect: Aspect) -> None:
    layout = layout_for(aspect)
    portrait = layout_for(Aspect.PORTRAIT)
    assert layout.subtitle.size < portrait.subtitle.size
    assert layout.headline.size < portrait.headline.size
    assert layout.subtitle.outline < portrait.subtitle.outline


def test_portrait_keeps_the_original_values() -> None:
    assert DEFAULT_LAYOUT is LAYOUTS[Aspect.PORTRAIT]
    assert DEFAULT_LAYOUT.product_max_width == 1000
    assert DEFAULT_LAYOUT.product_max_height == int(1920 * 0.48)
    assert DEFAULT_LAYOUT.product_center_y == int(1920 * 0.40)
    assert (DEFAULT_LAYOUT.subtitle.size, DEFAULT_LAYOUT.subtitle.margin_v) == (86, 560)
    assert (DEFAULT_LAYOUT.headline.size, DEFAULT_LAYOUT.headline.margin_v) == (96, 120)
    assert DEFAULT_LAYOUT.headline_bottom == 230
    assert isinstance(DEFAULT_LAYOUT, Layout)


@pytest.mark.parametrize("aspect", list(Aspect))
def test_logo_strips_are_outside_the_text_bands(aspect: Aspect) -> None:
    layout = layout_for(aspect)
    assert 0 < layout.logo_top.top < layout.logo_top.bottom < layout.headline.margin_v
    assert layout.subtitle_bottom < layout.logo_bottom.top
    assert layout.logo_bottom.bottom < layout.height
