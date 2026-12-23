"""Find every brief and script under a folder and decide which videos need rendering.

Used by ``outreel-studio batch``. A *job* is one script next to a ``product.json``:
``script.json`` renders to ``video.mp4`` and ``script.vN.json`` (hook variants) to
``video.vN.mp4``, in the same folder. Scripts whose numbers differ only in leading
zeros (``script.v1.json`` and ``script.v01.json``) would write the same video; they are
*clashes* and none of them is rendered. Nothing here renders; the CLI runs the jobs.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from . import ffmpeg
from .layout import Aspect, layout_for
from .logo import LogoOptions
from .models import Product
from .music import MusicError, choose_track
from .render import cover_path, srt_path, video_comment

logger = logging.getLogger(__name__)

BRIEF_NAME = "product.json"
_VARIANT = re.compile(r"script\.v(\d+)\.json")


@dataclass(frozen=True)
class Job:
    """One video to render.

    Attributes:
        brief: The ``product.json`` file.
        script: The script to render (``script.json`` or ``script.vN.json``).
        out: Destination video next to the brief (``video.mp4`` or ``video.vN.mp4``).
    """

    brief: Path
    script: Path
    out: Path


@dataclass(frozen=True)
class Clash:
    """A script left out because another script in its folder maps to the same video.

    Attributes:
        job: The script's would-be job.
        others: The other scripts with the same output video.
    """

    job: Job
    others: tuple[Path, ...]

    @property
    def reason(self) -> str:
        """Why the script is not rendered, naming the other files."""
        return "same output as " + ", ".join(path.name for path in self.others)


@dataclass(frozen=True)
class Found:
    """Every script found under a folder.

    Attributes:
        jobs: Scripts to render; no two share an output video.
        clashes: Scripts left out because they share an output video with another.
        order: Every script's job (``jobs`` and the clashes' jobs), sorted by folder and
            then as in :func:`_scripts`.
    """

    jobs: tuple[Job, ...]
    clashes: tuple[Clash, ...]
    order: tuple[Job, ...]


def _scripts(folder: Path) -> list[tuple[Path, Path]]:
    """Scripts in ``folder`` with their output videos: ``script.json`` first, then variants.

    Args:
        folder: A folder holding a ``product.json``.

    Returns:
        ``(script, video)`` pairs, variants in numeric order.
    """
    pairs: list[tuple[Path, Path]] = []
    plain = folder / "script.json"
    if plain.is_file():
        pairs.append((plain, folder / "video.mp4"))
    variants: list[tuple[int, Path]] = []
    for path in folder.iterdir():
        match = _VARIANT.fullmatch(path.name)
        if match and path.is_file():
            variants.append((int(match.group(1)), path))
    for number, path in sorted(variants):
        pairs.append((path, folder / f"video.v{number}.mp4"))
    return pairs


def scan(root: Path) -> Found:
    """Finds every ``product.json`` under ``root`` (``root`` included) and its scripts.

    A brief with no ``script.json`` or ``script.vN.json`` next to it is logged as a
    warning and left out. When two or more scripts in a folder map to the same video
    (``script.v1.json`` and ``script.v01.json`` both to ``video.v1.mp4``), none of them
    becomes a job: each is a :class:`Clash`, logged as an error naming the others.

    Args:
        root: The folder to search, recursively.

    Returns:
        The jobs and clashes, sorted by folder.
    """
    jobs: list[Job] = []
    clashes: list[Clash] = []
    order: list[Job] = []
    for brief in sorted(root.rglob(BRIEF_NAME)):
        if not brief.is_file():
            continue
        pairs = _scripts(brief.parent)
        if not pairs:
            logger.warning("No script.json or script.vN.json next to %s; left out.", brief)
        by_out: dict[Path, list[Path]] = {}
        for script, out in pairs:
            by_out.setdefault(out, []).append(script)
        for script, out in pairs:
            job = Job(brief, script, out)
            order.append(job)
            others = tuple(other for other in by_out[out] if other != script)
            if not others:
                jobs.append(job)
                continue
            clash = Clash(job, others)
            logger.error(
                "Not rendering %s: %s would also be written from %s.",
                script,
                out,
                ", ".join(str(other) for other in others),
            )
            clashes.append(clash)
    logger.debug("Found %d scripts under %s", len(order), root)
    return Found(tuple(jobs), tuple(clashes), tuple(order))


def find_jobs(root: Path) -> list[Job]:
    """The scripts under ``root`` that can be rendered; see :func:`scan`.

    Args:
        root: The folder to search, recursively.

    Returns:
        One job per script, sorted by folder; scripts that share an output video with
        another script are left out, so no two jobs share ``out``.
    """
    return list(scan(root).jobs)


def inputs(job: Job) -> list[Path]:
    """The files a job's video is made from: the brief, the script and the brief's images.

    Images are only listed when the brief can be read; a brief that cannot be read
    (missing, not UTF-8 text or not a valid brief) is reported when the job runs.

    Args:
        job: The job.

    Returns:
        The input files (some may not exist).
    """
    files = [job.brief, job.script]
    try:
        product = Product.load(job.brief)
    except (OSError, UnicodeDecodeError, ValidationError):
        return files
    return files + [(job.brief.parent / p).resolve() for p in product.images]


def _wanted_comment(
    job: Job, options: LogoOptions, music: Path | None, label: str | None
) -> str | None:
    """The metadata the job's video should carry; ``None`` when nothing is added.

    Raises:
        OSError: The logo or the track cannot be read.
        MusicError: The music folder cannot be read or has no tracks.
    """
    try:
        product = Product.load(job.brief)
    except (OSError, UnicodeDecodeError, ValidationError):
        return None  # reported when the job runs
    logo = options.resolve(product, job.brief.parent)
    track = choose_track(music, product.name) if music is not None else None
    return video_comment(logo, track, product.ai_label if label is None else label)


def is_up_to_date(
    job: Job,
    aspect: Aspect = Aspect.PORTRAIT,
    logo: LogoOptions | None = None,
    music: Path | None = None,
    label: str | None = None,
) -> bool:
    """Whether the job's video exists, is newer than its inputs and has the right look.

    The video's ``.srt`` subtitles and ``.cover.jpg`` image must exist too; a video
    without them (made before they were written) is rendered again. A missing
    input counts as changed, so the job runs and reports the problem. The video's frame
    size is read with ffmpeg and must match ``aspect``; a video ffmpeg cannot read (such
    as a partial file) is not up to date. Its metadata must name the wanted logo, corner
    and opacity (or none) and the wanted music track and AI label (or none), so a
    video made with others is rendered again.

    Args:
        job: The job.
        aspect: Aspect ratio the video should have.
        logo: The run's logo options; the brief's logo alone when ``None``.
        music: The run's ``--music`` file or folder, if any.
        label: The run's ``--ai-label``; the brief's when ``None``.

    Returns:
        ``True`` when the video can be kept.
    """
    try:
        made = job.out.stat().st_mtime
    except OSError:
        return False
    for path, what in ((srt_path(job.out), "subtitles"), (cover_path(job.out), "cover image")):
        if not path.is_file():
            logger.info("%s has no %s; rendering it again.", job.out, what)
            return False
    try:
        newest = max(path.stat().st_mtime for path in inputs(job))
    except OSError:
        return False
    if made <= newest:
        return False
    size = ffmpeg.video_size(job.out)
    if size != layout_for(aspect).size:
        logger.info("%s is %s, not %s; rendering it again.", job.out, size, aspect.value)
        return False
    try:
        wanted = _wanted_comment(job, logo or LogoOptions(), music, label)
    except (OSError, MusicError):
        return False
    if ffmpeg.video_comment(job.out) != wanted:
        logger.info(
            "%s was made with another logo setting, music or AI label; rendering it again.", job.out
        )
        return False
    return True
