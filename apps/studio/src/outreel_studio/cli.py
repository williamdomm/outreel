"""Command line: ``outreel-studio brief | script | preview | render | batch | make | voices``.

Result paths go to stdout; progress and diagnostics are log records on stderr.
"""

from __future__ import annotations

import importlib.metadata
import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, TypeVar

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table
from rich.text import Text

from outreel_llm import ConfigError, LLMError, LogLevel, configure_logging, echo_error
from outreel_llm.settings import SettingsError, load_settings

from . import ffmpeg, webpage
from .batch import Job, inputs, is_up_to_date, scan
from .briefgen import generate_brief
from .footage import check_media, describe_clip, is_clip
from .images import ImageCheckError
from .layout import Aspect, LogoCorner, layout_for
from .logo import Logo, LogoOptions, check_logo
from .models import Product, Script, check_ai_label
from .music import MusicError, check_music, pick_music
from .plan import plan_scenes
from .platforms import Platform, length_warning, pick_aspect
from .preview import check_preview_output, preview
from .render import check_output, cover_path, render, srt_path
from .scriptgen import MAX_VARIANTS, generate_script, generate_variants
from .voices import Gender, VoiceListError, fetch_voices, filter_voices

logger = logging.getLogger(__name__)

app = typer.Typer(
    name="outreel-studio",
    help="Product brief + photos -> promo video (9:16, 1:1 or 16:9).",
    no_args_is_help=True,
    add_completion=False,
)

BriefArg = Annotated[Path, typer.Argument(help="product.json", show_default=False)]
MusicOpt = Annotated[
    Path | None,
    typer.Option(
        "--music",
        help="Background music you have the rights to: a file, or a folder from which each "
        "product always gets the same track.",
        show_default=False,
    ),
]

# The rate format Edge TTS accepts (edge_tts.config.TTSConfig): a sign, digits, a percent sign.
_RATE_PATTERN = re.compile(r"[+-]\d+%")


def _check_rate(value: str | None) -> str | None:
    """Checks a ``--rate`` value before any work is done.

    Args:
        value: The option value, or ``None`` when it was not given.

    Returns:
        The value, unchanged.

    Raises:
        typer.BadParameter: The value is not a signed percentage such as ``+8%`` (status 2).
    """
    if value is not None and not _RATE_PATTERN.fullmatch(value):
        raise typer.BadParameter(f"{value!r} is not a signed percentage such as +8% or -5%.")
    return value


def _check_voice(value: str | None) -> str | None:
    """Checks a ``--voice`` value before any work is done.

    Args:
        value: The option value, or ``None`` when it was not given.

    Returns:
        The value with surrounding spaces removed.

    Raises:
        typer.BadParameter: The value is empty (status 2).
    """
    if value is None:
        return None
    if not value.strip():
        raise typer.BadParameter("must not be empty.")
    return value.strip()


VoiceOpt = Annotated[
    str | None,
    typer.Option(
        "--voice",
        help="Edge TTS voice for this run, e.g. en-US-AndrewMultilingualNeural "
        "(default: the script's voice).",
        callback=_check_voice,
        show_default=False,
    ),
]
RateOpt = Annotated[
    str | None,
    typer.Option(
        "--rate",
        help="Edge TTS speaking rate for this run, e.g. +8% or -5% (default: the script's rate).",
        callback=_check_rate,
        show_default=False,
    ),
]
AspectOpt = Annotated[
    Aspect | None,
    typer.Option(
        "--aspect",
        help="Output aspect ratio: 9:16 is 1080x1920, 1:1 is 1080x1080, 16:9 is 1920x1080 "
        "(default: the --platform's, else 9:16).",
        show_default=False,
    ),
]
PlatformOpt = Annotated[
    Platform | None,
    typer.Option(
        "--platform",
        help="Where the video will be posted: picks the aspect ratio (--aspect wins) and warns "
        "when the video is longer than Outreel's editable default for it.",
        show_default=False,
    ),
]
NoCacheOpt = Annotated[
    bool,
    typer.Option(
        "--no-cache",
        help="Speak every scene with Edge TTS instead of reusing cached voiceovers "
        "($OUTREEL_CACHE_DIR or the user cache folder); nothing is cached.",
    ),
]


