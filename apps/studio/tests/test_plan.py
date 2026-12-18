"""Render plan estimates: rate parsing, per-scene timing and script checks."""

from __future__ import annotations

from pathlib import Path

import pytest

from outreel_studio.models import Scene, Script
from outreel_studio.plan import WORDS_PER_SECOND, plan_scenes, rate_factor
from outreel_studio.tts import GAP_SECONDS

IMAGES = [Path("/p/a.jpg"), Path("/p/b.jpg")]


def _script(rate: str = "+0%") -> Script:
    return Script(
        title="t",
        scenes=[
            Scene(text="one two three four five six seven eight nine ten", image=1, headline="H"),
            Scene(text="  short   line ", image=0),
        ],
        rate=rate,
    )


@pytest.mark.parametrize(
    ("rate", "factor"), [("+0%", 1.0), ("+8%", 1.08), ("-5%", 0.95), ("+100%", 2.0)]
)
def test_rate_factor(rate: str, factor: float) -> None:
    assert rate_factor(rate) == pytest.approx(factor)


@pytest.mark.parametrize("rate", ["8%", "fast", "+8.5%", "", "-100%", "-150%"])
def test_rate_factor_rejects(rate: str) -> None:
    with pytest.raises(ValueError, match="Rate"):
        rate_factor(rate)


def test_plan_scenes_at_normal_rate() -> None:
    first, second = plan_scenes(_script(), IMAGES)
    assert (first.index, first.image, first.headline, first.words) == (1, IMAGES[1], "H", 10)
    assert first.seconds == pytest.approx(10 / WORDS_PER_SECOND + GAP_SECONDS)
    assert (second.index, second.image, second.headline, second.words) == (2, IMAGES[0], "", 2)


def test_faster_rate_shortens_the_estimate() -> None:
    normal = plan_scenes(_script(), IMAGES)[0].seconds
    fast = plan_scenes(_script("+25%"), IMAGES)[0].seconds
    assert fast - GAP_SECONDS == pytest.approx((normal - GAP_SECONDS) / 1.25)


def test_plan_checks_the_script_fits() -> None:
    with pytest.raises(ValueError, match="Scene 1 uses image 1, but only 1 images exist"):
        plan_scenes(_script(), IMAGES[:1])


def test_plan_rejects_unreadable_rate() -> None:
    with pytest.raises(ValueError, match="not a signed percentage"):
        plan_scenes(_script("quick"), IMAGES)
