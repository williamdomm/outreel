"""One picture of every scene, to check a script's images and headlines before rendering."""

from __future__ import annotations

import logging
import math
import tempfile
from collections.abc import Iterable
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import disclosure, subtitles, visuals
from .footage import check_media
from .layout import Aspect, layout_for
from .logo import Logo, place_logo
from .models import Script, check_ai_label
from .render import burn_filter, compose_frames, drawn_texts, same_file
from .settings import StudioSettings
from .typeface import choose_typeface

logger = logging.getLogger(__name__)

COLUMNS = {Aspect.PORTRAIT: 4, Aspect.SQUARE: 3, Aspect.LANDSCAPE: 2}
"""Most scenes side by side."""

CELL_SIDE = 640
"""Longer side of one scene's picture."""

GAP = 24
CAPTION_HEIGHT = 44
SHEET_RGB = (24, 24, 24)
TEXT_RGB = (235, 235, 235)


def check_preview_output(out: Path, sources: Iterable[Path]) -> None:
    """Refuses an output that is a folder or one of the files the preview is made from.

    Args:
        out: Destination JPEG.
        sources: The brief, the script, the photos, clips and the logo.

    Raises:
        ValueError: The output is an existing folder, or a source itself, also through a link.
    """
    if out.is_dir():
        raise ValueError(f"the preview {out} is a folder; name a .jpg file in it")
    for source in sources:
        if same_file(source, out):
            raise ValueError(
                f"the preview {out} would overwrite its own source {source}; choose another "
                "output name"
            )


def make_sheet(pictures: list[Image.Image], columns: int) -> Image.Image:
    """Puts numbered pictures of one size on a sheet, row by row.

    Args:
        pictures: The scenes in playback order, at least one.
        columns: Most pictures side by side.

    Returns:
        The sheet, each picture with ``Scene N`` below it.
    """
    columns = min(columns, len(pictures))
    rows = math.ceil(len(pictures) / columns)
    width, height = pictures[0].size
    step_x, step_y = width + GAP, height + CAPTION_HEIGHT + GAP
    sheet = Image.new("RGB", (GAP + columns * step_x, GAP + rows * step_y), SHEET_RGB)
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=26)
    for i, picture in enumerate(pictures):
        x, y = GAP + i % columns * step_x, GAP + i // columns * step_y
        sheet.paste(picture, (x, y))
        middle = (x + width // 2, y + height + CAPTION_HEIGHT // 2)
        draw.text(middle, f"Scene {i + 1}", fill=TEXT_RGB, font=font, anchor="mm")
    return sheet


def preview(
    script: Script,
    images: list[Path],
    out: Path,
    settings: StudioSettings | None = None,
    aspect: Aspect = Aspect.PORTRAIT,
    logo: Logo | None = None,
    label: str = "",
) -> Path:
    """Writes one JPEG with the frame of every scene, made as for the video.

    Each frame is the scene before any zoom, with its headline, the logo and the AI
    label but without subtitles; a video clip is shown by its still. No voiceover or video is made.

    Args:
        script: The script.
        images: Product photos and video clips; scenes refer to them by index.
        out: Destination JPEG, replaced only once the sheet is ready.
        settings: Fonts folder and headline font; read from ``OUTREEL_*`` when ``None``.
        aspect: Aspect ratio of the video.
        logo: Optional brand logo.
        label: Optional AI disclosure.

    Returns:
        ``out``.

    Raises:
        ValueError: The script does not fit the images, the preview would overwrite one of
            them or a folder, or an image or the logo cannot be used.
        RuntimeError: ffmpeg failed.
        OSError: The preview cannot be written.
    """
    script.check_images(len(images))
    label = check_ai_label(label)
    check_preview_output(out, [*images, *([logo.path] if logo is not None else [])])
    check_media(images)  # warnings for small images are the caller's to show
    settings = settings if settings is not None else StudioSettings()
    fonts_dir = settings.resolved_fonts_dir()
    typeface = choose_typeface(fonts_dir, settings.subtitle_font, drawn_texts(script, label))
    layout = layout_for(aspect)
    pictures: list[Image.Image] = []
    with tempfile.TemporaryDirectory(prefix="outreel-preview-") as folder:
        work = Path(folder)
        placed = place_logo(logo, layout, work / "logo.png") if logo is not None else None
        extra = ""
        if label:
            corner = logo.corner if logo is not None else None
            notice = disclosure.place_label(label, layout, corner, typeface.name, fonts_dir, work)
            extra = notice.event(subtitles.COVER_SECONDS)
        frames = compose_frames(script, images, layout, work)
        for i, scene in enumerate(script.scenes):
            text, picture = work / f"scene_{i:02d}.ass", work / f"scene_{i:02d}.jpg"
            subtitles.write_cover_ass(scene.headline, text, typeface, layout, extra)
            burn = burn_filter(text.name, fonts_dir, placed)
            visuals.make_cover(frames[scene.image].path, burn, picture, cwd=work)
            with Image.open(picture) as im:
                pictures.append(ImageOps.contain(im, (CELL_SIDE, CELL_SIDE)))
    data = BytesIO()
    make_sheet(pictures, COLUMNS[aspect]).save(data, "JPEG", quality=90)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data.getvalue())
    logger.debug("Preview of %d scenes -> %s", len(pictures), out)
    return out
