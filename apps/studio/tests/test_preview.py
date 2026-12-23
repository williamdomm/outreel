"""``outreel-studio preview``: the contact sheet, made with the bundled ffmpeg."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from outreel_studio import cli, tts
from outreel_studio.models import Scene, Script
from outreel_studio.preview import CAPTION_HEIGHT, GAP, make_sheet

runner = CliRunner()

RED, GREEN = (200, 40, 40), (40, 160, 60)


@pytest.fixture(autouse=True)
def setup(monkeypatch: pytest.MonkeyPatch, aileron: Path) -> None:
    """No log setup by the CLI, no speech, and no font of this machine."""

    def unreachable(*_args: object, **_kw: object) -> None:
        raise AssertionError("no voiceover may be made")

    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)
    monkeypatch.setattr(tts, "synthesize", unreachable)


@pytest.fixture
def product(tmp_path: Path, write_clip: Callable[..., Path]) -> tuple[Path, Path]:
    """A brief with a red photo, a green photo and a clip, and a script of five scenes."""
    folder = tmp_path / "product"
    folder.mkdir()
    for name, colour in (("a.png", RED), ("b.png", GREEN)):
        Image.new("RGB", (600, 600), colour).save(folder / name)
    write_clip(folder / "use.mp4")
    brief, script = folder / "product.json", folder / "script.json"
    data = {"name": "Bottle", "description": "Cold.", "images": ["a.png", "b.png", "use.mp4"]}
    brief.write_text(json.dumps(data), encoding="utf-8")
    scenes = [Scene(text="x", image=i, headline=h) for i, h in ((0, ""), (0, "Ice cold"), (1, ""))]
    Script(title="t", scenes=[*scenes, Scene(text="x", image=2), Scene(text="x")]).save(script)
    return brief, script


def _pixels(sheet: Path, cell: tuple[int, int], columns: int) -> Callable[[int, float, float], int]:
    """Returns a reader of one colour level at a relative place of a scene's picture."""
    with Image.open(sheet) as im:
        assert im.format == "JPEG"
        picture = im.convert("RGB")
    width, height = cell

    def at(scene: int, x: float, y: float, channel: int = 0) -> int:
        left = GAP + scene % columns * (width + GAP)
        top = GAP + scene // columns * (height + CAPTION_HEIGHT + GAP)
        pixel = picture.getpixel((left + int(x * width), top + int(y * height)))
        assert isinstance(pixel, tuple)
        return int(pixel[channel])

    return at


def test_preview_shows_every_scene(product: tuple[Path, Path]) -> None:
    brief, script = product
    before = {path: path.read_bytes() for path in brief.parent.iterdir()}
    result = runner.invoke(cli.app, ["preview", str(brief), str(script)])
    assert result.exit_code == 0, result.output
    sheet = brief.with_name("preview.jpg")
    assert result.stdout == f"Preview: {sheet}\n"
    assert set(brief.parent.iterdir()) == {*before, sheet}  # and nothing else is left
    assert all(path.read_bytes() == data for path, data in before.items())

    with Image.open(sheet) as im:
        assert im.size == (GAP + 4 * (360 + GAP), GAP + 2 * (640 + CAPTION_HEIGHT + GAP))
        whole = im.convert("RGB")
    at = _pixels(sheet, (360, 640), 4)
    assert at(0, 0.5, 0.4) > 170  # red photo
    assert at(1, 0.5, 0.4) > 170
    assert at(2, 0.5, 0.4) < 70  # green photo
    assert at(3, 0.5, 0.4) > 220  # the clip's red start
    assert at(4, 0.5, 0.4) > 170  # second row

    def brightest(scene: int) -> int:
        """The brightest green level in the headline band of a first-row scene."""
        left = GAP + scene * (360 + GAP)
        band = whole.crop((left, GAP + 40, left + 360, GAP + 77)).getchannel("G")
        low, high = band.getextrema()
        assert isinstance(low, (int, float))
        assert isinstance(high, (int, float))
        return int(high)

    assert brightest(1) > 220  # white headline
    assert brightest(0) < 60


