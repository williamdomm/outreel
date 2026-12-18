"""Write a short-form video script for a product.

The model is chosen in config/llm.toml (task: ``video_script``). The model's output is
validated against `ScriptDraft`, whose JSON schema is what the model is asked to fill.
"""

from __future__ import annotations

import json
import logging

from pydantic import BaseModel

from outreel_llm import LLM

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


def _brief(product: Product) -> str:
    words = int(product.target_seconds * 2.6)  # ~155 spoken words per minute
    brief_json = json.dumps(product.model_dump(), ensure_ascii=False, indent=2)
    count = len(product.images)
    return (
        f"Product brief (JSON):\n{brief_json}\n\n"
        f"There are {count} product images (indexes 0 to {count - 1}).\n"
        f"Target length: about {product.target_seconds} seconds, "
        f"so roughly {words} spoken words in total, "
        f"split into 5-8 scenes. Language: {product.language}."
    )


def generate_script(product: Product, llm: LLM | None = None) -> Script:
    """Asks the LLM routed to ``video_script`` for a script and validates it.

    Args:
        product: The product brief.
        llm: Gateway to use; loaded from ``config/llm.toml`` when ``None``.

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
        "video_script", instructions=SYSTEM, prompt=_brief(product), output_type=ScriptDraft
    )
    script = Script.model_validate(draft.model_dump())
    script.check_images(len(product.images))
    logger.debug("Script %r: %d scenes", script.title, len(script.scenes))
    return script
