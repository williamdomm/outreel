"""Write a short-form video script for a product. The model is chosen in config/llm.toml (task: video_script)."""

from __future__ import annotations

import json

from outreel_llm import LLM

from .models import Product, Script

SYSTEM = """You write scripts for short vertical product videos (TikTok Shop, Instagram Reels, YouTube Shorts).

Rules:
- Scene 1 is the hook: one punchy line that stops the scroll (a problem, a surprising fact, or a bold claim the product can back up).
- Middle scenes show concrete benefits drawn ONLY from the brief. Never invent specs, prices, reviews, certifications or results.
- The last scene is a clear call to action that matches the offer in the brief (or a neutral one if there is no offer).
- Each scene is 1-2 short spoken sentences, written to be read aloud: plain words, no emojis, no hashtags, no URLs.
- Spread the scenes across the available product images; image indexes start at 0.
- headline is optional: at most 5 words, only for scenes where big on-screen text helps (usually the hook and the CTA).
- caption: 1-2 sentences for the post. hashtags: 4-6 relevant tags without the # sign.
- Write in the language the brief asks for."""

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "scenes", "caption", "hashtags"],
    "properties": {
        "title": {"type": "string"},
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "image", "headline"],
                "properties": {
                    "text": {"type": "string"},
                    "image": {"type": "integer"},
                    "headline": {"type": "string"},
                },
            },
        },
        "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
    },
}


def _brief(product: Product) -> str:
    words = int(product.target_seconds * 2.6)  # ~155 spoken words per minute
    return (
        f"Product brief (JSON):\n{json.dumps(product.__dict__, ensure_ascii=False, indent=2)}\n\n"
        f"There are {len(product.images)} product images (indexes 0 to {len(product.images) - 1}).\n"
        f"Target length: about {product.target_seconds} seconds, so roughly {words} spoken words in total, "
        f"split into 5-8 scenes. Language: {product.language}."
    )


def generate_script(product: Product, llm: LLM | None = None) -> Script:
    llm = llm or LLM.load()
    data = llm.json("video_script", system=SYSTEM, user=_brief(product), schema=SCHEMA)
    script = Script.from_dict(data)
    script.validate(len(product.images))
    return script
