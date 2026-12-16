"""Draw placeholder product photos for the demo (a made-up insulated bottle).

The demo then needs no downloads.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).parent
FONT = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"


def bottle(
    draw: ImageDraw.ImageDraw, cx: int, top: int, color: tuple[int, int, int], scale: float = 1.0
) -> None:
    w, h = int(260 * scale), int(760 * scale)
    draw.rounded_rectangle(
        (cx - w // 2, top + int(120 * scale), cx + w // 2, top + h),
        radius=int(90 * scale),
        fill=color,
    )
    draw.rounded_rectangle(
        (cx - int(90 * scale), top, cx + int(90 * scale), top + int(150 * scale)),
        radius=int(30 * scale),
        fill=(40, 40, 46),
    )
    draw.rectangle(
        (cx - w // 2 + 20, top + int(380 * scale), cx + w // 2 - 20, top + int(470 * scale)),
        fill=(255, 255, 255),
    )
    draw.text(
        (cx, top + int(425 * scale)),
        "AURA",
        fill=color,
        anchor="mm",
        font=ImageFont.truetype(FONT, int(64 * scale)),
    )


def scene(
    name: str, bg: tuple[int, int, int], caption: str, colors: list[tuple[int, int, int]]
) -> None:
    img = Image.new("RGB", (1200, 1200), bg)
    d = ImageDraw.Draw(img)
    for i in range(0, 1200, 6):  # soft vertical gradient
        shade = int(i / 1200 * 40)
        d.line((0, i, 1200, i), fill=tuple(max(0, c - shade) for c in bg))
    n = len(colors)
    for i, c in enumerate(colors):
        bottle(d, int(1200 * (i + 1) / (n + 1)), 170, c, scale=1.0 if n == 1 else 0.85)
    d.text((600, 1100), caption, fill=(30, 30, 30), anchor="mm", font=ImageFont.truetype(FONT, 54))
    img.save(OUT / name, quality=92)


scene("img_hero.jpg", (232, 238, 245), "AURA Bottle 32 oz", [(46, 110, 190)])
scene(
    "img_colors.jpg", (245, 236, 228), "5 colors", [(220, 90, 80), (46, 110, 190), (70, 150, 110)]
)
scene("img_ice.jpg", (220, 236, 246), "Cold 24h - Hot 12h", [(80, 170, 200)])
scene("img_gym.jpg", (236, 236, 236), "Leak-proof lid", [(40, 40, 46)])
print("Wrote demo images to", OUT)
