"""Write a short-form video script for a product.

The model is chosen in config/llm.toml (task: ``video_script``). The model's output is
validated against `ScriptDraft`, whose JSON schema is what the model is asked to fill.
Hook variants (FR-S9) come from one call that fills a list of drafts (`ScriptVariants`).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, Field, create_model, model_validator

from outreel_llm import LLM

from .footage import is_clip
from .models import Product, Script

logger = logging.getLogger(__name__)

SYSTEM = (
    "You write scripts for short vertical product videos "
    "(TikTok Shop, Instagram Reels, YouTube Shorts).\n"
    "\n"
    "Rules:\n"
    "- Scene 1 is the hook: one punchy line that stops the scroll "
    "(a problem, a surprising fact, or a bold claim the product can back up).\n"
    "- Middle scenes show concrete benefits drawn ONLY from the brief. "
    "Never invent specs, prices, reviews, certifications or results.\n"
    "- The last scene is a clear call to action that matches the offer in the brief "
    "(or a neutral one if there is no offer).\n"
    "- Each scene is 1-2 short spoken sentences, written to be read aloud: "
    "plain words, no emojis, no hashtags, no URLs.\n"
    "- Spread the scenes across the available product images; image indexes start at 0.\n"
    "- headline is optional: at most 5 words, only for scenes where big on-screen text helps "
    "(usually the hook and the CTA).\n"
    "- caption: 1-2 sentences for the post. hashtags: 4-6 relevant tags without the # sign.\n"
    "- Write in the language the brief asks for."
)

# Appended to SYSTEM, so the shared prefix stays identical for both kinds of call.
VARIANTS_SYSTEM = SYSTEM + (
    "\n"
    "\n"
    "You are writing several variants of the script for an A/B test.\n"
    "- Every variant has a different hook (scene 1): a different opening line and, where "
    "the brief allows, a different kind of hook (problem, surprising fact, bold claim, "
    "question).\n"
    "- Every variant takes a different angle: lead with a different benefit, use case or "
    "audience from the brief. All the rules above still apply to each variant.\n"
    "- Return exactly the number of variants asked for, as complete scripts."
)

MAX_VARIANTS = 5
"""Most hook variants one call may ask for."""


class SceneDraft(BaseModel):
    """One scene as the model writes it.

    Attributes:
        text: What the voice says.
        image: Index into the product's images.
        headline: Optional big on-screen text; empty for none.
    """

    text: str
    image: int
    headline: str = ""


class ScriptDraft(BaseModel):
    """The script fields the model writes; voice settings keep their defaults.

    Attributes:
        title: Working title.
        scenes: Scenes in playback order.
        caption: Post caption.
        hashtags: Post hashtags without the ``#`` sign.
    """

    title: str
    scenes: list[SceneDraft]
    caption: str
    hashtags: list[str]


def _hook_key(draft: ScriptDraft) -> str:
    """The first scene's text, case-folded with spaces collapsed, for comparing hooks."""
    return " ".join(draft.scenes[0].text.split()).casefold() if draft.scenes else ""


class ScriptVariants(BaseModel):
    """Several scripts for one product, each with its own hook.

    Attributes:
        scripts: The variants, in the order the model wrote them.
    """

    scripts: list[ScriptDraft]

    @model_validator(mode="after")
    def _distinct_hooks(self) -> Self:
        """Rejects variants that open with the same line, so the model is asked again."""
        seen: dict[str, int] = {}
        for number, draft in enumerate(self.scripts, start=1):
            key = _hook_key(draft)
            if key and key in seen:
                raise ValueError(
                    f"Variants {seen[key]} and {number} open with the same hook; "
                    "every variant needs a different first scene."
                )
            seen.setdefault(key, number)
        return self


def _variants_model(count: int) -> type[ScriptVariants]:
    """`ScriptVariants` with exactly ``count`` scripts, so the schema states the number."""
    return create_model(
        "ScriptVariants",
        __base__=ScriptVariants,
        scripts=(Annotated[list[ScriptDraft], Field(min_length=count, max_length=count)], ...),
    )


