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
| M1 · server core | ✅ done | smoke 8/8 + live E2E: download→layout→usage→delete; see Session 1b notes |
| M2 · CLI client | ✅ done | 16 commands, `--json` everywhere (global + per-command); safety paths verified |
| M3 · web UI | ✅ done | dashboard, library browser, model page + README, discover, jobs, system; static checks pass (no headless browser on box for visual pass) |
| M4 · E2E verification | ✅ done (early) | tiny-model download → verify → usage → delete performed live during M1 |
| M5 · merge + docs sweep | ⬜ | final merge, docs sweep, tag v0.1.0 |
| M6 · serve launchers | ✅ done | run.sh + pensive.metadata pre-flight/launch/stop + web Run control + CLI; live-verified (see Session 2c) |
| M6b · running-serve discovery | ✅ done | docker-discovered running models (external included), stop by model, dashboard/library/run-modal surfaces (see Session 2d) |

Worktree strategy: feature work in `../hf-console-wt-<name>` (see `AGENTS.md` §4).

## Next up (exact, for the resuming session)

1. **Optional polish (M5)**:
   - Visual pass on the web UI with a real browser (none available on this box —
     static checks only: `node --check web/app.js` + id cross-check).
   - `pensive-ai-research` integration: serve-launcher side is DONE (M6) — the
     console launches/stops published `run.sh` recipes; what remains on that
     repo's side is recipe authoring (`push-to-pensive`) + run-log bookkeeping.
   - Consider surfacing `~/.cache/huggingface` (84 GB legacy hub cache) as a
     secondary read-only root via `extra_roots`.
   - Tag v0.1.0.
2. Update `docs/progress.md` at session end; keep `main` green.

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

- **2026-12-01 · Transfer acceleration uses Xet** (`HF_XET_HIGH_PERFORMANCE=1`), not
  hf_transfer — hf_hub 2.5 deprecates hf_transfer (verified: FutureWarning at
  runtime; `hf_xet` ships with huggingface_hub). Dep removed from pyproject.
- **2026-12-01 · huggingface_hub 2.5 API notes** (for future sessions):
  `list_models()` has NO `direction` kwarg (sort is descending) and prefers
  `expand=[...]` for gated/lastModified/tags; `whoami`/`model_info(files_metadata=)`
  unchanged. Search/trending validated live.
- **2026-12-01 · Quant requests must match a weight file** — the legacy
  `allow_patterns` plus `*.json|md|txt` companion patterns would otherwise "match"
  metadata-only repos (live-tested: bogus quant Q3_ZZZ queued 13 KB of json/md).
  Rejected server-side now with the repo's known quants in the error.
- **2026-12-01 · Download progress reconciled from disk** every ≥2 s: Xet downloads
  don't emit per-file tqdm closes, so tqdm hooks alone under-report
  (`files_done 1/10` observed). `dir_stats()` is the source of truth while
  `downloading`; final job record also uses it.
- **2026-12-01 · Re-download over an existing complete dir** verifies + reuses
  files (live-tested on an existing 9 GB Q8_0 — completed in seconds, no
  re-download) but records the dir size as a download event. Accepted; documented
  in architecture.md.
- **2026-12-01 · `shutil.disk_usage()` fails on nonexistent paths** — pre-check walks
  up to the nearest existing ancestor (download targets don't exist yet).
- **2026-12-01 · markdown rendering mutates parsed tokens then renders them**
  (`md.parse` → mutate → `md.renderer.render`) — `md.render()` re-parses and would
  silently drop the URL rewrites (caught by smoke test).
- **2026-12-04 · Serve launchers never override script internals** (M6). The
  console pre-flights `pensive.metadata` and refuses early with a human answer,
  but `run.sh` stays the final authority — when the user confirms a launch on a
  partially-used GPU for an exclusive recipe, we launch as-is and surface the
  script's own gate refusal in the serve logs (no `GPU_FREE_MIB_MAX`-style env
  overrides injected; that would be script-specific knowledge leaking into the
  generic wrapper).
