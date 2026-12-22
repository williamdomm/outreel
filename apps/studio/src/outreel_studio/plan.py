"""A render plan without rendering: which image each scene uses and roughly how long it runs.

The length is an estimate from the word count, not a measurement: Edge TTS is not
called. Narration is taken to run at ``WORDS_PER_SECOND`` at a rate of ``+0%``, scaled by
the script's rate (``+8%`` is 8 % faster), plus the silence the renderer adds after each
scene (``tts.GAP_SECONDS``).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .models import Script
from .tts import GAP_SECONDS

WORDS_PER_SECOND = 2.6

_RATE = re.compile(r"([+-]\d+)%")


@dataclass(frozen=True)
class ScenePlan:
    """One scene as it would be rendered.

    Attributes:
        index: Scene number, from 1.
        image: The product photo or video clip the scene shows.
        headline: Big on-screen text, or ``""``.
        words: Words the voice says.
        seconds: Estimated length, including the gap after the scene.
    """

    index: int
    image: Path
    headline: str
    words: int
    seconds: float


def rate_factor(rate: str) -> float:
    """Turns an Edge TTS rate into a speed multiplier.

    Args:
        rate: A signed percentage such as ``"+8%"`` or ``"-5%"``.

    Returns:
        The speed relative to ``+0%``, e.g. ``1.08`` for ``"+8%"``.

    Raises:
        ValueError: The rate is not a signed percentage, or is ``-100%`` or slower.
    """
    match = _RATE.fullmatch(rate)
    if match is None:
        raise ValueError(f"Rate {rate!r} is not a signed percentage such as +8% or -5%.")
    factor = 1 + int(match.group(1)) / 100
    if factor <= 0:
        raise ValueError(f"Rate {rate!r} leaves no speech to time.")
    return factor


def plan_scenes(script: Script, images: Sequence[Path]) -> list[ScenePlan]:
    """Builds the plan for every scene of a script.

    Args:
        script: The script, with any ``--voice`` / ``--rate`` overrides applied.
        images: Product photos and clips; scenes refer to them by index.

    Returns:
        One entry per scene, in playback order.

    Raises:
        ValueError: The script does not fit the images, or its rate cannot be read.
    """
    script.check_images(len(images))
    speed = WORDS_PER_SECOND * rate_factor(script.rate)
    plans: list[ScenePlan] = []
    for i, scene in enumerate(script.scenes, start=1):
        words = len(scene.text.split())
        plans.append(
            ScenePlan(
                index=i,
                image=images[scene.image],
                headline=scene.headline,
                words=words,
                seconds=words / speed + GAP_SECONDS,
            )
        )
    return plans
