"""ASS subtitle timing and text, from hand-made word timings."""

from __future__ import annotations

from pathlib import Path

import pytest

from outreel_studio.subtitles import HEADER, HIGHLIGHT, POP, RESET, _clean, _ts, write_ass
from outreel_studio.tts import SceneAudio, Word


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0:00:00.00"),
        (1.234, "0:00:01.23"),
        (1.236, "0:00:01.24"),
        (59.999, "0:01:00.00"),
        (61.5, "0:01:01.50"),
        (3723.45, "1:02:03.45"),
        (-2, "0:00:00.00"),
    ],
)
def test_ts(seconds: float, expected: str) -> None:
    assert _ts(seconds) == expected


def test_clean() -> None:
    assert _clean(r"{\b1}it's\ ok") == "B1IT'S OK"


def _events(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith(HEADER)
    return text[len(HEADER) :].splitlines()


def test_write_ass(tmp_path: Path) -> None:
    words = [
        Word("one", 0.0, 0.3),
        Word("two", 0.3, 0.6),
        Word("three", 0.6, 0.9),
        Word("four", 2.0, 2.4),
        Word("five", 2.4, 2.8),
    ]
    scenes = [SceneAudio(start=0.0, duration=1.5), SceneAudio(start=1.5, duration=1.6)]
    out = tmp_path / "subs.ass"
    write_ass(words, scenes, ["Hook {x}", "  "], out)
    events = _events(out)

    # One headline only: the blank one is skipped.
    heads = [e for e in events if ",Head," in e]
    assert heads == [f"Dialogue: 1,0:00:00.00,0:00:01.50,Head,,0,0,0,,{POP}HOOK X"]

    subs = [e for e in events if ",Sub," in e]
    assert len(subs) == 5
    # Group 1: three words; each line highlights the current word, the first one pops in.
    assert subs[0] == (
        f"Dialogue: 0,0:00:00.00,0:00:00.30,Sub,,0,0,0,,{POP}{HIGHLIGHT}ONE{RESET} TWO THREE"
    )
    assert (
        subs[1] == f"Dialogue: 0,0:00:00.30,0:00:00.60,Sub,,0,0,0,,ONE {HIGHLIGHT}TWO{RESET} THREE"
    )
    # Group end = min(next group's start 2.0, last end 0.9 + 0.6) = 1.5.
    assert (
        subs[2] == f"Dialogue: 0,0:00:00.60,0:00:01.50,Sub,,0,0,0,,ONE TWO {HIGHLIGHT}THREE{RESET}"
    )
    # Last group (two words) ends 0.4 s after its last word.
    assert (
        subs[3] == f"Dialogue: 0,0:00:02.00,0:00:02.40,Sub,,0,0,0,,{POP}{HIGHLIGHT}FOUR{RESET} FIVE"
    )
    assert subs[4] == f"Dialogue: 0,0:00:02.40,0:00:03.20,Sub,,0,0,0,,FOUR {HIGHLIGHT}FIVE{RESET}"


def test_group_ends_at_next_start_when_close(tmp_path: Path) -> None:
    words = [Word("a", 0.0, 0.2), Word("b", 0.2, 0.4), Word("c", 0.4, 0.6), Word("d", 0.8, 1.0)]
    out = tmp_path / "subs.ass"
    write_ass(words, [SceneAudio(0.0, 1.2)], [""], out)
    subs = [e for e in _events(out) if ",Sub," in e]
    assert subs[2].startswith("Dialogue: 0,0:00:00.40,0:00:00.80,")
    assert not [e for e in _events(out) if ",Head," in e]


def test_headlines_must_match_scenes(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="zip"):
        write_ass([], [SceneAudio(0.0, 1.0)], [], tmp_path / "subs.ass")
