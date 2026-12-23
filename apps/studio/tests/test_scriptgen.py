"""`generate_script` through the LLM gateway, with a fake model (no network, no keys)."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart

from outreel_llm import LLM, LLMError
from outreel_studio.models import Product
from outreel_studio.scriptgen import (
    MAX_VARIANTS,
    SYSTEM,
    VARIANTS_SYSTEM,
    ScriptDraft,
    _brief,
    _variants_model,
    _variants_prompt,
    generate_script,
    generate_variants,
)

PRODUCT = Product(name="Bottle", description="Keeps drinks cold.", images=["a.jpg"])


def draft(image: int = 0, hook: str = "Stay cold all day.") -> dict[str, Any]:
    """One script draft as a model would return it."""
    return {
        "title": "Bottle",
        "scenes": [{"text": hook, "image": image}],
        "caption": "",
        "hashtags": [],
    }


def variants(count: int, image: int = 0) -> dict[str, Any]:
    """``count`` drafts with different hooks, as a model would return them."""
    return {"scripts": [draft(image, f"Hook number {n}.") for n in range(1, count + 1)]}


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


def test_generate_variants(make_llm: Callable[..., LLM]) -> None:
    seen: list[list[ModelMessage]] = []
    scripts = generate_variants(PRODUCT, 3, make_llm(seen=seen, outputs=[variants(3)]))
    assert [s.scenes[0].text for s in scripts] == [
        "Hook number 1.",
        "Hook number 2.",
        "Hook number 3.",
    ]
    assert all(s.voice == "en-US-AvaMultilingualNeural" for s in scripts)

    (request,) = seen[0]
    assert isinstance(request, ModelRequest)
    prompts = [p.content for p in request.parts if isinstance(p, UserPromptPart)]
    assert prompts == [_variants_prompt(PRODUCT, 3)]
    assert request.instructions == VARIANTS_SYSTEM
    assert VARIANTS_SYSTEM.startswith(SYSTEM)


def test_variants_prompt() -> None:
    prompt = _variants_prompt(PRODUCT, 4)
    assert prompt.startswith(_brief(PRODUCT))
    assert prompt.endswith("Write 4 variants of the script, each with a different hook and angle.")


def test_generate_variants_retries_wrong_count(make_llm: Callable[..., LLM]) -> None:
    seen: list[list[ModelMessage]] = []
    llm = make_llm(seen=seen, outputs=[variants(2), variants(3)])
    assert len(generate_variants(PRODUCT, 3, llm)) == 3
    assert len(seen) == 2


def test_generate_variants_retries_same_hook(make_llm: Callable[..., LLM]) -> None:
    same = {"scripts": [draft(0, "Stay cold."), draft(0, "  stay   COLD. ")]}
    seen: list[list[ModelMessage]] = []
    scripts = generate_variants(PRODUCT, 2, make_llm(seen=seen, outputs=[same, variants(2)]))
    assert [s.scenes[0].text for s in scripts] == ["Hook number 1.", "Hook number 2."]
    assert len(seen) == 2
    assert "Variants 1 and 2 open with the same hook" in str(seen[1])


def test_generate_variants_gives_up(make_llm: Callable[..., LLM]) -> None:
    with pytest.raises(LLMError):
        generate_variants(PRODUCT, 3, make_llm(outputs=[variants(2)]))


def test_generate_variants_rejects_bad_image(make_llm: Callable[..., LLM]) -> None:
    with pytest.raises(
        ValueError, match=re.escape("Variant 1: Scene 1 uses image 2, but only 1 images exist.")
    ):
        generate_variants(PRODUCT, 2, make_llm(outputs=[variants(2, image=2)]))


@pytest.mark.parametrize("count", [0, MAX_VARIANTS + 1])
def test_generate_variants_count_out_of_range(count: int) -> None:
    with pytest.raises(ValueError, match="between 1 and 5"):
        generate_variants(PRODUCT, count)


def test_variants_schema_states_the_count() -> None:
    schema = _variants_model(3).model_json_schema()["properties"]["scripts"]
    assert (schema["minItems"], schema["maxItems"]) == (3, 3)


def test_logo_and_label_are_not_sent_to_the_model() -> None:
    prompt = _brief(PRODUCT.model_copy(update={"logo": "brand.png", "ai_label": "AI-generated"}))
    assert "logo" not in prompt
    assert "AI-generated" not in prompt


def test_video_clips_are_named_to_the_model() -> None:
    images = ["a.jpg", "use.MP4", "b.png", "c.webm"]
    prompt = _brief(PRODUCT.model_copy(update={"images": images}))
    assert "These are short video clips, not photos: 1, 3.\n" in prompt
    assert "video clips" not in _brief(PRODUCT)
