# Progress — session-resumable state

> **How to use this file** (agents: this is your memory across sessions)
> - Read top→bottom before working: Status table → Next up → Decisions → Session log.
> - **Append** session entries at the end of Session log; never rewrite or delete
>   history. One entry per session, dated, with exact "next step" for the successor.
> - Keep the Status table and "Next up" current *before* committing.
> - Record every non-obvious decision in Decisions (with date + rationale).

## Status

| Milestone | State | Notes |
|---|---|---|
| M0 · scaffold + docs | ✅ done | repo, uv project, docs, AGENTS.md; `uv sync` verified on py3.14 |
| M1 · server core | 🚧 in progress | modules: config, db, library, hub, jobs, metrics, system, readme, routes, main |
| M2 · CLI client | ⬜ | typer app → API; `--json` on everything |
| M3 · web UI | ⬜ | dashboard, library nav, model page, discover, jobs, system |
| M4 · E2E verification | ⬜ | tiny-model download → layout check → delete via API (cleanup included) |
| M5 · merge + docs sweep | ⬜ | merge worktree, finalize docs, tag v0.1.0 |

Worktree strategy: feature work in `../hf-console-wt-<name>` (see `AGENTS.md` §4).

## Next up (exact, for the resuming session)

1. **M1** in worktree `core-server` (create if absent: `git worktree add
   ../hf-console-wt-core-server -b feat/core-server`).
2. Write `server/` modules in this order (each is independent enough to verify):
   `config.py` → `db.py` → `library.py` (verify with `uv run python -c` scanner smoke
   against the real 16 TB root — it's fast, ~0.03s) → `system.py` (nvidia-smi/df
   parsing) → `metrics.py` → `jobs.py` (tqdm_class progress hook; disk pre-check) →
   `hub.py` (whoami/search/info; token resolution incl. legacy CSV) → `readme.py` →
   `routes/*` → `main.py`.
3. Verify: `uv run python -m server.smoke` (offline: scanner on real root, theme
   load, db init, config resolution) and `uv run uvicorn server.main:app` + hit
   `/api/health`, `/api/library`, `/api/system`.
4. Then M2 (CLI), M3 (web), M4 (E2E incl. a real tiny-model download into the
   library **and its deletion** to restore state), M5.

## Decisions

- **2026-12-01 · App name/location**: `hf-console` at `/trunk/ai/hf-console` (own git
  repo). Rationale: it manages the HF library specifically; name says so; keeps
  blast radius isolated from legacy `scripts/`.
- **2026-12-01 · Stack**: Python 3.14 via `uv` (no system pip exists); FastAPI +
  uvicorn server; typer+rich CLI; zero-build vanilla SPA web. Rationale: reuse
  `huggingface_hub` (same download semantics as legacy scripts), match existing
  `uv`-based tooling, no build toolchain needed on a nearly-full box.
- **2026-12-01 · Download semantics are byte-compatible with legacy
  `hf_bulk_download_v2.py`**: `provider/model[/quant]` layout, org-less → `misc/`,
  quant filter = `allow_patterns=[f"*{q}*"] + ["*.json","*.md","*.txt"]`,
  `max_workers=8`, hf_transfer auto-enabled. Rationale: downloads must land in the
  exact same layout the user's existing 16 TB library uses — no migration.
- **2026-12-01 · SQLite at `data/console.db`** for jobs + events. Rationale:
  zero-ops, single file, gitignored.
- **2026-12-01 · Default port 8790**; bind 127.0.0.1; optional bearer auth via
  `HF_CONSOLE_API_KEY` for remote use. Rationale: uncommon port, safe default.
- **2026-12-01 · Token resolution order**: env `HF_TOKEN` → `config.toml` → legacy
  CSV `/trunk/ai/scripts/HF_TOKEN` (CSV `name, value` rows). Rationale: honors the
  user's existing token storage without duplicating secrets.
- **2026-12-01 · Scanner is synchronous read-only** (verified ~11k files scan in
  ~0.03s). No background size cache needed. Revisit only if library grows ~100×.
- **2026-12-01 · Disk pre-check on every download** is mandatory (dataset 99% full).
  Refuse, don't warn.
- **2026-12-01 · `--json` on every CLI command** is an agent contract; do not break.
- **2026-12-01 · theme.json is the single theme source** for web (injected CSS vars)
  and CLI (rich styles). No hardcoded colors.
- **2026-12-01 · System info included** (GPU + consumers, df/lsblk, cpu/ram) per
  user request; CPU/RAM kept cheap (`/proc`) since Grafana already covers host
  metrics deeply.

## Session log

### 2026-12-01 · Session 1 (setup + requirements)

- Inspected `/trunk/ai`: 16 TB HF library (`provider/model/[quant]`), legacy bulk
  download scripts + CSV manifests + HF_TOKEN CSV, empty `datasets/`, one gguf dir.
- Environment verified: Python 3.14.4 (no pip) + uv 0.13.6; npm works but web kept
  zero-build; network OK (HF API 200, npm PONG, PyPI via uv OK).
- Host: 2× RTX PRO 5000 72GB Blackwell (idle at check); ZFS pool `trunk`, dataset
  `trunk/ai` 17 TB with 286 GB free (99% used) → disk safety is a core feature.
- `huggingface_hub` 2.5.0 installs on 3.14; `snapshot_download` supports `tqdm_class`
  (verified via signature inspection) → real byte progress possible.
- Legacy `hf_bulk_download_local_nvme.py` targets `/mnt/pve/nvme0-storage/...` which
  no longer exists — v2 script's `BASE_DIR=/trunk/ai/huggingface/models/` is the live
  convention.
- `~/.cache/huggingface` holds 84 GB (separate hub cache) — out of scope for now.
- `~/workspace/github/pensive-ai-research` does not exist yet — future inference
  integration; extension points documented in `docs/architecture.md`.
- Created repo: pyproject (uv, deps incl. hf-transfer), .gitignore (lock committed),
  README, AGENTS.md, docs/{architecture,progress}.md. `uv sync` verified.
- **Next step**: M1 server core in worktree `core-server` (see Next up).