- **2026-12-04 · Docker is the source of truth for serve state** — the `serves`
  table is only a handle. `live_status()` merges `docker inspect` + HTTP probe
  into every read and writes state back; nothing is killed at server restart
  (containers outlive the console by design).
- **2026-12-04 · `inference/run.sh` is NOT a launcher** — some HF repos ship their
  own `inference/run.sh` (DeepSeek dirs, 382–1759 bytes). Only a `run.sh` +
  `pensive.metadata` pair at model-root or quant-dir level (push-to-pensive
  convention) counts; the smoke check pins this.
- **2026-12-04 · Confirm-level denials are forceable, deny-level are not** —
  POST `/serve` returns 409 with the full preflight; `force: true` proceeds
  through confirm (partial-fit on exclusive recipe, exited container, blocked
  tier) but never through deny (no GPUs, no RAM, port busy, already running).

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

### 2026-12-01 · Session 1b (M1 server core, live-verified)

- Built all server modules in worktree `core-server`:
  `config.py` (env > config.toml > defaults; legacy CSV token fallback),
  `db.py` (SQLite WAL: jobs, usage/download/delete events, kv),
  `library.py` (read-only scanner, relpath walk, quant detection = subdir holding
  weight files, "root" pseudo-variant, config/index/README-frontmatter meta,
  `resolve_within` containment guard),
  `hub.py` (whoami/search/trending/model_info/raw README via hf_hub 2.5),
  `jobs.py` (2 worker threads, tqdm byte hooks + disk reconciliation, cooperative
  cancel, mandatory disk pre-check, legacy layout + allow_patterns),
  `system.py` (nvidia-smi GPU+procs, df/lsblk, /proc cpu+ram),
  `readme.py` (frontmatter split, gfm-like render, URL absolutize, scheme allowlist),
  `metrics.py` (summary merge), `routes/*`, `main.py` (SPA mount + theme injection
  + optional bearer auth), `smoke.py`, `scripts/run.sh`.
- `uv run python -m server.smoke` → 8/8 PASS (scanner on the real 17.96 TB root:
  43 providers / 92 models).
- Live E2E against running server: tiny model download (job lifecycle done, files
  in legacy layout), insufficient-space refusal (DeepSeek-V3 723 GB vs 306 GB free),
  usage event → metrics, README render (77 KB HTML from local README), quant delete
  + confirm/traversal guards, library state restored (test artifacts removed).
- Host facts surfaced via /api/system: 2× RTX PRO 5000 72GB idle, EPYC 7663 112c,
  1 TB RAM, /trunk/ai at 98.3% (306 GB free; models' logical size 17.96 TB >
  physical 17.5 TB → ZFS compression, worth showing in UI).
- **Next step**: M2 CLI (`cli/` package) per "Next up" above, then M3 web UI.

### 2026-12-01 · Session 1c (M2 CLI client)

- Built `cli/` package: `client.py` (httpx wrapper; URL from `--url`/`HF_CONSOLE_URL`,
  bearer from `HF_CONSOLE_API_KEY`), `theme.py` (rich styles from theme.json),
  `main.py` (typer app, 16 commands: status, account, list, tree, show, readme,
  search, trending, download [--wait], jobs [--watch], cancel, retry, delete, use,
  metrics, system).
- `--json` works as a global option AND after the command (per-command JsonFlag
  ORs into STATE) — agent contract honored in both positions.
- Verified live: status/tree/list/show/readme/search/trending/jobs/metrics/system,
  `--json` parseability, download refusal surfaced cleanly (disk), delete aborts on
  wrong confirm, usage recorded via `use`.
- Lessons: typer callback options must precede the command → per-command flag added;
  rich's `print_json` needs `import json` (rewriting a file dropped it — caught by
  runtime test); wrapper-dict shape mismatches between emit() and renderers were the
  recurring CLI bug class — final file written in one clean pass.