@pytest.mark.parametrize(
    ("args", "size"),
    [
        (["--platform", "feed"], (GAP + 3 * (640 + GAP), GAP + 2 * (640 + CAPTION_HEIGHT + GAP))),
        (["--aspect", "16:9"], (GAP + 2 * (640 + GAP), GAP + 3 * (360 + CAPTION_HEIGHT + GAP))),
    ],
)
def test_preview_aspect_logo_and_output(
    product: tuple[Path, Path], tmp_path: Path, args: list[str], size: tuple[int, int]
) -> None:
    logo = tmp_path / "brand.png"
    Image.new("RGBA", (400, 40), (0, 0, 255, 255)).save(logo)
    out = tmp_path / "new" / "sheet.jpg"
    command = ["preview", *map(str, product), "-o", str(out), *args]
    result = runner.invoke(cli.app, [*command, "--logo", str(logo), "--logo-opacity", "1"])
    assert result.exit_code == 0, result.output
    with Image.open(out) as im:
        assert im.size == size
        corner = im.convert("RGB").crop((GAP, GAP, size[0], GAP + 25))
    colours = corner.getcolors(corner.width * corner.height)
    assert colours is not None
    # Fully blue pixels only come from the logo, which is above every headline.
    assert any(isinstance(c, tuple) and c[2] > 200 and c[0] < 60 for _n, c in colours)


@pytest.mark.parametrize("name", ["a.png", "own.jpg", "brand.jpg", "product.json", "link.jpg"])
def test_preview_never_replaces_a_source(product: tuple[Path, Path], name: str) -> None:
    brief, script = product
    folder = brief.parent
    Image.new("RGB", (600, 600), RED).save(folder / "own.jpg")
    Image.new("RGB", (600, 100), RED).save(folder / "brand.jpg")
    (folder / "link.jpg").symlink_to(script)
    data = json.loads(brief.read_text(encoding="utf-8"))
    data |= {"images": ["a.png", "own.jpg", "use.mp4"], "logo": "brand.jpg"}
    brief.write_text(json.dumps(data), encoding="utf-8")
    before = {path: path.read_bytes() for path in folder.iterdir()}
    result = runner.invoke(cli.app, ["preview", str(brief), str(script), "-o", str(folder / name)])
    assert result.exit_code == 1
    wanted = "own source" if name.endswith(".jpg") else "always a JPG"
    assert wanted in result.stderr
    assert {path: path.read_bytes() for path in folder.iterdir()} == before


def test_preview_into_a_folder_is_refused_before_the_work(
    monkeypatch: pytest.MonkeyPatch, product: tuple[Path, Path], tmp_path: Path
) -> None:
    def unexpected(*_args: object) -> None:
        raise AssertionError("no frame may be made")

    monkeypatch.setattr("outreel_studio.preview.compose_frames", unexpected)
    folder = tmp_path / "sheets"
    folder.mkdir()
    result = runner.invoke(cli.app, ["preview", *map(str, product), "-o", str(folder)])
    assert result.exit_code == 1
    assert result.stderr == f"the preview {folder} is a folder; name a .jpg file in it\n"


def test_preview_that_cannot_be_written_is_one_line(
    product: tuple[Path, Path], tmp_path: Path
) -> None:
    (tmp_path / "file").write_text("mine", encoding="utf-8")
    out = tmp_path / "file" / "sheet.jpg"
    result = runner.invoke(cli.app, ["preview", *map(str, product), "-o", str(out)])
    assert result.exit_code == 1
    assert result.stderr.startswith(f"Cannot write {out}: ")
    assert result.stderr.count("\n") == 1
    assert (tmp_path / "file").read_text(encoding="utf-8") == "mine"


def test_preview_checks_the_script(product: tuple[Path, Path]) -> None:
    brief, script = product
    Script(title="t", scenes=[Scene(text="x", image=7)]).save(script)
    result = runner.invoke(cli.app, ["preview", str(brief), str(script)])
    assert result.exit_code == 1
    assert "Scene 1 uses image 7" in result.stderr
    assert not brief.with_name("preview.jpg").exists()


def test_sheet_of_few_scenes_has_no_empty_columns() -> None:
    sheet = make_sheet([Image.new("RGB", (90, 160))] * 2, 4)
    assert sheet.size == (GAP + 2 * (90 + GAP), GAP + 160 + CAPTION_HEIGHT + GAP)
