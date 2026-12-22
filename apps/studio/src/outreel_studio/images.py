"""Check the product photos before any work: each must exist and be an image Pillow reads.

A photo whose shorter side is under ``MIN_SIDE`` pixels still renders, but it is scaled
up and may look soft in a 1080-pixel-wide video, so it only gets a warning.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

from PIL import Image

logger = logging.getLogger(__name__)

MIN_SIDE = 400


class ImageCheckError(ValueError):
    """One or more product images cannot be used.

    Attributes:
        problems: One ``"<path>: <reason>"`` line per unusable image.
    """

    def __init__(self, problems: list[str], what: str = "Product images") -> None:
        """Builds the message: a header line, then one indented line per problem.

        Args:
            problems: One ``"<path>: <reason>"`` line per unusable image.
            what: What the images are, for the header line.
        """
        self.problems = problems
        super().__init__(f"{what} cannot be used:\n  " + "\n  ".join(problems))


def _open(path: Path) -> tuple[int, int]:
    """Fully decodes one image and returns its size in pixels.

    Args:
        path: The image file.

    Returns:
        ``(width, height)``.

    Raises:
        OSError, SyntaxError, ValueError, PIL.Image.DecompressionBombError: Pillow cannot
            read the file.
    """
    with Image.open(path) as img:
        img.load()
        return img.size


def check_images(
    paths: Sequence[Path], min_side: int = MIN_SIDE, what: str = "Product images"
) -> list[str]:
    """Opens every image and reports the ones that cannot be used.

    Every image is checked, so one error lists all the problems at once.

    Args:
        paths: The product photos.
        min_side: Shorter side, in pixels, below which an image gets a warning.
        what: What the images are, for the error message.

    Returns:
        Warnings for images that are usable but small; the caller decides how to show
        them.

    Raises:
        ImageCheckError: An image is missing, not a file, or not an image Pillow can
            read (a ``ValueError``).
    """
    problems: list[str] = []
    warnings: list[str] = []
    for path in paths:
        if not path.exists():
            problems.append(f"{path}: file does not exist")
            continue
        if not path.is_file():
            problems.append(f"{path}: not a file")
            continue
        try:
            width, height = _open(path)
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as e:
            problems.append(f"{path}: not an image Pillow can read ({e})")
            continue
        logger.debug("Image %s: %dx%d", path, width, height)
        if min(width, height) < min_side:
            warnings.append(
                f"{path} is only {width}x{height} px (shorter side under {min_side} px); "
                "it will be scaled up and may look blurry."
            )
    if problems:
        raise ImageCheckError(problems, what)
    return warnings
