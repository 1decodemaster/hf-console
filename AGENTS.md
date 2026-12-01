# AGENTS.md — working rules for this repo

This repo (`hf-console`) is developed primarily by coding agents across multiple,
independent sessions. The rules below exist so that any session can resume cleanly
and nothing outside this repo is ever damaged.

## 0. Read before doing anything

1. `docs/progress.md` — current milestone state, decisions log, session history.
2. `docs/architecture.md` — how the pieces fit together and *why*.
3. `git log --oneline -20` and `git status` — see what the last session left behind.

## 1. Session protocol (start → work → finish)

**Starting a session:**

```bash
cd /trunk/ai/hf-console
cat docs/progress.md            # where did the last session stop?
git log --oneline -10
git status                      # uncommitted work? finish/commit it first
uv sync                         # restore .venv from uv.lock
```

**Working:**

- Do feature work in a **git worktree**, not directly on `main` (see §4).
- Follow the code conventions of surrounding code; no drive-by reformatting.
- Every behavior change must be reflected in `docs/architecture.md` (API surface,
  data model, theme pipeline) — these docs are the contract for the next session.

**Finishing a session (non-negotiable):**

1. Update `docs/progress.md`: tick/advance milestones, append a dated session entry
   (what was done, what was learned, exact next step).
2. Commit (worktree), merge to `main` if the milestone is verified, delete the
   worktree.
3. Never leave `main` in a state that fails `uv run python -m server.smoke` (see §5).

## 2. Hard safety rules

- **The blast radius of this repo is `/trunk/ai/hf-console/` only.** Siblings
  (`/trunk/ai/scripts`, `/trunk/ai/huggingface`, `/trunk/ai/gguf`, `/trunk/ai/datasets`)
  contain 16 TB of the user's models and their original tooling. Never write,
  move, rename, or delete anything there from this repo's code or tooling — except
  through the app's own download/delete pipeline doing its intended job.
- **Deletion is the most dangerous operation.** It must: resolve the path, verify it
  is strictly inside the library root, reject symlinks escaping the root, require an
  explicit `confirm` value equal to the leaf name being deleted, and log an event.
  Never weaken these checks. Never bulk-delete in tests.
- **Disk is nearly full** (`trunk/ai` ZFS dataset: ~286 GB free of 17 TB, 99% used).
  Every download must pre-check `shutil.disk_usage()` against the expected repo size
  and refuse when insufficient. Never bypass or loosen the pre-check.
- **Secrets**: the HF token is read from env `HF_TOKEN` → `config.toml` → the legacy
  CSV `/trunk/ai/scripts/HF_TOKEN`. Never print tokens, never commit `config.toml`
  or anything containing `hf_...` strings. `data/`, `.venv/`, `config.toml` are
  gitignored — keep them that way.
- **Read-only integration**: the library scanner must only ever read (os.scandir /
  stat). The only writes into the library are download targets and confirmed deletes.

## 3. Environment facts (verified 2026-12-01)

| Fact | Value |
|---|---|
| Python | 3.14.4 system-wide, **no pip** — always use `uv` (`~/.local/bin/uv`) |
| Dependency mgmt | `uv sync` / `uv run` from `pyproject.toml` + committed `uv.lock` |
| Library root | `/trunk/ai/huggingface/models` — `provider/model/[quant]/`; `misc/` for org-less repos |
| Library size | ~16 TB, ~11k files, 45 providers; full scan ≈ instant (11k stat calls) |
| Filesystem | ZFS pool `trunk`; dataset `trunk/ai` 17 TB, 99% used |
| GPUs | 2× NVIDIA RTX PRO 5000 72GB Blackwell (`nvidia-smi` available) |
| HF token | `/trunk/ai/scripts/HF_TOKEN` is a CSV: header `name, value`, row `hf_download, hf_…` |
| Legacy cache | `~/.cache/huggingface` (84 GB) exists but is NOT the library; out of scope unless surfaced deliberately |
| Legacy scripts | `/trunk/ai/scripts/hf_bulk_download*.py` define the layout conventions we mirror |
| Future consumer | `~/workspace/github/pensive-ai-research` (inference scripts; repo not scaffolded yet) |

## 4. Git worktree workflow

`main` is always the merged, verified state. Feature work happens in worktrees so a
crashed or paused session never leaves `main` broken, and parallel sessions don't
stomp each other.

```bash
# create a worktree for a milestone/feature (branch auto-named from the worktree)
git worktree add ../hf-console-wt-feature-x -b feat/feature-x

# work there; run/tests must be executed with cwd inside the worktree
cd ../hf-console-wt-feature-x && uv sync

# merge when verified, then clean up
cd /trunk/ai/hf-console
git merge --no-ff feat/feature-x
git worktree remove ../hf-console-wt-feature-x
git branch -d feat/feature-x
```

OpenCode agents can use `tools.opencode.worktree_create(name)` /
`tools.opencode.worktree_list()` / `tools.opencode.worktree_remove(directory)` instead
of raw git.

Rules:
- One worktree per milestone/feature; name it after the milestone (e.g. `core-server`).
- Worktrees live **outside** the repo dir (`../hf-console-wt-*`) so the scanner and
  static mounts never pick them up.
- `docs/progress.md` updates happen in the worktree and merge together with the code.

## 5. Running & verifying

```bash
uv sync                                              # deps from lock
uv run uvicorn server.main:app --port 8790           # server (or ./scripts/run.sh)
uv run hf-console status                             # CLI → API smoke test
uv run python -m server.smoke                        # offline checks: scanner, theme, db, config
uv run hf-console <cmd> --json                       # every command has --json (agent contract)
```

OpenAPI docs at `/docs` when the server runs. The web UI is zero-build: edit
`web/*`, hard-refresh — no bundler, no node_modules.

## 6. Conventions

- **Theme**: no hardcoded colors anywhere. Web reads CSS custom properties generated
  from `theme.json`; CLI styles come from `cli/theme.py` loading the same file. Add a
  token to `theme.json`, then use it in both places.
- **CLI**: every command prints human output by default and exact JSON with `--json`.
  Local agents and future inference tooling consume `--json`; do not break it.
- **API**: all routes under `/api/*`; JSON only; no HTML from the API except the
  rendered-README endpoint. Errors are `{"detail": "..."}` (FastAPI default).
- **Server modules stay single-responsibility**: `library.py` (scan), `hub.py` (HF
  API), `jobs.py` (download queue), `metrics.py` (events + aggregates), `system.py`
  (host info), `readme.py` (render), `config.py`, `db.py`, `routes/*` (HTTP only).
- **Naming**: follow the layout contract — `provider/model/[quant]`; an org-less repo
  goes under provider `misc`.
- **Commits**: imperative mood, one concern per commit, reference milestone id
  (`M2: ...`).

## 7. When something is ambiguous

Check `docs/progress.md` Decisions first — if the decision isn't recorded there,
make the most conservative choice (don't delete, don't write, don't block), record
the decision with rationale, and flag it to the user in the session summary.
