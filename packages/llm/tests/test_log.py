from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from pydantic import SecretStr
from pydantic_ai.exceptions import ModelHTTPError, UnexpectedModelBehavior
from rich.logging import RichHandler

from outreel_llm import LLM, LogFormat, LogLevel, configure_logging, echo_error
from outreel_llm.log import JsonFormatter, hide_secret


@pytest.fixture
def restore_root() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("restore_root")
def test_configure_logging_is_idempotent() -> None:
    configure_logging("debug")
    configure_logging("WARNING")
    root = logging.getLogger()
    assert sum(isinstance(h, RichHandler) for h in root.handlers) == 1
    assert root.level == logging.WARNING


def test_log_level_ignores_case() -> None:
    assert LogLevel("debug") is LogLevel.DEBUG
    assert LogLevel(" Warning ") is LogLevel.WARNING
    with pytest.raises(ValueError, match="loud"):
        LogLevel("loud")


@pytest.mark.usefixtures("restore_root")
def test_configure_logging_accepts_enum() -> None:
    configure_logging(LogLevel.ERROR)
    assert logging.getLogger().level == logging.ERROR
    with pytest.raises(ValueError, match="loud"):
        configure_logging("loud")


def _json_lines(text: str) -> list[dict[str, str]]:
    return [json.loads(line) for line in text.splitlines()]


def _message(text: str) -> str:
    record = logging.LogRecord("outreel_llm.x", logging.INFO, "", 0, "%s", (text,), None)
    message = json.loads(JsonFormatter().format(record))["message"]
    assert isinstance(message, str)
    return message


@pytest.mark.usefixtures("restore_root")
def test_json_lines_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG", "JSON")
    logger = logging.getLogger("outreel_llm.test")
    logger.info("Two\nlines \u2028 and %s", "caf\u00e9")
    try:
        raise RuntimeError("it broke")
    except RuntimeError:
        logger.exception("Failed")
    captured = capsys.readouterr()
    assert captured.out == ""
    first, second = _json_lines(captured.err)
    assert datetime.fromisoformat(first.pop("time")).utcoffset() == timedelta(0)
    assert first == {
        "level": "INFO",
        "logger": "outreel_llm.test",
        "message": "Two\nlines \u2028 and caf\u00e9",
    }
    assert second["level"] == "ERROR"
    assert second["exception"].startswith("Traceback")
    assert second["exception"].endswith("RuntimeError: it broke")


@pytest.mark.usefixtures("restore_root")
def test_format_can_change_and_keeps_one_handler() -> None:
    root = logging.getLogger()
    root.handlers.clear()  # pytest's own
    for log_format in (LogFormat.RICH, LogFormat.JSON, LogFormat.JSON, LogFormat.RICH):
        configure_logging("INFO", log_format)
        assert len(root.handlers) == 1
        assert isinstance(root.handlers[0], RichHandler) is (log_format is LogFormat.RICH)
    with pytest.raises(ValueError, match="xml"):
        configure_logging("INFO", "xml")


@pytest.mark.usefixtures("restore_root")
def test_json_drops_debug_records_of_other_libraries(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG", LogFormat.JSON)
    logging.getLogger("some_sdk").debug("request body: the prompt")
    logging.getLogger("some_sdk").warning("retrying")
    logging.getLogger("outreel_agent.x").debug("ours")
    lines = _json_lines(capsys.readouterr().err)
    assert [line["message"] for line in lines] == ["retrying", "ours"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Lead 1 (hello@shop.example) moved", "Lead 1 ([email]) moved"),
        ("'jane.doe+x@@shop' is bad", "'[email]' is bad"),
        ("https://shop.example/?to=a%40shop.example&x=1", "https://shop.example/?to=[email]&x=1"),
        ("https://shop.example/@brand", "https://shop.example/@brand"),
        (
            "name=[input_value='Jane', input_type=str]",
            "name=[input_value=[omitted], input_type=str]",
        ),
    ],
)
def test_json_redacts_personal_data(text: str, expected: str) -> None:
    assert _message(text) == expected


def test_json_omits_provider_replies() -> None:
    http = _message(str(ModelHTTPError(403, "cheap", {"flagged_input": "the prompt"})))
    assert "403" in http
    assert "the prompt" not in http
    assert "the prompt" not in _message(str(UnexpectedModelBehavior("Bad reply", "the prompt")))


def test_json_hides_keys_the_gateway_loaded(
    monkeypatch: pytest.MonkeyPatch, config_path: Path
) -> None:
    monkeypatch.setattr("outreel_llm.log._secrets", set())
    monkeypatch.setenv("TEST_A_KEY", "key-0123456789")
    LLM.load(config_path)
    hide_secret(SecretStr("short"))
    assert _message("Bearer key-0123456789, short") == "Bearer [secret], short"
    try:
        raise RuntimeError("key-0123456789")
    except RuntimeError:
        record = logging.LogRecord("x", logging.ERROR, "", 0, "Failed", (), sys.exc_info())
    assert "key-0123456789" not in JsonFormatter().format(record)


@pytest.mark.usefixtures("restore_root")
def test_echo_error_follows_the_format(capsys: pytest.CaptureFixture[str]) -> None:
    logger = logging.getLogger("outreel_llm.test")
    configure_logging("CRITICAL", LogFormat.RICH)
    echo_error("Plain [text]", logger)
    assert capsys.readouterr().err == "Plain [text]\n"
    configure_logging("CRITICAL", LogFormat.JSON)
    echo_error("100% broken", logger)
    [line] = _json_lines(capsys.readouterr().err)
    assert (line["level"], line["message"]) == ("ERROR", "100% broken")
