"""The Edge TTS voice list, fetched from Microsoft's service and filtered by locale and gender."""

from __future__ import annotations

import asyncio
import logging
from enum import StrEnum

import aiohttp
import edge_tts
from edge_tts.typing import Voice

logger = logging.getLogger(__name__)


class Gender(StrEnum):
    """Voice genders as Edge TTS reports them."""

    FEMALE = "Female"
    MALE = "Male"


class VoiceListError(Exception):
    """The voice list could not be fetched (no network, or the service refused)."""


def fetch_voices() -> list[Voice]:
    """Downloads every available Edge TTS voice.

    Returns:
        The voices as Edge TTS reports them.

    Raises:
        VoiceListError: The request failed or timed out.
    """
    try:
        voices = asyncio.run(edge_tts.list_voices())
    except (aiohttp.ClientError, OSError, TimeoutError) as e:
        raise VoiceListError(f"Could not fetch the Edge TTS voice list: {e}") from e
    logger.debug("Edge TTS lists %d voices", len(voices))
    return voices


def filter_voices(
    voices: list[Voice], locale: str | None = None, gender: Gender | None = None
) -> list[Voice]:
    """Keeps the voices that match a locale and a gender, sorted by short name.

    Args:
        voices: Voices from `fetch_voices`.
        locale: A full locale such as ``en-US`` or a language such as ``en``; case is
            ignored. ``None`` keeps every locale.
        gender: The gender to keep. ``None`` keeps both.

    Returns:
        The matching voices, sorted by ``ShortName``.
    """
    wanted = locale.strip().lower() if locale else None

    def matches(voice: Voice) -> bool:
        if gender is not None and voice["Gender"] != gender.value:
            return False
        if wanted is None:
            return True
        have = voice["Locale"].lower()
        return have == wanted or have.startswith(wanted + "-")

    return sorted((v for v in voices if matches(v)), key=lambda v: v["ShortName"])
