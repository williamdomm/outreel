"""Word-by-word TikTok-style subtitles and scene headlines, written as an ASS file.

The word being spoken is highlighted. The same word timings also give a plain SubRip
(``.srt``) file, written next to the video for platforms and players that take a
separate caption track.
"""

from __future__ import annotations

import bisect
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from .layout import DEFAULT_LAYOUT, Layout
from .settings import DEFAULT_FONT
from .tts import SceneAudio, Word
from .typeface import Typeface

logger = logging.getLogger(__name__)

FONT = DEFAULT_FONT
WORDS_PER_LINE = 3

_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font},{sub.size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,{sub.outline},{sub.shadow},2,{margin_h},{margin_h},{sub.margin_v},1
Style: Head,{font},{head.size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,{head.outline},{head.shadow},8,{margin_h},{margin_h},{head.margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def header(font: str = FONT, layout: Layout = DEFAULT_LAYOUT) -> str:
    """Returns the ASS header (script info and styles) with a given font family and layout.

    Args:
        font: Font family of the subtitles and headlines.
        layout: Canvas size (``PlayResX`` / ``PlayResY``), font sizes and margins; 9:16 by
            default.

    Returns:
        The header, ending with the ``[Events]`` format line.
    """
    return _HEADER.format(
        font=font.replace(",", ""),
        width=layout.width,
        height=layout.height,
        margin_h=layout.margin_h,
        sub=layout.subtitle,
        head=layout.headline,
    )


HEADER = header()
"""The header with the default font and the 9:16 layout."""

HIGHLIGHT = r"{\c&H00F2FF&\fscx110\fscy110}"  # yellow (ASS colours are BGR), slightly larger
RESET = r"{\c&HFFFFFF&\fscx100\fscy100}"
POP = r"{\fscx80\fscy80\t(0,90,\fscx100\fscy100)}"


def _ts(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def _clean(text: str, *, breaks: bool = False) -> str:
    r"""Makes text safe for an ASS event and upper-cases it.

    Braces and backslashes are removed so the text cannot start an override
    tag. Line breaks (``\r\n``, ``\r``, ``\n``) would end the event line and
    drop the rest of the text, so they are replaced.

    Args:
        text: Raw headline or word text.
        breaks: If true (headlines), each line break becomes an ASS hard break
            ``\N``, with spaces around it and empty lines removed; if false
            (spoken words), each line break becomes a single space.

    Returns:
        The cleaned, upper-case text.
    """
    text = text.replace("{", "").replace("}", "").replace("\\", "").upper()
    if breaks:
        lines = [line.strip() for line in _LINE_BREAK.split(text)]
        return r"\N".join(line for line in lines if line)
    return _LINE_BREAK.sub(" ", text)


def _headline(text: str, typeface: Typeface, layout: Layout) -> str:
    """A headline as ASS text that fits between the side margins, or ``""``."""
    lines = _clean(text, breaks=True).split(r"\N")
    style = layout.headline
    room = layout.width - 2 * (layout.margin_h + style.outline + style.shadow)
    lines, size = typeface.fit(lines, style.size, room)
    joined = r"\N".join(lines)
    return joined if size == style.size else rf"{{\fs{size}}}{joined}"


def _group_size(words: list[str], typeface: Typeface, layout: Layout) -> str:
    """The tag that makes a group of spoken words fit the width, or ``""``."""
    style = layout.subtitle
    room = layout.width - 2 * (layout.margin_h + style.outline + style.shadow)
    # The spoken word is drawn 10% larger; the longest one decides.
    text = " ".join(words)
    grown = max(typeface.width(word, style.size) for word in words) * 0.1
    natural = typeface.width(text, style.size) + grown
    return rf"{{\fs{int(style.size * room / natural)}}}" if natural > room else ""


def event(start: float, end: float, text: str) -> str:
    """An ASS event line for a text above the subtitles and headlines.

    Args:
        start: Seconds from the start.
        end: Seconds from the start.
        text: The text with its override tags, used as it is.
    """
    return f"Dialogue: 2,{_ts(start)},{_ts(end)},Sub,,0,0,0,,{text}\n"


def write_ass(
    words: list[Word],
    scenes: list[SceneAudio],
    headlines: list[str],
    out: Path,
    typeface: Typeface = Typeface(FONT),  # noqa: B008 - frozen
    layout: Layout = DEFAULT_LAYOUT,
    extra: str = "",
) -> None:
    """Writes an ASS subtitle file with highlighted words and scene headlines.

    Args:
        words: Spoken words with timings, in order.
        scenes: Scene timings, one per headline.
        headlines: Headline per scene; blank ones are skipped.
        out: Destination ``.ass`` file.
        typeface: Font of the subtitles and headlines.
        layout: Canvas size, font sizes and margins; 9:16 by default.
        extra: More event lines, such as the AI label's.
    """
    lines = [header(typeface.name, layout), extra]

    for scene, headline in zip(scenes, headlines, strict=True):
        if headline.strip():
            lines.append(
                f"Dialogue: 1,{_ts(scene.start)},{_ts(scene.start + scene.duration)},Head,,0,0,0,,"
                f"{POP}{_headline(headline, typeface, layout)}\n"
            )

    groups = [words[i : i + WORDS_PER_LINE] for i in range(0, len(words), WORDS_PER_LINE)]
    for g_idx, group in enumerate(groups):
        next_start = groups[g_idx + 1][0].start if g_idx + 1 < len(groups) else group[-1].end + 0.4
        group_end = min(next_start, group[-1].end + 0.6)
        size = _group_size([_clean(w.text) for w in group], typeface, layout)
        for w_idx, word in enumerate(group):
            start = word.start
            end = group[w_idx + 1].start if w_idx + 1 < len(group) else group_end
            parts = [
                f"{HIGHLIGHT}{_clean(w.text)}{RESET}" if j == w_idx else _clean(w.text)
                for j, w in enumerate(group)
            ]
            prefix = size + (POP if w_idx == 0 else "")
            lines.append(
                f"Dialogue: 0,{_ts(start)},{_ts(end)},Sub,,0,0,0,,{prefix}{' '.join(parts)}\n"
            )

    out.write_text("".join(lines), encoding="utf-8")
    logger.debug("Subtitles: %d lines -> %s", len(lines) - 2, out)


def write_cover_ass(
    headline: str,
    out: Path,
    typeface: Typeface = Typeface(FONT),  # noqa: B008 - frozen
    layout: Layout = DEFAULT_LAYOUT,
    extra: str = "",
) -> None:
    """Writes an ASS file with one still headline, for the cover image.

    The headline has the video's style and place but no pop-in, so it is at full size
    in the first frame.

    Args:
        headline: The first scene's headline; when blank, the file has no event for it.
        out: Destination ``.ass`` file.
        typeface: Font of the headline.
        layout: Canvas size, font sizes and margins; 9:16 by default.
        extra: More event lines, such as the AI label's.
    """
    text = _headline(headline, typeface, layout)
    line = (
        f"Dialogue: 0,{_ts(0)},{_ts(COVER_SECONDS)},Head,,0,0,0,,{text}\n" if text.strip() else ""
    )
    out.write_text(header(typeface.name, layout) + line + extra, encoding="utf-8")


COVER_SECONDS = 10
"""Length of the events in a cover's ASS file, of which only the first frame is used."""

SRT_MAX_WORDS = 7
"""Most words in one ``.srt`` cue."""
SRT_MAX_SECONDS = 2.5
"""Longest ``.srt`` cue, from its first word's start to its last word's end."""


@dataclass(frozen=True)
class Cue:
    """One SubRip cue.

    Attributes:
        start: Seconds from the start of the video.
        end: Seconds from the start of the video; never before ``start``.
        text: The words, separated by single spaces.
    """

    start: float
    end: float
    text: str


def srt_timestamp(seconds: float) -> str:
    """Formats seconds as a SubRip timestamp ``HH:MM:SS,mmm``.

    Args:
        seconds: Seconds from the start of the video; negative values count as 0.

    Returns:
        The timestamp, rounded to the nearest millisecond; hours are not limited to 99.
    """
    ms = max(0, round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _scene_of(word: Word, starts: list[float]) -> int:
    """Index of the scene a word is spoken in (the last scene starting at or before it)."""
    return max(0, bisect.bisect_right(starts, word.start) - 1)


def srt_cues(
    words: list[Word],
    scenes: list[SceneAudio],
    max_words: int = SRT_MAX_WORDS,
    max_seconds: float = SRT_MAX_SECONDS,
) -> list[Cue]:
    """Groups spoken words into SubRip cues.

    A cue holds at most ``max_words`` words and lasts at most ``max_seconds`` (a single
    word longer than that is a cue of its own). A cue never spans two scenes. Line
    breaks inside a word become spaces and blank words are skipped.

    Args:
        words: Spoken words with timings, in order.
        scenes: Scene timings, in order; a word belongs to the last scene starting at or
            before it.
        max_words: Most words per cue.
        max_seconds: Longest cue in seconds.

    Returns:
        The cues, in order.
    """
    starts = [scene.start for scene in scenes]
    cues: list[Cue] = []
    group: list[Word] = []
    group_scene = -1

    def flush() -> None:
        if group:
            text = " ".join(w.text for w in group)
            cues.append(Cue(group[0].start, max(group[-1].end, group[0].start), text))
            group.clear()

    for word in words:
        text = " ".join(_LINE_BREAK.sub(" ", word.text).split())
        if not text:
            continue
        scene = _scene_of(word, starts)
        if group and (
            scene != group_scene
            or len(group) >= max_words
            or word.end - group[0].start > max_seconds
        ):
            flush()
        group.append(Word(text, word.start, word.end))
        group_scene = scene
    flush()
    return cues


def write_srt(words: list[Word], scenes: list[SceneAudio], out: Path) -> None:
    """Writes a SubRip (``.srt``) file of the spoken words, numbered from 1, in UTF-8.

    Cues follow :func:`srt_cues`: at most :data:`SRT_MAX_WORDS` words or
    :data:`SRT_MAX_SECONDS` seconds each, never across a scene boundary.

    Args:
        words: Spoken words with timings, in order (the same as for :func:`write_ass`).
        scenes: Scene timings, in order.
        out: Destination ``.srt`` file.
    """
    blocks = [
        f"{n}\n{srt_timestamp(cue.start)} --> {srt_timestamp(cue.end)}\n{cue.text}\n"
        for n, cue in enumerate(srt_cues(words, scenes), start=1)
    ]
    out.write_text("\n".join(blocks), encoding="utf-8")
    logger.debug("SRT: %d cues -> %s", len(blocks), out)
