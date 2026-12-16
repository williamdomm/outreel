# Outreel Studio

Turn a product brief and product photos into a vertical 9:16 promo video for TikTok Shop, Instagram Reels and YouTube Shorts:

- **Script** from the LLM routed to `video_script` in `config/llm.toml`: hook, benefits taken only from the brief, CTA.
- **Voiceover** by Edge TTS (free, no key).
- **Word-by-word subtitles** with the current word highlighted, plus a big headline per scene.
- **Product photos** become moving clips (blurred backdrop + slow zoom).
- **Caption and hashtags** saved to a `.txt` next to the video.

Runs on a normal laptop, no GPU.

## Usage

Commands run from the repository root.

1. Make a folder per product with `product.json` and the product photos (see `examples/demo/`).
2. Write the script, then review and edit `script.json` by hand:
   ```bash
   uv run outreel-studio script path/to/product.json
   ```
3. Render:
   ```bash
   uv run outreel-studio render path/to/product.json path/to/script.json
   ```
   Add `--music track.mp3` for background music you have the rights to.

`uv run outreel-studio make product.json` does both steps with no review. Use it only once you trust the output.

### Demo (no API key needed)

```bash
uv run python apps/studio/examples/demo/make_images.py
uv run outreel-studio render apps/studio/examples/demo/product.json apps/studio/examples/demo/script.json
```

## script.json

| Field | Meaning |
|---|---|
| `scenes[].text` | what the voice says |
| `scenes[].image` | index into `images` in product.json |
| `scenes[].headline` | optional big on-screen text (≤5 words) |
| `voice`, `rate` | Edge TTS voice and speed, e.g. `en-US-AndrewMultilingualNeural`, `+10%` |
| `caption`, `hashtags` | post text written to `video.txt` |

## Notes

- Subtitle font is Arial Black from macOS (`/System/Library/Fonts/Supplemental`). On other systems, change `FONTS_DIR` in `render.py`.

## Rules for client work

- Use only photos and claims the client owns or provides. Don't make up reviews, specs or results.
- Mark AI voice and AI content where the platform asks for it (TikTok's AI-generated content label).
- Every video passes a human review of `script.json` before it is rendered.
