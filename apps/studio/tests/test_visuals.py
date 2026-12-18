"""Frame composition with Pillow and the clip's ffmpeg arguments (ffmpeg not run)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from outreel_studio import ffmpeg, visuals
from outreel_studio.layout import Aspect, layout_for


@pytest.mark.parametrize("size", [(200, 120), (90, 300)])
def test_compose_frame(tmp_path: Path, size: tuple[int, int]) -> None:
    src = tmp_path / "photo.png"
    Image.new("RGB", size, (200, 30, 30)).save(src)
    out = tmp_path / "frame.jpg"
    visuals.compose_frame(src, out)
    with Image.open(out) as frame:
        assert frame.format == "JPEG"
        assert frame.size == (1080, 1920)
        assert frame.mode == "RGB"


@pytest.mark.parametrize("aspect", list(Aspect))
@pytest.mark.parametrize("size", [(1600, 300), (300, 1600), (800, 800)])
def test_compose_frame_keeps_product_between_text_bands(
    tmp_path: Path, aspect: Aspect, size: tuple[int, int]
) -> None:
    layout = layout_for(aspect)
    src = tmp_path / "photo.png"
    Image.new("RGB", size, (255, 0, 0)).save(src)
    out = tmp_path / "frame.jpg"
    visuals.compose_frame(src, out, layout)
    with Image.open(out) as frame:
        assert frame.size == layout.size
        # The backdrop is the photo at 55 % brightness; only the product is bright red.
        mask = frame.getchannel("R").point(lambda v: 255 if v > 200 else 0)
        bbox = mask.getbbox()
    assert bbox is not None
    left, top, right, bottom = bbox
    assert layout.headline_bottom < top
    assert bottom <= layout.subtitle_top
    assert right - left <= layout.product_max_width
    assert bottom - top <= layout.product_max_height
    # Centred horizontally, within a pixel or two of JPEG blur.
    assert abs((left + right) - layout.width) <= 4


@pytest.mark.parametrize("aspect", list(Aspect))
def test_make_clip_size_per_aspect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, aspect: Aspect
) -> None:
    layout = layout_for(aspect)
    calls: list[list[str]] = []
    monkeypatch.setattr(ffmpeg, "run", lambda args, cwd=None: calls.append(args))
    visuals.make_clip(tmp_path / "f.jpg", 1.0, tmp_path / "c.mp4", zoom_in=True, layout=layout)
    (args,) = calls
    vf = args[args.index("-vf") + 1]
    assert vf.startswith(f"scale={layout.width * 2}:{layout.height * 2},")
    assert f":s={layout.width}x{layout.height}:" in vf


@pytest.mark.parametrize(
    ("zoom_in", "zoom"), [(True, "z='1+0.08*on/45'"), (False, "z='1.08-0.08*on/45'")]
)
def test_make_clip_args(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, zoom_in: bool, zoom: str
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(ffmpeg, "run", lambda args, cwd=None: calls.append(args))
    visuals.make_clip(tmp_path / "f.jpg", 1.5, tmp_path / "c.mp4", zoom_in=zoom_in)
    (args,) = calls
    assert args[args.index("-frames:v") + 1] == "45"
    assert zoom in args[args.index("-vf") + 1]
    assert args[-1] == str(tmp_path / "c.mp4")


def test_ffmpeg_run_reports_failure(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        ffmpeg.run(["-i", str(tmp_path / "missing.png"), str(tmp_path / "out.png")])


def test_ffmpeg_run(tmp_path: Path) -> None:
    args = ["-f", "lavfi", "-i", "color=c=black:s=16x16", "-frames:v", "1", "black.png"]
    ffmpeg.run(args, cwd=tmp_path)
    with Image.open(tmp_path / "black.png") as img:
        assert img.size == (16, 16)
