"""Serve routes: pre-flight info, launch, stop, logs for run.sh launchers.

HTTP layer only — decisions live in server/serve.py. Launch/stop responses
always state WHERE the serve lands (GPU ids, port, container, image) so the
UI can highlight it.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import cache
from .. import serve as svc
from ..library import model_dir

router = APIRouter(prefix="/api", tags=["serve"])


class ServeIn(BaseModel):
    quant: str | None = None
    force: bool = False


class ServeStopIn(BaseModel):
    quant: str | None = None


def _launcher_or_404(request: Request, provider: str, model: str, quant: str | None):
    """Resolve the launcher pair; when no quant is given, quant-dir launchers
    win over a model-root pair (sarvam keeps its pair inside Q4_K_M/).
    Returns (model_dir, launcher, quant_used)."""
    root = request.app.state.cfg.library_root
    mdir = model_dir(root, provider, model)
    if mdir is None:
        raise HTTPException(404, f"model not found: {provider}/{model}")

    def _no_launcher() -> HTTPException:
        return HTTPException(
            404,
            f"no run.sh + pensive.metadata launcher for {provider}/{model}"
            + (f"/{quant}" if quant else "")
            + " (only models published via pensive-ai-research push-to-pensive have one)",
        )

    if quant and quant != "root":
        launcher = svc.find_launcher(mdir, quant)
        if launcher is None:
            raise _no_launcher()
        return mdir, launcher, quant

    from ..library import quant_subdirs

    for q in quant_subdirs(mdir):
        launcher = svc.find_launcher(mdir, q)
        if launcher is not None:
            return mdir, launcher, q
    launcher = svc.find_launcher(mdir, None)  # model-root pair
    if launcher is None:
        raise _no_launcher()
    return mdir, launcher, "root"


def _preflight(request: Request, mdir: Path, launcher: dict, quant_used: str) -> dict:
    """Assemble the full pre-flight payload: launcher facts + live decision."""
    meta = launcher["metadata"]
    repo_id = f"{mdir.parent.name}/{mdir.name}"
    quant_key = quant_used if quant_used and quant_used != "root" else None

    system = request.app.state.system()
    gpus = system.get("gpus", [])
    ram_avail = system.get("cpu_ram", {}).get("mem_available_bytes", 0)

    port = int((meta.get("requires") or {}).get("port_free")
               or (meta.get("serve") or {}).get("port") or 0)
    container = (meta.get("serve") or {}).get("container")
    weights_present = svc.has_weight_files(Path(launcher["dir"]))
    active = request.app.state.db.active_serve(repo_id, quant_key)

    decision = svc.decide(
        meta,
        gpus=gpus,
        ram_available_bytes=ram_avail,
        weights_present=weights_present,
        port_busy=svc.port_in_use(port) if port else False,
        container_state=svc.container_state(container) if container else None,
        active_serve=active,
    )

    serves = [
        svc.serve_row_summary(svc.live_status(r))
        for r in request.app.state.db.list_serves()
        if r["repo_id"] == repo_id and (quant_key is None or r.get("quant") == quant_key)
    ]
    return {
        "available": True,
        "repo_id": repo_id,
        "quant": quant_used,
        "script": launcher["script"],
        "dir": launcher["dir"],
        "metadata": meta,
        "preflight": decision,
        "serves": serves,
    }


@router.get("/library/models/{provider}/{model}/serve")
def serve_info(provider: str, model: str, request: Request, quant: str | None = None):
    """Launcher info + live pre-flight for the Run button (never cached)."""
    mdir, launcher, quant_used = _launcher_or_404(request, provider, model, quant)
    return _preflight(request, mdir, launcher, quant_used)


@router.post("/library/models/{provider}/{model}/serve")
def serve_launch(provider: str, model: str, body: ServeIn, request: Request):
    """Launch the recipe: re-runs pre-flight server-side, then executes
    `bash run.sh --serve [gpu_id]`. 409 + preflight payload when the decision
    is confirm (retry with force=true) or deny (force cannot override deny)."""
    mdir, launcher, quant_used = _launcher_or_404(request, provider, model, body.quant)
    pre = _preflight(request, mdir, launcher, quant_used)
    decision = pre["preflight"]
    plan = decision["plan"]

    if decision["decision"] == "deny":
        return JSONResponse(
            status_code=409,
            content={
                "detail": "refused: " + " | ".join(decision["reasons"]),
                "preflight": decision,
            },
        )
    if decision["decision"] == "confirm" and not body.force:
        return JSONResponse(
            status_code=409,
            content={
                "detail": "confirmation required: " + " | ".join(decision["reasons"]),
                "preflight": decision,
            },
        )

    gpu_ids = ",".join(map(str, plan["gpus"])) or None
    meta = pre["metadata"]
    db = request.app.state.db
    quant_record = quant_used if quant_used and quant_used != "root" else None
    serve_id = db.create_serve(
        repo_id=pre["repo_id"],
        quant=quant_record,
        script_path=pre["script"],
        container=plan["container"],
        port=plan["port"],
        gpu_ids=gpu_ids,
        image=plan["image"],
        runtime=plan["runtime"],
        detail="launching…",
    )

    result = svc.launch_script(pre["script"], plan["gpu_arg"])
    ok = result["returncode"] == 0
    db.update_serve(
        serve_id,
        state="launching" if ok else "failed",
        detail=f"rc={result['returncode']}\n{result['output']}"[-4000:],
    )
    if ok:
        db.record_usage(
            provider, model, quant_record,
            "load",
            engine=plan["runtime"] or "run.sh",
            note=f"run.sh serve on GPU {gpu_ids or '?'} port {plan['port']}"
                 f" container {plan['container']}",
        )
        cache.invalidate_repo(pre["repo_id"])
        cache.CACHE.invalidate(cache.KEY_SUMMARY)

    row = svc.live_status(db.get_serve(serve_id))
    return {
        "ok": ok,
        "serve": svc.serve_row_summary(row),
        "preflight": decision,
        "launch_output": result["output"],
        "submitted_to": {
            "gpus": plan["gpus"],
            "gpu_arg": plan["gpu_arg"],
            "port": plan["port"],
            "container": plan["container"],
            "image": plan["image"],
            "runtime": plan["runtime"],
        },
    }


@router.get("/serves")
def serves_list(request: Request, limit: int = 50):
    """All serve handles with live docker/HTTP state merged in."""
    rows = request.app.state.db.list_serves(limit=limit)
    return {"serves": [svc.serve_row_summary(svc.live_status(r)) for r in rows]}


@router.get("/serves/running")
def serves_running(request: Request):
    """Discovered running serves across the whole library: any container whose
    name matches a model's own pensive.metadata — console-launched or not."""
    root = request.app.state.cfg.library_root
    system = request.app.state.system()
    gpus = [g for g in system.get("gpus", []) if "error" not in g]
    db = request.app.state.db
    return {"running": svc.discover_running(root, gpus, managed=db.active_serve)}


