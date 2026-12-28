# Video style guide

The default look of a studio video. Values are the ones in code; change both together.

## Canvas and layout

30 fps. Three canvases, picked with `--aspect` or `--platform` on `render`, `make` and `batch` (geometry in `apps/studio/src/outreel_studio/layout.py`):

| Aspect | Canvas | Use |
|---|---|---|
| `9:16` (default) | 1080 × 1920 | TikTok, Reels, Shorts |
| `1:1` | 1080 × 1080 | Feed posts |
| `16:9` | 1920 × 1080 | YouTube, websites |

Every frame has three horizontal bands so text never covers the product. 9:16:

```
┌──────────────────────┐ 0
│   HEADLINE band      │ ~120–230 px  (top-aligned, margin 120)
├──────────────────────┤
│                      │
│   PRODUCT band       │ centred at 40% height, max 48% of frame height,
│   (never cropped)    │ max width 1000 px
│                      │
├──────────────────────┤ ~1260 px
│   SUBTITLE band      │ bottom-aligned, margin 560 (lower third,
│                      │ clear of platform UI at the very bottom)
└──────────────────────┘ 1920
```

The shorter canvases keep the same bands with smaller text and margins (platform UI does not cover the bottom of square and landscape feeds, so the subtitle margin is small):

| | 9:16 | 1:1 | 16:9 |
|---|---|---|---|
| Headline band (px from top) | 120–230 | 50–133 | 50–133 |
| Product box: max width × max height | 1000 × 921 | 1000 × 700 | 1600 × 700 |
| Product centre (px from top) | 768 | 535 | 535 |
| Subtitle band (px from top) | 1261–1360 | 942–1020 | 942–1020 |
| Side text margin | 60 | 50 | 80 |
| Logo strip, top corners (px from top) | 28–104 | 12–44 | 12–44 |
| Logo strip, bottom corners (px from top) | 1390–1490 | 1028–1064 | 1028–1064 |
| Logo max width | 360 | 300 | 300 |

Band edges count one line of text as 1.15 × the font size. A tall photo fills the product box height; a wide one its width; the tallest product leaves at least 30 px to either text band (tested in `test_layout.py`).

A logo keeps its proportions, sits at the side text margin, is centred in its strip and is drawn at 85 % opacity by default. Headlines of several lines grow down and subtitles grow up, so neither reaches a logo strip.

An AI label (off by default) stands in the bottom logo strip, at the left text margin, or at the right one when the logo is bottom-left. White, 2 px outline, as typed (not uppercase), 40 px (1:1 and 16:9: 28 px) or smaller when it would not fit.

Background: the same photo, cover-fitted to the canvas, Gaussian blur 40, brightness 55%.

Transparent photos (a PNG or WebP with an alpha channel, or a palette image with a transparent colour) are placed on white first: their transparent parts are white in the product and light grey in the dimmed backdrop, never black (tested in `test_visuals.py`).

## Motion

- Each scene: slow zoom 1.00 → 1.08 or 1.08 → 1.00, alternating, linear over the scene.
- Rendered at 2× resolution and scaled down, to avoid zoompan jitter.
- Client footage keeps its own motion: no zoom, muted, fitted to the product box over a still backdrop made like a photo's from one of its frames, cut off or looped to the scene. HDR clips are converted to SDR: white paper (203 nits) becomes near-white and brighter highlights are compressed (`mobius`).
- Cuts are hard cuts on scene boundaries (the voice gap of 0.25 s hides them).

## Typography

| Element | Font | Size | Colour | Outline / shadow | Case |
|---|---|---|---|---|---|
| Subtitle | Arial Black | 86 px (1:1 and 16:9: 68 px) | white; current word `#FFF200`-ish yellow at 110% | 7 px black / 3 px (1:1 and 16:9: 6 / 3) | UPPERCASE |
| Headline | Arial Black | 96 px (1:1 and 16:9: 72 px) | white | 8 px black / 4 px (1:1 and 16:9: 6 / 3) | UPPERCASE |

Sizes are in ASS script pixels: `PlayResX` / `PlayResY` are set to the canvas size, so they are output pixels too.

- The font family is configurable with `OUTREEL_SUBTITLE_FONT` (default Arial Black); pick a heavy sans-serif so the outlined uppercase text stays readable. When it lacks letters of the text, a bold font that has them is used for the whole video (`outreel_studio.typeface`).
- A headline wider than the frame is drawn smaller, down to 60 % of its size, and below that on two lines of at most half the size.
- Subtitles: 3 words per line; a line pops in from 80% to 100% over 90 ms.
- Headlines: ≤ 5 words, only on scenes where they add something (usually hook and CTA).
- A line break in a `script.json` headline (`"Glow up\nfast"`) becomes a line break on screen (an ASS `\N` hard break); spaces around it and empty lines are dropped. A line break inside spoken scene text is shown as a space in the subtitles.

## Cover

`<stem>.cover.jpg` is the first scene's frame before any zoom, with its headline at full size (no pop-in), no subtitles, at the canvas size.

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

Music (optional) at 12% volume under the voice, 1.5 s fade-out at the end. A short track repeats.

The mix, 48 kHz stereo, is brought to -14 LUFS integrated by one constant gain, with peaks limited to -1.5 dBTP before AAC encoding (`loudness.py`). -14 is a working default, not a verified platform rule.
