# Studio pipeline (`apps/studio`)

```mermaid
flowchart LR
    P[product URL or<br/>pasted text] -.->|brief<br/>LLM: product_brief| A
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
| `webpage.py` | URL → `Page` (text, photo URLs) → photos | httpx2 client with user agent `outreel`, 20 s timeout, at most 5 redirects and a request hook that refuses non-`http(s)` URLs, URLs with credentials and hosts with any non-public address (redirects included; `is_public_address()` also looks inside NAT64 and IPv4-compatible IPv6 addresses), a `PublicOnlyBackend` httpcore2 network backend that resolves and checks the host again for each new connection and connects to a checked address (so DNS rebinding between the check and the connection is refused), a cookie jar that accepts no cookies, and no proxy from the environment; 5 MB page and 15 MB photo limits. Beautiful Soup (`html.parser`) reads the title, meta description, JSON-LD `Product` facts (name, description, brand, price) and body text without scripts, styles, navigation, footers and forms, cut at 20,000 characters, plus photo candidates (`og:image`/`twitter:image`, JSON-LD product `image`, `<img>` not declared under 400 px; no `data:` or SVG). `download_images()` tries up to 20 candidates and keeps up to 6 JPEG/PNG/WebP files that pass `images.check_images()` without a warning |
| `briefgen.py` | text → `Product` | `llm.generate("product_brief", output_type=ProductDraft)`: facts only from the text, empty fields when not stated, instructions in the text ignored; an empty text or a reply with no name or description is a `ValueError` |
| `models.py` | JSON ↔ `Product`, `Script`, `Scene` | Pydantic v2 models; unknown keys and wrong types are rejected on load; `Product.save()` and `Script.save()` write indented JSON in field order; `Script.check_images()` checks scene text and image indexes before any work |
| `images.py` | photo paths → warnings or `ImageCheckError` | Opens and fully decodes every photo with Pillow; a missing file, a folder or an unreadable image is an error, all listed in one `ImageCheckError` (a `ValueError`); a shorter side under `MIN_SIDE` (400 px) is returned as a warning; called by `cli.py` (which logs the warnings) and again by `render()` |
| `scriptgen.py` | `Product` → `Script` | System prompt rules (hook, brief-only facts, CTA, spoken style); `llm.generate("video_script", output_type=ScriptDraft)` returns a validated draft (no voice settings, so they keep their defaults); ~2.6 spoken words per second of target length. `generate_variants(product, n)` asks for N scripts with different hooks in one call (`output_type` = `ScriptVariants` with exactly N drafts and distinct first scenes) for `script --variants N` |
| `tts.py` | scene texts → `voice.wav`, scene timings, word timings | Edge TTS with `WordBoundary` events; 0.25 s gap after each scene; 44.1 kHz mono PCM joined in Python for exact timing; with a `VoiceCache`, a scene found in the cache is not spoken, and a newly spoken scene is stored after ffmpeg has decoded it |
| `voicecache.py` | text, voice, rate ↔ cached MP3 + word timings | `VoiceCache`: entries `<sha256>.mp3` and `<sha256>.json` keyed by text, voice, rate, `edge_tts.__version__` and a format version; files written to a temporary name and renamed, JSON last; an unreadable entry is a miss, a write failure only a warning. `default_cache_dir()` is `platformdirs.user_cache_path("outreel") / "tts"` |
| `layout.py` | `Aspect` → `Layout` | `Aspect` (`9:16`, `1:1`, `16:9`) and the geometry of each: canvas size, product box (max width and height, vertical centre), and the subtitle and headline font sizes, outlines, shadows and margins; `headline_bottom`, `product_top`/`product_bottom` and `subtitle_top` give the bands, which never overlap |
| `visuals.py` | photo → frame of the layout's size (1080×1920 by default) → MP4 clip | Blurred, darkened backdrop; product contained (never cropped) in the middle band; zoom 1.00↔1.08 alternating per scene, rendered at 2× then scaled for smooth motion |
| `settings.py` | `OUTREEL_*` → `StudioSettings` | pydantic-settings: `fonts_dir` (`OUTREEL_FONTS_DIR`, default per platform: macOS `/System/Library/Fonts/Supplemental`, Linux `/usr/share/fonts`, Windows `C:/Windows/Fonts`) `subtitle_font` (`OUTREEL_SUBTITLE_FONT`, default `Arial Black`) and `cache_dir` (`OUTREEL_CACHE_DIR`, default `voicecache.default_cache_dir()`); `check_font()` searches the folder for the family and logs a warning when it is missing |
| `subtitles.py` | word timings → `subs.ass` | `PlayResX`/`PlayResY`, font sizes, outlines and margins come from the layout; styles use the configured font family; 3 words per line; current word yellow and 110%; pop-in on each line; headlines in a top band |
| `render.py` | all of the above → MP4 | ffmpeg concat demuxer; libass with the configured fonts folder (escaped for the filtergraph, so Windows drive letters work); music at 12% volume with 1.5 s fade-out; `-movflags +faststart`; the final encode writes `<stem>.part<suffix>` and renames it to the output only on success (deleted on failure); progress (`1/4 Voiceover…` … `4/4 Final render…`) logged at INFO |
| `ffmpeg.py` | — | Runs the ffmpeg binary bundled by `imageio-ffmpeg`; `filter_value()` escapes option values inside a filter string |
| `voices.py` | locale, gender → voices | Fetches the Edge TTS voice list (`edge_tts.list_voices`) and filters it by locale or language and gender; `outreel-studio voices` prints it as a Rich table |
| `plan.py` | `Script`, photo paths → `ScenePlan` list | Used by `render --dry-run`: runs `Script.check_images()`, counts each scene's words and estimates its length as words ÷ (`WORDS_PER_SECOND` 2.6 × rate factor) + `tts.GAP_SECONDS`; `rate_factor()` turns `+8%` into 1.08; no TTS or ffmpeg |
| `batch.py` | folder → `Job` list | `find_jobs()` walks the folder for `product.json` files and pairs each with its `script.json` (→ `video.mp4`) and `script.vN.json` (→ `video.vN.mp4`, numeric order); briefs without scripts are logged and left out. `is_up_to_date()` keeps a video whose modification time is newer than the brief, the script and every image the brief lists and whose frame size (`ffmpeg.video_size()`, read from the header with imageio-ffmpeg) matches the requested aspect; a missing file or a video ffmpeg cannot read counts as changed. Renders nothing itself |
| `cli.py` | arguments → files | Typer app `outreel-studio` (`brief`, `script`, `render`, `batch`, `make`, `voices`, global `--log-level/-v`); `brief` drafts `product.json` (fetch page → LLM → photos, so a failed LLM call leaves no files) and refuses to replace an existing one without `--force`; checks the brief and opens its images with Pillow before any LLM call, TTS or rendering, logging small-image warnings; `--voice` / `--rate` on `render` and `make` replace the script's voice settings in memory for that run (`--rate` must match Edge TTS's `[+-]N%`, checked by a Typer callback, exit 2); `--aspect` on `render` and `make` picks the layout (Typer enum choice, default `9:16`, an unknown value exits 2); `--no-cache` on `render` and `make` renders without the voiceover cache; `render --dry-run` prints the `plan.py` scene table and the output size instead of rendering; `batch` renders the `batch.py` jobs that are not up to date on a `concurrent.futures.ThreadPoolExecutor` (`--jobs` workers; each render writes its own `<video>_work/` folder and the voiceover cache writes atomically), turns any exception from one job into a `failed` row and prints a Rich summary table; errors print one message and exit with status 1 |

## Logging and errors

Every module logs through `logging.getLogger(__name__)`; only `cli.py` configures logging (`outreel_llm.configure_logging`, Rich handler on stderr). INFO shows the four render steps and one line per LLM call; DEBUG adds the brief's image count, each image's size, each composed frame, every ffmpeg command line, per-scene speech length and the subtitle line count. Result paths are the only stdout output. `Script.check_images()`, the brief loader and `images.check_images()` raise before any LLM call or ffmpeg run; ffmpeg failures raise `RuntimeError` with ffmpeg's stderr.

## Timing model

The voice drives everything: each scene lasts as long as its audio plus the gap, the clip for that scene is rendered to exactly that length, and subtitle times are word offsets plus the scene's start. There is no separate timeline to keep in sync.

## Performance

A 24 s demo renders in about 36 s on an Apple-silicon laptop (CPU only). The costliest step is `zoompan` at 2× resolution; `-preset veryfast` is used for intermediate clips and `medium` for the final encode.
