"""Assemble the final video: scene clips + voiceover + subtitles (+ optional music)."""

from __future__ import annotations

import logging
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import disclosure, ffmpeg, loudness, subtitles, tts, visuals
from .footage import check_media, is_clip, tone_map
from .layout import Aspect, Layout, layout_for
from .logo import Logo, PlacedLogo, place_logo
from .models import Script, check_ai_label
from .music import fingerprint as music_fingerprint
from .settings import StudioSettings
from .typeface import choose_typeface
from .voicecache import VoiceCache

logger = logging.getLogger(__name__)


def srt_path(out: Path) -> Path:
    """The SubRip subtitle file written next to a video: ``<out stem>.srt``.

    Args:
        out: The video file.

    Returns:
        ``out`` with its last suffix replaced by ``.srt`` (``video.v1.mp4`` gives
        ``video.v1.srt``; ``promo`` gives ``promo.srt``).
    """
    return out.with_suffix(".srt")


def cover_path(out: Path) -> Path:
    """The cover image written next to a video: ``<out stem>.cover.jpg``.

    Args:
        out: The video file.

    Returns:
        ``out`` with its last suffix replaced by ``.cover.jpg`` (``video.v1.mp4`` gives
        ``video.v1.cover.jpg``).
    """
    return out.with_suffix(".cover.jpg")


def write_post(script: Script, out: Path, label: str) -> Path:
    """Writes the caption, the AI label if any and the hashtags next to the video.

    Args:
        script: The rendered script.
        out: The video file; the post text goes to the same name with ``.txt``.
        label: The AI disclosure, or ``""``.

    Returns:
        The written text file.
    """
    tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in script.hashtags)
    post = out.with_suffix(".txt")
    parts = [script.caption, label, tags] if label else [script.caption, tags]
    post.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    return post


def _part_path(out: Path) -> Path:
    """Where ffmpeg writes the video before it replaces ``out``."""
    return out.with_name(f"{out.stem}.part{out.suffix}")


def _work_path(out: Path) -> Path:
    """The folder for a render's intermediate files, removed when it ends."""
    return out.with_suffix("").with_name(out.stem + "_work")


def same_file(a: Path, b: Path) -> bool:
    """Whether two paths name one existing file, also through links or other letter case."""
    try:
        return a.samefile(b)
    except OSError:
        return False


def check_output(out: Path, sources: Iterable[Path]) -> None:
    """Refuses an output name whose render would replace or delete one of its source files.

    Args:
        out: Destination video.
        sources: The photos, clips and other files the video is made from.

    Raises:
        ValueError: A source is the video itself, its cover or its ``.part`` file, or is in
            its ``_work`` folder.
    """
    written = (out, cover_path(out), _part_path(out))
    work = _work_path(out)
    for source in sources:
        if any(same_file(source, path) for path in written) or any(
            same_file(parent, work) for parent in source.absolute().parents
        ):
            raise ValueError(
                f"rendering {out} would overwrite its own source {source}; rename the source "
                "file or choose another output name"
            )


def video_comment(
    logo: Logo | None = None, music: Path | None = None, label: str = ""
) -> str | None:
    """The ``comment`` metadata of a video: the fingerprints of what was added to it.

    Args:
        logo: The brand logo, if any.
        music: The background track, if any.
        label: The AI label, if any.

    Returns:
        The fingerprints separated by spaces, or ``None`` when nothing was added.

    Raises:
        OSError: The logo or the track cannot be read.
    """
    parts = [logo.fingerprint()] if logo is not None else []
    if music is not None:
        parts.append(music_fingerprint(music))
    if label:
        parts.append(disclosure.fingerprint(label))
    return " ".join(parts) or None


def drawn_texts(script: Script, label: str) -> list[str]:
    """Every text a video shows, to choose a font that has all its letters."""
    return [label, *(text for scene in script.scenes for text in (scene.text, scene.headline))]


