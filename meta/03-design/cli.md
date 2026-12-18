# CLI conventions

Both command lines are [Typer](https://typer.tiangolo.com/) apps ([ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md)); `--help` works on the app and on every command, and running an app with no command shows its help.

| Command | Purpose |
|---|---|
| `outreel-studio [-v/--log-level LEVEL] <command>` | Global option: logging level for this run |
| `outreel-studio script <brief> [-o/--out script.json] [--variants N]` | Write `script.json` next to the brief for review; `--variants N` (2–5) writes `script.v1.json` … `script.vN.json` with different hooks, and `-o` is then their folder |
| `outreel-studio render <brief> <script> [-o/--out video.mp4] [--music file] [--keep-work] [--voice NAME] [--rate ±N%] [--dry-run]` | Render from a reviewed script; `--dry-run` only checks the inputs and prints the scene plan with estimated lengths |
| `outreel-studio make <brief> [-o/--out video.mp4] [--music file] [--voice NAME] [--rate ±N%]` | Script + render with no review (only when trusted) |
| `outreel-studio voices [--locale en-US\|en] [--gender Female\|Male]` | Table of Edge TTS voices for `--voice` (needs network) |
| `outreel-llm check` | Providers, keys and routes at a glance |
| `outreel-llm ping [TASK]` | Send one tiny **real, billed** request through TASK's route (default `default`) and print which model answered, latency, tokens and cost; it is written to the ledger |
| `outreel-llm usage [--by task\|model\|provider] [--today \| --since YYYY-MM-DD] [--json]` | Cost and token totals from the ledger (default `--by task`); `--today` keeps only today's (UTC) calls and adds today's spending against each `[limits]` cap; `--since` keeps calls on or after that UTC day (inclusive); `--json` prints the same totals as one JSON object (`by`, `since`, `day`, `groups`, `total`, `caps`) |

Conventions:

- **Outputs land next to the input** by default (`script.json` or `script.v1.json` … `script.vN.json`, `video.mp4`, `video.txt` beside `product.json`); `-o/--out` overrides.
- **Results on stdout, logs on stderr.** Output paths (`Script: …`, `Video: …`, `Caption: …`) and `outreel-llm` reports are printed to stdout, as is the `render --dry-run` scene table and its `Estimated total: …` line. Progress and diagnostics go through stdlib `logging` with a Rich handler on stderr (`outreel_llm.configure_logging`). Level: `--log-level/-v` on `outreel-studio` (placed before the command), else `OUTREEL_LOG_LEVEL`, default `INFO`; `outreel-llm` uses `OUTREEL_LOG_LEVEL`. Render steps log `1/4 Voiceover…` to `4/4 Final render…`, and each LLM call logs one INFO line from `outreel_llm.gateway`: `task: model in+out tok, $cost, seconds`.
- **Exit codes.** `0` success. `1` user or config error: invalid or missing brief or script, missing or unreadable images (every bad image listed in one message; images under 400 px on the shorter side only log a warning), a script that does not fit the images, a failed LLM call (including `NoProviderAvailable` and `BudgetExceeded` when a `[limits]` daily cap is reached), a missing or invalid `config/llm.toml`, a failed Edge TTS voice-list request or no voice matching the `voices` filters, each with one message on stderr and no traceback. Config messages name the file and the problem on one line: `Config file … does not exist.`, `Could not find config/llm.toml in … or its parents; set OUTREEL_LLM_CONFIG.`, `Invalid config file …: TOML syntax error: … (at line N, column M)` or `Invalid config file …: N validation errors: location: message; …`. `outreel-llm` checks the config for every command (`ping` also exits with 1 when its call fails); `outreel-studio` loads it only for `script` and `make` (`render` makes no LLM call). `2` usage error reported by Typer (unknown option, missing argument, a `--rate` that is not a signed percentage like `+8%` / `-5%`, an empty `--voice`, a `--gender` other than `Female` / `Male`, a `--variants` outside 1–5, a `--since` that is not `YYYY-MM-DD` or is combined with `--today`), checked before any other work.
- **Fail early and clearly.** Input checks run before any rendering or paid call.
- **Look before you render.** `render --dry-run` runs the same brief, script and image checks (and applies `--voice` / `--rate`), then prints the plan instead of calling Edge TTS or ffmpeg; it writes no files.
- **Overrides are per run.** `--voice` and `--rate` on `render` and `make` replace the script's values for that run only (logged at INFO); `script.json` is never rewritten by them.
- **Review by default.** Commands that skip human review are explicit (`make`).
- **Paths in files are relative to the file** (`images` in `product.json` are relative to that file).
- **No network in `outreel-llm`, except `ping`.** `check` and `usage` only read the config, keys and ledger. `ping` is the one command that calls a model; it says so in its help, and its cost lands in the ledger.