def _brief(product: Product) -> str:
    words = int(product.target_seconds * 2.6)  # ~155 spoken words per minute
    # The logo and the AI label only matter to the renderer.
    fields = product.model_dump(exclude={"logo", "logo_corner", "logo_opacity", "ai_label"})
    brief_json = json.dumps(fields, ensure_ascii=False, indent=2)
    count = len(product.images)
    clips = [str(i) for i, name in enumerate(product.images) if is_clip(Path(name))]
    note = f"These are short video clips, not photos: {', '.join(clips)}.\n" if clips else ""
    return (
        f"Product brief (JSON):\n{brief_json}\n\n"
        f"There are {count} product images (indexes 0 to {count - 1}).\n"
        f"{note}"
        f"Target length: about {product.target_seconds} seconds, "
        f"so roughly {words} spoken words in total, "
        f"split into 5-8 scenes. Language: {product.language}."
    )


def generate_script(
    product: Product, llm: LLM | None = None, *, reference: str | None = None
) -> Script:
    """Asks the LLM routed to ``video_script`` for a script and validates it.

    Args:
        product: The product brief.
        llm: Gateway to use; loaded from ``config/llm.toml`` when ``None``.
        reference: What the script is for, kept on the ledger line (see `LLM.generate`).

    Returns:
        A script whose scenes only use existing images.

    Raises:
        outreel_llm.ConfigError: ``config/llm.toml`` is missing or invalid.
        outreel_llm.NoProviderAvailable: No model on the route has an API key.
        outreel_llm.LLMError: Every model failed or returned invalid output.
        ValueError: The script does not fit the product's images.
    """
    llm = llm or LLM.load()
    draft = llm.generate(
        "video_script",
        instructions=SYSTEM,
        prompt=_brief(product),
        output_type=ScriptDraft,
        reference=reference,
    )
    script = Script.model_validate(draft.model_dump())
    script.check_images(len(product.images))
    logger.debug("Script %r: %d scenes", script.title, len(script.scenes))
    return script


def _variants_prompt(product: Product, count: int) -> str:
    return (
        f"{_brief(product)}\n\n"
        f"Write {count} variants of the script, each with a different hook and angle."
    )


def generate_variants(product: Product, count: int, llm: LLM | None = None) -> list[Script]:
    """Asks the LLM routed to ``video_script`` for ``count`` scripts with different hooks.

    One call returns every variant. Variants whose first scenes are the same (ignoring
    case and spacing), or the wrong number of variants, count as invalid output and are
    sent back to the model once.

    Args:
        product: The product brief.
        count: How many variants, 1 to `MAX_VARIANTS`.
        llm: Gateway to use; loaded from ``config/llm.toml`` when ``None``.

    Returns:
        ``count`` scripts whose scenes only use existing images.

    Raises:
        outreel_llm.ConfigError: ``config/llm.toml`` is missing or invalid.
        outreel_llm.NoProviderAvailable: No model on the route has an API key.
        outreel_llm.LLMError: Every model failed or returned invalid output.
        ValueError: ``count`` is out of range, or a variant does not fit the product's
            images.
    """
    if not 1 <= count <= MAX_VARIANTS:
        raise ValueError(f"Variants must be between 1 and {MAX_VARIANTS}, not {count}.")
    llm = llm or LLM.load()
    reply = llm.generate(
        "video_script",
        instructions=VARIANTS_SYSTEM,
        prompt=_variants_prompt(product, count),
        output_type=_variants_model(count),
    )
    scripts: list[Script] = []
    for number, draft in enumerate(reply.scripts, start=1):
        script = Script.model_validate(draft.model_dump())
        try:
            script.check_images(len(product.images))
        except ValueError as e:
            raise ValueError(f"Variant {number}: {e}") from e
        scripts.append(script)
    logger.debug("%d script variants: %s", len(scripts), ", ".join(s.title for s in scripts))
    return scripts
