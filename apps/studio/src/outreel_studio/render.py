"""Assemble the final video: product clips + voiceover + subtitles (+ optional music)."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from . import ffmpeg, subtitles, tts, visuals
from .models import Script

logger = logging.getLogger(__name__)

# libass looks up the subtitle font (Arial Black) in this folder, which exists on macOS only.
# Font folders for Linux and Windows are a roadmap item; on those systems, point this at a
# folder that holds Arial Black (or change FONT in subtitles.py).
FONTS_DIR = "/System/Library/Fonts/Supplemental"


def render(
    script: Script,
    images: list[Path],
    out: Path,
    music: Path | None = None,
    keep_work: bool = False,
) -> Path:
    """Renders a script into a vertical 9:16 MP4.

    Args:
        script: The reviewed script.
        images: Product photos; scenes refer to them by index.
        out: Destination video file.
        music: Optional background music, mixed under the voice and faded out.
        keep_work: Keep the intermediate files in ``<out>_work/``.

    Returns:
        The path of the rendered video.

    Raises:
        ValueError: The script does not fit the images.
        RuntimeError: ffmpeg failed.
    """
    script.check_images(len(images))
    work = out.with_suffix("").with_name(out.stem + "_work")
    work.mkdir(parents=True, exist_ok=True)

    logger.info("1/4 Voiceover…")
    _voice_track, scene_audio, words = tts.synthesize(
        [s.text for s in script.scenes], script.voice, script.rate, work
    )

    logger.info("2/4 Product clips…")
    frames: dict[int, Path] = {}
    for idx in sorted({s.image for s in script.scenes}):
        frames[idx] = work / f"frame_{idx:02d}.jpg"
        visuals.compose_frame(images[idx], frames[idx])

    clip_list = work / "clips.txt"
    with clip_list.open("w") as f:
        for i, (scene, audio) in enumerate(zip(script.scenes, scene_audio, strict=True)):
            clip = work / f"clip_{i:02d}.mp4"
            visuals.make_clip(frames[scene.image], audio.duration, clip, zoom_in=i % 2 == 0)
            f.write(f"file '{clip.name}'\n")

    logger.info("3/4 Subtitles…")
    subtitles.write_ass(words, scene_audio, [s.headline for s in script.scenes], work / "subs.ass")

    logger.info("4/4 Final render…")
    total = sum(a.duration for a in scene_audio)
    args = ["-f", "concat", "-safe", "0", "-i", "clips.txt", "-i", "voice.wav"]
    if music:
        fade_at = max(0.0, total - 1.5)
        args += ["-stream_loop", "-1", "-i", str(music.resolve())]
        args += [
            "-filter_complex",
            f"[2:a]volume=0.12,afade=t=out:st={fade_at:.2f}:d=1.5[m];"
            "[1:a][m]amix=inputs=2:duration=first:normalize=0[a]",
            "-map",
            "0:v",
            "-map",
            "[a]",
        ]
    else:
        args += ["-map", "0:v", "-map", "1:a"]
    args += [
        "-vf",
        f"ass=subs.ass:fontsdir={FONTS_DIR},format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-color_range",
        "tv",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-t",
        f"{total:.2f}",
        "-movflags",
        "+faststart",
        str(out.resolve()),
    ]
    ffmpeg.run(args, cwd=work)

    if not keep_work:
        shutil.rmtree(work)
    return out
