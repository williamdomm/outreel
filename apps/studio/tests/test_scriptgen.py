"""`generate_script` through the LLM gateway, with a fake model (no network, no keys)."""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart

from outreel_llm import LLM
from outreel_studio.models import Product
from outreel_studio.scriptgen import SYSTEM, ScriptDraft, _brief, generate_script

PRODUCT = Product(name="Bottle", description="Keeps drinks cold.", images=["a.jpg"])


def test_generate_script(make_llm: Callable[..., LLM]) -> None:
    seen: list[list[ModelMessage]] = []
    script = generate_script(PRODUCT, make_llm(0, seen))
    assert script.title == "Bottle"
    assert script.scenes[0].headline == "Ice"
    assert script.hashtags == ["bottle", "#cold drinks"]
    assert script.voice == "en-US-AvaMultilingualNeural"
    assert script.rate == "+8%"

    (request,) = seen[0]
    assert isinstance(request, ModelRequest)
    prompts = [p.content for p in request.parts if isinstance(p, UserPromptPart)]
    assert prompts == [_brief(PRODUCT)]
    assert request.instructions == SYSTEM


def test_generate_script_rejects_bad_image(make_llm: Callable[..., LLM]) -> None:
    with pytest.raises(
        ValueError, match=re.escape("Scene 1 uses image 3, but only 1 images exist.")
    ):
        generate_script(PRODUCT, make_llm(3))


def test_brief() -> None:
    brief = _brief(PRODUCT)
    assert brief.startswith('Product brief (JSON):\n{\n  "name": "Bottle",\n')
    assert '"images": [\n    "a.jpg"\n  ]' in brief
    assert "There are 1 product images (indexes 0 to 0)." in brief
    assert "about 30 seconds, so roughly 78 spoken words in total" in brief
    assert brief.endswith("split into 5-8 scenes. Language: English.")


def test_draft_schema_has_no_voice_settings() -> None:
    assert set(ScriptDraft.model_json_schema()["properties"]) == {
        "title",
        "scenes",
        "caption",
        "hashtags",
    }
