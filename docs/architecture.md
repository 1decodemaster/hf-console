# Architecture

Last updated: 2026-12-04 (serve launchers). If you change behavior, change this file
in the same commit (see `AGENTS.md` §1).

## Purpose

Manage a ~16 TB local Hugging Face model library (`/trunk/ai/huggingface/models`,
layout `provider/model/[quant]/`) through a REST API + web UI + CLI, replacing
ad-hoc CSV-driven bulk-download scripts, with disk safety as a first-class concern
(the hosting ZFS dataset is 99% full).

## Components

```
web/ (SPA, zero-build)      cli/ (typer + rich, --json everywhere)
        │  HTTP/JSON                 │  HTTP/JSON
        ▼                            ▼
server/main.py ── FastAPI app, mounts web/, OpenAPI at /docs
  ├─ routes/      HTTP layer only; parses/validates, delegates, shapes responses
  ├─ config.py    paths, port, token resolution, feature flags (env > config.toml > defaults)
  ├─ db.py        SQLite (data/console.db): jobs, usage/download events, serves, kv cache
  ├─ library.py   read-only scanner of the library root → providers/models/quants/files
  ├─ hub.py       huggingface_hub wrapper: whoami, search, model info, raw README fetch
  ├─ jobs.py      download queue (worker threads), progress, cancel, disk pre-check
  ├─ serve.py     run.sh + pensive.metadata launchers: discovery, pre-flight, launch/stop
  ├─ metrics.py   event recording + aggregates (top used, downloads 30d, disk by provider)
  ├─ system.py    host facts: nvidia-smi (GPUs + compute procs), df/lsblk, /proc cpu+ram
  └─ readme.py    markdown → sanitized HTML, relative URLs → huggingface.co resolve URLs
theme.json ── single source of design tokens → injected as CSS vars into web/index.html
              and loaded by cli/theme.py for rich styles
```

### Why this shape

- **CLI talks to the API, never to the filesystem directly.** One source of truth for
  library state (server), so remote use, the web UI, and agents see identical data.
- **SQLite for state** — zero-ops, single file under `data/` (gitignored). Survives
  restarts; the queue is drained/reconciled at startup.
- **Zero-build web** — no node_modules, no bundler on a box with 286 GB free. The SPA
  is 3 files; the server injects theme CSS vars so web and CLI can't drift.
- **Scanner is synchronous** — verified: full walk is ~11k files / ~0.03s warm.
  No background du machinery needed unless the library grows 100×.

## Library layout contract

```
<trunk/ai/huggingface/models>/
  └── <provider>/              # HF org/author; "misc" for org-less repo ids
        └── <model>/           # repo name
              ├── [files]      # weights + configs at this level ⇒ no quant split
              └── <quant>/     # e.g. Q4_K_M, Q8_0, FP8 — a quant variant iff it
                               #   contains weight files (gguf/safetensors/bin)
```

- **Quant detection**: a subdirectory of a model dir is a quant variant iff it holds
  weight-like files; a model dir with weight files directly at its root has the
  pseudo-quant `root`. Dotfiles/dirs (`.cache`) are skipped everywhere.
- **Model metadata** is derived, not stored as truth: `config.json` (architectures,
  model_type), `*.index.json` (`metadata.total_size` → weight bytes), README YAML
  frontmatter (`license`, `pipeline_tag`). Scanner output is authoritative for
  *what exists on disk*; DB caches only volatile aggregates if ever needed.
- **Launcher flags**: every variant also reports `launcher` (`run.sh` +
  `pensive.metadata` published side-by-side) and models report a derived
  `runnable` flag — two stat calls per variant, powers the web Run control.

## Download pipeline (mirrors legacy scripts exactly)

1. `POST /api/hub/download {repo_id, quant?}` → **idempotent per (repo_id, quant)**:
   if a queued/downloading job already exists for the pair, that job is returned
   with `deduplicated: true` instead of spawning a duplicate (double-click, second
   tab, CLI re-run). Only then is HF model info resolved incl. per-file sizes
   (`files_metadata=True`).
