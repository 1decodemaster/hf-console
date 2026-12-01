# hf-console

A self-hosted management console for a local Hugging Face model library.

The library it manages lives at `/trunk/ai/huggingface/models/` (~16 TB, laid out as
`provider/model/[quant]/`), is nearly 99% of its ZFS dataset, and until now was only
writable through ad-hoc CSV-driven bulk-download scripts. hf-console wraps that
library with a proper REST API, a web UI, and a CLI client — with disk safety baked
in.

```
┌────────────┐   HTTP/JSON   ┌─────────────────────────────┐
│  web UI    │ ◄────────────► │  server (FastAPI, :8790)    │──► SQLite state (jobs, metrics)
│ (zero-     │                │                             │
│  build SPA)│                │  library │ hub │ jobs │     │──► /trunk/ai/huggingface/models/
└────────────┘                │  metrics│ system│ readme    │    (provider/model/[quant]/)
┌────────────┐                │                             │
│  CLI       │ ◄────────────► │  huggingface_hub (+xet/     │──► huggingface.co APIs
│ (typer)    │                │  hf-transfer)               │    (search, info, whoami, dl)
└────────────┘                └─────────────────────────────┘
```

## Features

- **Model management** — browse/download/delete models; downloads land in the same
  `provider/model/[quant]/` layout the existing scripts use (byte-compatible).
- **Hugging Face integration** — search, model info (files, sizes, tags, gated
  status), trending, account via `whoami`; authenticated downloads incl. gated repos.
- **Provider & quantization aware** — the folder structure *is* the navigation:
  providers → models → quant variants → files, with sizes and config summaries.
- **Metrics** — usage events, download history (bytes/duration/speed), per-provider
  disk usage, free-space monitoring. Rendered on a dashboard; also plain JSON.
- **README rendering** — model cards rendered from local `README.md` (or fetched from
  the Hub when missing), with images rewritten to absolute `huggingface.co` URLs —
  like the model page on the Hub.
- **System visibility** — GPUs (with the processes consuming them), disk overview for
  the whole trunk pool, CPU/RAM/load.
- **Disk safety** — every download is pre-checked against free space on the target
  dataset (the pool is nearly full; this is not optional).
- **Agent-friendly** — every CLI command supports `--json`; the API is OpenAPI
  documented at `/docs`. Designed to be driven by local coding agents and, later,
  inference tooling (see `pensive-ai-research` integration notes in
  `docs/architecture.md`).

## Quickstart

```bash
cd /trunk/ai/hf-console
uv sync                                          # creates .venv from uv.lock

uv run uvicorn server.main:app --host 127.0.0.1 --port 8790   # or: ./scripts/run.sh
uv run hf-console status                         # CLI smoke test
uv run hf-console --help
```

- Web UI: <http://127.0.0.1:8790/>
- API docs: <http://127.0.0.1:8790/docs>

Remote access: start the server with `--host 0.0.0.0` and set an API key
(`HF_CONSOLE_API_KEY=...`); the CLI picks it up from the same env var or
`config.toml`.

## Repository map

| Path | Purpose |
|---|---|
| `server/` | FastAPI app: library scanner, hub integration, download queue, metrics, system info, README renderer |
| `cli/` | Terminal client (talks to the API, never touches the library directly) |
| `web/` | Zero-build single-page UI, themed entirely from `theme.json` |
| `theme.json` | Single source of truth for colors/typography — consumed by web *and* CLI |
| `docs/` | Architecture + session-resumable progress state (**start here when resuming**) |
| `AGENTS.md` | Working rules for coding agents — read before changing anything |

## Status

Actively developed. See `docs/progress.md` for the current milestone state and
`docs/architecture.md` for how the pieces fit together.