def burn_filter(ass: str, fonts_dir: Path, logo: PlacedLogo | None) -> str:
    """The ffmpeg video filter that draws the logo and an ASS file on the picture.

    Args:
        ass: Name of the ASS file in the work folder.
        fonts_dir: Folder libass searches for fonts.
        logo: The logo, a file in the work folder, if there is one.
    """
    text = f"ass={ass}:fontsdir={ffmpeg.filter_value(fonts_dir.as_posix())}"
    if logo is None:
        return text
    return f"null[v];movie={logo.file.name}[logo];[v][logo]overlay={logo.x}:{logo.y},{text}"


@dataclass(frozen=True)
class SceneFrame:
    """The still frame of one product image.

    Attributes:
        path: The composed JPEG, without text or logo.
        box: Where the product sits on it.
        tone_map: Filters that convert an HDR clip to SDR; ``""`` for a photo or SDR clip.
    """

    path: Path
    box: visuals.Box
    tone_map: str = ""


def compose_frames(
    script: Script, images: list[Path], layout: Layout, work: Path
) -> dict[int, SceneFrame]:
    """Composes the frame of every image the script uses.

    Args:
        script: The script.
        images: Product photos and clips, by index.
        layout: Frame geometry.
        work: Folder for the frames.

    Returns:
        The frames by image index.

    Raises:
        RuntimeError: ffmpeg could not take a still from a clip.
    """
    frames: dict[int, SceneFrame] = {}
    for idx in sorted({s.image for s in script.scenes}):
        path, photo, to_sdr = work / f"frame_{idx:02d}.jpg", images[idx], ""
        if is_clip(photo):
            to_sdr = tone_map(photo)
            photo = work / f"still_{idx:02d}.png"
            visuals.extract_still(images[idx], photo, to_sdr)
        frames[idx] = SceneFrame(path, visuals.compose_frame(photo, path, layout), to_sdr)
    return frames


