"""Platform presets for ``--platform``: an aspect ratio and a length to warn about.

The numbers in :data:`PRESETS` are working defaults of this project, not verified platform
rules. Platforms change their limits, and they can differ by account and by upload method:
check the platform's own help pages before a campaign and edit the table.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .layout import Aspect


class Platform(StrEnum):
    """Where a video will be posted, written as on the command line."""

    TIKTOK = "tiktok"
    REELS = "reels"
    SHORTS = "shorts"
    FEED = "feed"
    YOUTUBE = "youtube"


@dataclass(frozen=True)
class Preset:
    """Defaults for one platform.

    Attributes:
        aspect: Output aspect ratio.
        max_seconds: Longest video that gets no warning.
    """

    aspect: Aspect
    max_seconds: float


PRESETS: dict[Platform, Preset] = {
    Platform.TIKTOK: Preset(Aspect.PORTRAIT, 60),
    Platform.REELS: Preset(Aspect.PORTRAIT, 60),
    Platform.SHORTS: Preset(Aspect.PORTRAIT, 60),
    Platform.FEED: Preset(Aspect.SQUARE, 60),
    Platform.YOUTUBE: Preset(Aspect.LANDSCAPE, 600),
}
"""Editable defaults per platform; not verified platform rules (see the module docstring)."""


def pick_aspect(aspect: Aspect | None, platform: Platform | None) -> Aspect:
    """The aspect ratio to render: ``--aspect``, else the platform's, else 9:16.

    Args:
        aspect: The explicit aspect ratio, if given.
        platform: The platform, if given.

    Returns:
        The aspect ratio.
    """
    if aspect is not None:
        return aspect
    return PRESETS[platform].aspect if platform is not None else Aspect.PORTRAIT


def length_warning(seconds: float, platform: Platform) -> str | None:
    """A warning for a video longer than the platform's default limit.

    Args:
        seconds: Length of the video.
        platform: The platform.

    Returns:
        One line, or ``None`` when the video is within the limit.
    """
    limit = PRESETS[platform].max_seconds
    if seconds <= limit:
        return None
    return (
        f"{seconds:.1f} s is over the {limit:g} s limit set for {platform.value} in Outreel's "
        "presets; check the platform's current limit or shorten the script."
    )
