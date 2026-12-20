"""`Product` and `Script`: loading, saving and the image check."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from outreel_studio.models import Product, Scene, Script

DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo"


def test_load_demo_product() -> None:
    product = Product.load(DEMO / "product.json")
    assert product.name == "AURA Insulated Bottle 32 oz"
    assert product.target_seconds == 30
    assert len(product.images) == 4


def test_product_defaults() -> None:
    product = Product(name="n", description="d")
    assert product.features == []
    assert product.tone == "energetic, friendly, honest"
    assert product.language == "English"
    assert product.target_seconds == 30
    assert product.images == []


def test_product_rejects_unknown_key(tmp_path: Path) -> None:
    brief = tmp_path / "product.json"
    brief.write_text(json.dumps({"name": "n", "description": "d", "colour": "red"}))
    with pytest.raises(ValidationError, match="colour"):
        Product.load(brief)


def test_load_demo_script() -> None:
    script = Script.load(DEMO / "script.json")
    assert len(script.scenes) == 6
    assert script.scenes[0].image == 2
    assert script.voice == "en-US-AvaMultilingualNeural"
    script.check_images(4)


def test_save_round_trip_is_byte_identical(tmp_path: Path) -> None:
    original = (DEMO / "script.json").read_bytes()
    out = tmp_path / "script.json"
    Script.load(DEMO / "script.json").save(out)
    assert out.read_bytes() == original
    Script.load(out).save(out)
    assert out.read_bytes() == original


def test_save_format(tmp_path: Path) -> None:
    out = tmp_path / "script.json"
    Script(title="Café", scenes=[Scene(text="Olá")]).save(out)
    text = out.read_text(encoding="utf-8")
    assert text.endswith("}\n")
    assert '"title": "Café"' in text
    assert list(json.loads(text)) == ["title", "scenes", "caption", "hashtags", "voice", "rate"]
    assert json.loads(text)["scenes"] == [{"text": "Olá", "image": 0, "headline": ""}]


@pytest.mark.parametrize(
    ("scenes", "image_count", "message"),
    [
        ([], 1, "Script has no scenes."),
        ([Scene(text="hi")], 0, "The product brief lists no images."),
        ([Scene(text="hi"), Scene(text="  ")], 1, "Scene 2 has no text."),
        ([Scene(text="hi", image=2)], 2, "Scene 1 uses image 2, but only 2 images exist."),
        ([Scene(text="hi", image=-1)], 2, "Scene 1 uses image -1, but only 2 images exist."),
    ],
)
def test_check_images_errors(scenes: list[Scene], image_count: int, message: str) -> None:
    script = Script(title="t", scenes=scenes)
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        script.check_images(image_count)


def test_check_images_ok() -> None:
    Script(title="t", scenes=[Scene(text="hello", image=1)]).check_images(image_count=2)


def test_load_ignores_a_byte_order_mark(tmp_path: Path) -> None:
    brief = tmp_path / "product.json"
    brief.write_text(json.dumps({"name": "Café", "description": "Cold."}), encoding="utf-8-sig")
    assert brief.read_bytes().startswith(b"\xef\xbb\xbf")
    assert Product.load(brief).name == "Café"

    script = tmp_path / "script.json"
    Script.load(DEMO / "script.json").save(script)
    script.write_bytes(b"\xef\xbb\xbf" + script.read_bytes())
    assert Script.load(script) == Script.load(DEMO / "script.json")


def test_load_rejects_text_that_is_not_utf8(tmp_path: Path) -> None:
    brief = tmp_path / "product.json"
    brief.write_bytes(json.dumps({"name": "Café"}, ensure_ascii=False).encode("cp1252"))
    with pytest.raises(UnicodeDecodeError):
        Product.load(brief)