2. **Disk pre-check**: `expected = Σ file sizes (+5%)`; compared against free space of
   the target filesystem (walks up to the nearest existing ancestor for statvfs);
   refuse with a clear error when insufficient. Non-negotiable (dataset is ~98–99%
   full). Additionally, a requested quant must match at least one *weight* file
   (`*.gguf|safetensors|bin|pt|pth|onnx`) — metadata-only matches are rejected.
3. Target dir: `library_root/provider/model[/quant]`; org-less repos → `misc/`.
4. `snapshot_download(..., local_dir=target, max_workers=8, token=…)`:
   - quant given → `allow_patterns = [f"*{quant}*"] + ["*.json", "*.md", "*.txt"]`
     (same convention as `/trunk/ai/scripts/hf_bulk_download_v2.py`);
   - no quant → full snapshot;
   - transfer acceleration: `HF_XET_HIGH_PERFORMANCE=1` (huggingface_hub 2.x
     deprecated `hf_transfer`; Xet is built in — verified against hf_hub 2.5.0);
   - `tqdm_class` hook reports byte progress into the job record.
5. Job record in SQLite: queued → downloading → done/failed/cancelled, with
   `done_bytes/total_bytes`, current file, speed. Progress is **reconciled against
   the target dir every ≥2 s** (`dir_stats`) because Xet downloads don't emit
   reliable per-file tqdm closes (`files_done` is reconciled the same way). Cancel
   is cooperative (flag checked in the tqdm update hook). Startup reconciles jobs
   stuck in `queued|downloading` → `failed`.
6. On completion: download event recorded (bytes = final dir size, duration, speed).
   Known nuance: re-running a download over an already-complete dir records the
   dir size as "downloaded" even though files were only verified — accepted for
   now; documented here so nobody is surprised by the 30-day series.

## Serve launchers (`run.sh` + `pensive.metadata`)

Some model dirs carry a launcher pair published by pensive-ai-research's
`push-to-pensive.sh` (8 as of 2026-12-04): a `run.sh` script next to a
`pensive.metadata` JSON (`schema: pensive.metadata/1`) — at the **quant dir**
level (e.g. `sarvamai/sarvam-30b-gguf/Q4_K_M/`) or the **model root**. Upstream
`inference/run.sh` files that ship inside some repos are never treated as
launchers. `server/serve.py` turns these into a one-click Run:

- **Discovery** (`find_launcher`): quant dir first, then model root; a pair with
  unparseable metadata counts as absent. Route-level: no quant given →
  quant-dir launchers win over a root pair.
- **Pre-flight** (`decide`, pure + unit-tested): against LIVE host facts.
  - `requires.gpus_free` N GPUs must each have `min_gpu_free_gb_per_gpu` *free*
    VRAM (a GPU at ≤ 2 GiB used counts as idle — mirrors the launchers' own
    `GPU_FREE_MIB_MAX=2000` exclusivity gate).
  - Idle GPUs win (most free VRAM first, lowest index on ties). A
    partially-used GPU with enough free VRAM is used directly when
    `exclusive: false` (sharing warning); when `exclusive: true` the decision
    is **confirm** — the user is asked, and warned that the script's own gate
    may still refuse. The console never overrides script internals.
  - Fewer qualifying GPUs than needed → **deny** with a per-GPU breakdown of
    who holds what. Running serves are never stopped automatically.
  - Host RAM (`min_host_ram_avail_gb`), port (`port_free`, socket bind test),
    weights present, container state (`docker inspect`), an already-tracked
    console serve (dedupe, like downloads) and `status.tier`
    (`blocked` → confirm with `blocked_reason`; `offload` → warning) are all
    enforced; every reason accumulates, decision = worst severity.
  - When a live serve owns the resources (container running / console serve
    active), resource checks are skipped — the actionable reason is "already
    running".
- **GPU arg contract** (from the launchers themselves): `serve.run_command`
  containing `<gpu_id>` → the chosen GPU id is passed as the first bare arg
  (single-GPU recipes map it to `GPU_ID`/`GPU`/`CUDA_VISIBLE_DEVICES`);
  multi-GPU recipes take no arg. `serve.gpu.count == 1` is the fallback.