- **Next step**: M3 web UI per "Next up" above.

### 2026-12-01 · Session 1d (M3 web UI)

- Built zero-build SPA: `web/index.html` (shell + theme injection point),
  `web/app.css` (all colors via `--c-*` vars from theme.json — no hardcoded
  colors), `web/app.js` (hash router, 6 views: dashboard w/ GPU cards + disk
  posture + top providers, library w/ provider sidebar + searchable model cards,
  model page w/ quant table + guarded delete + usage recording + rendered README
  tab, discover w/ search + trending + quant-picker download modal, jobs w/ live
  progress + cancel/retry, system w/ auto-refresh).
- Verified via HTTP: theme vars injected into `/`, static assets 200, SPA fallback
  200, `/api/*` 404s stay JSON; `node --check web/app.js` passes; all 28 DOM ids
  referenced by app.js exist (static cross-check). No headless browser on box →
  visual pass deferred (noted in Next up).
- Added `config.example.toml`.
- **Next step**: optional M5 polish (see Next up); tag v0.1.0 when satisfied.

### 2026-12-01 · Session 1e (remote hosting via Tailscale)

- Deployed as systemd **user** service (`scripts/hf-console.service`, enabled with
  linger already set → survives reboot/logout): `systemctl --user status hf-console`.
- Config persisted in gitignored `config.toml`: `host=0.0.0.0`, `port=8790`,
  `api_key=<generated>` — tailnet access at `http://100.72.1.84:8790` (host: pensive).
- Auth scope fixed: bearer requirement applies to `/api/*` only (routers +
  health), NOT the static shell — app-wide dependency had 401'd the UI shell so
  the in-UI key prompt could never load. UI now prompts once for the key and
  stores it in localStorage; CLI falls back to `config.toml api_key` when the env
  var is unset (local CLI keeps working with zero setup).
- Verified: shell/assets 200 without key, `/api/*` 401 without / 200 with key via
  tailscale IP, local CLI green, 2 GPUs visible via remote /api/system.
- **Next step**: unchanged (M5 polish list); service is the deployment of record.

### 2026-12-01 · Session 1f (fix: model page routing)

