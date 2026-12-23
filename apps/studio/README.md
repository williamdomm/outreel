# Outreel Studio

Turn a product brief and product photos into a vertical 9:16 promo video for TikTok Shop, Instagram Reels and YouTube Shorts, or a 1:1 or 16:9 one for feeds and YouTube (`--aspect`):

- **Brief from a product page or pasted text** (`brief`): the LLM routed to `product_brief` drafts `product.json` from a public product page (plus up to 6 of its photos) or a text file, using only facts in that text.
- **Script** from the LLM routed to `video_script` in `config/llm.toml`: hook, benefits taken only from the brief, CTA.
- **Hook variants** (`script --variants N`, up to 5): N scripts from one LLM call, each with a different hook and angle, for A/B tests.
- **Batch rendering** (`batch`): every `script.json` and `script.vN.json` under a folder, skipping videos that are already up to date, several at once with `--jobs`.
- **Scene preview** (`preview`): one picture with the frame and headline of every scene, in seconds, to check a script before rendering.
- **Voiceover** by Edge TTS (free, no key).
- **Word-by-word subtitles** with the current word highlighted, plus a big headline per scene.
- **Product photos** become moving clips (blurred backdrop + slow zoom).
- **Client footage** (optional): `.mp4`, `.mov` and `.webm` clips next to the photos, shown muted on the same blurred backdrop, cut off or looped to the length of their scene.
- **SubRip subtitles** (`.srt`) next to every video, for platforms and players that take a separate caption track: at most 7 words or 2.5 s per cue, never across scenes.
- **Cover image** (`.cover.jpg`) next to every video, at the video's full size: the first scene's photo and headline in the same layout and font, for use as the platform thumbnail.
- **Brand logo** (optional): a watermark in a corner of the video and the cover, clear of the headline, product and subtitles at every aspect ratio.
- **AI label** (optional, off by default): a small on-screen disclosure with your text, also in the caption file.
- **Caption and hashtags** saved to a `.txt` next to the video.

Runs on a normal laptop, no GPU.

## Usage

Commands run from the repository root.

1. Make a folder per product with `product.json` and the product photos or video clips (see `examples/demo/`), or let the LLM draft them from a public product page or a pasted description, then review and edit `product.json`:
   ```bash
   uv run outreel-studio brief https://shop.example/products/bottle -o products/bottle
   uv run outreel-studio brief products/bottle/pasted.txt   # writes products/bottle/product.json, no photos
   ```
2. Write the script, then review and edit `script.json` by hand:
   ```bash
   uv run outreel-studio script path/to/product.json
   ```
   For an A/B test, `--variants 3` writes `script.v1.json`, `script.v2.json` and `script.v3.json` instead, each with a different hook; review each one, then render them all with `batch` (step 3).
   To see every scene with its headline in one picture, without a voiceover or video:
   ```bash
   uv run outreel-studio preview path/to/product.json path/to/script.json   # writes preview.jpg next to the brief
   ```
3. Render:
   ```bash
   uv run outreel-studio render path/to/product.json path/to/script.json
   ```
   Add `--music track.mp3` for background music, or `--music folder` to give each product its own track from a folder; you need the rights to every track (see Notes). Add `--dry-run` first to check the inputs and see each scene's image, headline, word count and estimated length without making any audio or video.

   To render every reviewed script in a folder tree at once (all hook variants, many products):
   ```bash
   uv run outreel-studio batch products --jobs 2
   ```
   Each `script.json` becomes `video.mp4` and each `script.vN.json` becomes `video.vN.mp4` next to its `product.json`. Videos newer than their brief, script and images, with the frame size of the requested `--aspect`, are skipped, so running it again only renders what you edited (or what was made at another aspect ratio).

`uv run outreel-studio make product.json` does both steps with no review. Use it only once you trust the output.

### Demo (no API key needed)

Works on macOS, Linux and Windows: the placeholder images use the font bundled with Pillow, so no system font is needed. `make_images.py` takes an optional output folder (default: the demo folder). The render step uses Edge TTS, which needs network.

```bash
uv run python apps/studio/examples/demo/make_images.py
uv run outreel-studio render apps/studio/examples/demo/product.json apps/studio/examples/demo/script.json
```

## Commands

