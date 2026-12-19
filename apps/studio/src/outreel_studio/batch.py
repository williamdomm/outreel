"""Find every brief and script under a folder and decide which videos need rendering.

Used by ``outreel-studio batch``. A *job* is one script next to a ``product.json``:
``script.json`` renders to ``video.mp4`` and ``script.vN.json`` (hook variants) to
``video.vN.mp4``, in the same folder. Nothing here renders; the CLI runs the jobs.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from . import ffmpeg
from .layout import Aspect, layout_for
from .models import Product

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


def find_jobs(root: Path) -> list[Job]:
    """Finds every ``product.json`` under ``root`` (``root`` included) and its scripts.

    A brief with no ``script.json`` or ``script.vN.json`` next to it is logged as a
    warning and left out.

    Args:
        root: The folder to search, recursively.

    Returns:
        One job per script, sorted by folder.
    """
    jobs: list[Job] = []
    for brief in sorted(root.rglob(BRIEF_NAME)):
        if not brief.is_file():
            continue
        pairs = _scripts(brief.parent)
        if not pairs:
            logger.warning("No script.json or script.vN.json next to %s; left out.", brief)
        jobs += [Job(brief, script, out) for script, out in pairs]
    logger.debug("Found %d scripts under %s", len(jobs), root)
    return jobs


def inputs(job: Job) -> list[Path]:
    """The files a job's video is made from: the brief, the script and the brief's images.

    Images are only listed when the brief can be read; a brief that cannot be read is
    reported when the job runs.

    Args:
        job: The job.

    Returns:
        The input files (some may not exist).
    """
    files = [job.brief, job.script]
    try:
        product = Product.load(job.brief)
    except (OSError, ValidationError):
        return files
    return files + [(job.brief.parent / p).resolve() for p in product.images]


def is_up_to_date(job: Job, aspect: Aspect = Aspect.PORTRAIT) -> bool:
    """Whether the job's video exists, is newer than its inputs and has the right size.

    A missing input counts as changed, so the job runs and reports the problem. The
    video's frame size is read with ffmpeg and must match ``aspect``; a video ffmpeg
    cannot read (such as a partial file) is not up to date.

    Args:
        job: The job.
        aspect: Aspect ratio the video should have.

    Returns:
        ``True`` when the video can be kept.
    """
    try:
        made = job.out.stat().st_mtime
    except OSError:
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
    return True