LogoOpt = Annotated[
    Path | None,
    typer.Option(
        "--logo",
        help="Brand logo for this run, best a PNG with transparency (default: the brief's logo).",
        show_default=False,
    ),
]
LogoCornerOpt = Annotated[
    LogoCorner | None,
    typer.Option(
        "--logo-corner",
        help="Corner of the logo (default: the brief's logo_corner, top-right).",
        show_default=False,
    ),
]


def _check_opacity(value: float | None) -> float | None:
    """Checks a ``--logo-opacity`` value before any work is done.

    Raises:
        typer.BadParameter: The value is not above 0 and at most 1 (status 2).
    """
    if value is not None and not 0 < value <= 1:
        raise typer.BadParameter(f"{value} is not above 0 and at most 1.")
    return value


LogoOpacityOpt = Annotated[
    float | None,
    typer.Option(
        "--logo-opacity",
        help="Logo opacity, above 0 and up to 1 (default: the brief's logo_opacity, 0.85).",
        callback=_check_opacity,
        show_default=False,
    ),
]


NoLogoOpt = Annotated[
    bool,
    typer.Option("--no-logo", help="Leave out the brief's logo for this run."),
]


def _check_label(value: str | None) -> str | None:
    """Checks an ``--ai-label`` value before any work is done.

    Raises:
        typer.BadParameter: The text cannot be used as a label (status 2).
    """
    try:
        return check_ai_label(value) if value is not None else None
    except ValueError as e:
        raise typer.BadParameter(f"{e}.") from e


AiLabelOpt = Annotated[
    str | None,
    typer.Option(
        "--ai-label",
        help="AI disclosure for this run, e.g. 'AI-generated': a small on-screen label and a "
        "line in the caption file; '' for none (default: the brief's ai_label, none). Whether "
        "a label is required depends on the platform and the law: you decide.",
        callback=_check_label,
        show_default=False,
    ),
]


def _logo_options(
    path: Path | None, corner: LogoCorner | None, opacity: float | None, off: bool
) -> LogoOptions:
    """Collects the logo options of one run.

    Raises:
        typer.BadParameter: ``--logo`` and ``--no-logo`` are both given (status 2).
    """
    if off and path is not None:
        raise typer.BadParameter("cannot be combined with --logo.", param_hint="--no-logo")
    return LogoOptions(path, corner, opacity, off)


def _override_voice(script: Script, voice: str | None, rate: str | None) -> Script:
    """Applies ``--voice`` and ``--rate`` to a script for this run only.

    Args:
        script: The loaded or generated script.
        voice: Edge TTS voice to use instead of the script's, if given.
        rate: Edge TTS rate to use instead of the script's, if given.

    Returns:
        A copy of the script with the given values; the script file is not changed.
    """
    update = {k: v for k, v in (("voice", voice), ("rate", rate)) if v is not None}
    if not update:
        return script
    logger.info("Voice settings for this run: %s", ", ".join(f"{k} {v}" for k, v in update.items()))
    return script.model_copy(update=update)


def _fail(message: str) -> typer.Exit:
    """Prints ``message`` to stderr and returns the exit to raise (status 1)."""
    echo_error(message, logger)
    return typer.Exit(code=1)


def _not_utf8(path: Path) -> str:
    """The one-line message for a brief or script that is not UTF-8 text."""
    return f"{path} is not UTF-8 text"


def _load_product(brief: Path) -> tuple[Product, list[Path]]:
    """Loads the brief, resolves its images relative to the brief file and checks them.

    Every photo is opened with Pillow and every video clip with ffmpeg; small ones are
    logged as warnings.

    Args:
        brief: The ``product.json`` file.

    Returns:
        The brief and the absolute paths of its images.

    Raises:
        typer.Exit: The brief is invalid, or an image is missing or unreadable (status 1).
    """
    try:
        product = Product.load(brief)
    except UnicodeDecodeError as e:
        raise _fail(_not_utf8(brief)) from e
    except (OSError, ValidationError) as e:
        raise _fail(f"Invalid product brief {brief}:\n{e}") from e
    paths = [(brief.parent / p).resolve() for p in product.images]
    logger.debug("Brief %s lists %d images", brief, len(paths))
    try:
        warnings = check_media(paths)
    except ImageCheckError as e:
        raise _fail(str(e)) from e
    for warning in warnings:
        logger.warning(warning)
    return product, paths


