# CLI conventions

Both command lines are [Typer](https://typer.tiangolo.com/) apps ([ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md)); `--help` works on the app and on every command, and running an app with no command shows its help.

| Command | Purpose |
|---|---|
| `outreel-studio [-v/--log-level LEVEL] <command>` | Global option: logging level for this run |
| `outreel-studio script <brief> [-o/--out script.json]` | Write `script.json` next to the brief for review |
| `outreel-studio render <brief> <script> [-o/--out video.mp4] [--music file] [--keep-work]` | Render from a reviewed script |
| `outreel-studio make <brief> [-o/--out video.mp4] [--music file]` | Script + render with no review (only when trusted) |
| `outreel-llm check` | Providers, keys and routes at a glance |
| `outreel-llm usage [--by task\|model\|provider]` | Cost and token totals from the ledger (default `--by task`) |

Conventions:

- **Outputs land next to the input** by default (`script.json`, `video.mp4`, `video.txt` beside `product.json`); `-o/--out` overrides.
- **Results on stdout, logs on stderr.** Output paths (`Script: …`, `Video: …`, `Caption: …`) and `outreel-llm` reports are printed to stdout. Progress and diagnostics go through stdlib `logging` with a Rich handler on stderr (`outreel_llm.configure_logging`). Level: `--log-level/-v` on `outreel-studio` (placed before the command), else `OUTREEL_LOG_LEVEL`, default `INFO`; `outreel-llm` uses `OUTREEL_LOG_LEVEL`. Render steps log `1/4 Voiceover…` to `4/4 Final render…`, and each LLM call logs one INFO line from `outreel_llm.gateway`: `task: model in+out tok, $cost, seconds`.
- **Exit codes.** `0` success. `1` user or config error: invalid or missing brief or script, missing images, a script that does not fit the images, or a failed LLM call (including `NoProviderAvailable`), each with one message on stderr and no traceback. A missing or invalid `config/llm.toml` also exits with `1`, but today shows the Python error (Rich traceback) rather than a one-line message. `2` usage error reported by Typer (unknown option, missing argument).
- **Fail early and clearly.** Input checks run before any rendering or paid call.
- **Review by default.** Commands that skip human review are explicit (`make`).
- **Paths in files are relative to the file** (`images` in `product.json` are relative to that file).
- **No network in `outreel-llm`.** `check` and `usage` only read the config, keys and ledger.
