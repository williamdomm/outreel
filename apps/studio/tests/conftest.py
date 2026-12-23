"""Shared fixtures: no API keys, no config override and a scratch working directory."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageFont
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from outreel_llm import LLM
from outreel_studio import ffmpeg

KEY_VARS = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Runs every test in an empty folder with no keys, so no real LLM can be reached.

    The voiceover cache points into ``tmp_path`` so no test reads or fills the user's cache.
    """
    for var in (
        *KEY_VARS,
        "OUTREEL_LLM_CONFIG",
        "OUTREEL_LOG_LEVEL",
        "OUTREEL_LOG_FORMAT",
        "OUTREEL_FONTS_DIR",
        "OUTREEL_SUBTITLE_FONT",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OUTREEL_CACHE_DIR", str(tmp_path / "cache"))
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)


@pytest.fixture
def write_tone() -> Callable[[Path], Path]:
    """Writes a 0.2 s sine tone in the format of the file's suffix; returns the path."""

    def write(path: Path) -> Path:
        ffmpeg.run(["-f", "lavfi", "-i", "sine=duration=0.2", str(path)])
        return path

    return write


@pytest.fixture
def write_clip() -> Callable[..., Path]:
    """Writes a 1 s clip, red then blue from 0.5 s, with a loud tone as its sound."""

    def write(path: Path, size: str = "640x480") -> Path:
        args: list[str] = []
        for source in (f"color=red:s={size}:r=30:d=0.5", f"color=blue:s={size}:r=30:d=0.5"):
            args += ["-f", "lavfi", "-i", source]
        args += ["-f", "lavfi", "-i", "sine=frequency=3000:duration=1", "-filter_complex"]
        args += ["[0:v][1:v]concat[v]", "-map", "[v]", "-map", "2:a", str(path)]
        ffmpeg.run(args)
        return path

    return write


@pytest.fixture
def write_hdr_clip() -> Callable[..., Path]:
    """Writes a 0.4 s 10-bit BT.2020 clip, (200, 60, 40) on the left and 119 grey on the right.

    ``size`` is its width and height, both even.

    ``transfer`` is ``arib-std-b67`` (HLG) or ``smpte2084`` (PQ); white is at 203 nits.
    Without ``tagged``, the clip names only its transfer function.
    """

    def write(
        path: Path,
        transfer: str = "arib-std-b67",
        tagged: bool = True,
        size: tuple[int, int] = (640, 480),
    ) -> Path:
        picture = path.with_suffix(".png")
        image = Image.new("RGB", size, (200, 60, 40))
        image.paste((119, 119, 119), (size[0] // 2, 0, *size))
        image.save(picture)
        vf = (
            "format=gbrp,setparams=range=pc:colorspace=gbr:color_primaries=bt709:color_trc=bt709,"
            "zscale=t=linear:npl=203,format=gbrpf32le,"
            f"zscale=t={transfer}:p=bt2020:m=bt2020nc:r=tv:npl=203,format=yuv420p10le"
        )
        if not tagged:
            vf += ",setparams=colorspace=unknown:color_primaries=unknown"
        args = ["-loop", "1", "-i", str(picture), "-t", "0.4", "-r", "30", "-vf", vf]
        ffmpeg.run([*args, "-c:v", "libx265", "-x265-params", "log-level=error", str(path)])
        return path

    return write


@pytest.fixture
def aileron(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Makes the font bundled with Pillow the subtitle font, for tests that look at text.

    A CI machine may have no fonts at all, and libass then draws nothing.
    """
    font = ImageFont.load_default(20)
    assert isinstance(font, ImageFont.FreeTypeFont)
    folder = tmp_path / "fonts"
    folder.mkdir()
    (folder / "aileron.ttf").write_bytes(font.font_bytes)
    monkeypatch.setenv("OUTREEL_FONTS_DIR", str(folder))
    monkeypatch.setenv("OUTREEL_SUBTITLE_FONT", "Aileron")
    return folder


REPO_CONFIG = Path(__file__).resolve().parents[3] / "config" / "llm.toml"


def draft(image: int = 0) -> dict[str, Any]:
    """A script draft as a model would return it."""
    return {
        "title": "Bottle",
        "scenes": [{"text": "Stay cold all day.", "image": image, "headline": "Ice"}],
        "caption": "Meet the bottle.",
        "hashtags": ["bottle", "#cold drinks"],
    }


@pytest.fixture
def make_llm(tmp_path: Path) -> Callable[..., LLM]:
    """Builds gateways on a copy of the repo config whose every call a fake model serves.

    ``make(image, seen)`` returns a gateway whose fake model answers with `draft(image)`
    and appends the messages it receives to ``seen``. ``make(seen=..., outputs=[...])``
    answers the n-th call with ``outputs[n]`` (the last one once they run out) instead.
    The ledger lands in ``tmp_path``.
    """
    config = tmp_path / "config" / "llm.toml"
    config.parent.mkdir()
    shutil.copy(REPO_CONFIG, config)

    def make(
        image: int = 0,
        seen: list[list[ModelMessage]] | None = None,
        outputs: list[dict[str, Any]] | None = None,
    ) -> LLM:
        calls: list[int] = []

        def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            if seen is not None:
                seen.append(messages)
            calls.append(len(calls))
            args = outputs[min(len(calls), len(outputs)) - 1] if outputs else draft(image)
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, args)])

        return LLM.load(config, model_override=FunctionModel(reply))

    return make