def render(
    script: Script,
    images: list[Path],
    out: Path,
    music: Path | None = None,
    keep_work: bool = False,
    settings: StudioSettings | None = None,
    aspect: Aspect = Aspect.PORTRAIT,
    use_cache: bool = True,
    logo: Logo | None = None,
    label: str = "",
) -> Path:
    """Renders a script into an MP4 of the given aspect ratio (vertical 9:16 by default).

    Args:
        script: The reviewed script.
        images: Product photos and video clips (`footage.is_clip`); scenes refer to them by
            index. A clip is shown muted, cut off or looped to the scene's length, and
            converted to SDR when it is HDR.
        out: Destination video file. ffmpeg writes ``<stem>.part<suffix>`` next to it,
            renamed to ``out`` only when the encode succeeds and deleted when it fails, so
            ``out`` is never a partial video. The file is always MP4, whatever its suffix.
            The spoken words are also written as SubRip subtitles to ``<stem>.srt``
            (:func:`srt_path`), through ``<stem>.part.srt`` under the same rule: it
            replaces an earlier ``.srt`` only when the encode succeeds. So does the cover
            image ``<stem>.cover.jpg`` (:func:`cover_path`): the first scene's frame with
            its headline, at the video's full size.
        music: Optional background music, mixed under the voice and faded out. The
            sound is brought to `loudness.TARGET_LUFS`, with or without music. Its
            fingerprint is stored in the MP4's ``comment`` metadata.
        keep_work: Keep the intermediate files in ``<out>_work/`` (its path is logged);
            otherwise the folder is removed when the render ends, failed or not.
        settings: Fonts folder and subtitle font; read from ``OUTREEL_*`` when ``None``.
        aspect: Output aspect ratio: 9:16 (1080x1920), 1:1 (1080x1080) or 16:9 (1920x1080).
        use_cache: Reuse and store each scene's voiceover in the voiceover cache
            (``settings.resolved_cache_dir()``); ``False`` speaks every scene.
        logo: Optional brand logo, drawn over the video and the cover for their whole
            length. Its fingerprint is stored in the ``comment`` metadata too
            (:func:`video_comment`).
        label: Optional AI disclosure (`models.check_ai_label`), shown small below the
            subtitles of the video and on the cover for their whole length. Its
            fingerprint is stored in the ``comment`` metadata too.

    Returns:
        The path of the rendered video.

    Raises:
        ValueError: The script does not fit the images, the label cannot be used, rendering
            would overwrite a source file (`check_output`), or an image or the logo is
            missing or unreadable (``outreel_studio.images.ImageCheckError``).
        RuntimeError: ffmpeg failed.
    """
    script.check_images(len(images))
    label = check_ai_label(label)
    extras = [music, logo.path if logo is not None else None]
    check_output(out, [*images, *(path for path in extras if path is not None)])
    check_media(images)  # warnings for small images are the caller's to show
    settings = settings if settings is not None else StudioSettings()
    fonts_dir = settings.resolved_fonts_dir()
    typeface = choose_typeface(fonts_dir, settings.subtitle_font, drawn_texts(script, label))
    layout = layout_for(aspect)
    logger.debug("Aspect %s: %dx%d", aspect.value, layout.width, layout.height)
    work = _work_path(out)
    work.mkdir(parents=True, exist_ok=True)
    try:
        placed = place_logo(logo, layout, work / "logo.png") if logo is not None else None
        notice = None
        if label:
            corner = logo.corner if logo is not None else None
            notice = disclosure.place_label(label, layout, corner, typeface.name, fonts_dir, work)
        logger.info("1/4 Voiceover…")
        cache = VoiceCache(settings.resolved_cache_dir()) if use_cache else None
        voice_track, scene_audio, words = tts.synthesize(
            [s.text for s in script.scenes], script.voice, script.rate, work, cache=cache
        )

        logger.info("2/4 Product clips…")
        frames = compose_frames(script, images, layout, work)
        clip_list = work / "clips.txt"
        with clip_list.open("w") as f:
            for i, (scene, audio) in enumerate(zip(script.scenes, scene_audio, strict=True)):
                clip = work / f"clip_{i:02d}.mp4"
                source, frame = images[scene.image], frames[scene.image]
                if is_clip(source):
                    visuals.make_footage_clip(
                        source, frame.path, frame.box, audio.duration, clip, frame.tone_map
                    )
                else:
                    zoom_in = i % 2 == 0
                    visuals.make_clip(
                        frame.path, audio.duration, clip, zoom_in=zoom_in, layout=layout
                    )
                f.write(f"file '{clip.name}'\n")

        logger.info("3/4 Subtitles…")
        headlines = [s.headline for s in script.scenes]
        total = sum(a.duration for a in scene_audio)
        subtitles.write_ass(
            words,
            scene_audio,
            headlines,
            work / "subs.ass",
            typeface,
            layout,
            extra=notice.event(total) if notice is not None else "",
        )

        cover = work / "cover.jpg"
        subtitles.write_cover_ass(
            headlines[0],
            work / "cover.ass",
            typeface,
            layout,
            extra=notice.event(subtitles.COVER_SECONDS) if notice is not None else "",
        )
        visuals.make_cover(
            frames[script.scenes[0].image].path,
            burn_filter("cover.ass", fonts_dir, placed),
            cover,
            cwd=work,
        )

        srt = srt_path(out)
        partial_srt = srt.with_name(f"{srt.stem}.part.srt")

        logger.info("4/4 Final render…")
        partial = _part_path(out)
        mixed = work / "mix.wav"
        loudness.mix(voice_track, music, total, mixed)
        args = ["-f", "concat", "-safe", "0", "-i", "clips.txt", "-i", mixed.name]
        args += ["-map", "0:v", "-map", "1:a", "-af", loudness.leveling_filter(mixed)]
        comment = video_comment(logo, music, label)
        if comment is not None:
            args += ["-metadata", f"comment={comment}"]
        args += [
            "-vf",
            f"{burn_filter('subs.ass', fonts_dir, placed)},format=yuv420p",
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
            "-f",
            "mp4",
            str(partial.resolve()),
        ]
        try:
            subtitles.write_srt(words, scene_audio, partial_srt)
            ffmpeg.run(args, cwd=work)
            partial.replace(out)
            partial_srt.replace(srt)
            cover.replace(cover_path(out))
        finally:
            partial.unlink(missing_ok=True)
            partial_srt.unlink(missing_ok=True)
    finally:
        if keep_work:
            logger.info("Intermediate files kept in %s", work)
        else:
            shutil.rmtree(work, ignore_errors=True)
    return out
