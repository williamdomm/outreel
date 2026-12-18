from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from outreel_llm import UsageRecord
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