- **Launch**: `bash run.sh --serve [gpu_id]` runs synchronously (bounded
  300 s — the scripts return once the container starts; the engine keeps
  loading inside docker). Serve rows live in the `serves` table; **docker is
  the source of truth** — `live_status()` merges `docker inspect` + an HTTP
  probe (`/health`, then `/v1/models`) into every read and writes state back
  (`launching|up|failed|stopped`). A successful launch records a `load` usage
  event (engine = runtime, note = GPU/port/container).
- **Stop**: the launcher's own `--stop` verb; `docker rm -f <container>` only
  as fallback when the script is gone, and only ever for that recipe's
  container.
- **Where it lands is always surfaced**: every response/UI view states GPU
  ids, port, container name, image — the web modal highlights it (`serve-where`)
  and the endpoint link appears once the serve is up.
- The script remains the final authority (shard counts, its own exclusivity
  gates) — the console only refuses early with a human answer.

### Running-serve discovery (docker, any launcher)

`GET /api/serves/running` walks the library for `pensive.metadata` files (model
root + first-level subdirs — a stat per dir, no full scan) and probes each one's
declared `serve.container` via `docker inspect`. Anything `running` is listed —
**whether the console launched it or not** (manual serves show as
`managed: false`/`external`); GPU attribution is best-effort: container main
pid + descendants intersected with nvidia-smi compute apps. A console-tracked
serve row (state launching/up) links the entry to its `serve_id`.

`POST /api/library/models/{p}/{m}/serve/stop` stops a discovered serve. The
container name is **always resolved server-side from that model's own
pensive.metadata** — never accepted from the client — so unrelated containers
(system stacks, other users' docker work) are unreachable by construction. The
launcher's `--stop` verb runs first (recipe bookkeeping), with
`docker rm -f <that container only>` as fallback when the script is gone. A
tracked serve row is updated to `stopped`. The same endpoint powers the
run-modal's "stop the running serve" button (shown when preflight denies with
"container already running"), closing the stop → relaunch loop.

## Metrics model

- `usage` events: appended via `POST /api/library/models/{p}/{m}/usage`
  (`kind: load|reference|benchmark`, optional engine/note). CLI: `hf-console use …`.
  Inference engines (future: `pensive-ai-research`) record loads through the API.
- `download` events: recorded automatically by the job pipeline.
- Aggregates (`GET /api/metrics/summary`): totals, per-provider disk usage, top-used
  models, 30-day download series. All plain JSON; web renders as cards/sparklines.

## System info (`GET /api/system`)

- GPUs: `nvidia-smi --query-gpu=...` (name, mem, util, temp, power) +
  `--query-compute-apps=...` joined with `ps` to name the consuming processes/services.
- Disks: `df` for the mounts that matter (/, /trunk, /trunk/ai, /mnt/scratch) +
  `lsblk -J` tree for topology; library totals from the scanner.
- CPU/RAM/load: `/proc/cpuinfo`, `/proc/meminfo`, `/proc/loadavg` — cheap, no deps.
- All parsers are defensive: if `nvidia-smi` is absent/odd, return an empty GPU list
  with an error note — never fail the endpoint.

## Response caching (server-side, stale-while-revalidate)

`server/cache.py` (TTLCache singleton) caches the slowly-changing endpoints:
`/api/library` (30 s), `/api/library/models/{p}/{m}` (20 s), rendered/raw README
(300 s), `/api/metrics/summary` (10 s). Behavior:

- Fresh request → served from cache (`X-Cache: HIT`, `X-Cache-Age: n`).
- Expired → the stale value is served immediately and a background thread
  recomputes (`X-Cache: STALE`) — pages never block on a rescan.
- `?refresh=1` recomputes synchronously (`X-Cache: MISS`) — used by the web
  refresh button and by the "always live" toggle.
- **Invalidation is event-driven**: download jobs reaching a terminal state
  (done/failed/cancelled — partial files count), deletes (incl. root-variant),
  and usage events drop the affected `model:<repo>`/`readme:<repo>`/`summary`/
  `library` keys. TTLs are backstops only.
- NEVER cached: `/api/system` (GPU/process facts), `/api/jobs`, `/api/hub/*`.

Web controls (top bar): **always live** toggle — OFF (default) = cached mode
with dynamic sections (dashboard GPU panel, system page, jobs, discover) still
auto-refreshing; ON = client sends `refresh=1` on every cacheable fetch (the
old always-fresh behavior). The **↻** button beside it refetches everything in
the current tab with a forced recompute. A cache chip shows the current view's
cache state. The CLI is unaffected (same data, headers available).

