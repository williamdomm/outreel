"""Voice listing: the Edge TTS voice list is replaced by a fixed one, so no network is used."""

from __future__ import annotations

from typing import Any

import aiohttp
import edge_tts
import pytest
from edge_tts.typing import Voice
from typer.testing import CliRunner

from outreel_studio import cli
from outreel_studio.voices import Gender, VoiceListError, fetch_voices, filter_voices

runner = CliRunner()


def _voice(short: str, gender: str, locale: str, personalities: list[str]) -> Any:
    return {
        "Name": f"Microsoft Server Speech Text to Speech Voice ({short})",
        "ShortName": short,
        "Gender": gender,
        "Locale": locale,
        "SuggestedCodec": "audio-24khz-48kbitrate-mono-mp3",
        "FriendlyName": short,
        "Status": "GA",
        "VoiceTag": {"ContentCategories": ["General"], "VoicePersonalities": personalities},
    }


VOICES: list[Voice] = [
    _voice("vi-VN-NamMinhNeural", "Male", "vi-VN", ["Friendly"]),
    _voice("en-US-AvaMultilingualNeural", "Female", "en-US", ["Expressive", "Caring"]),
    _voice("en-GB-SoniaNeural", "Female", "en-GB", []),
    _voice("en-US-AndrewMultilingualNeural", "Male", "en-US", ["Warm"]),
]


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps the CLI from replacing pytest's log handlers."""
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


@pytest.fixture
def fake_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """Serves `VOICES` instead of Microsoft's voice list."""

    async def list_voices() -> list[Voice]:
        return VOICES

    monkeypatch.setattr(edge_tts, "list_voices", list_voices)


def _names(found: list[Voice]) -> list[str]:
    return [v["ShortName"] for v in found]


def test_filter_without_options_sorts_all() -> None:
    assert _names(filter_voices(VOICES)) == [
        "en-GB-SoniaNeural",
        "en-US-AndrewMultilingualNeural",
        "en-US-AvaMultilingualNeural",
        "vi-VN-NamMinhNeural",
    ]


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en-US", ["en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural"]),
        ("EN-us", ["en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural"]),
        (
            "en",
            ["en-GB-SoniaNeural", "en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural"],
        ),
        ("e", []),
        ("fr-FR", []),
    ],
)
def test_filter_by_locale(locale: str, expected: list[str]) -> None:
    assert _names(filter_voices(VOICES, locale=locale)) == expected


def test_filter_by_locale_and_gender() -> None:
    found = filter_voices(VOICES, locale="en-US", gender=Gender.FEMALE)
    assert _names(found) == ["en-US-AvaMultilingualNeural"]


def test_fetch_voices(fake_list: None) -> None:
    assert fetch_voices() == VOICES


def test_fetch_voices_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def offline() -> list[Voice]:
        raise aiohttp.ClientConnectionError("no route to host")

    monkeypatch.setattr(edge_tts, "list_voices", offline)
    with pytest.raises(VoiceListError, match="Could not fetch the Edge TTS voice list"):
        fetch_voices()


def test_cli_lists_voices_as_a_table(fake_list: None) -> None:
    result = runner.invoke(cli.app, ["voices"])
    assert result.exit_code == 0, result.output
    for text in ("Voice", "Gender", "Locale", "Personalities", "vi-VN-NamMinhNeural"):
        assert text in result.stdout
    assert "Expressive, Caring" in result.stdout


def test_cli_filters(fake_list: None) -> None:
    result = runner.invoke(cli.app, ["voices", "--locale", "en-US", "--gender", "male"])
    assert result.exit_code == 0, result.output
    assert "en-US-AndrewMultilingualNeural" in result.stdout
    for other in ("AvaMultilingual", "Sonia", "NamMinh"):
        assert other not in result.stdout


def test_cli_no_match_exits_1(fake_list: None) -> None:
    result = runner.invoke(cli.app, ["voices", "--locale", "fr-FR"])
    assert result.exit_code == 1
    assert "No Edge TTS voices match" in result.stderr


def test_cli_invalid_gender_is_a_usage_error(fake_list: None) -> None:
    result = runner.invoke(cli.app, ["voices", "--gender", "Other"])
    assert result.exit_code == 2


def test_cli_network_error_exits_1(monkeypatch: pytest.MonkeyPatch) -> None:
    async def offline() -> list[Voice]:
        raise TimeoutError

    monkeypatch.setattr(edge_tts, "list_voices", offline)
    result = runner.invoke(cli.app, ["voices"])
    assert result.exit_code == 1
    assert "Could not fetch the Edge TTS voice list" in result.stderr
