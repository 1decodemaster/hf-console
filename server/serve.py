"""Serve-launcher integration: the run.sh + pensive.metadata wrapper.

Some model dirs carry a launcher pair published by pensive-ai-research's
`push-to-pensive.sh`: a quant-specific (or model-root) `run.sh` script plus a
`pensive.metadata` JSON (schema `pensive.metadata/1`) declaring what the recipe
requires and where it serves. This module turns those files into a one-click
"Run" for the console:

  1. discovery   — find the launcher pair for a model/quant (never the
                   upstream `inference/run.sh` files some repos ship),
  2. pre-flight  — decide ready / confirm / deny against LIVE host facts
                   (per-GPU free VRAM, host RAM, port, container state),
  3. control     — launch `run.sh --serve [gpu_id]`, stop it, tail logs,
                   keeping a DB handle; live truth always comes from docker.

Decision principles (mirrors the scripts' own gates, which stay authoritative):

- `requires.gpus_free` N GPUs must each have `min_gpu_free_gb_per_gpu` FREE
  VRAM (used VRAM by other serves is not ours to count).
- A completely idle GPU (≤ EXCLUSIVE_SLACK_MB used) is always preferred; a
  partially-used GPU that still has enough free VRAM is a viable target only
  when the recipe is not `exclusive` — otherwise the user is asked to confirm
  (the script's own exclusivity gate may still refuse; we never override it).
- Not enough qualifying GPUs → deny with a per-GPU "who holds what" breakdown
  so the user knows what to free. Existing serves are never touched.
- Tier `blocked` never launches without an explicit confirmation carrying
  `status.blocked_reason`.

All subprocess helpers are defensive: a missing docker/nvidia-smi yields a
clear refusal reason, never an exception.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

# A GPU is considered "idle" when used VRAM is at or below this — mirrors the
# GPU_FREE_MIB_MAX=2000 exclusivity gate in the published launchers.
EXCLUSIVE_SLACK_MB = 2048.0

# `bash run.sh --serve` returns after the container starts (docker run -d);
# the engine load itself continues inside the container. Generous, but bounded.
LAUNCH_TIMEOUT_S = 300
STOP_TIMEOUT_S = 60
PROBE_TIMEOUT_S = 2.0

WEIGHT_SUFFIXES = (".gguf", ".safetensors", ".bin", ".pt", ".pth", ".onnx")


# --------------------------------------------------------------------------- #
# Launcher discovery
# --------------------------------------------------------------------------- #

def _read_metadata(path: Path) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    schema = str(data.get("schema", ""))
    if not schema.startswith("pensive.metadata/"):
        return None
    return data


def find_launcher(model_dir: Path, quant: str | None) -> dict | None:
    """Locate the run.sh + pensive.metadata pair for a model/quant.

    Quant dirs (like sarvamai/sarvam-30b-gguf/Q4_K_M) own their pair; other
    models keep it at the model root. The pseudo-quant "root" maps to the
    model dir itself. Upstream `inference/run.sh` files are never matched —
    only a pair in the model dir or a quant dir counts.
    """
    candidates: list[Path] = []
    if quant and quant != "root":
        candidates.append(model_dir / quant)
    candidates.append(model_dir)
    for d in candidates:
        script = d / "run.sh"
        meta_path = d / "pensive.metadata"
        if script.is_file() and meta_path.is_file():
            meta = _read_metadata(meta_path)
            if meta is None:
                # a pair with unparseable metadata is unusable — the decision
                # engine has nothing to run on; surface as "no launcher"
                return None
            return {
                "dir": str(d),
                "script": str(script),
                "metadata_path": str(meta_path),
                "metadata": meta,
            }
    return None


def has_weight_files(path: Path) -> bool:
    """True when the dir holds at least one weight-like file at its top level."""
    try:
        for entry in path.iterdir():
            if entry.is_file() and entry.suffix.lower() in WEIGHT_SUFFIXES:
                return True
    except OSError:
        pass
    return False


# --------------------------------------------------------------------------- #
# Host probes (port / docker)
# --------------------------------------------------------------------------- #

def port_in_use(port: int) -> bool:
    """True when something already listens on the port (any interface)."""
    for host in ("0.0.0.0", "127.0.0.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((host, port))
        except OSError:
            return True
    return False


def docker(*args: str, timeout: float = 10.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["docker", *args], capture_output=True, text=True,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 125, ""
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def container_state(name: str) -> str | None:
    """docker container status ('running', 'exited', …) or None if absent."""
    rc, out = docker("inspect", "-f", "{{.State.Status}}", name)
    if rc != 0:
        return None
    return out.strip() or None


def container_logs(name: str, tail: int = 100) -> str | None:
    rc, out = docker("logs", "--tail", str(tail), name)
    if rc != 0 and not out:
        return None
    return out[-8000:] or None


def http_probe(port: int) -> bool:
    """Best-effort readiness probe: /health (llama.cpp) then /v1/models."""
    for path in ("/health", "/v1/models"):
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}{path}", timeout=PROBE_TIMEOUT_S
            ) as resp:
                if resp.status < 500:
                    return True
        except Exception:  # noqa: BLE001 — probe is best-effort by design
            continue
    return False


# --------------------------------------------------------------------------- #
# Discovery: running serves across the whole library
# --------------------------------------------------------------------------- #

def launcher_metadata_files(root: Path) -> list[tuple[str, str, Path, dict]]:
    """(provider, model, dir, metadata) for every pensive.metadata in the library.

    Checks each model dir and its first-level subdirs (quant dirs) — the two
    places push-to-pensive publishes to. Read-only; cost ≈ one stat per dir.
    """
    found: list[tuple[str, str, Path, dict]] = []
    if not root.is_dir():
        return found
    try:
        providers = [p for p in os.scandir(root) if p.is_dir(follow_symlinks=False)]
    except OSError:
        return found
    for provider in providers:
        try:
            models = [m for m in os.scandir(provider.path) if m.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for model in models:
            model_dir = Path(model.path)
            candidates = [model_dir]
            try:
                candidates.extend(
                    Path(d.path) for d in os.scandir(model.path)
                    if d.is_dir(follow_symlinks=False) and not d.name.startswith(".")
                )
            except OSError:
                pass
            for d in candidates:
                meta_path = d / "pensive.metadata"
                if not meta_path.is_file():
                    continue
                meta = _read_metadata(meta_path)
                if meta is None:
                    continue
                found.append((provider.name, model.name, d, meta))
    return found


def _descendant_pids(pid: int, depth: int = 2) -> set[int]:
    """pid + descendants (engines spawn worker children that hold the GPU)."""
    pids = {pid}
    for _ in range(depth):
        nxt: set[int] = set()
        for p in pids:
            try:
                with open(f"/proc/{p}/task/{p}/children", encoding="utf-8") as f:
                    nxt.update(int(x) for x in f.read().split())
            except (OSError, ValueError):
                continue
        if not nxt:
            break
        pids |= nxt
    return pids


def container_gpu_ids(name: str, gpus: list[dict]) -> list[int]:
    """Best-effort GPU indices for a container: its main pid (docker inspect)
    plus descendants, intersected with nvidia-smi compute apps per GPU."""
    rc, out = docker("inspect", "-f", "{{.State.Pid}}", name)
    if rc != 0:
        return []
    try:
        pids = _descendant_pids(int(out.strip()))
    except ValueError:
        return []
    hits: set[int] = set()
    for g in gpus:
        if any(p.get("pid") in pids for p in g.get("procs", [])):
            hits.add(g["index"])
    return sorted(hits)


def discover_running(
    root: Path,
    gpus: list[dict],
    *,
    state_probe=container_state,
    http_probe_fn=http_probe,
    gpu_probe=container_gpu_ids,
    managed=None,
) -> list[dict]:
    """All launcher-declared containers currently running, across the library.

    A container belongs to a model iff its name matches that model's OWN
    pensive.metadata (server-resolved — never client-supplied). `managed` is a
    callable(repo_id, quant) -> serve row | None marking console-tracked serves.
    """
    entries: list[dict] = []
    for provider, model, mdir, meta in launcher_metadata_files(root):
        serve = meta.get("serve") or {}
        status = meta.get("status") or {}
        container = serve.get("container")
        if not container:
            continue
        if state_probe(container) != "running":
            continue
        repo_id = f"{provider}/{model}"
        quant = None if mdir == root / provider / model else mdir.name
        port = int(serve.get("port") or 0)
        row = managed(repo_id, quant) if managed else None
        script = mdir / "run.sh"
        entries.append({
            "repo_id": repo_id,
            "quant": quant,
            "container": container,
            "state": "running",
            "http_up": bool(port) and http_probe_fn(port),
            "port": port,
            "gpu_ids": gpu_probe(container, gpus),
            "runtime": serve.get("runtime"),
            "image": serve.get("image"),
            "tier": status.get("tier"),
            "measured": status.get("measured"),
            "managed": bool(row),
            "serve_id": row["id"] if row else None,
            "script": str(script) if script.is_file() else None,
            "endpoint": f"http://<host>:{port}/v1" if port else None,
        })
    entries.sort(key=lambda e: e["repo_id"])
    return entries


# --------------------------------------------------------------------------- #
# Pre-flight decision
# --------------------------------------------------------------------------- #

def _gb(mb: float) -> float:
    return round(mb / 1024.0, 1)


def _held_by(gpu: dict) -> str:
    procs = gpu.get("procs") or []
    if not procs:
        return ""
    return "; ".join(
        f"{Path(p.get('process_name', '?')).name} pid {p.get('pid')}"
        f" ({_gb(p.get('mem_mb', 0))} GB)"
        for p in procs[:3]
    )


def decide(
    meta: dict,
    *,
    gpus: list[dict],
    ram_available_bytes: int,
    weights_present: bool,
    port_busy: bool,
    container_state: str | None,
    active_serve: dict | None,
) -> dict:
    """Pure pre-flight decision — no side effects, fully unit-testable.

    Returns {"decision": ready|confirm|deny, "reasons": [], "warnings": [],
    "plan": {...}}. `reasons` explain the decision; `warnings` never block.
    """
    serve = meta.get("serve") or {}
    requires = meta.get("requires") or {}
    status = meta.get("status") or {}
    gpu_req = serve.get("gpu") or {}

    reasons: list[str] = []
    warnings: list[str] = []
    decision = "ready"

    def block(reason: str):
        reasons.append(reason)
        nonlocal decision
        decision = "deny"

    def confirm(reason: str):
        reasons.append(reason)
        nonlocal decision
        if decision != "deny":
            decision = "confirm"

    def warn(text: str):
        if text not in warnings:
            warnings.append(text)

    # ---- static facts -----------------------------------------------------
    need = int(requires.get("gpus_free") or gpu_req.get("count") or 1)
    min_free_gb = requires.get("min_gpu_free_gb_per_gpu")
    if min_free_gb is None:
        vram = gpu_req.get("vram_per_gpu_gb")
        min_free_gb = float(vram) + 2.0 if vram else None
    min_free_gb = float(min_free_gb) if min_free_gb is not None else None
    exclusive = bool(requires.get("exclusive", True))
    ram_req_gb = float(requires.get("min_host_ram_avail_gb") or 0)
    port = int(requires.get("port_free") or serve.get("port") or 0)
    run_command = str(serve.get("run_command") or "")
    pass_gpu_arg = "<gpu_id>" in run_command or (not run_command and need == 1)
    tier = str(status.get("tier") or "unknown")

    ram_avail_gb = round(ram_available_bytes / 1e9, 1)

    # ---- per-GPU eligibility ----------------------------------------------
    gpus = [g for g in gpus if "error" not in g]
    detail = []
    for g in gpus:
        free_mb = float(g.get("mem_total_mb", 0)) - float(g.get("mem_used_mb", 0))
        fits = min_free_gb is None or free_mb >= min_free_gb * 1024
        idle = fits and float(g.get("mem_used_mb", 0)) <= EXCLUSIVE_SLACK_MB
        detail.append({
            "index": g.get("index"),
            "used_gb": _gb(g.get("mem_used_mb", 0)),
            "total_gb": _gb(g.get("mem_total_mb", 0)),
            "free_gb": _gb(free_mb),
            "fits": fits,
            "idle": idle,
            "held_by": _held_by(g),
        })
    idle_ids = [d["index"] for d in detail if d["idle"]]
    fit_ids = [d["index"] for d in detail if d["fits"]]
    # pick order: most free VRAM first, lowest index on ties
    by_free = sorted(
        (d for d in detail if d["fits"]),
        key=lambda d: (-d["free_gb"], d["index"]),
    )

    # ---- container / dedupe (a live serve makes resource checks moot) -----
    skip_resources = False
    if active_serve:
        block(
            f"already serving via console: serve {active_serve['id']} "
            f"(state {active_serve['state']}, container "
            f"{active_serve.get('container') or '?'})"
        )
        skip_resources = True
    if container_state == "running":
        block(
            f"container '{serve.get('container')}' is already running — this "
            "recipe's serve is live (docker ps). Stop it first; nothing "
            "running will be touched."
        )
        skip_resources = True
    elif container_state:
        confirm(
            f"container '{serve.get('container')}' exists in state "
            f"'{container_state}' — the launcher may refuse or replace it; "
            "run --stop first for a clean slate"
        )

    gpu_arg = None
    chosen: list = []

    # ---- tier / port / weights / RAM / GPU placement ------------------------
    # (skipped only when a live serve already owns the resources)
    if not skip_resources:
        if tier == "blocked":
            confirm(
                "recipe tier is 'blocked'"
                + (f": {status.get('blocked_reason')}" if status.get("blocked_reason") else "")
                + " — launch anyway only if you accept this"
            )
        elif tier == "offload":
            warn(
                "tier 'offload': measured but slow (CPU offload / comm-bound) — "
                f"{status.get('measured') or 'see recipe'}"
            )

        if port and port_busy:
            block(
                f"port {port} is already in use — the recipe requires it free "
                "(stop the holder or change PORT env at the shell)"
            )
        if not weights_present:
            block("no weight files in the launcher dir — download incomplete?")
        if ram_req_gb and ram_avail_gb < ram_req_gb:
            block(
                f"host RAM: needs ≥ {ram_req_gb:.0f} GB available, "
                f"{ram_avail_gb:.0f} GB available — free memory or stop a "
                "RAM-heavy serve"
            )

        if len(fit_ids) < need:
            holders = "; ".join(
                f"GPU {d['index']}: {d['free_gb']} GB free"
                + (f" (held by {d['held_by']})" if d["held_by"] else " (idle)")
                for d in detail
            ) or "no GPUs visible to nvidia-smi"
            block(
                f"needs {need} GPU(s) with ≥ {min_free_gb:.0f} GB free VRAM each — "
                f"current state: {holders}. Free up a GPU and retry; running "
                "serves are never stopped automatically."
            )
        elif len(idle_ids) >= need:
            chosen = [d["index"] for d in by_free if d["idle"]][:need]
        elif not exclusive:
            chosen = [d["index"] for d in by_free][:need]
            warn(
                "GPU sharing: target GPU(s) already hold memory — the recipe "
                "does not require exclusivity, so this proceeds by design"
            )
        else:
            partial = " · ".join(
                f"GPU {d['index']} has {d['free_gb']} GB free but holds "
                f"{d['used_gb']} GB" + (f" ({d['held_by']})" if d["held_by"] else "")
                for d in by_free[:need]
            )
            confirm(
                f"only partially-used GPU(s) qualify ({partial}) — the recipe "
                "asks for an exclusive GPU; its own gate may refuse the launch. "
                "Free the GPU for a guaranteed clean run, or confirm to try."
            )

    if pass_gpu_arg and need == 1 and chosen:
        gpu_arg = str(chosen[0])

    if chosen:
        warn(f"submitting to GPU {','.join(map(str, chosen))}"
             + (f" (arg {gpu_arg})" if gpu_arg else "") + f" · port {port}")

    plan = {
        "needs_gpus": need,
        "min_gpu_free_gb": min_free_gb,
        "exclusive": exclusive,
        "gpus": chosen,
        "gpu_arg": gpu_arg,
        "pass_gpu_arg": pass_gpu_arg,
        "port": port,
        "port_free": not port_busy,
        "container": serve.get("container"),
        "container_state": container_state,
        "image": serve.get("image"),
        "runtime": serve.get("runtime"),
        "tier": tier,
        "measured": status.get("measured"),
        "ram_required_gb": ram_req_gb or None,
        "ram_available_gb": ram_avail_gb,
        "endpoint": f"http://<host>:{port}/v1" if port else None,
        "gpus_detail": detail,
    }
    return {"decision": decision, "reasons": reasons, "warnings": warnings, "plan": plan}


# --------------------------------------------------------------------------- #
# Control: launch / stop / live status
# --------------------------------------------------------------------------- #

def launch_script(script: str, gpu_arg: str | None, timeout: float = LAUNCH_TIMEOUT_S) -> dict:
    """Run `bash run.sh --serve [gpu_id]` synchronously (it exits once the
    container is started; the engine keeps loading inside docker)."""
    cmd = ["bash", script, "--serve"]
    if gpu_arg:
        cmd.append(gpu_arg)
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False,
            cwd=str(Path(script).parent),
        )
        return {
            "returncode": proc.returncode,
            "output": ((proc.stdout or "") + (proc.stderr or ""))[-4000:],
        }
    except subprocess.TimeoutExpired as e:
        return {"returncode": 124, "output": f"launcher timed out after {timeout}s\n{e}"}
    except OSError as e:
        return {"returncode": 127, "output": f"failed to run launcher: {e}"}


def stop_script(script: str, container: str | None, timeout: float = STOP_TIMEOUT_S) -> dict:
    """Stop via the launcher's own --stop verb; docker fallback if the script
    is gone. Only ever touches THIS recipe's container."""
    if script and Path(script).is_file():
        try:
            proc = subprocess.run(
                ["bash", script, "--stop"], capture_output=True, text=True,
                timeout=timeout, check=False, cwd=str(Path(script).parent),
            )
            if proc.returncode == 0:
                return {"returncode": 0, "output": ((proc.stdout or "") + (proc.stderr or ""))[-2000:]}
        except (OSError, subprocess.TimeoutExpired) as e:
            out = str(e)
        else:
            out = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
        # fall through to docker fallback
    if container:
        rc, out = docker("rm", "-f", container)
        return {"returncode": rc, "output": out or "docker rm -f"}
    return {"returncode": 1, "output": "no launcher script and no container name"}


