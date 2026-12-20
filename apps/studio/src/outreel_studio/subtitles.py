"""Word-by-word TikTok-style subtitles and scene headlines, written as an ASS file.

The word being spoken is highlighted.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .layout import DEFAULT_LAYOUT, Layout
from .settings import DEFAULT_FONT
from .tts import SceneAudio, Word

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


def write_ass(
    words: list[Word],
    scenes: list[SceneAudio],
    headlines: list[str],
    out: Path,
    font: str = FONT,
    layout: Layout = DEFAULT_LAYOUT,
) -> None:
    """Writes an ASS subtitle file with highlighted words and scene headlines.

    Args:
        words: Spoken words with timings, in order.
        scenes: Scene timings, one per headline.
        headlines: Headline per scene; blank ones are skipped.
        out: Destination ``.ass`` file.
        font: Font family of the subtitles and headlines.
        layout: Canvas size, font sizes and margins; 9:16 by default.
    """
    lines = [header(font, layout)]

    for scene, headline in zip(scenes, headlines, strict=True):
        if headline.strip():
            lines.append(
                f"Dialogue: 1,{_ts(scene.start)},{_ts(scene.start + scene.duration)},Head,,0,0,0,,"
                f"{POP}{_clean(headline, breaks=True)}\n"
            )

    groups = [words[i : i + WORDS_PER_LINE] for i in range(0, len(words), WORDS_PER_LINE)]
    for g_idx, group in enumerate(groups):
        next_start = groups[g_idx + 1][0].start if g_idx + 1 < len(groups) else group[-1].end + 0.4
        group_end = min(next_start, group[-1].end + 0.6)
        for w_idx, word in enumerate(group):
            start = word.start
            end = group[w_idx + 1].start if w_idx + 1 < len(group) else group_end
            parts = [
                f"{HIGHLIGHT}{_clean(w.text)}{RESET}" if j == w_idx else _clean(w.text)
                for j, w in enumerate(group)
            ]
            prefix = POP if w_idx == 0 else ""
            lines.append(
                f"Dialogue: 0,{_ts(start)},{_ts(end)},Sub,,0,0,0,,{prefix}{' '.join(parts)}\n"
            )

    out.write_text("".join(lines), encoding="utf-8")
    logger.debug("Subtitles: %d lines -> %s", len(lines) - 1, out)
