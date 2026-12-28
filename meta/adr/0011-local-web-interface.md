# ADR-0011: A local, server-rendered web interface

- **Status:** accepted
- **Date:** 2026-12-26

## Context

Everything so far is a command line. Making a video means editing JSON files, and working a lead means remembering which command comes next. The operator asked for an interface to use the product with. It must work on the same laptop and files, without a second toolchain ([ADR-0001](0001-monorepo-uv-workspace.md)), keep the human approvals of [ADR-0006](0006-human-in-the-loop-and-compliance.md), and not put contact data or keys at risk.

## Decision

- A fourth workspace member, `apps/web`, started with `outreel-web`. It is a thin layer: it calls the public functions of `outreel_studio` and `outreel_agent` and holds no rule of its own.
- **FastAPI** with **Jinja2** templates and **uvicorn**. Pages are rendered on the server and work as plain forms; one small script file without dependencies adds the scene editor, progress polling and confirmations. No Node, no build step.
- **Same data as the command line.** A video is a folder with `product.json`, `script.json` and `video.mp4` under `data/projects` (`OUTREEL_PROJECTS_DIR`); a lead's demo is its existing demo folder. The only new file is `options.json` (platform and music). Deleting moves the folder to `.trash`.
- **Only this computer.** There is no login, so the server listens on 127.0.0.1 only, with no option to change it. Because any website the operator visits can still send requests to localhost, foreign `Host` names are refused (DNS rebinding), every form must come from the same origin (CSRF), and a Content-Security-Policy allows no inline or third-party script.
- **Keys never pass through the browser.** The settings page says which are set; they stay in `.env`.
- Renders, model calls and website reads run in two background threads, one job per video or lead. Jobs are kept in memory; their results are in files and in the lead store.
- English texts are the translation keys; `locales/vi.json` holds the Vietnamese ones, and a test fails when one is missing.

## Alternatives considered

| Option | Why not |
|---|---|
| React or Vue front end with a JSON API | A second language, toolchain and test stack for one user and six pages |
| Streamlit, Gradio | Quick to start, but the scene editor, the approval flow and file handling would fight the framework |
| Desktop app (Tauri, Electron) | Packaging and signing per platform; the web pages could be wrapped later |
| Celery or RQ for jobs | A broker to run for one operator |

## Consequences

- Command line and interface can be used on the same video or lead in turn.
- A render that is running when the server stops is lost and has to be started again.
- Serving several people needs a login, a job queue and another store; that is a new decision, not a setting.
- Errors that come from the packages below are shown in English in both languages, apart from the common ones.