def live_status(row: dict) -> dict:
    """Live truth for a serve row: docker state + HTTP readiness, written back
    into `state` (the DB row is only a handle; docker is the source of truth)."""
    container = row.get("container")
    state = row.get("state", "launching")
    port = row.get("port") or 0
    if row.get("state") == "stopped" and not container:
        return {**row, "live_state": "stopped", "http_up": False}

    cstate = container_state(container) if container else None
    http_up = bool(port) and http_probe(port) if cstate == "running" else False

    if cstate == "running":
        live = "up" if http_up else "launching"
    elif cstate is None:
        live = "failed" if state not in ("stopped",) else "stopped"
    else:
        live = "failed"

    merged = {**row, "live_state": live, "container_state": cstate, "http_up": http_up}
    if live != state:
        merged["state"] = live
        merged["updated_at"] = time.time()
    return merged


def serve_row_summary(row: dict) -> dict:
    """Compact, UI-facing shape of a serve row (adds WHERE highlighting)."""
    return {
        "id": row.get("id"),
        "repo_id": row.get("repo_id"),
        "quant": row.get("quant"),
        "state": row.get("state"),
        "gpu_ids": row.get("gpu_ids"),
        "port": row.get("port"),
        "container": row.get("container"),
        "image": row.get("image"),
        "runtime": row.get("runtime"),
        "endpoint": f"http://<host>:{row['port']}/v1" if row.get("port") else None,
        "detail": row.get("detail"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
