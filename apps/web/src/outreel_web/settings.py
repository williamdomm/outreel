"""Web settings (``OUTREEL_*`` environment variables or ``.env``)."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_PROJECTS = Path("data/projects")
"""Folder of the video projects when ``OUTREEL_PROJECTS_DIR`` is unset."""


class WebSettings(BaseSettings):
    """Settings of the web interface.

    Attributes:
        projects_dir: Folder with one subfolder per video project
            (``OUTREEL_PROJECTS_DIR``); a relative path is taken from the working directory.
    """

    model_config = SettingsConfigDict(
        env_prefix="OUTREEL_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    projects_dir: Path = DEFAULT_PROJECTS
