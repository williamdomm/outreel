"""The web application.

It is made for one operator on their own computer: it listens on the loopback address only and
has no login. A page on another site can still make a browser send requests to it, so the app
answers only for local host names and refuses forms that another origin submitted.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from outreel_agent.store import StoreBusyError

from . import routes_home, routes_leads, routes_videos
from .jobs import BusyError, JobRunner
from .projects import Projects
from .settings import WebSettings
from .web import Services, go, page, static_folder, translate

logger = logging.getLogger(__name__)

HOSTS = ["127.0.0.1", "localhost"]
"""Host names the app answers for; others could be a rebound DNS name."""

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def _same_origin(request: Request) -> bool:
    """Whether a request that changes something comes from our own pages.

    Browsers send ``Sec-Fetch-Site`` or at least ``Origin`` with every form; a client that
    sends neither is not a browser another site could misuse.
    """
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site in {"same-origin", "none"}
    origin = request.headers.get("origin")
    return origin is None or urlsplit(origin).netloc == request.headers.get("host")


def _back(request: Request) -> str:
    """The page a form was sent from, as a local path."""
    parts = urlsplit(request.headers.get("referer", ""))
    local = parts.netloc == request.headers.get("host") and parts.path.startswith("/")
    return parts.path if local and not parts.path.startswith("//") else "/"


def create_app(settings: WebSettings | None = None) -> FastAPI:
    """Builds the application.

    Args:
        settings: Web settings; read from the environment when ``None``.
    """
    settings = settings if settings is not None else WebSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.services = Services(Projects(settings.projects_dir.resolve()), JobRunner())
        yield
        app.state.services.jobs.close()

    app = FastAPI(
        title="Outreel", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method not in {"GET", "HEAD"} and not _same_origin(request):
            return PlainTextResponse("Refused: sent from another site.", status_code=403)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)

    async def refused(request: Request, exc: Exception) -> Response:
        if request.method in {"GET", "HEAD"}:
            return page(request, "error.html", 400, detail=str(exc))
        return go(_back(request), translate(request)(str(exc)), error=True)

    async def invalid(request: Request, exc: Exception) -> Response:
        return await refused(request, ValueError("Some fields are missing or not valid."))

    async def not_found(request: Request, exc: Exception) -> Response:
        status = exc.status_code if isinstance(exc, HTTPException | StarletteHTTPException) else 404
        return page(request, "error.html", status, detail="")

    async def broken(request: Request, exc: Exception) -> Response:
        detail = "Unexpected error; the terminal shows the details."
        return page(request, "error.html", 500, detail=detail)

    app.add_exception_handler(Exception, broken)
    for error in (ValueError, LookupError, BusyError, StoreBusyError):
        app.add_exception_handler(error, refused)
    app.add_exception_handler(RequestValidationError, invalid)
    app.add_exception_handler(StarletteHTTPException, not_found)
    app.mount("/static", StaticFiles(directory=static_folder()), name="static")
    for routes in (routes_home, routes_videos, routes_leads):
        app.include_router(routes.router)
    return app
