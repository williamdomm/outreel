from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import pytest

from outreel_llm import LedgerError, LLMError, UsageRecord
from outreel_llm.ledger import Totals, append, group, on_day, read, since, spent, today


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "usage.jsonl"
    first = UsageRecord(
        task="t",
        model="cheap",
        model_id="alpha/cheap-1",
        provider="alpha",
        input_tokens=10,
        output_tokens=5,
        cache_read_tokens=2,
        cost_usd=0.001,
        seconds=1.5,
    )
    append(path, first)
    append(path, first.model_copy(update={"task": "u"}))
    rows = read(path)
    assert rows == [first, first.model_copy(update={"task": "u"})]
    assert set(json.loads(path.read_text().splitlines()[0])) == {
        "task",
        "model",
        "model_id",
        "provider",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cost_usd",
        "seconds",
        "at",
    }
    assert rows[0].at.endswith("+00:00")


def test_missing_file_reads_empty(tmp_path: Path) -> None:
    assert read(tmp_path / "none.jsonl") == []


def test_reads_old_rows(tmp_path: Path) -> None:
    path = tmp_path / "old.jsonl"
    old = {
        "task": "video_script",
        "model": "deepseek-flash",
        "model_id": "deepseek/x",
        "provider": "openrouter",
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_read_tokens": 0,
        "cost_usd": 0.0002,
        "seconds": 2.0,
        "at": "2026-12-01T10:00:00+00:00",
        "text_chars": 123,  # a field this version does not know
    }
    minimal = {"task": "lead_score", "model": "m"}
    path.write_text(json.dumps(old) + "\n\n" + json.dumps(minimal) + "\n", encoding="utf-8")
    rows = read(path)
    assert [r.task for r in rows] == ["video_script", "lead_score"]
    assert rows[0].at == "2026-12-01T10:00:00+00:00"
    assert rows[1].input_tokens == 0
    assert rows[1].cost_usd == 0.0
    assert [r.reference for r in rows] == [None, None]
    append(path, UsageRecord(task="lead_score", model="m", reference="lead:3"))
    append(path, UsageRecord(task="ping", model="m"))
    assert [r.reference for r in read(path)] == [None, None, "lead:3", None]
    assert path.read_text(encoding="utf-8").count('"reference"') == 1


def test_day_is_utc_date() -> None:
    assert UsageRecord(task="t", model="m", at="2026-12-18T23:30:00-02:00").day == date(
        2026, 12, 19
    )
    assert UsageRecord(task="t", model="m", at="2026-12-18T10:00:00").day == date(2026, 12, 18)
    assert UsageRecord(task="t", model="m", at="yesterday").day is None


def test_today_and_on_day_and_spent() -> None:
    now = UsageRecord(task="a", model="m", cost_usd=0.5)
    other = UsageRecord(task="b", model="m", cost_usd=0.25)
    old = UsageRecord(task="a", model="m", cost_usd=9.0, at="2000-01-01T00:00:00+00:00")
    assert now.day == today()
    todays = on_day([now, old, other], today())
    assert todays == [now, other]
    assert spent(todays) == 0.75
    assert spent(todays, task="a") == 0.5
    assert spent([], task="a") == 0


def test_since_and_group() -> None:
    rows = [
        UsageRecord(task="a", model="m", cost_usd=1.0, at="2026-11-30T12:00:00+00:00"),
        UsageRecord(task="a", model="m", cost_usd=0.5, input_tokens=3, at="2026-12-01T00:00:00Z"),
        UsageRecord(task="b", model="m", cost_usd=0.75, output_tokens=2, at="2026-12-02T00:00"),
        UsageRecord(task="c", model="m", cost_usd=5.0, at="not a time"),
    ]
    kept = since(rows, date(2026, 12, 1))
    assert kept == rows[1:3]
    groups = group(kept, "task")
    assert [(g.key, g.calls, g.cost_usd) for g in groups] == [("b", 1, 0.75), ("a", 1, 0.5)]
    assert groups[1].input_tokens == 3
    assert groups[0].output_tokens == 2
    assert group([], "task") == []


def test_totals_serialize_rounded_cost() -> None:
    totals = Totals()
    for _ in range(3):
        totals.add(UsageRecord(task="t", model="m", cost_usd=0.1))
    assert totals.model_dump()["cost_usd"] == 0.3


