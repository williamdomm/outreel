# Studio pipeline (`apps/studio`)

```mermaid
flowchart LR
    A[product.json<br/>+ photos] --> B[scriptgen<br/>LLM: video_script]
    B --> C["script.json<br/>human review"]
    C --> D[tts<br/>Edge TTS per scene]
    D -->|word timings| F[subtitles<br/>ASS file]
    D -->|scene durations| E[visuals<br/>compose frame + zoompan clip]
    E --> G[render<br/>concat + voice + ASS + music]
    F --> G
    G --> H[video.mp4<br/>video.txt]
```

| Module | Input → output | Key details |
|---|---|---|
| `models.py` | JSON ↔ `Product`, `Script`, `Scene` | `Script.validate()` checks scene text and image indexes before any work |
| `scriptgen.py` | `Product` → `Script` | System prompt rules (hook, brief-only facts, CTA, spoken style); JSON schema; ~2.6 spoken words per second of target length |
| `tts.py` | scene texts → `voice.wav`, scene timings, word timings | Edge TTS with `WordBoundary` events; 0.25 s gap after each scene; 44.1 kHz mono PCM joined in Python for exact timing |
| `visuals.py` | photo → 1080×1920 frame → MP4 clip | Blurred, darkened backdrop; product contained (never cropped) in the middle band; zoom 1.00↔1.08 alternating per scene, rendered at 2× then scaled for smooth motion |
| `subtitles.py` | word timings → `subs.ass` | 3 words per line; current word yellow and 110%; pop-in on each line; headlines in a top band |
| `render.py` | all of the above → MP4 | ffmpeg concat demuxer; libass with system fonts dir; music at 12% volume with 1.5 s fade-out; `-movflags +faststart` |
| `ffmpeg.py` | — | Runs the ffmpeg binary bundled by `imageio-ffmpeg` |

## Timing model

The voice drives everything: each scene lasts as long as its audio plus the gap, the clip for that scene is rendered to exactly that length, and subtitle times are word offsets plus the scene's start. There is no separate timeline to keep in sync.

## Performance

A 24 s demo renders in about 36 s on an Apple-silicon laptop (CPU only). The costliest step is `zoompan` at 2× resolution; `-preset veryfast` is used for intermediate clips and `medium` for the final encode.
