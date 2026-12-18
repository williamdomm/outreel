# ADR-0004: Render locally with bundled ffmpeg, Pillow and Edge TTS

- **Status:** accepted
- **Date:** 2026-12-16

## Context

The operator works on a laptop without a GPU and wants zero setup beyond `uv sync` (NFR-3). Video generation services cost money per second and produce generic output; this product's videos are built from the client's own photos.

## Decision

- **ffmpeg** from `imageio-ffmpeg` (a pip-installed static build with libx264 and libass), called as a subprocess.
- **Pillow** composes each frame; ffmpeg `zoompan` adds motion; **ASS subtitles** rendered by libass.
- **Edge TTS** for voiceover: free, no key, gives word timings for subtitles.
- No generative video models in the default path.

## Alternatives considered

| Option | Why not |
|---|---|
| MoviePy | Slower per-frame Python processing; extra layer over ffmpeg anyway |
| System ffmpeg | Extra install step that differs per OS |
| Paid TTS (ElevenLabs, Azure) by default | Cost and keys where the free option already works well; kept as a future option |
| AI video generation (Seedance, Veo, Kling…) | Per-second cost, slower, and risk of misrepresenting the product |

## Consequences

- A 24 s video renders in ~36 s on CPU.
- Edge TTS is an unofficial endpoint and could change: a TTS provider interface is on the roadmap.
- libass needs a fonts directory. It is chosen per platform (macOS `/System/Library/Fonts/Supplemental`, Linux `/usr/share/fonts`, Windows `C:/Windows/Fonts`) and can be set with `OUTREEL_FONTS_DIR`; a missing subtitle font is logged as a warning and libass substitutes another one.
