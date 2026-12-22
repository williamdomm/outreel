"""Platform presets: the aspect ratio each one picks and the length warning."""

from __future__ import annotations

import pytest

from outreel_studio.layout import Aspect
from outreel_studio.platforms import PRESETS, Platform, length_warning, pick_aspect


def test_every_platform_has_a_preset() -> None:
    assert set(PRESETS) == set(Platform)
    assert all(preset.max_seconds > 0 for preset in PRESETS.values())


def test_pick_aspect() -> None:
    assert pick_aspect(None, None) is Aspect.PORTRAIT
    assert pick_aspect(None, Platform.TIKTOK) is Aspect.PORTRAIT
    assert pick_aspect(None, Platform.FEED) is Aspect.SQUARE
    assert pick_aspect(None, Platform.YOUTUBE) is Aspect.LANDSCAPE
    assert pick_aspect(Aspect.PORTRAIT, Platform.YOUTUBE) is Aspect.PORTRAIT


@pytest.mark.parametrize("platform", list(Platform))
def test_length_warning(platform: Platform) -> None:
    limit = PRESETS[platform].max_seconds
    assert length_warning(limit, platform) is None
    warning = length_warning(limit + 1, platform)
    assert warning is not None
    assert f"{limit:g} s limit set for {platform.value}" in warning
