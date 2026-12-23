"""Mix the voice with the music and bring every video to one loudness.

The mix is measured with ffmpeg's EBU R128 ``loudnorm`` filter and then gets one constant
gain and a peak limiter. ``loudnorm`` could also apply the correction, but a voiceover's
peaks usually leave it no room for a constant gain, and it then changes the volume over
time, which pumps the music in the pauses. A constant gain keeps the balance of voice and
music, the fade-out and the timing.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path

from . import ffmpeg

logger = logging.getLogger(__name__)

TARGET_LUFS = -14.0
"""Integrated loudness of every video. A working default, not a verified platform rule."""

TRUE_PEAK_DB = -1.5
"""Highest peak before AAC encoding, which may add a few tenths of a decibel."""

TOLERANCE = 0.2
"""Distance from the target, in LU, that needs no further correction."""

ROUNDS = 3
"""Most corrections of the gain for the loudness the limiter takes away."""

MUSIC_VOLUME = 0.12
"""Music volume under the voice."""

FADE_SECONDS = 1.5
"""Length of the music's fade-out at the end."""

SAMPLE_RATE = 48_000
_FORMAT = f"aformat=sample_fmts=fltp:sample_rates={SAMPLE_RATE}:channel_layouts=stereo"


def mix(voice: Path, music: Path | None, seconds: float, out: Path) -> None:
    """Writes the voice, with the music under it, as a stereo WAV file.

    Args:
        voice: The full voice track; the mix is as long as it.
        music: Optional background music; a short track repeats.
        seconds: Length of the video, for the fade-out.
        out: Destination WAV file (32-bit float, so nothing clips here).

    Raises:
        RuntimeError: ffmpeg failed.
    """
    args = ["-i", str(voice.resolve())]
    if music is not None:
        fade_at = max(0.0, seconds - FADE_SECONDS)
        args += ["-stream_loop", "-1", "-i", str(music.resolve()), "-filter_complex"]
        args += [
            f"[0:a]{_FORMAT}[v];[1:a]{_FORMAT},volume={MUSIC_VOLUME},"
            f"afade=t=out:st={fade_at:.2f}:d={FADE_SECONDS}[m];"
            "[v][m]amix=inputs=2:duration=first:normalize=0[a]",
            "-map",
            "[a]",
        ]
    else:
        args += ["-af", _FORMAT]
    ffmpeg.run([*args, "-c:a", "pcm_f32le", str(out.resolve())])


def measure(path: Path, filters: str = "anull") -> tuple[float, float]:
    """Measures the sound of a file with ``loudnorm``'s analysis (EBU R128).

    Args:
        path: An audio or video file.
        filters: Audio filters to apply before measuring; the file is not changed.

    Returns:
        Integrated loudness in LUFS and true peak in dBTP; ``-inf`` for silence, or for
        the loudness of sound shorter than 0.4 s.

    Raises:
        RuntimeError: ffmpeg failed or printed no measurement.
    """
    chain = f"{filters},loudnorm=print_format=json"
    args = ["-i", str(path.resolve()), "-map", "0:a:0", "-af", chain]
    text = ffmpeg.report([*args, "-f", "null", "-"])
    try:
        values, _end = json.JSONDecoder().raw_decode(text[text.rindex("{") :])
        return float(values["input_i"]), float(values["input_tp"])
    except (ValueError, KeyError) as e:
        raise RuntimeError(f"ffmpeg printed no loudness for {path}") from e


def _chain(gain: float) -> str:
    """A constant gain in decibels, then the limiter."""
    return (
        f"volume={gain:.2f}dB,aresample={SAMPLE_RATE * 4},"
        f"alimiter=limit={TRUE_PEAK_DB}dB:attack=5:release=50:level=false:latency=true,"
        f"aresample={SAMPLE_RATE}"
    )


def leveling_filter(path: Path) -> str:
    """The audio filter that brings a file to :data:`TARGET_LUFS`.

    The limiter takes some loudness away where it lowers peaks, so the result is measured
    and the gain raised by what is missing, up to `ROUNDS` times.

    Args:
        path: The mix, as written by :func:`mix`.

    Returns:
        A constant gain, then a limiter at :data:`TRUE_PEAK_DB` that works at four times
        the sample rate, so that it also catches peaks between samples. ``"anull"`` (no
        change) for a silent or very short mix, which has no loudness.

    Raises:
        RuntimeError: The file cannot be measured.
    """
    before, peak = measure(path)
    if not math.isfinite(before):
        logger.debug("The sound of %s has no measurable loudness; it is left as it is", path)
        return "anull"
    gain = TARGET_LUFS - before
    after = before
    for _ in range(ROUNDS):
        after, _peak = measure(path, _chain(gain))
        if abs(TARGET_LUFS - after) <= TOLERANCE:
            break
        gain += TARGET_LUFS - after
    logger.debug(
        "Loudness %.1f LUFS, peak %.1f dBTP: gain %+.1f dB (%.1f LUFS when last measured)",
        before,
        peak,
        gain,
        after,
    )
    return _chain(gain)