`outreel-studio` is a [Typer](https://typer.tiangolo.com/) app; `--help` works on every command.

| Command | Arguments | Options |
|---|---|---|
| `brief` | `SOURCE`: an `http`/`https` URL of a public product page, or a UTF-8 text file | `-o/--out` folder for `product.json` and the photos (required for a URL; default for a file: the file's folder; created if missing), `--force` replace an existing `product.json` and, for a URL, existing photos named `img_1.jpg` … `img_6.webp` (otherwise either one exits 1 before any network or LLM call). For a URL: downloads the page (user agent `outreel`, 20 s timeout, at most 5 MB), reads its title, meta description, JSON-LD product facts and visible text (at most 20,000 characters go to the LLM), asks the `product_brief` model for the brief, then downloads up to 6 photos (from `og:image` / `twitter:image`, the JSON-LD product `image`, then `<img>` tags not declared under 400 px; at most 20 tried, 15 MB each) as `img_1.jpg` … and keeps only JPEG, PNG or WebP files that pass the image check with a shorter side of at least 400 px. Each photo is written to a temporary `.part` file and renamed only once it passes the check, so with `--force` an existing file is replaced only by a photo that is kept, and a rejected download never deletes one. Only public pages are fetched: URLs with a user name or password and hosts that resolve to private, loopback or link-local addresses (also inside NAT64 or IPv4-compatible IPv6 addresses) are refused, on redirects too; each connection goes to an address that was checked, so a host that changes its DNS answer between the check and the connection is refused too. No cookies are kept or sent, and proxy settings from the environment are not used. For a text file: the brief has no `images`; a warning reminds you to add photos. The model fills name, description, features (up to 8), price, offer, audience and language only from the text; tone and length keep their defaults |
| `script` | `BRIEF` (product.json) | `-o/--out` script.json (default: `script.json` next to the brief), `--variants N` 1–5 (default 1): with N above 1, one LLM call writes `script.v1.json` … `script.vN.json`, each with a different hook (scene 1) and angle, next to the brief or in the `-o` folder (created if missing); each hook is logged at INFO |
| `preview` | `BRIEF` `SCRIPT` | `-o/--out` JPG (default: `preview.jpg` next to the brief; an earlier preview is replaced, a source file never), `--aspect`, `--platform`, `--logo`, `--logo-corner`, `--logo-opacity`, `--no-logo`, `--ai-label` as for `render`. Writes one picture with every scene's frame in the video's layout: photo or a still of the clip, headline, logo and AI label, without subtitles. No voiceover, video or network |
| `render` | `BRIEF` `SCRIPT` | `-o/--out` video (default: `video.mp4` next to the brief), `--music` an audio file or a folder of them (see Notes), `--keep-work` keep intermediate files in `<out>_work/`, `--voice NAME` and `--rate ±N%` replace the script's `voice` and `rate` for this run (the file is not changed), `--aspect 9:16\|1:1\|16:9` output size: 1080×1920 (default), 1080×1080 or 1920×1080, `--platform tiktok\|reels\|shorts\|feed\|youtube` picks the aspect and warns about the length (see Platform presets), `--logo FILE`, `--logo-corner top-left\|top-right\|bottom-left\|bottom-right` and `--logo-opacity N` (above 0, up to 1) replace the brief's logo settings for this run and `--no-logo` leaves its logo out (see Notes), `--ai-label TEXT` shows an AI disclosure (see Notes), `--no-cache` speak every scene instead of reusing cached voiceovers (see Notes), `--dry-run` checks the brief, script and images and prints a table of scenes (number, image file, headline, words, estimated seconds), the output size and the estimated total instead of rendering: no Edge TTS, no rendering, no files written (ffmpeg only checks the video clips and a `--music` track); a clip is shown with its length and whether it is trimmed or looped |
| `batch` | `FOLDER` | Finds every `product.json` under the folder (subfolders included) and renders each `script.json` next to it to `video.mp4` and each `script.vN.json` to `video.vN.mp4`, with the `.srt` subtitles, the `.cover.jpg` image and the caption `.txt` beside each video. `--music`, `--aspect`, `--platform`, `--logo`, `--logo-corner`, `--logo-opacity`, `--no-logo`, `--ai-label` and `--no-cache` as for `render` (for every product); `--jobs/-j N` renders N videos at once (threads, default 1); `--force` renders even videos that are newer than their brief, script and every image and already have the wanted frame size (otherwise those are skipped as up to date; a video that ffmpeg cannot read, has no `.srt` or `.cover.jpg`, or was made with another logo, corner, opacity, music track or AI label is rendered again). A brief with no script is logged as a warning and left out. Scripts that would write the same video (`script.v1.json` and `script.v01.json`) are not rendered and are listed as failed with `same output as <other file>`. A failed video (invalid brief or script, bad image, script that does not fit, Edge TTS or ffmpeg error) does not stop the others; at the end a table lists each script's status (`rendered`, `skipped`, `failed`) and reason, then `Rendered N, skipped M, failed K.`. Exit 1 if any video failed or no script was found |
| `make` | `BRIEF` | `-o/--out` video, `--music` file or folder, `--voice NAME`, `--rate ±N%`, `--aspect`, `--platform`, `--logo`, `--logo-corner`, `--logo-opacity`, `--no-logo`, `--ai-label`, `--no-cache` (as for `render`; the saved `script.json` keeps the generated values). The script is always written to `script.json` next to the brief. |
| `voices` | none | `--locale` a locale (`en-US`) or a language (`en`), case ignored; `--gender Female\|Male`. Prints a table of Edge TTS voice names (for `--voice` and `script.json`'s `voice`), gender, locale and personalities, sorted by name. Needs network. |

Global option, placed before the command: `-v/--log-level LEVEL` (for example `uv run outreel-studio -v DEBUG render …`). Without it the level comes from `OUTREEL_LOG_LEVEL`, default `INFO`. Levels are `DEBUG`, `INFO`, `WARNING`, `ERROR` and `CRITICAL`, in any letter case; any other value is an error.

`uv run outreel-studio --version` prints `outreel-studio X.Y.Z` (the installed package version) and exits; it works even when settings or the config are invalid.

- **stdout:** result paths only (`Image: …`, `Brief: …`, `Script: …`, `Video: …`, `Subtitles: …` (the `.srt`) and `Cover: …` (the `.cover.jpg`) from `render` and `make`, `Caption: …`, `Preview: …`), or for `batch` the summary table and totals line, or for `render --dry-run` the scene table, an `Output: ASPECT, WxH` line and an `Estimated total: N s (S scenes, VOICE at RATE)` line. The estimate is about 2.6 words per second at `+0%`, scaled by the rate (`+8%` is 8 % faster), plus the 0.25 s pause after each scene; real Edge TTS timing differs by voice and text.
- **stderr:** progress and diagnostics as log lines through Rich, or as JSON lines with `OUTREEL_LOG_FORMAT=json` (`1/4 Voiceover…` to `4/4 Final render…`, one line per LLM call with model, tokens and cost).
- **Exit status:** `0` on success; `1` with one message on stderr for an invalid or missing `product.json` or `script.json`, a logo that cannot be used, a `--music` file or folder that is missing, has no tracks or whose chosen track ffmpeg cannot read, a missing image or a file Pillow cannot read as an image or ffmpeg as a video clip (all such files are listed in one message), a script that does not fit the images, a script `rate` that `--dry-run` cannot read as `±N%`, a failed LLM call (including no API key for the `video_script` or `product_brief` route), a `brief` source that is refused, cannot be fetched or read, is not an HTML page or is too large, a `brief` text that names no product, an existing `product.json` without `--force`, a voice list that cannot be fetched, or no voice matching the `voices` filters; `1` from `batch` when any video failed (the reasons are in the summary table) or no script was found; `2` for a usage error reported by Typer (unknown option, missing argument, a `--rate` that is not a signed percentage such as `+8%` or `-5%`, an empty `--voice`, an `--aspect` other than `9:16`, `1:1` or `16:9`, an unknown `--platform` or `--logo-corner`, a `--logo-opacity` not above 0 and at most 1, a `--variants` outside 1–5, a `--gender` other than `Female` or `Male`, a `brief` URL without `-o`, a `batch` folder that does not exist or a `--jobs` below 1), before any LLM call or rendering.

## Platform presets

`--platform` on `render`, `make` and `batch` picks the aspect ratio (an explicit `--aspect` wins) and logs a warning when the finished video, or the `--dry-run` estimate, is longer than the preset's limit. The video is still made.

| `--platform` | Aspect | Warn above |
|---|---|---|
| `tiktok` | 9:16 | 60 s |
| `reels` | 9:16 | 60 s |
| `shorts` | 9:16 | 60 s |
| `feed` | 1:1 | 60 s |
| `youtube` | 16:9 | 600 s |

These limits are this project's working defaults, **not verified platform rules**. Platforms change their limits, and they can differ by account and upload method: check the platform's current help pages and edit the one table, `PRESETS` in `src/outreel_studio/platforms.py`.

## Data models

Both files are [Pydantic v2](https://docs.pydantic.dev/) models in `models.py`. Unknown keys and wrong types are rejected on load with the field named in the error.

**`Product`** (`product.json`): `name`, `description` (required); `features`, `price`, `offer`, `audience`, `tone` (default `"energetic, friendly, honest"`), `language` (default `"English"`), `target_seconds` (default 30), `images` (photos and `.mp4`, `.mov` or `.webm` clips, paths relative to the brief file); optional `logo` (path relative to the brief file), `logo_corner` (default `"top-right"`) and `logo_opacity` (default 0.85), and `ai_label` (default empty: no label), which are not sent to the LLM.

**`Script`** (`script.json`):

| Field | Meaning |
|---|---|
| `title` | working title |
| `scenes[].text` | what the voice says |
| `scenes[].image` | index into `images` in product.json (default 0) |
| `scenes[].headline` | optional big on-screen text (≤5 words) |
| `voice`, `rate` | Edge TTS voice and speed, e.g. `en-US-AndrewMultilingualNeural`, `+10%` (defaults `en-US-AvaMultilingualNeural`, `+8%`); `--voice` / `--rate` on `render` and `make` override them for one run |
| `caption`, `hashtags` | post text written to `video.txt` |

Before any LLM call, TTS or rendering, every image in the brief is opened and fully decoded with Pillow (`images.check_images()`): a missing file, a folder, or a file that is not a readable image is an error, and all such images are reported together. A video clip is checked with ffmpeg instead (`footage.check_media()` covers both): its first frame must decode. An image or clip whose shorter side is under 400 px is only a warning (logged on stderr): it still renders, but is scaled up and may look blurry.

`Script.check_images(n)` runs before any rendering and after script generation: the script needs at least one scene, every scene needs text, and every `image` index must exist. The LLM fills `ScriptDraft` (in `scriptgen.py`), which has no voice settings, so they keep their defaults. For `--variants N` it fills `ScriptVariants`: a list of exactly N drafts whose first scenes must differ (ignoring case and spacing); a wrong count or a repeated hook is sent back to the model once.

## Tests

Tests live in `apps/studio/tests/` (models, image checks on temporary images, subtitles and their layout per aspect, settings and font lookup, frame geometry per aspect, render-plan estimates, script and brief generation with a Pydantic AI `FunctionModel`, page parsing and photo downloads with `httpx2.MockTransport`, the CLI with `typer.testing.CliRunner`, including `batch` with a fake renderer). They need no network, keys or real renders. From the repository root:

```bash
uv run pytest apps/studio/tests
```

The suite includes `tests/test_render_e2e.py` (marker `render`, a few seconds): a 2-scene render through the bundled ffmpeg with a stubbed TTS, probed for size, H.264, AAC and duration. Only the Edge TTS call in `tts.py` and real page fetches by `brief` need network; the demo render above is the TTS check.

## Notes

- **Subtitle font.** Subtitles and headlines use Arial Black by default. libass looks the font up in a fonts folder, chosen per platform unless you set one:

  | Setting | Default |
  |---|---|
  | `OUTREEL_FONTS_DIR` | macOS `/System/Library/Fonts/Supplemental`, Linux `/usr/share/fonts`, Windows `C:/Windows/Fonts` |
  | `OUTREEL_SUBTITLE_FONT` | `Arial Black` (a font family name, not a file name) |

  Both are read from the environment or `.env` in the working directory (`StudioSettings` in `settings.py`). Before rendering, the folder and its subfolders are searched for the family (by file name, then by the name stored in each font file). If it is missing, a warning is logged and libass substitutes another font, so the video still renders. Arial Black is not installed on most Linux systems: install it (for example the `ttf-mscorefonts-installer` package), or set `OUTREEL_SUBTITLE_FONT` to a bold font you have, such as `DejaVu Sans`.

- **Logo.** Use a PNG with a transparent background; any image Pillow reads works, but one without transparency shows as a box (a warning says so). Transparent borders are cut off, then the logo is scaled to fit a strip above the headline (top corners) or below the subtitles (bottom corners). On 1:1 and 16:9 these strips are only 32 to 36 px high, so a wide wordmark reads better there than a square mark. Apps may draw their own buttons over the edges of a vertical video, so check the corner in the app you post to. A missing, unreadable or fully transparent logo is an error before any LLM call or rendering. A short hash of the logo, corner and opacity is stored in the MP4's `comment` metadata so `batch` knows when to render again.

- **AI label.** `"ai_label": "AI-generated"` in `product.json`, or `--ai-label "AI-generated"` for one run (`--ai-label ''` leaves the brief's out), shows that text for the whole video and on the cover, below the subtitles on the left (on the right when the logo is bottom-left), and adds it as a line to the caption file. It has at most 40 characters and is drawn smaller when it would not fit. **Whether you need a label, and what it must say, depends on the platform and the law where you publish; that is your decision.** The label does not replace a platform's own AI-content switch.

- **Client footage.** List a clip in `images` like a photo and point scenes at its index. It is scaled to fit the product area without cropping, plays from its start in every scene that uses it, without its own sound and without the slow zoom, and is cut off at the scene's end or, if it is shorter, starts again. The backdrop is a still of one of its first frames, which also makes the cover when the first scene uses the clip. HDR footage (HLG or PQ, as many phones record) is converted to SDR with softened highlights; a clip needs its HDR colour tag for that, and if ffmpeg lacks the filters a warning says so and the clip may look flat: export it as SDR then. A clip must not have the name of the video to be made (`video.mp4`, or `video.vN.mp4` for a variant in `batch`): the render stops before any work instead of overwriting it. The script model gets the file names and which images are clips, not what they show, so check in `script.json` that each clip fits its scene. Use only footage you have the rights to.

- **Music.** You need the rights to every track you use, for commercial use and on the platform you post to; Outreel does not check licences. `--music FOLDER` picks one `.mp3`, `.m4a`, `.aac`, `.wav`, `.flac`, `.ogg` or `.opus` file directly in the folder (not in subfolders) by a stable hash of the product's `name` and the file name, and logs it: the same product always gets the same track, in every render and variant, and adding a track only changes the products that move to it. A missing path, a folder without tracks or a chosen track that ffmpeg cannot read is an error before any LLM call or rendering. A short hash of the track goes into the MP4's `comment` metadata, so `batch --music` renders a video again when its track changes, and `batch` without `--music` renders a video that has recorded music again without it. Videos made by 0.5.0 record no music, so `batch` without `--music` keeps them.

- **Loudness.** Every video is brought to about -14 LUFS (EBU R128 integrated loudness) with peaks limited to -1.5 dBTP before AAC encoding, so different voices and tracks sound equally loud. The target is this project's default (`TARGET_LUFS` in `src/outreel_studio/loudness.py`), **not a verified platform rule**. `batch` does not render videos made by 0.5.0 again for this; use `--force`.

- **Voiceover cache.** Each scene's Edge TTS audio and word timings are cached, keyed by a hash of the scene text, voice, rate and the installed `edge-tts` version. Re-rendering after an edit only calls Edge TTS for the scenes whose text, voice or rate changed (the log says `Voiceover: N of M scenes from the cache`). Only speech that was received and decoded by ffmpeg is stored; a cached file that ffmpeg can no longer decode is deleted and that scene is spoken again. The folder is `OUTREEL_CACHE_DIR` (environment or `.env`), by default macOS `~/Library/Caches/outreel/tts`, Linux `~/.cache/outreel/tts` (or `$XDG_CACHE_HOME/outreel/tts`), Windows `%LOCALAPPDATA%\outreel\Cache\tts`. Use `--no-cache` on `render` or `make` to speak every scene and store nothing; deleting the folder is always safe.

## Rules for client work

- Use only photos, footage and claims the client owns or provides. Don't make up reviews, specs or results.
- Mark AI voice and AI content where the platform asks for it (TikTok's AI-generated content label); `ai_label` adds a visible one.
- Every video passes a human review of `script.json` before it is rendered.