## Security model

- Listens on `0.0.0.0:8790` when deployed as the systemd user unit
  (`scripts/hf-console.service`, enabled with linger) — remote access via
  Tailscale. `scripts/run.sh` (manual/dev launcher) refuses to start while the
  unit is active — a manual instance that wins the port race crash-loops the
  service's auto-restart, and run.sh's default 127.0.0.1 bind silently breaks
  LAN access (Session 2b outage). All `/api/*` routes require `Authorization: Bearer …` **when**
  `HF_CONSOLE_API_KEY` / `config.toml api_key` is set (it is, in the live
  deployment); the static UI shell intentionally stays open (no data in it) so
  the UI can prompt for the key once and store it in localStorage.
- Stricter alternative: bind uvicorn to the tailscale IP only.
- Token resolution for HF calls (server-side only): env `HF_TOKEN` → `config.toml`
  → legacy CSV `/trunk/ai/scripts/HF_TOKEN` (CSV rows `name, value`).
- README renderer: HTML is sanitized (no raw HTML passthrough), images/links
  restricted to http(s); relative URLs rewritten to
  `https://huggingface.co/<repo>/resolve/main/<path>`.

## API surface (M1–M4 target)

| Method & path | Purpose |
|---|---|
| `GET /api/health` | liveness + version |
| `GET /api/theme` | theme tokens (web fallback) |
| `GET /api/library` | full tree: providers → models → quants (sizes, file counts, meta) |
| `GET /api/library/models/{provider}/{model}` | model detail: files per quant, config summary, usage stats |
| `DELETE /api/library/models/{provider}/{model}?confirm=<model>` | delete whole model |
| `DELETE /api/library/models/{provider}/{model}/quants/{quant}?confirm=<quant>` | delete one quant variant |
| `POST /api/library/models/{provider}/{model}/usage` | record usage event |
| `GET /api/library/models/{provider}/{model}/serve?quant=` | launcher info + live pre-flight (ready/confirm/deny + plan) |
| `POST /api/library/models/{provider}/{model}/serve` | launch via run.sh (`{quant?, force?}`); 409 carries preflight |
| `GET /api/serves` | serve handles + live docker/HTTP state |
| `GET /api/serves/running` | docker-discovered running serves across the library (external ones included) |
| `POST /api/serves/{id}/stop` | stop a serve (launcher `--stop`) |
| `POST /api/library/models/{provider}/{model}/serve/stop` | stop a discovered serve by model (container resolved from its metadata) |
| `GET /api/serves/{id}/logs?tail=` | docker logs tail (launcher output fallback) |
| `GET /api/hub/whoami` | account linked via token |
| `GET /api/hub/search?q=&author=&limit=` | hub discovery |
| `GET /api/hub/models/{repo_id}` | hub model info incl. file sizes, gated flag |
| `POST /api/hub/download` | enqueue download job (pre-checked) |
| `GET /api/jobs` / `POST /api/jobs/{id}/cancel` / `POST /api/jobs/{id}/retry` | queue control |
| `GET /api/metrics/summary` | aggregates for dashboard |
| `GET /api/system` | GPU/disk/cpu/ram facts |
| `GET /api/library/models/{provider}/{model}/readme` | rendered HTML (`?raw=1` → markdown text) |

## Extension points (planned, not built)

- **`/api/inference/*`** namespace for `~/workspace/github/pensive-ai-research`:
  partially realized by the serve-launcher feature (`server/serve.py`, 2026-12-04) —
  the console now launches/stops the published `run.sh` recipes itself. A future
  `/api/inference/*` namespace would cover recipe *authoring* (push-to-pensive)
  and run-log bookkeeping, which still live in that repo. Design constraint kept
  today: library detail responses always include absolute local paths per quant so
  external tools never re-derive them.
- **Local agent integration**: agents drive the console via CLI `--json` (or OpenAPI
  directly). `docs/progress.md` + `AGENTS.md` are the cross-session memory.
- **Extra library roots** (e.g. `~/.cache/huggingface`, `/mnt/scratch`) — config list;
  scanner already takes a root argument.