def _load_script(path: Path) -> Script:
    """Loads ``script.json``.

    Raises:
        typer.Exit: The file is missing or invalid (status 1).
    """
    try:
        return Script.load(path)
    except UnicodeDecodeError as e:
        raise _fail(_not_utf8(path)) from e
    except (OSError, ValidationError) as e:
        raise _fail(f"Invalid script {path}:\n{e}") from e


def _find_logo(product: Product, brief: Path, options: LogoOptions) -> Logo | None:
    """Picks the logo from the options or the brief and checks the file.

    Args:
        product: The brief.
        brief: The ``product.json`` file.
        options: The logo options.

    Returns:
        The logo, or ``None`` when there is none.

    Raises:
        ImageCheckError: The logo cannot be used.
    """
    logo = options.resolve(product, brief.parent)
    if logo is None:
        if options.corner is not None or options.opacity is not None:
            logger.warning("No logo for %s; the logo corner and opacity have no effect.", brief)
        return None
    for warning in check_logo(logo.path):
        logger.warning(warning)
    logger.info("Logo %s, %s, opacity %g", logo.path, logo.corner.value, logo.opacity)
    return logo


def _load_logo(product: Product, brief: Path, options: LogoOptions) -> Logo | None:
    """As :func:`_find_logo`, for ``render`` and ``make``.

    Raises:
        typer.Exit: The logo cannot be used (status 1).
    """
    try:
        return _find_logo(product, brief, options)
    except ImageCheckError as e:
        raise _fail(str(e)) from e


def _load_music(music: Path | None, product: Product) -> Path | None:
    """Picks the ``--music`` track for a product and checks it.

    Raises:
        typer.Exit: The file or folder is missing, the folder has no tracks, or the track
            cannot be read (status 1).
    """
    try:
        return pick_music(music, product.name) if music is not None else None
    except MusicError as e:
        raise _fail(str(e)) from e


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


def _check_video_out(out: Path | None) -> None:
    """Rejects an ``-o`` video name whose suffix is not ``.mp4``; no suffix is accepted.

    Raises:
        typer.Exit: The suffix is something else (status 1, one line on stderr).
    """
    if out is not None and out.suffix and out.suffix.lower() != ".mp4":
        raise _fail(f"-o {out}: the video is always MP4; use a .mp4 name or none.")


def _check_sources(
    out: Path, images: list[Path], music: Path | None = None, logo: Logo | None = None
) -> None:
    """Stops ``render`` and ``make`` before any work when the video would replace a source.

    Raises:
        typer.Exit: See `outreel_studio.render.check_output` (status 1).
    """
    extras = [music, logo.path if logo is not None else None]
    try:
        check_output(out, [*images, *(path for path in extras if path is not None)])
    except ValueError as e:
        raise _fail(str(e)) from e


def _warn_length(out: Path, platform: Platform | None) -> None:
    """Logs a warning when a finished video is longer than its platform's limit."""
    if platform is None:
        return
    info = ffmpeg.video_info(out)
    warning = length_warning(info.seconds, platform) if info is not None else None
    if warning:
        logger.warning("%s: %s", out, warning)


def _render(
    script: Script,
    images: list[Path],
    out: Path,
    music: Path | None,
    keep_work: bool,
    aspect: Aspect,
    use_cache: bool = True,
    logo: Logo | None = None,
    label: str = "",
) -> None:
    """Renders the video (with its subtitles and cover) and writes the post text next to it.

    Args:
        script: The script to render.
        images: Product photos and clips, by index.
        out: Destination video file.
        music: Optional background music.
        keep_work: Keep the intermediate files.
        aspect: Output aspect ratio.
        use_cache: Reuse and store per-scene voiceovers.
        logo: Optional brand logo.
        label: Optional AI disclosure.

    Raises:
        typer.Exit: The script does not fit the images, or the voiceover or ffmpeg
            failed (status 1, one line on stderr).
    """
    try:
        render(
            script,
            images,
            out,
            music=music,
            keep_work=keep_work,
            aspect=aspect,
            use_cache=use_cache,
            logo=logo,
            label=label,
        )
    except ValueError as e:
        raise _fail(str(e)) from e
    except RuntimeError as e:
        raise _fail(f"Render failed: {_reason(e)}") from e
    typer.echo(f"Video: {out}")
    typer.echo(f"Subtitles: {srt_path(out)}")
    typer.echo(f"Cover: {cover_path(out)}")
    typer.echo(f"Caption: {_write_post(script, out, label)}")


