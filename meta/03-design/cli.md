# CLI conventions

| Command | Purpose |
|---|---|
| `outreel-studio script <brief>` | Write `script.json` next to the brief for review |
| `outreel-studio render <brief> <script> [-o out.mp4] [--music file] [--keep-work]` | Render from a reviewed script |
| `outreel-studio make <brief>` | Script + render with no review (only when trusted) |
| `outreel-llm check` | Providers, keys and routes at a glance |
| `outreel-llm usage [--by task/model/provider]` | Cost and token totals from the ledger |

Conventions:

- **Outputs land next to the input** by default (`script.json`, `video.mp4`, `video.txt` beside `product.json`); `-o` overrides.
- **Progress on stdout, LLM call log on stderr** (`[llm] task: model in+out tok, $cost, seconds`).
- **Fail early and clearly.** Missing images, invalid scripts and missing keys stop before any rendering or paid call, with the fix in the message.
- **Review by default.** Commands that skip human review are explicit (`make`).
- **Paths in files are relative to the file** (`images` in `product.json` are relative to that file).
