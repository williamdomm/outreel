"""Command line: ``outreel-studio script | render | make``.

Result paths go to stdout; progress and diagnostics are log records on stderr.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from outreel_llm import ConfigError, LLMError, configure_logging
from outreel_llm.settings import Settings

from .images import ImageCheckError, check_images
from .models import Product, Script
from .render import render
from .scriptgen import generate_script

logger = logging.getLogger(__name__)

app = typer.Typer(
    name="outreel-studio",
    help="Product brief + photos -> 9:16 promo video.",
    no_args_is_help=True,
    add_completion=False,
)

BriefArg = Annotated[Path, typer.Argument(help="product.json", show_default=False)]
MusicOpt = Annotated[
    Path | None, typer.Option("--music", help="Background music you have the rights to.")
]


def _fail(message: str) -> typer.Exit:
    """Prints ``message`` to stderr and returns the exit to raise (status 1)."""
    typer.echo(message, err=True)
    return typer.Exit(code=1)


def _load_product(brief: Path) -> tuple[Product, list[Path]]:
    """Loads the brief, resolves its images relative to the brief file and checks them.

    Every image is opened with Pillow; small images are logged as warnings.

    Args:
        brief: The ``product.json`` file.

    Returns:
        The brief and the absolute paths of its images.

    Raises:
        typer.Exit: The brief is invalid, or an image is missing or unreadable (status 1).
    """
    try:
        product = Product.load(brief)
    except (OSError, ValidationError) as e:
        raise _fail(f"Invalid product brief {brief}:\n{e}") from e
    paths = [(brief.parent / p).resolve() for p in product.images]
    logger.debug("Brief %s lists %d images", brief, len(paths))
    try:
        warnings = check_images(paths)
    except ImageCheckError as e:
        raise _fail(str(e)) from e
    for warning in warnings:
        logger.warning(warning)
    return product, paths


def _write_script(product: Product, out: Path) -> Script:
    """Generates a script with the LLM and saves it.

    Args:
        product: The product brief.
        out: Destination ``script.json``.

    Returns:
        The generated script.

    Raises:
        typer.Exit: ``config/llm.toml`` is missing or invalid, or no model could write a
            valid script (status 1).
    """
    try:
        script = generate_script(product)
    except (ConfigError, LLMError, ValueError) as e:
        raise _fail(str(e)) from e
    script.save(out)
    typer.echo(f"Script: {out}")
    return script


def _render(
    script: Script, images: list[Path], out: Path, music: Path | None, keep_work: bool
) -> None:
    """Renders the video and writes the post text next to it.

    Args:
        script: The script to render.
        images: Product photos, by index.
        out: Destination video file.
        music: Optional background music.
        keep_work: Keep the intermediate files.

    Raises:
        typer.Exit: The script does not fit the images (status 1).
    """
    try:
        render(script, images, out, music=music, keep_work=keep_work)
    except ValueError as e:
        raise _fail(str(e)) from e
    typer.echo(f"Video: {out}")
    tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in script.hashtags)
    post = out.with_suffix(".txt")
    post.write_text(f"{script.caption}\n\n{tags}\n", encoding="utf-8")
    typer.echo(f"Caption: {post}")


@app.callback()
def _main(
    log_level: Annotated[
        str | None,
        typer.Option(
            "--log-level",
            "-v",
            help="Logging level, e.g. DEBUG or WARNING (default: $OUTREEL_LOG_LEVEL or INFO).",
            show_default=False,
        ),
    ] = None,
) -> None:
    """Product brief + photos -> 9:16 promo video."""
    configure_logging(log_level or Settings().log_level)


@app.command()
def script(
    brief: BriefArg,
    out: Annotated[
        Path | None,
        typer.Option("-o", "--out", help="script.json (default: next to the brief)."),
    ] = None,
) -> None:
    """Write a script with the LLM set for video_script in config/llm.toml.

    Review and edit it before rendering.
    """
    product, _ = _load_product(brief)
    _write_script(product, out or brief.with_name("script.json"))


@app.command("render")
def render_cmd(
    brief: BriefArg,
    script: Annotated[Path, typer.Argument(help="script.json", show_default=False)],
    out: Annotated[
        Path | None,
        typer.Option("-o", "--out", help="video.mp4 (default: next to the brief)."),
    ] = None,
    music: MusicOpt = None,
    keep_work: Annotated[bool, typer.Option("--keep-work", help="Keep intermediate files.")] = (
        False
    ),
) -> None:
    """Render a video from a brief and a (reviewed) script."""
    _, images = _load_product(brief)
    try:
        loaded = Script.load(script)
    except (OSError, ValidationError) as e:
        raise _fail(f"Invalid script {script}:\n{e}") from e
    _render(loaded, images, out or brief.with_name("video.mp4"), music, keep_work)


@app.command()
def make(
    brief: BriefArg,
    out: Annotated[
        Path | None,
        typer.Option("-o", "--out", help="video.mp4 (default: next to the brief)."),
    ] = None,
    music: MusicOpt = None,
) -> None:
    """Script + render in one go (no review step)."""
    product, images = _load_product(brief)
    generated = _write_script(product, brief.with_name("script.json"))
    _render(generated, images, out or brief.with_name("video.mp4"), music, keep_work=False)


if __name__ == "__main__":
    app()