- User-reported: clicking any model card → `not found: #/model/deepseek-ai/DeepSeek-V4-Flash`.
- Root cause: SPA router had no `#/model/:provider/:name` route — cards (and the
  dashboard's most-used links) navigate to `#/model/…` but only
  `#/library/:provider/:model` was registered. Fallback view rendered "not found".
- Fix: registered `#/model/...` (kept `#/library/...` as alias); model pages now
  highlight the Library nav item (`setActiveNav` maps "model" → "library").
- Verified: `node --check`, regex match on the exact failing hash, API returns the
  model (159.6 GB, root quant), service restarted, asset served via tailscale IP.
- Lesson: the web SPA's routes and its internal `location.hash` assignments were
  only statically id-checked, not behaviorally — if a browser is ever available,
  add a click-through pass to the M5 list.
- **Next step**: unchanged (M5 polish list).

### 2026-12-01 · Session 1g (fix: duplicate downloads on double-click)

- User-reported: double-clicking download spawned two active jobs (their
  `ccore/Inkling-2-Mini-3D-Coder` attempts, later killed by service restarts —
  still retryable from the Jobs page).
- Fix at the correct layer — server-side idempotency: `enqueue()` returns the
  existing queued/downloading job for the same (repo_id, quant) with
  `deduplicated: true` (`db.find_active_job`, `quant IS ?` for NULL matching).
  UI disable alone would miss tabs/CLI.
- UI: Download button disables + shows "queueing…" on click, re-enables on error;
  modal shows an "already downloading" notice listing active jobs for the repo;
  toast says "already in progress" on dedupe. CLI prints the same note.
- Live-verified: two rapid enqueues of Qwen/Qwen3-0.6B → same job id, second
  `deduplicated: true`; cancel + delete restored library (94 = 92 baseline + the
  user's own Inkling-2-Mini + OpenJev-GGUF downloads — console in real use).
- Known minor: deleting a model dir while the worker is mid-cancel can surface as
  `failed` (ENOENT on .cache incomplete file) instead of `cancelled` — harmless,
  the dir is gone either way; noted so nobody chases it.
- **Next step**: unchanged (M5 polish list).

### 2026-12-01 · Session 1h (inference prep + sqlite race root cause)

- Task: run vLLM (docker) for `ccore/Inkling-2-Mini-3D-Coder` with the base recipe
  (TP=1, `--reasoning-parser inkling`, dspark speculative config).
- Discovered the downloaded `Q8_0` view only matched the GGUF (27.8 GB, complete,
  byte-exact) + json/md/txt — the 25 merged safetensors shards (52.8 GB) never
  matched `*Q8_0*`. vLLM needs the shards → full-repo download to model ROOT
  (151.7 GB; fits in free space; xet chunk cache makes previously-seen content
  ~local-copy speed).
- **ROOT-CAUSED the "queued forever" ghost job**: `sqlite3.InterfaceError` from
  unsynchronized shared-connection use — API reads (user's browser polling
  /api/jobs every 3s) raced worker writes mid-enqueue; exception hit AFTER
  `create_job` but BEFORE `queue.put` → DB row existed, never queued, broken-pipe
  500. Fixed by locking ALL db access (reads included); also fixed:
  cancel-of-queued jobs (was a silent no-op), `_run_job` now skips stale queue
  entries, `GET /api/jobs` returns `queue: {queue_depth, workers_alive}` for
  diagnosability. Verified: 12 concurrent polls all 200 while downloading.
- Added `scripts/serve-vllm.sh` (start/stop/logs/status; defaults = this model +
  base recipe; mounts model dir ro, HF_HUB_OFFLINE=1, `--max-model-len 65536`
  pending KV-cache validation, `--served-model-name` = repo id).
- Download job `3e24f70ceb66` in flight (~113 GB left at ~50 MB/s ≈ 40 min).
- **Next step**: when download done → verify 25/25 shards at ROOT →
  `scripts/serve-vllm.sh` → `curl :8000/v1/models` → usage event → docs. Full
  checklist persisted at /tmp/opencode/vllm-task-state.md.

### 2026-12-01 · Session 1i (vLLM inference server LIVE)

- Full-repo download of ccore/Inkling-2-Mini-3D-Coder completed (25/25 shards
  verified at model ROOT; 206 GB incl. the Q8_0/ GGUF view).
- **vLLM CANNOT serve the ccore fine-tune**: its checkpoint ships BF16 expert
  weights (LoRA merge dequantized them — verified via safetensors header:
  `model.llm.layers.0.mlp.experts.w13_weight = BF16`; 52.8 GB vs base's 20.2 GB)
  and vLLM's Inkling2 implementation requires NVFP4/MXFP8 experts declared in
  `hf_quant_config.json`, which the ccore repo lacks. Not fixable client-side.
- **The base model was already in the library** (`thinkingmachines/Inkling-2-Mini`,
  19 GB, downloaded by the user via the console earlier — includes
  `hf_quant_config.json` + `mtp.safetensors` draft weights). Served THAT instead.
- **SERVER LIVE**: `scripts/serve-vllm.sh` → docker `vllm/vllm-openai:nightly`
  (v0.34.1rc1), local path mount ro, TP=1 on GPU 0, `--max-model-len 65536`,
  `--reasoning-parser inkling`, dspark speculative (7 tokens, probabilistic).
  Startup ~6-7 min (weights + FlashInfer autotune + CUDA graphs; one transient
  OOM during graph capture, auto-recovered via breakable cudagraphs).
- **E2E verified**: `/v1/models` 200; chat completion with the card's system
  prompt → natural stop, reasoning parsed by inkling parser, complete Three.js
  HTML scene (three.module.min.js + Scene + WebGLRenderer), 4898 completion
  tokens. OpenAI endpoint: `http://100.72.1.84:8000/v1` (tailnet) or
  `localhost:8000` (box).
- **Console integration confirmed**: /api/system shows `VLLM::EngineCore` pid
  consuming 61.4 GB on GPU 0. Usage event recorded (kind=load, engine=vllm-docker).
- **Next step**: optional — serve the fine-tune behavior via llama.cpp with the
  local Q8_0 GGUF (recipe differs from user's vllm ask; offer, don't build
  unprompted). M5 polish list unchanged.

### 2026-12-01 · Session 1j (llama.cpp fine-tune server + LAN access)

- Added `scripts/serve-llamacpp.sh` (start/stop/logs/status): dockerized
  `ghcr.io/ggml-org/llama.cpp:server-cuda`, GPU 1, ctx 65536, `-ngl 99`,
  `--mmproj` (vision) from the model root, `--alias ccore/Inkling-2-Mini-3D-Coder`,
  `--metrics` exposed. Port **8001** published on 0.0.0.0 (LAN + tailscale) so
  both inference servers run side by side: vLLM base on GPU 0/:8000, llama.cpp
  fine-tune on GPU 1/:8001.
- **E2E verified**: `/v1/models` up in ~40s; same Three.js prompt as the vLLM
  base test → natural stop, complete HTML scene, **1809 completion tokens vs the
  base's 4898 (~63% fewer — within the README's claimed 34–86% band)**. The
  fine-tune does what its card promises.
- **LAN accessibility verified**: LAN IP is 192.168.1.234 (enp66s0f0np0);
  both :8000 and :8001 answer 200 via LAN IP AND tailscale IP (100.72.1.84).
  No API keys on the inference endpoints (per user request: LAN-accessible) —
  llama.cpp supports `--api-key` and vLLM `--api-key` if that ever changes.
- Console integration: /api/system shows both consumers — VLLM::EngineCore 61.4 GB
  on GPU 0, llama-server 29.6 GB on GPU 1. Usage events recorded for both models.
- **Next step**: unchanged (M5 polish list); both servers auto-restart via
  docker `--restart unless-stopped` + systemd console service.

### 2026-12-01 · Session 1k (root-variant delete fix + llama.cpp slot fix)

- User-reported: deleting root-only models (e.g. `nvidia/GLM-5.2-NVFP4`, 464.9 GB,
  quants=['root']) failed — "quant not found …/root". Root cause: 'root' is the
  scanner's pseudo-variant (weights directly in the model dir) but the delete
  endpoint looked for a physical `<model>/root/` dir.
- Fix (server): `DELETE /quants/root` now handles both shapes — root-only model →
  removes the whole model (confirm='root'); mixed model → removes the root-bucket
  content (loose files + non-weight subdirs), keeps quant dirs, reports which
  survived. Symlink-safe (is_dir(follow_symlinks=False) → unlink of the link
  itself). New smoke check `delete-root-variant` covers both shapes + the confirm
  guard on a synthetic temp library (9/9). Rehosted via systemd restart; live
  model verified.
- llama.cpp sample-02 500 root cause: 4 KV slots × 65536 ctx over-subscribed KV
  ("failed to prepare attention base ubatches", "Context size exceeded"). Fixed
  with `-np 1` (full context, one generation at a time); `generate-samples.py`
  now accepts slug args for single reruns. Retry in flight.
- **Next step**: report sample-02 result; M5 polish list unchanged.

### 2026-12-01 · Session 1l (README demo reproduction — complete)

- All 5 demos generated under card conditions (temp 0.9, card seeds, 45K budget),
  llama.cpp `-np 1` fix verified in the retry: all finish=stop, html_valid,
  72–91 tok/s on GPU 1. Results (completion tokens, ours vs card's fine-tune
  numbers): panda 11,486 (card 37,898) · home 21,711 (~24K) · manhattan 24,114
  (29,427) · mars 20,380 (34,264) · ganges-temple 15,330 (no card benchmark).
  Our counts run lower than the card's — plausibly Q8_0-GGUF sampling vs the
  card's BF16/vLLM runs + counting differences; all outputs are complete,
  browser-valid scenes either way.
- Samples served by the console at `/samples/<slug>.html` (static mount, LAN +
  tailscale verified) — also on disk at `hf-console/data/samples/`.
- User guidance locked in: the card's outputs need `max_tokens` 20–45K (defaults
  truncate mid-reasoning — the main reason reproduction failed), pinned seeds
  64–67 at temp 0.9, and the fine-tune endpoint (:8001) not the base (:8000).
- **Next step**: unchanged (M5 polish list).

### 2026-12-01 · Session 1m (context/maxed-out serving per user request)

- llama.cpp (GPU 1): context raised **65536 → 1048576 (the model's true max)** —
  fits because the arch is hybrid-attention (KV ≈ 32 KB/token); GPU 1 now at
  63.4/73.4 GB with ~10 GB headroom. Added `--jinja` (explicit) and
  `-n $((CTX/2))` → server-side default output cap = 524,288 tokens.
- vLLM (GPU 0): max-model-len **65536 → 120000** — model max is 1M but GPU 0's
  KV pool is the binding constraint. Interesting: the pool *grew* from 126,026
  to 208,965 tokens with the larger max-len (smaller CUDA-graph capture
  footprint freed VRAM). Kept 120K deliberately: 1.74× concurrency (two
  simultaneous 120K requests) beats one ~200K request, and pool size is noisy
  across restarts — raising further means re-measuring per restart.
- vLLM has no server-side default-output flag — per-request `max_tokens` 60000
  (= half of ctx) documented in the script.
- Both verified generating post-change (smoke 120-token requests; reasoning
  parsers active on both). Both containers `--restart unless-stopped` (reserved).
- **Next step**: unchanged (M5 polish list).

### 2026-12-01 · Session 1n (tool calling for OpenWebUI)

- User hit `"auto" tool choice requires --enable-auto-tool-choice and
  --tool-call-parser` from OpenWebUI against the vLLM base endpoint.
- vLLM nightly registers 61 tool parsers including a native **`inkling`** one
  (matches the model's `<|message_model|>name<|content_invoke_tool_json|>{json}`
  marker format from chat_template.jinja). Added `--enable-auto-tool-choice
  --tool-call-parser inkling` to serve-vllm.sh; rehosted.
- Verified: the exact failing request shape (tools + tool_choice=auto) now
  returns `finish: tool_calls` with correct arguments on BOTH endpoints
  (vLLM base + llama.cpp fine-tune — llama.cpp handles tools natively via
  --jinja, no flag needed).
- **Next step**: unchanged (M5 polish list).

### 2026-12-02 · Session 2a (server-side response caching + live toggle)

- Implemented per user design: stale-while-revalidate cache for slowly-changing
  endpoints (library 30s, model detail 20s, README 300s, metrics summary 10s);
  `/api/system`, `/api/jobs`, `/api/hub/*` stay live-only.
- Headers `X-Cache: HIT|MISS|STALE` + `X-Cache-Age` on cached endpoints;
  `?refresh=1` forces synchronous recompute.
- Event-driven invalidation: job terminal states (incl. partial files from
  failed/cancelled), deletes (incl. root-variant), usage events.
- Web: top-bar "always live" toggle (default OFF = cached; ON = old always-fresh
  behavior via refresh=1 on cacheable fetches), ↻ button = refetch current tab
  with force, cache chip showing state, dashboard GPU panel now an async
  live section (5s) independent of cached page data.
- Smoke: new `response-cache` check (10/10). Live-verified: MISS→HIT→forced
  MISS; usage event → summary invalidated (MISS). CLI unchanged. One bug caught
  live: missing JSONResponse import in routes/misc.py (500) — fixed.
- **Next step**: unchanged (M5 polish list).

### 2026-12-04 · Session 2b (fix: server down after reboot — port squat)

- User-reported: server unreachable over LAN since last shutdown. User had run
  `./scripts/run.sh` (per README) after reboot → "port already in use" → then
  `kill`/`pkill` on the uvicorn process.
- Root cause chain (journalctl + process forensics; user action order confirmed
  post-hoc — the rogue cmdline exactly matched `scripts/run.sh` defaults):
  1. systemd service auto-started at boot (00:55) on 0.0.0.0:8790 — healthy,
     LAN worked (tailscale browser hit at 00:59).
  2. User's `run.sh` attempt correctly failed EADDRINUSE (service held the port).
  3. User's `kill`/`pkill` hit **the service's uvicorn** (SIGTERM → exit 143 at
     01:00:33). Uvicorn's graceful drain lingered ~30 s on the user's open
     browser keep-alive connections — but it closes the LISTENER immediately,
     so the port looked free while the old process was still dying.
  4. User re-ran `run.sh` at 01:00:30 inside that window → bound 127.0.0.1:8790
     (run.sh's default host) — localhost-only, no LAN.
  5. systemd auto-restarted the service (01:00:37 onward) → EADDRINUSE crash
     loop (restart counter 25+) against the manual instance → console down.
- Fix: verified no in-flight jobs on the manual instance (`hf-console jobs
  --json` — all `done`), killed the rogue `uv run`/uvicorn tree, `systemctl
  --user reset-failed hf-console && start`. Verified: listens 0.0.0.0:8790;
  shell 200 + authed /api/health 200 on localhost, LAN 192.168.1.234, tailscale
  100.72.1.84; CLI green.
- Lesson: with the systemd service installed (Session 1e), **run.sh is redundant
  and the service is the deployment of record** — don't run it to "bring the
  server up after reboot"; check `systemctl --user status hf-console` /
  `journalctl --user -u hf-console` instead. `pkill uvicorn` cannot tell the
  service's process from a manual one. Also: `scripts/run.sh` defaults to
  127.0.0.1 — a manual instance that wins the port race silently kills LAN
  access while localhost keeps working (deceptive). Hardening applied: a
  run.sh guard now refuses (and points at the service) when the unit is active.
  Deliberately NOT added: `SuccessExitStatus=143` on the unit — with
  `Restart=on-failure`, classifying an external SIGTERM (stray pkill) as failure
  is what makes the service self-heal; the red `failed` state after a deliberate
  `systemctl --user stop` is cosmetic (exit 143 = uvicorn's clean SIGTERM exit).
- **Next step**: unchanged (M5 polish list).

### 2026-12-04 · Session 2c (M6: serve launchers — run.sh + pensive.metadata)

- User request: one-click "Run" for models that carry the pensive-ai-research
  launcher pair (`run.sh` + `pensive.metadata/1`, 8 published) — decide GPU args
  from the metadata + live GPU state, prompt when resources are short, never
  disturb running serves, always show where a serve lands; grey out the control
  for models without a launcher.
- Server: `server/serve.py` (discovery incl. the `inference/run.sh` exclusion,
  pure pre-flight `decide()`, launch/stop/live-status via docker CLI), routes in
  `server/routes/serve.py` (info/preflight, launch with 409+preflight and
  force-gating, serves list, stop, logs), `serves` table + methods in db.py,
  scanner `launcher` flags + model `runnable` flag. `decide()` rules: free-VRAM
  floor per GPU from `requires`, idle preference (≤2 GiB used, mirroring the
  launchers' `GPU_FREE_MIB_MAX`), partial-fit allowed when `exclusive:false`,
  confirm-gated when exclusive, deny with per-GPU holder breakdown otherwise;
  RAM/port/weights/container/tier checks accumulate; GPU arg passed iff
  `serve.run_command` contains `<gpu_id>` (verified against all 8 metadata
  files). Docker is the serve-state source of truth (`live_status` merges
  inspect + /health probe, writes back).
- Web: model page ▶ Run button (disabled + tooltip when no launcher; tier badge
  when present), run modal with the WHERE highlight (GPU · port · container ·
  endpoint), per-GPU eligibility table, reasons/warnings, "Launch anyway" for
  confirm, live Serve panel (logs + stop); Jobs page gained a live Serves
  section. CSS only via theme vars. `api()` now attaches error bodies (409
  preflight round-trip).
- CLI: `serve-info`, `serve [--force]` (renders 409 preflight, exit 1 on
  refusal), `serves`, `serve-stop`, `serve-logs` — all with `--json`.
- Live-verified (test server :8791/:8792 + worktree DB): sarvam preflight →
  deny "container already running" (true at test time); DeepSeek-V4.1-Flash →
  deny with 3 stacked reasons (exited container, blocked tier, needs 2×76 GB);
  GLM KT → deny short by 3 GB on GPU1; full synthetic E2E (busybox container in
  /tmp/opencode/test-lib): ready-with-sharing-warning → launch on GPU 1 with
  arg → live state → stop → container gone; double-launch dedupe 409; usage
  events recorded; CLI human + --json verified. One logic bug caught live
  (confirm-level reasons masked the GPU deny — resource checks now skip only
  when a live serve owns the resources) + one rich-markup tag bug.
- Smoke: `serve-decision` (10-case matrix), `serve-launcher` (discovery +
  inference/ exclusion + broken JSON), `serve-metadata-live` (all 8 real files
  parse; run_command/gpus_free consistency) → 13/13.
- Docs: architecture.md §Serve launchers + API table rows; decisions recorded
  (no script-internals override; docker as truth; inference/run.sh exclusion;
  force semantics).
- **Next step**: unchanged (M5 polish list). When a GPU is actually free, the
  first real one-click launch (e.g. sarvam after stopping the manual container)
  is the remaining behavioral check — the preflight/launch path itself is
  E2E-verified synthetically.

### 2026-12-04 · Session 2d (M6b: running-serve discovery + stop by model)

- User request confirmed via questions: (a) stop scope = ANY running container
  whose name matches a library pensive.metadata (manual/external serves
  included), (b) surfaces = dashboard panel + library strip + run-modal stop.
- Server: `launcher_metadata_files()` walk (stat per model/quant dir — no full
  scan), `discover_running()` (docker inspect per declared container; GPU
  attribution = container main pid + /proc descendants ∩ nvidia-smi compute
  apps; `managed` flag + serve_id link when a console row is active;
  injectable probes → unit-testable). New routes: `GET /api/serves/running`,
  `POST /api/library/models/{p}/{m}/serve/stop` — container name always
  resolved server-side from the model's own metadata (client never supplies
  it); launcher `--stop` verb first, `docker rm -f <container>` fallback.
- Web: shared `runningServesHtml` (dashboard table + library chips), stop
  wiring with toasts, dashboard live tick now refreshes GPU panel + running
  panel together, run modal gains "■ Stop the running serve" when preflight
  denies with container-running (re-preflights after stop → ready).
- CLI: `hf-console running` (+--json); `serve-stop` now accepts a serve id OR
  PROVIDER/MODEL. Fixed a latent emit/render shape bug in `serves` human
  output (render iterated the wrapper dict; JSON path was unaffected).
- Verified: 14/14 smoke (new `serve-discovery` check with injected probes);
  live: real-library discovery shows the external sarvam serve (GPU 1 via pid
  match, http up, managed=false); synthetic E2E launch → discovered as
  managed+linked → stop via repo endpoint → container gone + row stopped.
- **Next step**: unchanged (M5 polish list).
