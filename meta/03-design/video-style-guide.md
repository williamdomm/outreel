# Video style guide

The default look of a studio video. Values are the ones in code; change both together.

## Canvas and layout

1080 × 1920 (9:16), 30 fps. The frame has three horizontal bands so text never covers the product:

```
┌──────────────────────┐ 0
│   HEADLINE band      │ ~120–230 px  (top-aligned, margin 120)
├──────────────────────┤
│                      │
│   PRODUCT band       │ centred at 40% height, max 48% of frame height,
│   (never cropped)    │ max width 1000 px
│                      │
├──────────────────────┤ ~1270 px
│   SUBTITLE band      │ bottom-aligned, margin 560 (lower third,
│                      │ clear of platform UI at the very bottom)
└──────────────────────┘ 1920
```

Background: the same photo, cover-fitted, Gaussian blur 40, brightness 55%.

## Motion

- Each scene: slow zoom 1.00 → 1.08 or 1.08 → 1.00, alternating, linear over the scene.
- Rendered at 2× resolution and scaled down, to avoid zoompan jitter.
- Cuts are hard cuts on scene boundaries (the voice gap of 0.25 s hides them).

## Typography

| Element | Font | Size | Colour | Outline / shadow | Case |
|---|---|---|---|---|---|
| Subtitle | Arial Black | 86 px | white; current word `#FFF200`-ish yellow at 110% | 7 px black / 3 px | UPPERCASE |
| Headline | Arial Black | 96 px | white | 8 px black / 4 px | UPPERCASE |

- The font family is configurable with `OUTREEL_SUBTITLE_FONT` (default Arial Black); pick a heavy sans-serif so the outlined uppercase text stays readable.
- Subtitles: 3 words per line; a line pops in from 80% to 100% over 90 ms.
- Headlines: ≤ 5 words, only on scenes where they add something (usually hook and CTA).

## Voice

- Default: `en-US-AvaMultilingualNeural` at +8% rate. Faster than conversational, still clear.
- 0.25 s silence between scenes.

## Script shape

| Scene | Job | Typical length |
|---|---|---|
| 1 | Hook: problem, surprising fact or bold claim the product can back | 1 sentence |
| 2…n-1 | One concrete benefit each, from the brief only | 1–2 sentences |
| n | CTA matching the offer | 1–2 sentences |

5–8 scenes for 25–35 s.

## Audio

Music (optional) at 12% volume under the voice, 1.5 s fade-out at the end.
