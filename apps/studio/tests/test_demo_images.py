"""The demo image script runs anywhere: no system font, any output folder."""

import subprocess
import sys
from pathlib import Path

from PIL import Image

SCRIPT = Path(__file__).parents[1] / "examples" / "demo" / "make_images.py"
NAMES = ("img_hero.jpg", "img_colors.jpg", "img_ice.jpg", "img_gym.jpg")


def test_make_images_writes_four_jpegs(tmp_path: Path) -> None:
    out = tmp_path / "demo"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(out)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in out.iterdir()) == sorted(NAMES)
    for name in NAMES:
        with Image.open(out / name) as img:
            assert img.format == "JPEG"
            assert img.size == (1200, 1200)
            assert img.mode == "RGB"