@router.post("/library/models/{provider}/{model}/serve/stop")
def serve_stop_repo(provider: str, model: str, body: ServeStopIn, request: Request):
    """Stop a discovered running serve by model. The container name comes from
    that model's OWN pensive.metadata (never the client); the launcher's
    --stop verb runs first, `docker rm -f <container>` is the fallback."""
    mdir, launcher, quant_used = _launcher_or_404(request, provider, model, body.quant)
    container = (launcher["metadata"].get("serve") or {}).get("container")
    if not container:
        raise HTTPException(400, "pensive.metadata declares no container to stop")
    quant_key = quant_used if quant_used and quant_used != "root" else None
    db = request.app.state.db

    result = svc.stop_script(launcher["script"], container)
    row = db.active_serve(f"{provider}/{model}", quant_key)
    if row:
        db.update_serve(
            row["id"],
            state="stopped" if result["returncode"] == 0 else row["state"],
            detail=f"stopped via discovery\n{result['output']}"[-2000:],
        )
        row = db.get_serve(row["id"])
    return {
        "ok": result["returncode"] == 0,
        "container": container,
        "quant": quant_used,
        "output": result["output"],
        "serve": svc.serve_row_summary(row) if row else None,
    }


@router.post("/serves/{serve_id}/stop")
def serve_stop(serve_id: str, request: Request):
    db = request.app.state.db
    row = db.get_serve(serve_id)
    if row is None:
        raise HTTPException(404, f"serve not found: {serve_id}")
    result = svc.stop_script(row["script_path"], row.get("container"))
    state = "stopped" if result["returncode"] == 0 else row["state"]
    detail = f"stop rc={result['returncode']}\n{result['output']}"[-2000:]
    db.update_serve(serve_id, state=state, detail=detail)
    return {
        "ok": result["returncode"] == 0,
        "serve": svc.serve_row_summary(db.get_serve(serve_id)),
        "output": result["output"],
    }


@router.get("/serves/{serve_id}/logs")
def serve_logs(serve_id: str, request: Request, tail: int = 100):
    db = request.app.state.db
    row = db.get_serve(serve_id)
    if row is None:
        raise HTTPException(404, f"serve not found: {serve_id}")
    logs = svc.container_logs(row["container"], tail=tail) if row.get("container") else None
    return {
        "serve_id": serve_id,
        "container": row.get("container"),
        "source": "docker logs" if logs is not None else "launcher output",
        "logs": logs or row.get("detail") or "(no logs yet)",
    }
