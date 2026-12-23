"""Make a sample video for one lead with Outreel Studio (FR-A5), in two steps.

`prepare_demo` builds ``product.json`` from the stored website data, downloads the product's
photos and has the LLM (task: ``video_script``) write ``script.json``. It stops there: a
person reviews both files (ADR-0006). `render_demo` then renders the reviewed script.

A demo shows the lead's own product and photos. It is a sample for that lead only: it is not
published or shown to anyone else.
"""

from __future__ import annotations

import logging
from pathlib import Path

import httpx2

from outreel_llm import LLM
from outreel_studio.footage import check_media
from outreel_studio.logo import LogoOptions, check_logo
from outreel_studio.models import Product, Script
from outreel_studio.render import check_output, render
from outreel_studio.scriptgen import generate_script
from outreel_studio.webpage import download_images

from .costs import reference
from .leads import SiteData
from .score import product_check
from .store import LeadRecord

logger = logging.getLogger(__name__)

DEMOS = "demos"
"""Folder next to the lead store that holds one folder per lead, named after its domain."""
BRIEF = "product.json"
SCRIPT = "script.json"
VIDEO = "video.mp4"


class DemoError(ValueError):
    """The demo cannot be prepared or rendered; the message says what to do."""


def demo_folder(store: Path, lead: LeadRecord) -> Path:
    """The folder of a lead's demo, e.g. ``data/demos/shop.example``.

    Args:
        store: The lead store file.
        lead: The lead.
    """
    return store.parent / DEMOS / lead.domain


def build_brief(lead: LeadRecord, site: SiteData, product: str) -> tuple[Product, list[str]]:
    """Builds a brief from the stored website data only; no LLM is involved.

    Args:
        lead: The lead.
        site: Its website data.
        product: The product to show; must be one the site names.

    Returns:
        The brief, without images, and the photo URLs to download: the product's own, or
        the page's when it has none.

    Raises:
        DemoError: No product is given, or the site does not name it.
    """
    if not product.strip():
        raise DemoError("No product to demo was picked; name one with --product.")
    try:
        name = product_check(site)(product.strip())
    except ValueError as exc:
        raise DemoError(f"Product {product!r} {exc}.") from exc
    found = next((item for item in site.products if item.name == name), None)
    about = found.description if found else ""
    if not about:
        about = f"{name}, sold by {lead.name}."
        if site.description:
            about += f" About the shop: {site.description}"
    urls = found.image_urls if found and found.image_urls else site.image_urls
    if not (found and found.image_urls) and urls:
        logger.warning(
            "The site lists no photos for %s; photos from the whole page are used. "
            "Check that they show it.",
            name,
        )
    return Product(name=name, description=about, price=found.price if found else ""), urls


def _load_brief(path: Path) -> Product:
    """Reads a brief.

    Raises:
        DemoError: It cannot be read or is not a valid brief.
    """
    try:
        return Product.load(path)
    except (OSError, ValueError) as exc:
        raise DemoError(f"Invalid product brief {path}: {exc}") from exc


def prepare_demo(
    lead: LeadRecord,
    site: SiteData,
    product: str,
    folder: Path,
    client: httpx2.Client,
    *,
    force: bool = False,
    llm: LLM | None = None,
) -> tuple[Path, Path]:
    """Writes the brief, photos and script of a lead's demo, for review.

    A brief left by a run that found no photos or could not write the script is used as it
    is, with the operator's changes.

    Args:
        lead: The lead.
        site: Its website data.
        product: The product to show.
        folder: The demo folder; created if missing.
        client: Client from `outreel_studio.webpage.open_client` with ``honour_robots=True``.
        force: Start over, replacing an existing brief, photos and script.
        llm: Gateway to use; loaded from ``config/llm.toml`` when ``None``.

    Returns:
        The brief and script files.

    Raises:
        DemoError: A script exists already, the product is not on the site, or there is no
            usable photo.
        outreel_llm.ConfigError: ``config/llm.toml`` is missing or invalid.
        outreel_llm.LLMError: No model could write a valid script.
    """
    brief_path, script_path = folder / BRIEF, folder / SCRIPT
    if script_path.exists() and not force:
        raise DemoError(
            f"{script_path} already exists; review it and use --render, or start over with --force."
        )
    if brief_path.exists() and not force:
        logger.info("Using the existing %s", brief_path)
        brief = _load_brief(brief_path)
    else:
        brief, urls = build_brief(lead, site, product)
        folder.mkdir(parents=True, exist_ok=True)
        script_path.unlink(missing_ok=True)  # it belongs to the brief being replaced
        images = download_images(urls, folder, client)
        brief = brief.model_copy(update={"images": [image.name for image in images]})
        brief.save(brief_path)
    if not brief.images:
        raise DemoError(
            f"No usable photos; add some to {folder}, list them under images in {BRIEF} "
            "and run this again."
        )
    _check_images(brief, folder)
    try:
        script = generate_script(brief, llm, reference=reference(lead))
    except ValueError as exc:
        if type(exc) is not ValueError:  # ConfigError has its own message
            raise
        raise DemoError(f"The script does not fit the photos: {exc}") from exc
    script.save(script_path)
    return brief_path, script_path


def _check_images(brief: Product, folder: Path) -> list[Path]:
    """Checks the brief's photos and clips and returns their paths.

    Raises:
        DemoError: One is missing or unreadable, or the demo video would overwrite it.
    """
    images = [(folder / name).resolve() for name in brief.images]
    try:
        for warning in check_media(images):
            logger.warning(warning)
        check_output(folder / VIDEO, images)
    except ValueError as exc:
        raise DemoError(str(exc)) from exc
    return images


def render_demo(folder: Path) -> tuple[Path, str]:
    """Renders the reviewed brief and script of a demo folder.

    Args:
        folder: The demo folder written by `prepare_demo`.

    Returns:
        The video, with subtitles and a cover image next to it, and the product's name.

    Raises:
        DemoError: The brief, script, photos or logo cannot be used, or rendering failed.
    """
    script_path = folder / SCRIPT
    if not script_path.exists():
        raise DemoError(f"No script at {script_path}; run the command without --render first.")
    brief = _load_brief(folder / BRIEF)
    images = _check_images(brief, folder)
    try:
        script = Script.load(script_path)
    except (OSError, ValueError) as exc:
        raise DemoError(f"Invalid script {script_path}: {exc}") from exc
    try:
        logo = LogoOptions().resolve(brief, folder)
        if logo is not None:
            for warning in check_logo(logo.path):
                logger.warning(warning)
        video = render(script, images, folder / VIDEO, logo=logo, label=brief.ai_label)
    except (ValueError, RuntimeError) as exc:
        raise DemoError(f"Render failed: {exc}") from exc
    return video, brief.name
