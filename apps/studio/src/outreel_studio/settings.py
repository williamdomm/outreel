"""Studio settings (``OUTREEL_*``) and the subtitle font lookup.

libass, which burns the subtitles into the video, is given a fonts folder and a font family
name. When the family is not in that folder, libass substitutes another font (through
fontconfig on Linux), so the video still renders but looks different. `check_font` finds
that case before rendering and logs a warning.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from PIL import ImageFont
from pydantic_settings import BaseSettings, SettingsConfigDict

from .voicecache import default_cache_dir

logger = logging.getLogger(__name__)

DEFAULT_FONT = "Arial Black"
"""Subtitle and headline font family used when ``OUTREEL_SUBTITLE_FONT`` is unset."""

FONT_SUFFIXES = frozenset({".ttf", ".otf", ".ttc", ".otc"})
"""File extensions searched for fonts."""

_FONTS_DIRS = {
    "darwin": Path("/System/Library/Fonts/Supplemental"),
    "linux": Path("/usr/share/fonts"),
    "win32": Path("C:/Windows/Fonts"),
}


def default_fonts_dir(platform: str | None = None) -> Path:
    """Returns the system fonts folder for a platform.

    Args:
        platform: A `sys.platform` value; the running platform when ``None``.

    Returns:
        ``/System/Library/Fonts/Supplemental`` on macOS, ``C:/Windows/Fonts`` on Windows and
        ``/usr/share/fonts`` on Linux and every other platform.
    """
    platform = sys.platform if platform is None else platform
    if platform.startswith("linux"):
        platform = "linux"
    return _FONTS_DIRS.get(platform, _FONTS_DIRS["linux"])


class StudioSettings(BaseSettings):
    """Studio settings read from ``OUTREEL_*`` environment variables or ``.env``.

    Attributes:
        fonts_dir: Folder libass searches for the subtitle font (``OUTREEL_FONTS_DIR``);
            the platform's system fonts folder when unset (see `default_fonts_dir`).
        subtitle_font: Font family of the subtitles and headlines (``OUTREEL_SUBTITLE_FONT``).
        cache_dir: Folder of the per-scene voiceover cache (``OUTREEL_CACHE_DIR``); the
            platform's user cache folder when unset (see
            `outreel_studio.voicecache.default_cache_dir`).
    """

    model_config = SettingsConfigDict(
        env_prefix="OUTREEL_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    fonts_dir: Path | None = None
    subtitle_font: str = DEFAULT_FONT
    cache_dir: Path | None = None

    def resolved_fonts_dir(self) -> Path:
        """Returns `fonts_dir`, or the platform default when it is unset."""
        return self.fonts_dir if self.fonts_dir is not None else default_fonts_dir()

    def resolved_cache_dir(self) -> Path:
        """Returns `cache_dir`, or the platform's user cache folder when it is unset."""
        return self.cache_dir if self.cache_dir is not None else default_cache_dir()


def _key(name: str) -> str:
    """Normalises a font or file name for comparison: lower case, no spaces, ``_`` or ``-``."""
    return "".join(c for c in name.lower() if c.isalnum())


def _names(path: Path) -> set[str]:
    """Returns the normalised family and family-with-style names stored in a font file."""
    try:
        family, style = ImageFont.truetype(str(path), 12).getname()
    except (OSError, ValueError):
        return set()
    return {_key(family or ""), _key(f"{family} {style}")}


def find_font(fonts_dir: Path, family: str) -> Path | None:
    """Finds a font file of a family in a folder and its subfolders.

    A file whose name matches the family (``Arial Black.ttf``, ``Arial_Black.ttf``) is taken
    first; otherwise each font file's family name is read with Pillow (``ariblk.ttf``).

    Args:
        fonts_dir: Folder to search.
        family: Font family name, e.g. ``"Arial Black"``, or one with its style, e.g.
            ``"Arial Bold"``.

    Returns:
        The first matching file, or ``None`` when the folder is missing or has no match.
    """
    if not fonts_dir.is_dir():
        return None
    files = sorted(p for p in fonts_dir.rglob("*") if p.suffix.lower() in FONT_SUFFIXES)
    wanted = _key(family)
    for path in files:
        if _key(path.stem) == wanted:
            return path
    for path in files:
        if wanted in _names(path):
            return path
    return None


def check_font(fonts_dir: Path, family: str) -> Path | None:
    """Looks up the subtitle font and logs a warning when it cannot be found.

    Args:
        fonts_dir: Folder libass will search.
        family: Subtitle font family.

    Returns:
        The font file, or ``None`` (libass then substitutes another font).
    """
    path = find_font(fonts_dir, family)
    if path is None:
        logger.warning(
            "Subtitle font %r not found in %s; libass will substitute another font. "
            "Set OUTREEL_FONTS_DIR to a folder that holds it, or OUTREEL_SUBTITLE_FONT "
            "to an installed font.",
            family,
            fonts_dir,
        )
    else:
        logger.debug("Subtitle font %r: %s", family, path)
    return path
