"""What every page needs: templates, language, messages and the shared services."""

from __future__ import annotations

import json
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from .i18n import LANGUAGES, Translate, pick_language, translator
from .jobs import JobRunner
from .outreach import demo_project, open_store
from .projects import Project, Projects

LANGUAGE_COOKIE = "outreel_language"
FLASH_COOKIE = "outreel_message"
MAX_FLASH_BYTES = 2500
"""Longest message; browsers drop a cookie of more than 4 KB."""

_TEMPLATES = Jinja2Templates(
    env=Environment(
        loader=PackageLoader("outreel_web", "templates"),
        autoescape=select_autoescape(),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
)


def _local(moment: datetime) -> datetime:
    """A stored UTC time in this computer's time zone."""
    return moment.replace(tzinfo=UTC).astimezone()


_TEMPLATES.env.filters["local"] = _local


@dataclass(frozen=True)
class Services:
    """What the routes share.

    Attributes:
        projects: The video projects.
        jobs: Background work.
    """

    projects: Projects
    jobs: JobRunner


def services(request: Request) -> Services:
    """The services of the running app."""
    found: Services = request.app.state.services
    return found


Shared = Annotated[Services, Depends(services)]


def language(request: Request) -> str:
    """The language of the page being answered."""
    return pick_language(
        request.cookies.get(LANGUAGE_COOKIE), request.headers.get("accept-language")
    )


def translate(request: Request) -> Translate:
    """The function that translates texts for this request."""
    return translator(language(request))


T = Annotated[Translate, Depends(translate)]


def page(request: Request, template: str, status: int = 200, **values: object) -> HTMLResponse:
    """Renders a template in the reader's language, with a waiting message if there is one."""
    code = language(request)
    context = {
        "t": translator(code),
        "lang": code,
        "languages": LANGUAGES,
        "path": request.url.path,
        "flash": _read_flash(request.cookies.get(FLASH_COOKIE)),
        **values,
    }
    response = _TEMPLATES.TemplateResponse(request, template, context, status_code=status)
    if request.cookies.get(FLASH_COOKIE):
        response.delete_cookie(FLASH_COOKIE)
    return response


def _read_flash(cookie: str | None) -> tuple[str, str] | None:
    """Reads the message of the previous request: its kind (``ok`` or ``error``) and text."""
    try:
        kind, text = json.loads(urlsafe_b64decode(cookie or ""))
    except (TypeError, ValueError):
        return None
    return ("error" if kind == "error" else "ok"), str(text)


def go(url: str, message: str = "", *, error: bool = False) -> Response:
    """Redirects after a form, with a message for the next page."""
    response = RedirectResponse(url, status_code=303)
    if message:
        short = message.encode()[:MAX_FLASH_BYTES].decode(errors="ignore")
        value = json.dumps(["error" if error else "ok", short], ensure_ascii=False).encode()
        cookie = urlsafe_b64encode(value).decode()
        response.set_cookie(FLASH_COOKIE, cookie, httponly=True, samesite="strict", max_age=60)
    return response


def find_project(key: str, shared: Shared) -> Project:
    """The project named in the URL: a video, or a lead's demo (``lead-<id>``).

    Raises:
        HTTPException: There is none (404).
    """
    number = key.removeprefix("lead-")
    if number != key and number.isascii() and number.isdigit():
        with open_store() as store:
            try:
                project = demo_project(store, store.get(int(number)))
            except LookupError as exc:
                raise HTTPException(404) from exc
        found = project if project.exists else None
    else:
        found = shared.projects.get(key)
    if found is None:
        raise HTTPException(404)
    return found


ProjectPath = Annotated[Project, Depends(find_project)]


def static_folder() -> Path:
    """The folder with the style sheet and script."""
    return Path(__file__).parent / "static"