def _write_post(script: Script, out: Path, label: str) -> Path:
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


def _show_plan(
    script: Script, images: list[Path], aspect: Aspect, platform: Platform | None
) -> None:
    """Prints the scene table, the output size and the estimated length; nothing is rendered.

    Args:
        script: The script, with any overrides applied.
        images: Product photos and clips, by index.
        aspect: Output aspect ratio.
        platform: Platform whose length limit the estimate is compared with.

    Raises:
        typer.Exit: The script does not fit the images, or its rate cannot be read
            (status 1).
    """
    try:
        plans = plan_scenes(script, images)
    except ValueError as e:
        raise _fail(str(e)) from e
    table = Table("Scene", "Image", "Headline", "Words", "Est. s")
    for column in (0, 3, 4):
        table.columns[column].justify = "right"
    for p in plans:
        table.add_row(
            str(p.index),
            Text(
                f"{p.image.name} ({describe_clip(p.image, p.seconds)})"
                if is_clip(p.image)
                else p.image.name
            ),
            Text(p.headline or "-"),
            str(p.words),
            f"{p.seconds:.1f}",
        )
    Console().print(table)
    layout = layout_for(aspect)
    typer.echo(f"Output: {aspect.value}, {layout.width}x{layout.height}")
    total = sum(p.seconds for p in plans)
    typer.echo(
        f"Estimated total: {total:.1f} s ({len(plans)} scenes, {script.voice} at {script.rate})"
    )
    warning = length_warning(total, platform) if platform is not None else None
    if warning:
        logger.warning("Estimated length: %s", warning)
    logger.info("Dry run: nothing was rendered.")


def _show_version(value: bool) -> None:
    """Prints ``outreel-studio X.Y.Z`` and exits when ``--version`` is given.

    Runs eagerly, before settings are loaded, so it works without a valid setup.

    Args:
        value: Whether ``--version`` was passed.

    Raises:
        typer.Exit: Always (status 0) when ``value`` is true.
    """
    if value:
        typer.echo(f"outreel-studio {importlib.metadata.version('outreel-studio')}")
        raise typer.Exit(0)


