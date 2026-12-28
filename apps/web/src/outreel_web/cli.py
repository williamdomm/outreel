"""Command line: ``outreel-web`` starts the interface and opens it in the browser."""

from __future__ import annotations

import importlib.metadata
import logging
import socket
import threading
import webbrowser
from typing import Annotated

import typer
import uvicorn

from outreel_agent.settings import load_agent_settings
from outreel_llm import configure_logging, echo_error
from outreel_llm.settings import SettingsError, load_settings

from .app import create_app

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
"""The only address served: there is no login, so nobody else may reach it."""

app = typer.Typer(name="outreel-web", add_completion=False)


def _show_version(value: bool) -> None:
    """Prints ``outreel-web X.Y.Z`` and exits when ``--version`` is given."""
    if value:
        typer.echo(f"outreel-web {importlib.metadata.version('outreel-web')}")
        raise typer.Exit(0)


def _port_taken(port: int) -> bool:
    """Whether something answers on the port already."""
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((HOST, port)) == 0


@app.command()
def main(
    port: Annotated[int, typer.Option(min=1024, max=65535, help="Port to listen on.")] = 8321,
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open the page in your browser.")
    ] = True,
    version: Annotated[
        bool,
        typer.Option(
            "--version", help="Show the version and exit.", callback=_show_version, is_eager=True
        ),
    ] = False,
) -> None:
    """Start the web interface on this computer. Stop it with Ctrl+C.

    It uses the same .env, lead store and files as the other commands, and only this computer
    can reach it.
    """
    try:
        settings = load_settings()
        load_agent_settings()
    except SettingsError as e:
        echo_error(str(e), logger)
        raise typer.Exit(code=1) from e
    configure_logging(settings.log_level, settings.log_format)
    url = f"http://localhost:{port}"
    if _port_taken(port):
        echo_error(f"Port {port} is in use. Is Outreel open at {url}? Else use --port.", logger)
        raise typer.Exit(code=1)
    typer.echo(f"Outreel: {url} (stop with Ctrl+C)")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(create_app(), host=HOST, port=port, log_config=None, access_log=False)
