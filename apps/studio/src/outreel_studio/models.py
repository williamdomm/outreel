"""Data shapes shared by every step: the product brief (input) and the video script (editable middle step)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Product:
    name: str
    description: str
    features: list[str] = field(default_factory=list)
    price: str = ""
    offer: str = ""
    audience: str = ""
    tone: str = "energetic, friendly, honest"
    language: str = "English"
    target_seconds: int = 30
    images: list[str] = field(default_factory=list)  # paths relative to the brief file

    @classmethod
    def load(cls, path: Path) -> "Product":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(**data)


@dataclass
class Scene:
    text: str  # what the voice says
    image: int = 0  # index into the product's images
    headline: str = ""  # optional big on-screen text for this scene


@dataclass
class Script:
    title: str
    scenes: list[Scene]
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    voice: str = "en-US-AvaMultilingualNeural"
    rate: str = "+8%"

    @classmethod
    def from_dict(cls, data: dict) -> "Script":
        scenes = [Scene(**s) for s in data.pop("scenes")]
        return cls(scenes=scenes, **data)

    @classmethod
    def load(cls, path: Path) -> "Script":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def validate(self, image_count: int) -> None:
        if not self.scenes:
            raise ValueError("Script has no scenes.")
        if image_count == 0:
            raise ValueError("The product brief lists no images.")
        for i, s in enumerate(self.scenes):
            if not s.text.strip():
                raise ValueError(f"Scene {i + 1} has no text.")
            if not 0 <= s.image < image_count:
                raise ValueError(f"Scene {i + 1} uses image {s.image}, but only {image_count} images exist.")
