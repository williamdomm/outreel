"""Product image checks with Pillow, on small images written to a temporary folder."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from PIL import Image

from outreel_studio.images import MIN_SIDE, ImageCheckError, check_images


def _image(path: Path, size: tuple[int, int], fmt: str = "PNG") -> Path:
    Image.new("RGB", size, (10, 200, 90)).save(path, format=fmt)
    return path


def test_good_images_pass(tmp_path: Path) -> None:
    paths = [
        _image(tmp_path / "a.png", (MIN_SIDE, MIN_SIDE)),
        _image(tmp_path / "b.jpg", (1200, 800), "JPEG"),
    ]
    assert check_images(paths) == []


@pytest.mark.parametrize("size", [(399, 1200), (1200, 120)])
def test_small_image_is_a_warning(tmp_path: Path, size: tuple[int, int]) -> None:
    path = _image(tmp_path / "small.png", size)
    (warning,) = check_images([path])
    assert warning.startswith(f"{path} is only {size[0]}x{size[1]} px")
    assert f"under {MIN_SIDE} px" in warning


def test_min_side_is_configurable(tmp_path: Path) -> None:
    path = _image(tmp_path / "a.png", (300, 300))
    assert check_images([path], min_side=300) == []
    assert len(check_images([path], min_side=301)) == 1


def test_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "gone.jpg"
    with pytest.raises(ImageCheckError) as info:
        check_images([path])
    assert info.value.problems == [f"{path}: file does not exist"]
    assert str(info.value) == f"Product images cannot be used:\n  {path}: file does not exist"
    assert isinstance(info.value, ValueError)


def test_directory_is_not_a_file(tmp_path: Path) -> None:
    with pytest.raises(ImageCheckError) as info:
        check_images([tmp_path])
    assert info.value.problems == [f"{tmp_path}: not a file"]


@pytest.mark.parametrize("data", [b"", b"jpg", b"%PDF-1.7\n"])
def test_not_an_image(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "photo.jpg"
    path.write_bytes(data)
    with pytest.raises(ImageCheckError) as info:
        check_images([path])
    (problem,) = info.value.problems
    assert problem.startswith(f"{path}: not an image Pillow can read (")


def test_truncated_image(tmp_path: Path) -> None:
    path = _image(tmp_path / "cut.png", (500, 500))
    path.write_bytes(path.read_bytes()[:200])
    with pytest.raises(ImageCheckError) as info:
        check_images([path])
    (problem,) = info.value.problems
    assert problem.startswith(f"{path}: not an image Pillow can read")


def test_all_problems_reported_at_once(tmp_path: Path) -> None:
    good = _image(tmp_path / "good.png", (800, 800))
    small = _image(tmp_path / "small.png", (100, 100))
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"nope")
    missing = tmp_path / "missing.png"
    with pytest.raises(ImageCheckError) as info:
        check_images([good, bad, small, missing])
    assert [p.split(":")[0] for p in info.value.problems] == [str(bad), str(missing)]


def test_sizes_logged_at_debug(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = _image(tmp_path / "a.png", (640, 480))
    with caplog.at_level(logging.DEBUG, logger="outreel_studio.images"):
        check_images([path])
    assert f"Image {path}: 640x480" in caplog.text
