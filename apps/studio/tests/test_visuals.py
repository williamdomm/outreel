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


def _rgb(frame: Image.Image, xy: tuple[int, int]) -> tuple[int, int, int]:
    """The RGB value of one pixel of an RGB frame."""
    pixel = frame.getpixel(xy)
    assert isinstance(pixel, tuple)
    r, g, b = pixel[:3]
    return r, g, b


def _transparent_photo(mode: str) -> Image.Image:
    """A 400 x 400 photo, fully transparent black except an opaque red 100 x 100 square."""
    im = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    im.paste((255, 0, 0, 255), (150, 150, 250, 250))
    if mode == "P":
        # Palette index 0 is the transparent black, index 1 the red.
        pal = Image.new("P", (400, 400), 0)
        pal.putpalette([0, 0, 0, 255, 0, 0])
        pal.paste(1, (150, 150, 250, 250))
        pal.info["transparency"] = 0
        return pal
    return im


@pytest.mark.parametrize("mode", ["RGBA", "P"])
def test_compose_frame_puts_transparent_photo_on_white(tmp_path: Path, mode: str) -> None:
    src = tmp_path / "photo.png"
    _transparent_photo(mode).save(src)
    with Image.open(src) as check:
        assert check.mode == mode
        if mode == "P":
            assert "transparency" in check.info
    out = tmp_path / "frame.jpg"
    visuals.compose_frame(src, out)
    layout = layout_for(Aspect.PORTRAIT)
    with Image.open(out) as frame:
        cx, cy = layout.width // 2, layout.product_center_y
        # The 400 px photo is scaled to fill the product box; the red square is its middle quarter.
        r, g, b = _rgb(frame, (cx, cy))
        assert r > 200
        assert g < 60
        assert b < 60
        # Inside the product band but outside the square: white, not black.
        for point in [(cx - 400, cy), (cx + 400, cy), (cx, cy - 400), (cx, cy + 400)]:
            assert min(_rgb(frame, point)) > 235, point
        # The dimmed backdrop is light grey, not black.
        assert min(_rgb(frame, (5, 5))) > 100


def test_compose_frame_keeps_opaque_photo_colours(tmp_path: Path) -> None:
    src = tmp_path / "photo.png"
    Image.new("RGB", (400, 400), (20, 40, 200)).save(src)
    out = tmp_path / "frame.jpg"
    visuals.compose_frame(src, out)
    layout = layout_for(Aspect.PORTRAIT)
    with Image.open(out) as frame:
        r, g, b = _rgb(frame, (layout.width // 2, layout.product_center_y))
        assert abs(r - 20) < 8
        assert abs(g - 40) < 8
        assert abs(b - 200) < 8
        # Backdrop: the same colour at 55 % brightness.
        r, g, b = _rgb(frame, (5, 5))
        assert abs(r - 11) < 8
        assert abs(g - 22) < 8
        assert abs(b - 110) < 8


def test_make_cover_draws_full_range_white_and_keeps_the_photo_colours(tmp_path: Path) -> None:
    """A filter that draws limited-range white (as libass does) gives white, not grey."""
    frame = tmp_path / "frame.jpg"
    Image.new("RGB", (320, 180), (200, 60, 40)).save(frame, quality=95)
    out = tmp_path / "cover.jpg"
    visuals.make_cover(frame, "drawbox=x=0:y=0:w=80:h=80:color=white:t=fill", out, cwd=tmp_path)
    with Image.open(out) as cover:
        assert cover.format == "JPEG"
        assert cover.size == (320, 180)
        assert min(_rgb(cover, (40, 40))) >= 250
        for level, wanted in zip(_rgb(cover, (240, 120)), (200, 60, 40), strict=True):
            assert abs(level - wanted) < 8
