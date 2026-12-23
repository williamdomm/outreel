"""Data shapes shared by every step.

The product brief is the input; the video script is the editable middle step. Both are
Pydantic models, so a file with a missing field, a wrong type or an unknown key is
rejected when it is loaded.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .layout import LogoCorner

MAX_AI_LABEL = 40
"""Most characters in an AI label, so it stays readable in its strip."""


def check_ai_label(text: str) -> str:
    """Checks the text of an AI label.

    Args:
        text: The label; blank for none.

    Returns:
        The text without surrounding spaces.

    Raises:
        ValueError: The text is too long, has several lines or holds a character the
            subtitle format cannot draw.
    """
    text = text.strip()
    if len(text) > MAX_AI_LABEL:
        raise ValueError(f"an AI label has at most {MAX_AI_LABEL} characters, not {len(text)}")
    if any(c in "{}\\" or not (c.isprintable() or c in "\u200c\u200d") for c in text):
        raise ValueError(
            "an AI label is one line without braces, backslashes or control characters"
        )
    return text


class Product(BaseModel):
    """A product brief, loaded from ``product.json``.

    Attributes:
        name: Product name.
        description: What the product is and does.
        features: Concrete features the script may mention.
        price: Price as shown to viewers, e.g. ``"$24.99"``.
        offer: Current offer, used for the call to action.
        audience: Who the video is for.
        tone: Voice of the script.
        language: Language the script is written in.
        target_seconds: Target video length.
        images: Product photo and video clip (``.mp4``, ``.mov``, ``.webm``) paths, relative to
            the brief file.
        logo: Optional brand logo (a PNG with transparency), relative to the brief file;
            empty for none.
        logo_corner: Corner of the video the logo is drawn in.
        logo_opacity: Logo opacity, above 0 and up to 1.
        ai_label: Optional AI disclosure, such as ``"AI-generated"``, shown small on the
            video and written to the caption file; empty for none.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    features: list[str] = []
    price: str = ""
    offer: str = ""
    audience: str = ""
    tone: str = "energetic, friendly, honest"
    language: str = "English"
    target_seconds: int = 30
    images: list[str] = []
    logo: str = ""
    logo_corner: LogoCorner = LogoCorner.TOP_RIGHT
    logo_opacity: float = Field(default=0.85, gt=0, le=1)
    ai_label: str = ""

    @field_validator("ai_label")
    @classmethod
    def _check_ai_label(cls, value: str) -> str:
        """Applies :func:`check_ai_label`."""
        return check_ai_label(value)

    @classmethod
    def load(cls, path: Path) -> Product:
        """Reads a brief from a JSON file.

        The file must be UTF-8 text; a UTF-8 byte order mark at its start is ignored.

        Args:
            path: The ``product.json`` file.

        Returns:
            The product brief.

        Raises:
            UnicodeDecodeError: The file is not UTF-8 text.
            pydantic.ValidationError: The file is not a valid brief.
        """
        return cls.model_validate_json(path.read_text(encoding="utf-8-sig"))

    def save(self, path: Path) -> None:
        """Writes the brief as indented JSON, keys in field order, non-ASCII kept as is.

        Args:
            path: Destination file.
        """
        path.write_text(
            json.dumps(self.model_dump(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )


class Scene(BaseModel):
    """One scene of the video.

    Attributes:
        text: What the voice says.
        image: Index into the product's images.
        headline: Optional big on-screen text for this scene.
    """

    model_config = ConfigDict(extra="forbid")

    text: str
    image: int = 0
    headline: str = ""


class Script(BaseModel):
    """A video script: scenes plus the post caption and voice settings.

    Attributes:
        title: Working title.
        scenes: Scenes in playback order.
        caption: Post caption.
        hashtags: Post hashtags, with or without ``#``.
        voice: Edge TTS voice name.
        rate: Edge TTS speaking rate, e.g. ``"+8%"``.
    """

    model_config = ConfigDict(extra="forbid")

    title: str
    scenes: list[Scene]
    caption: str = ""
    hashtags: list[str] = []
    voice: str = "en-US-AvaMultilingualNeural"
    rate: str = "+8%"

    @classmethod
    def load(cls, path: Path) -> Script:
        """Reads a script from a JSON file.

        The file must be UTF-8 text; a UTF-8 byte order mark at its start is ignored.

        Args:
            path: The ``script.json`` file.

        Returns:
            The script.

        Raises:
            UnicodeDecodeError: The file is not UTF-8 text.
            pydantic.ValidationError: The file is not a valid script.
        """
        return cls.model_validate_json(path.read_text(encoding="utf-8-sig"))

    def save(self, path: Path) -> None:
        """Writes the script as indented JSON, keys in field order, non-ASCII kept as is.

        Args:
            path: Destination file.
        """
        path.write_text(
            json.dumps(self.model_dump(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def check_images(self, image_count: int) -> None:
        """Checks that the script can be rendered with the given number of images.

        Args:
            image_count: How many product images exist.

        Raises:
            ValueError: The script has no scenes, a scene has no text, or a scene
                points at an image that does not exist.
        """
        if not self.scenes:
            raise ValueError("Script has no scenes.")
        if image_count == 0:
            raise ValueError("The product brief lists no images.")
        for i, s in enumerate(self.scenes):
            if not s.text.strip():
                raise ValueError(f"Scene {i + 1} has no text.")
            if not 0 <= s.image < image_count:
                raise ValueError(
                    f"Scene {i + 1} uses image {s.image}, but only {image_count} images exist."
                )