@app.callback()
def _main(
    log_level: Annotated[
        LogLevel | None,
        typer.Option(
            "--log-level",
            "-v",
            help="Logging level, in any letter case (default: $OUTREEL_LOG_LEVEL or INFO).",
            show_default=False,
            case_sensitive=False,
        ),
    ] = None,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Show the version and exit.",
            callback=_show_version,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Product brief + photos -> promo video (9:16, 1:1 or 16:9)."""
    try:
        settings = load_settings()
    except SettingsError as e:
        echo_error(str(e), logger)
        raise typer.Exit(code=1) from e
    configure_logging(log_level or settings.log_level, settings.log_format)


def _write_variants(product: Product, count: int, folder: Path) -> list[Path]:
    """Generates ``count`` hook variants in one LLM call and saves them.

    Args:
        product: The product brief.
        count: How many variants.
        folder: Where ``script.v1.json`` … ``script.vN.json`` go; created if missing.

    Returns:
        The written files, in variant order.

    Raises:
        typer.Exit: ``config/llm.toml`` is missing or invalid, or no model could write
            valid variants (status 1).
    """
    try:
        scripts = generate_variants(product, count)
    except (ConfigError, LLMError, ValueError) as e:
        raise _fail(str(e)) from e
    folder.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for number, variant in enumerate(scripts, start=1):
        path = folder / f"script.v{number}.json"
        variant.save(path)
        hook = variant.scenes[0].text
        logger.info("Variant %d hook: %s", number, hook)
        typer.echo(f"Script: {path}")
        paths.append(path)
    return paths


def _is_url(source: str) -> bool:
    """Whether a ``brief`` source is a URL rather than a file path."""
    return "://" in source


def _read_text(source: str) -> str:
    """Reads a pasted description for ``brief``.

    Raises:
        typer.Exit: The file cannot be read as UTF-8 text (status 1).
    """
    try:
        return webpage.read_text(Path(source))
    except (OSError, UnicodeDecodeError) as e:
        raise _fail(f"Cannot read {source}: {e}") from e


def _draft_brief(text: str, source: str) -> Product:
    """Asks the LLM for a brief.

    Raises:
        typer.Exit: ``config/llm.toml`` is missing or invalid, no model could write a
            valid brief, or the text names no product (status 1).
    """
    try:
        return generate_brief(text, source)
    except (ConfigError, LLMError, ValueError) as e:
        raise _fail(str(e)) from e


@app.command("brief")
def brief_cmd(
    source: Annotated[
        str,
        typer.Argument(
            help="A public product page (http/https URL) or a UTF-8 text file with a pasted "
            "description.",
            show_default=False,
        ),
    ],
    out: Annotated[
        Path | None,
        typer.Option(
            "-o",
            "--out",
            help="Folder for product.json and the photos (required for a URL; default for a "
            "file: the file's folder).",
            show_default=False,
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Overwrite an existing product.json and, for a URL, photos named "
            "img_1.jpg … img_6.webp.",
        ),
    ] = False,
) -> None:
    """Draft product.json from a product page or pasted text with the LLM set for product_brief.

    For a URL, the page and up to 6 product photos (og:image, JSON-LD product image,
    large <img>) are downloaded; only public http/https addresses are fetched. The LLM
    fills the brief only from the text. Review and edit product.json before writing a
    script.
    """
    if _is_url(source) and out is None:
        raise typer.BadParameter("-o/--out is required when SOURCE is a URL.", param_hint="-o")
    folder = out if out is not None else Path(source).parent
    target = folder / "product.json"
    if target.exists() and not force:
        raise _fail(f"{target} already exists; use --force to overwrite it.")
    if _is_url(source) and not force:
        taken = webpage.photo_paths(folder)
        if taken:
            names = ", ".join(path.name for path in taken)
            raise _fail(
                f"{folder} already has {names}, which the downloaded photos could replace; "
                "move them or use --force."
            )
    images: list[Path] = []
    if not _is_url(source):
        product = _draft_brief(_read_text(source), source)
    else:
        try:
            with webpage.open_client() as client:
                page = webpage.fetch_page(source, client)
                product = _draft_brief(page.text, source)
                folder.mkdir(parents=True, exist_ok=True)
                images = webpage.download_images(page.image_urls, folder, client)
        except webpage.FetchError as e:
            raise _fail(str(e)) from e
    product = product.model_copy(update={"images": [p.name for p in images]})
    folder.mkdir(parents=True, exist_ok=True)
    product.save(target)
    for image in images:
        typer.echo(f"Image: {image}")
    typer.echo(f"Brief: {target}")
    if not images:
        logger.warning(
            "No product photos were saved; add photos to %s and list them in images.", folder
        )


@app.command()
def script(
    brief: BriefArg,
    out: Annotated[
        Path | None,
        typer.Option(
            "-o",
            "--out",
            help="script.json; with --variants above 1, the folder for script.v1.json … "
            "(default: next to the brief).",
            show_default=False,
        ),
    ] = None,
    variants: Annotated[
        int,
        typer.Option(
            "--variants",
            min=1,
            max=MAX_VARIANTS,
            help="How many scripts to write, each with a different hook and angle.",
        ),
    ] = 1,
) -> None:
    """Write a script with the LLM set for video_script in config/llm.toml.

    Review and edit it before rendering. --variants N (2 to 5) asks for N scripts in one
    call and writes script.v1.json to script.vN.json instead of script.json.
    """
    product, _ = _load_product(brief)
    if variants == 1:
        _write_script(product, out or brief.with_name("script.json"))
    else:
        _write_variants(product, variants, out or brief.parent)


@app.command("preview")
def preview_cmd(
    brief: BriefArg,
    script: Annotated[Path, typer.Argument(help="script.json", show_default=False)],
    out: Annotated[
        Path | None,
        typer.Option("-o", "--out", help="preview.jpg (default: next to the brief)."),
    ] = None,
    aspect: AspectOpt = None,
    platform: PlatformOpt = None,
    logo: LogoOpt = None,
    logo_corner: LogoCornerOpt = None,
    logo_opacity: LogoOpacityOpt = None,
    no_logo: NoLogoOpt = False,
    ai_label: AiLabelOpt = None,
) -> None:
    """Write one JPG with the frame of every scene, for a quick review.

    Each frame has its headline, the logo and the AI label, as in the video;
    subtitles are left out. No voiceover or video is made and no network is needed.
    """
    options = _logo_options(logo, logo_corner, logo_opacity, no_logo)
    if out is not None and out.suffix and out.suffix.lower() not in (".jpg", ".jpeg"):
        raise _fail(f"-o {out}: the preview is always a JPG; use a .jpg name or none.")
    product, images = _load_product(brief)
    brand = _load_logo(product, brief, options)
    loaded = _load_script(script)
    sheet = out or brief.with_name("preview.jpg")
    try:
        check_preview_output(sheet, [brief, script])
        preview(
            loaded,
            images,
            sheet,
            aspect=pick_aspect(aspect, platform),
            logo=brand,
            label=product.ai_label if ai_label is None else ai_label,
        )
    except ValueError as e:
        raise _fail(str(e)) from e
    except RuntimeError as e:
        raise _fail(f"Preview failed: {_reason(e)}") from e
    except OSError as e:
        raise _fail(f"Cannot write {sheet}: {e.strerror or e}.") from e
    typer.echo(f"Preview: {sheet}")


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
    voice: VoiceOpt = None,
    rate: RateOpt = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Check the brief, script and images and print the scene plan with an "
            "estimated length; no voiceover or video is made.",
        ),
    ] = False,
    aspect: AspectOpt = None,
    platform: PlatformOpt = None,
    no_cache: NoCacheOpt = False,
    logo: LogoOpt = None,
    logo_corner: LogoCornerOpt = None,
    logo_opacity: LogoOpacityOpt = None,
    no_logo: NoLogoOpt = False,
    ai_label: AiLabelOpt = None,
) -> None:
    """Render a video from a brief and a (reviewed) script.

    --voice and --rate replace the script's voice settings for this run; script.json is
    not changed. --dry-run estimates each scene at about 2.6 words per second, scaled by
    the rate, plus the pause after each scene. Each scene's voiceover is cached, so a
    re-render only speaks scenes whose text, voice or rate changed (--no-cache skips it).
    """
    options = _logo_options(logo, logo_corner, logo_opacity, no_logo)
    _check_video_out(out)
    product, images = _load_product(brief)
    brand = _load_logo(product, brief, options)
    track = _load_music(music, product)
    video = out or brief.with_name("video.mp4")
    _check_sources(video, images, track, brand)
    loaded = _override_voice(_load_script(script), voice, rate)
    if dry_run:
        _show_plan(loaded, images, pick_aspect(aspect, platform), platform)
        return
    _render(
        loaded,
        images,
        video,
        track,
        keep_work,
        pick_aspect(aspect, platform),
        use_cache=not no_cache,
        logo=brand,
        label=product.ai_label if ai_label is None else ai_label,
    )
    _warn_length(video, platform)


@dataclass(frozen=True)
class _Outcome:
    """What happened to one batch job.

    Attributes:
        job: The job.
        status: ``rendered``, ``skipped`` or ``failed``.
        reason: Why it was skipped or failed; empty when rendered.
    """

    job: Job
    status: str
    reason: str = ""


def _reason(error: Exception) -> str:
    """One line describing why a batch job failed.

    A Pydantic validation error is reduced to its first error's location and message;
    a multi-line message (such as the image check's list) is joined onto one line.
    """
    if isinstance(error, ValidationError):
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "file"
        more = f" (+{error.error_count() - 1} more)" if error.error_count() > 1 else ""
        return f"invalid {error.title}: {where}: {first['msg']}{more}"
    lines = [line.strip() for line in str(error).splitlines() if line.strip()]
    return " ".join(lines) or type(error).__name__


_T = TypeVar("_T")


class _NotUtf8Error(ValueError):
    """A batch job's brief or script is not UTF-8 text."""


def _load_for_job(load: Callable[[Path], _T], path: Path) -> _T:
    """Loads a batch job's brief or script, naming the file if it is not UTF-8 text.

    Raises:
        _NotUtf8Error: The file is not UTF-8 text; the message is one line.
    """
    try:
        return load(path)
    except UnicodeDecodeError as e:
        raise _NotUtf8Error(_not_utf8(path)) from e


def _render_job(
    job: Job,
    aspect: Aspect,
    use_cache: bool,
    options: LogoOptions,
    music: Path | None,
    ai_label: str | None,
) -> _Outcome:
    """Loads, checks and renders one batch job; any error becomes a ``failed`` outcome.

    Args:
        job: The brief, script and output video.
        aspect: Output aspect ratio.
        use_cache: Reuse and store per-scene voiceovers.
        options: The logo options.
        music: The ``--music`` file or folder, if given.
        ai_label: The ``--ai-label``, if given.

    Returns:
        ``rendered``, or ``failed`` with the reason.
    """
    try:
        product = _load_for_job(Product.load, job.brief)
        images = [(job.brief.parent / p).resolve() for p in product.images]
        for warning in check_media(images):
            logger.warning("%s: %s", job.brief, warning)
        logo = _find_logo(product, job.brief, options)
        script = _load_for_job(Script.load, job.script)
        track = pick_music(music, product.name) if music is not None else None
        label = product.ai_label if ai_label is None else ai_label
        logger.info("Rendering %s -> %s", job.script, job.out)
        render(
            script,
            images,
            job.out,
            music=track,
            keep_work=False,
            aspect=aspect,
            use_cache=use_cache,
            logo=logo,
            label=label,
        )
        _write_post(script, job.out, label)
    except Exception as e:  # one failed video must not stop the batch
        reason = _reason(e)
        logger.error("Failed %s: %s", job.script, reason)
        logger.debug("Traceback for %s", job.script, exc_info=True)
        return _Outcome(job, "failed", reason)
    return _Outcome(job, "rendered")


def _show_summary(outcomes: list[_Outcome], root: Path) -> None:
    """Prints one row per job and the totals to stdout."""
    styles = {"rendered": "green", "skipped": "dim", "failed": "red"}
    table = Table("Status", "Script", "Video", "Reason")
    for o in outcomes:
        table.add_row(
            Text(o.status, style=styles[o.status]),
            Text(str(o.job.script.relative_to(root))),
            Text(str(o.job.out.relative_to(root))),
            Text(o.reason or "-"),
        )
    Console().print(table)
    counts = {s: sum(o.status == s for o in outcomes) for s in styles}
    typer.echo(
        f"Rendered {counts['rendered']}, skipped {counts['skipped']}, failed {counts['failed']}."
    )


@app.command()
def batch(
    folder: Annotated[
        Path,
        typer.Argument(
            help="Folder searched (with its subfolders) for product.json files.",
            exists=True,
            file_okay=False,
            show_default=False,
        ),
    ],
    aspect: AspectOpt = None,
    platform: PlatformOpt = None,
    jobs: Annotated[
        int, typer.Option("--jobs", "-j", min=1, help="How many videos to render at once.")
    ] = 1,
    force: Annotated[
        bool,
        typer.Option("--force", help="Render even when a video is newer than its inputs."),
    ] = False,
    no_cache: NoCacheOpt = False,
    music: MusicOpt = None,
    logo: LogoOpt = None,
    logo_corner: LogoCornerOpt = None,
    logo_opacity: LogoOpacityOpt = None,
    no_logo: NoLogoOpt = False,
    ai_label: AiLabelOpt = None,
) -> None:
    """Render every reviewed script under a folder, each next to its brief.

    Each product.json with a script.json renders to video.mp4, and each script.vN.json
    (hook variants) to video.vN.mp4, in the brief's folder, with .srt subtitles, a
    .cover.jpg image and a caption file beside it. A video newer than its brief, script
    and images (and with its .srt, .cover.jpg and the same logo, music and AI label) is
    skipped unless --force. A failed video does not stop the others; a table of rendered,
    skipped and failed videos is printed at the end, and the exit status is 1 if any
    failed. Scripts that would write the same video (script.v1.json and script.v01.json)
    are not rendered and are reported as failed.
    """
    options = _logo_options(logo, logo_corner, logo_opacity, no_logo)
    if logo is not None:
        try:
            check_logo(logo)
        except ImageCheckError as e:
            raise _fail(str(e)) from e
    if music is not None:
        try:
            check_music(music)
        except MusicError as e:
            raise _fail(str(e)) from e
    wanted = pick_aspect(aspect, platform)
    scanned = scan(folder)
    if not scanned.order:
        raise _fail(f"No product.json with a script.json or script.vN.json under {folder}.")
    outcomes: dict[Job, _Outcome] = {
        clash.job: _Outcome(clash.job, "failed", clash.reason) for clash in scanned.clashes
    }
    found = scanned.jobs
    todo: list[Job] = []
    for job in found:
        try:
            check_output(job.out, inputs(job))
        except ValueError as e:
            logger.error("Failed %s: %s", job.script, e)
            outcomes[job] = _Outcome(job, "failed", str(e))
            continue
        if not force and is_up_to_date(job, wanted, options, music, ai_label):
            logger.info("Up to date: %s", job.out)
            _warn_length(job.out, platform)
            outcomes[job] = _Outcome(job, "skipped", "up to date")
        else:
            todo.append(job)
    logger.info(
        "%d of %d videos to render, %d at a time", len(todo), len(found), min(jobs, len(todo))
    )
    if todo:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            done = pool.map(
                lambda job: _render_job(job, wanted, not no_cache, options, music, ai_label), todo
            )
            for outcome in done:
                outcomes[outcome.job] = outcome
                if outcome.status == "rendered":
                    typer.echo(f"Video: {outcome.job.out}")
                    _warn_length(outcome.job.out, platform)
    ordered = [outcomes[job] for job in scanned.order]
    _show_summary(ordered, folder)
    if any(o.status == "failed" for o in ordered):
        raise typer.Exit(code=1)


@app.command()
def make(
    brief: BriefArg,
    out: Annotated[
        Path | None,
        typer.Option("-o", "--out", help="video.mp4 (default: next to the brief)."),
    ] = None,
    music: MusicOpt = None,
    voice: VoiceOpt = None,
    rate: RateOpt = None,
    aspect: AspectOpt = None,
    platform: PlatformOpt = None,
    no_cache: NoCacheOpt = False,
    logo: LogoOpt = None,
    logo_corner: LogoCornerOpt = None,
    logo_opacity: LogoOpacityOpt = None,
    no_logo: NoLogoOpt = False,
    ai_label: AiLabelOpt = None,
) -> None:
    """Script + render in one go (no review step).

    --voice and --rate replace the script's voice settings for this run; the saved
    script.json keeps the generated values.
    """
    options = _logo_options(logo, logo_corner, logo_opacity, no_logo)
    _check_video_out(out)
    product, images = _load_product(brief)
    brand = _load_logo(product, brief, options)
    track = _load_music(music, product)
    video = out or brief.with_name("video.mp4")
    _check_sources(video, images, track, brand)
    generated = _write_script(product, brief.with_name("script.json"))
    generated = _override_voice(generated, voice, rate)
    _render(
        generated,
        images,
        video,
        track,
        keep_work=False,
        aspect=pick_aspect(aspect, platform),
        use_cache=not no_cache,
        logo=brand,
        label=product.ai_label if ai_label is None else ai_label,
    )
    _warn_length(video, platform)


@app.command()
def voices(
    locale: Annotated[
        str | None,
        typer.Option(
            "--locale",
            help="Only this locale (en-US) or language (en); case is ignored.",
            show_default=False,
        ),
    ] = None,
    gender: Annotated[
        Gender | None,
        typer.Option(
            "--gender", help="Only this gender.", case_sensitive=False, show_default=False
        ),
    ] = None,
) -> None:
    """List the Edge TTS voices for --voice and script.json's voice (needs network)."""
    try:
        found = filter_voices(fetch_voices(), locale, gender)
    except VoiceListError as e:
        raise _fail(str(e)) from e
    if not found:
        raise _fail("No Edge TTS voices match the given --locale and --gender.")
    table = Table("Voice", "Gender", "Locale", "Personalities")
    table.columns[0].no_wrap = True
    for v in found:
        tag = v.get("VoiceTag") or {}
        table.add_row(
            Text(v["ShortName"]),
            Text(v["Gender"]),
            Text(v["Locale"]),
            Text(", ".join(tag.get("VoicePersonalities", []))),
        )
    Console().print(table)
    logger.info("%d voices", len(found))


if __name__ == "__main__":
    app()
