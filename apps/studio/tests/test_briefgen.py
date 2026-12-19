"""`generate_brief` through the LLM gateway, with a fake model (no network, no keys)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart

from outreel_llm import LLM
from outreel_llm.config import LLMConfig
from outreel_studio.briefgen import SYSTEM, TASK, ProductDraft, _prompt, generate_brief

REPO_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "llm.toml"

DRAFT: dict[str, Any] = {
    "name": "Frost Bottle",
    "description": "A steel bottle that keeps drinks cold for 24 hours.",
    "features": ["24 h cold", "Leak-proof lid"],
    "price": "$24.99",
    "offer": "",
    "audience": "",
    "language": "English",
}


def test_generate_brief(make_llm: Callable[..., LLM]) -> None:
    seen: list[list[ModelMessage]] = []
    product = generate_brief("Frost Bottle ...", "page.txt", make_llm(seen=seen, outputs=[DRAFT]))
    assert product.name == "Frost Bottle"
    assert product.features == ["24 h cold", "Leak-proof lid"]
    assert product.price == "$24.99"
    assert product.images == []
    assert product.tone == "energetic, friendly, honest"
    assert product.target_seconds == 30

    (request,) = seen[0]
    assert isinstance(request, ModelRequest)
    prompts = [p.content for p in request.parts if isinstance(p, UserPromptPart)]
    assert prompts == [_prompt("Frost Bottle ...", "page.txt")]
    assert prompts[0] == "Source: page.txt\n\nText:\n<<<\nFrost Bottle ...\n>>>"
    assert request.instructions == SYSTEM


def test_generate_brief_rejects_empty_text(make_llm: Callable[..., LLM]) -> None:
    with pytest.raises(ValueError, match=r"No text to build a brief from in x\.txt"):
        generate_brief("  \n", "x.txt", make_llm(outputs=[DRAFT]))


def test_generate_brief_needs_a_product(make_llm: Callable[..., LLM]) -> None:
    empty = {**DRAFT, "name": "", "description": ""}
    with pytest.raises(ValueError, match="No product name or description"):
        generate_brief("About us", "https://shop.example", make_llm(outputs=[empty]))


def test_draft_schema() -> None:
    schema = ProductDraft.model_json_schema()
    assert set(schema["properties"]) == {
        "name",
        "description",
        "features",
        "price",
        "offer",
        "audience",
        "language",
    }
    assert schema["properties"]["features"]["maxItems"] == 8


def test_route_in_repo_config() -> None:
    config = LLMConfig.from_toml(REPO_CONFIG_PATH)
    assert config.routes[TASK] == ["deepseek-flash", "deepseek-direct", "claude-opus"]