def test_blank_lines_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "usage.jsonl"
    row = UsageRecord(task="t", model="m", cost_usd=0.25)
    path.write_text(f"\n{row.model_dump_json()}\n   \n\n{row.model_dump_json()}\n\n")
    assert read(path) == [row, row]


def test_truncated_last_line_is_skipped_with_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "usage.jsonl"
    row = UsageRecord(task="t", model="m", cost_usd=0.25)
    append(path, row)
    path.write_text(path.read_text() + row.model_dump_json()[:20])  # a crash mid-append
    with caplog.at_level(logging.WARNING, logger="outreel_llm.ledger"):
        assert read(path) == [row]
    assert len(caplog.records) == 1
    assert str(path) in caplog.text
    assert "line 2" in caplog.text


def test_append_after_truncated_line_drops_the_fragment(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "usage.jsonl"
    first = UsageRecord(task="t", model="m", cost_usd=0.25)
    append(path, first)
    path.write_bytes(path.read_bytes() + first.model_dump_json().encode()[:20])  # a crash
    assert read(path) == [first]
    second = UsageRecord(task="u", model="m")
    with caplog.at_level(logging.WARNING, logger="outreel_llm.ledger"):
        append(path, second)
    assert "incomplete record" in caplog.text
    assert str(path) in caplog.text
    lines = [record.model_dump_json(exclude_none=True) for record in (first, second)]
    assert path.read_text().splitlines() == lines
    assert path.read_text().endswith("\n")
    third = UsageRecord(task="v", model="m")
    append(path, third)
    assert read(path) == [first, second, third]


def test_append_after_lone_truncated_line(tmp_path: Path) -> None:
    path = tmp_path / "usage.jsonl"
    path.write_text('{"task": "t", "mod')
    row = UsageRecord(task="u", model="m")
    append(path, row)
    assert read(path) == [row]


def test_append_keeps_a_valid_unterminated_last_record(tmp_path: Path) -> None:
    path = tmp_path / "usage.jsonl"
    first = UsageRecord(task="t", model="m")
    path.write_text(first.model_dump_json())  # written by hand without a newline
    second = UsageRecord(task="u", model="m")
    append(path, second)
    assert read(path) == [first, second]


def test_append_finds_the_tail_across_read_chunks(tmp_path: Path) -> None:
    path = tmp_path / "usage.jsonl"
    first = UsageRecord(task="t", model="m")
    append(path, first)
    path.write_bytes(path.read_bytes() + b"x" * 10_000)  # a long cut-short line
    second = UsageRecord(task="u", model="m")
    append(path, second)
    assert read(path) == [first, second]


def test_non_utf8_middle_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "usage.jsonl"
    row = UsageRecord(task="t", model="m").model_dump_json().encode()
    path.write_bytes(row + b"\n\xff\xfe\n" + row + b"\n")
    with pytest.raises(LedgerError, match="line 2 is not a valid record: not UTF-8 text"):
        read(path)


def test_last_line_cut_inside_a_character_is_skipped(tmp_path: Path) -> None:
    path = tmp_path / "usage.jsonl"
    row = UsageRecord(task="t", model="m")
    append(path, row)
    path.write_bytes(path.read_bytes() + '{"task": "caf\u00e9'.encode()[:-1])
    assert read(path) == [row]
    append(path, row)
    assert read(path) == [row, row]


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        ("not json", "Invalid JSON"),
        ('{"model": "m"}', "task: Field required"),
        ("[1, 2]", "Input should be an object"),
    ],
)
def test_damaged_middle_line_raises(tmp_path: Path, bad: str, reason: str) -> None:
    path = tmp_path / "usage.jsonl"
    row = UsageRecord(task="t", model="m").model_dump_json()
    path.write_text(f"{row}\n\n{bad}\n{row}\n")
    with pytest.raises(LedgerError) as exc:
        read(path)
    assert isinstance(exc.value, LLMError)
    message = str(exc.value)
    assert message.startswith(f"Ledger {path} line 3 is not a valid record: ")
    assert reason in message
    assert "\n" not in message


def test_damaged_terminated_last_line_raises(tmp_path: Path) -> None:
    path = tmp_path / "usage.jsonl"
    path.write_text('{"task": "t", "model": "m"}\n{"task": \n')
    with pytest.raises(LedgerError, match="line 2"):
        read(path)
