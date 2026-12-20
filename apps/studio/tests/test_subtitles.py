"""ASS subtitle timing and text, from hand-made word timings."""

from __future__ import annotations

from pathlib import Path

import pytest

from outreel_studio.layout import Aspect, layout_for
from outreel_studio.subtitles import (
    HEADER,
    HIGHLIGHT,
    POP,
    RESET,
    _clean,
    _ts,
    header,
    write_ass,
)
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


def test_clean_line_breaks() -> None:
    # Spoken words: any line break becomes one space.
    assert _clean("glow\nup") == "GLOW UP"
    assert _clean("a\r\nb\rc") == "A B C"
    # Headlines: line breaks become ASS hard breaks; spaces around them and empty lines go.
    assert _clean("Glow up\nfast", breaks=True) == r"GLOW UP\NFAST"
    assert _clean("one \r\n\r\n two\rthree\n", breaks=True) == r"ONE\NTWO\NTHREE"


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


def _style(text: str, name: str) -> list[str]:
    (line,) = [ln for ln in text.splitlines() if ln.startswith(f"Style: {name},")]
    return line.split(",")


def test_default_header_is_portrait() -> None:
    assert "PlayResX: 1080\nPlayResY: 1920\n" in HEADER
    assert header(layout=layout_for(Aspect.PORTRAIT)) == HEADER
    sub = _style(HEADER, "Sub")
    assert (sub[2], sub[16], sub[17], sub[19], sub[20], sub[21]) == (
        "86",
        "7",
        "3",
        "60",
        "60",
        "560",
    )
    head = _style(HEADER, "Head")
    assert (head[2], head[16], head[17], head[21]) == ("96", "8", "4", "120")


@pytest.mark.parametrize("aspect", list(Aspect))
def test_header_follows_layout(aspect: Aspect) -> None:
    layout = layout_for(aspect)
    text = header(layout=layout)
    assert f"PlayResX: {layout.width}\nPlayResY: {layout.height}\n" in text
    for name, style, alignment in (("Sub", layout.subtitle, "2"), ("Head", layout.headline, "8")):
        fields = _style(text, name)
        assert len(fields) == 23
        assert fields[2] == str(style.size)
        assert (fields[16], fields[17]) == (str(style.outline), str(style.shadow))
        assert fields[18] == alignment  # 2 = bottom centre, 8 = top centre
        assert (fields[19], fields[20]) == (str(layout.margin_h), str(layout.margin_h))
        assert fields[21] == str(style.margin_v)


def test_write_ass_uses_layout(tmp_path: Path) -> None:
    layout = layout_for(Aspect.LANDSCAPE)
    out = tmp_path / "subs.ass"
    write_ass([Word("hi", 0.0, 0.5)], [SceneAudio(0.0, 1.0)], ["Wow"], out, layout=layout)
    text = out.read_text(encoding="utf-8")
    assert text.startswith(header(layout=layout))
    assert "PlayResX: 1920\nPlayResY: 1080\n" in text


def test_line_breaks_keep_one_event_per_line(tmp_path: Path) -> None:
    words = [Word("glow\nup", 0.0, 0.4), Word("fast", 0.4, 0.8)]
    scenes = [SceneAudio(start=0.0, duration=1.0)]
    plain, broken = tmp_path / "plain.ass", tmp_path / "broken.ass"
    write_ass([Word("glow up", 0.0, 0.4), Word("fast", 0.4, 0.8)], scenes, ["Glow up fast"], plain)
    write_ass(words, scenes, ["Glow up\nfast"], broken)

    events = _events(broken)
    assert all(e.startswith("Dialogue: ") for e in events)
    assert len(events) == len(_events(plain))
    heads = [e for e in events if ",Head," in e]
    assert heads == [f"Dialogue: 1,0:00:00.00,0:00:01.00,Head,,0,0,0,,{POP}GLOW UP\\NFAST"]
    subs = [e for e in events if ",Sub," in e]
    assert subs[0].endswith(f"{POP}{HIGHLIGHT}GLOW UP{RESET} FAST")
