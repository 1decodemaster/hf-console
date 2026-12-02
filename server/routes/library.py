"""Library routes: browse, detail, usage events, README rendering, deletion."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import cache
from .. import library as lib
from .. import readme as rd
from ..library import model_dir, quant_dir, resolve_within

router = APIRouter(prefix="/api/library", tags=["library"])

# TTLs (seconds) — event-driven invalidation makes these mere backstops
TTL_LIBRARY = 30
TTL_MODEL = 20
TTL_README = 300


def _cached(value, state: str, age: float) -> JSONResponse:
    return JSONResponse(
        content=value,
        headers={"X-Cache": state, "X-Cache-Age": f"{age:.0f}"},
    )


class UsageIn(BaseModel):
    kind: str = "load"
    quant: str | None = None
    engine: str | None = None
    note: str | None = None


@router.get("")
def get_library(request: Request, refresh: bool = False):
    value, state, age = cache.CACHE.get_or_compute(
        cache.KEY_LIBRARY,
        TTL_LIBRARY,
        lambda: lib.scan_library(request.app.state.cfg.library_root),
        force=refresh,
    )
    return _cached(value, state, age)


@router.get("/models/{provider}/{model}")
def get_model(provider: str, model: str, request: Request, refresh: bool = False):
    root = request.app.state.cfg.library_root
    if model_dir(root, provider, model) is None:
        raise HTTPException(404, f"model not found: {provider}/{model}")

    def compute():
        m = lib.scan_model(model_dir(root, provider, model), provider)
        m["usage"] = request.app.state.db.usage_for_model(provider, model)
        return m

    value, state, age = cache.CACHE.get_or_compute(
        f"model:{provider}/{model}", TTL_MODEL, compute, force=refresh
    )
    return _cached(value, state, age)


@router.post("/models/{provider}/{model}/usage")
def post_usage(provider: str, model: str, body: UsageIn, request: Request):
    root = request.app.state.cfg.library_root
    if model_dir(root, provider, model) is None:
        raise HTTPException(404, f"model not found: {provider}/{model}")
    if body.kind not in ("load", "reference", "benchmark", "export"):
        raise HTTPException(400, "kind must be one of load|reference|benchmark|export")
    request.app.state.db.record_usage(
        provider, model, body.quant, body.kind, body.engine, body.note
    )
    cache.invalidate_repo(f"{provider}/{model}")
    cache.CACHE.invalidate(cache.KEY_SUMMARY)
    return {"ok": True, "recorded": body.kind}


def _validated_dir(request: Request, parts: list[str], label: str):
    root = request.app.state.cfg.library_root
    path = resolve_within(root, *parts)
    if path is None or not path.is_dir():
        raise HTTPException(404, f"{label} not found")
    return root, path


def _do_delete(request: Request, parts: list[str], confirm: str) -> dict:
    """Shared delete path: containment check, confirm match, rmtree, event."""
    root, path = _validated_dir(request, parts, "target")
    if confirm != path.name:
        raise HTTPException(
            400,
            f"confirm must equal the leaf name being deleted ('{path.name}'); got '{confirm}'",
        )
    freed = lib.dir_size(path)
    shutil.rmtree(path)  # does not follow symlinks out of the tree
    provider = parts[0]
    model = parts[1] if len(parts) > 1 else ""
    quant = parts[2] if len(parts) > 2 else None
    request.app.state.db.record_delete(provider, model, quant, freed, path.name)
    cache.invalidate_repo(f"{provider}/{model}")
    return {
        "ok": True,
        "deleted": str(path),
        "freed_bytes": freed,
        "freed_gb": round(freed / 1e9, 2),
        "at": time.time(),
    }


@router.delete("/models/{provider}/{model}")
def delete_model(provider: str, model: str, confirm: str, request: Request):
    _validated_dir(request, [provider, model], "model")  # 404 first if absent
    return _do_delete(request, [provider, model], confirm)


@router.delete("/models/{provider}/{model}/quants/{quant}")
def delete_quant(provider: str, model: str, quant: str, confirm: str, request: Request):
    root = request.app.state.cfg.library_root
    mdir = model_dir(root, provider, model)
    if mdir is None:
        raise HTTPException(404, f"model not found: {provider}/{model}")

    if quant == "root":
        # pseudo-variant: weights sit directly in the model dir, no physical
        # <model>/root/ exists — handle both shapes explicitly
        if confirm != "root":
            raise HTTPException(400, "confirm must equal 'root' for the root variant")
        qdirs = set(lib.quant_subdirs(mdir))
        if not qdirs:
            # root is the model's ONLY variant → deleting it removes the model
            freed = lib.dir_size(mdir)
            shutil.rmtree(mdir)
            request.app.state.db.record_delete(provider, model, "root", freed, str(mdir))
            return {
                "ok": True,
                "deleted": str(mdir),
                "freed_bytes": freed,
                "freed_gb": round(freed / 1e9, 2),
                "at": time.time(),
            }
        # mixed model: remove root-bucket content, keep the quant dirs
        freed = 0
        for entry in os.scandir(mdir):
            if entry.name.startswith(".") or entry.name in qdirs:
                continue
            p = Path(entry.path)
            try:
                if entry.is_dir(follow_symlinks=False):
                    freed += lib.dir_size(p)
                    shutil.rmtree(p)  # symlinks never reach here (is_dir False)
                elif entry.is_file(follow_symlinks=False):
                    freed += entry.stat(follow_symlinks=False).st_size
                    p.unlink()  # removes the symlink itself, never the target
            except OSError as e:
                raise HTTPException(500, f"failed removing {p.name}: {e}")
        request.app.state.db.record_delete(provider, model, "root", freed, str(mdir))
        return {
            "ok": True,
            "deleted": f"{mdir} (root variant; quant dirs kept: {', '.join(sorted(qdirs))})",
            "freed_bytes": freed,
            "freed_gb": round(freed / 1e9, 2),
            "at": time.time(),
        }

    if quant_dir(root, provider, model, quant) is None:
        raise HTTPException(404, f"quant not found: {provider}/{model}/{quant}")
    return _do_delete(request, [provider, model, quant], confirm)


@router.get("/models/{provider}/{model}/readme")
def get_readme(provider: str, model: str, request: Request, raw: bool = False, refresh: bool = False):
    repo_id = f"{provider}/{model}"

    def compute():
        root = request.app.state.cfg.library_root
        mdir = model_dir(root, provider, model)
        source = "local"
        text = None
        if mdir is not None and (mdir / "README.md").is_file():
            text = (mdir / "README.md").read_text(encoding="utf-8", errors="replace")
        else:
            text = request.app.state.hub.fetch_readme(repo_id)
            source = "hub"
        if not text:
            raise HTTPException(404, f"no README available for {repo_id}")
        if raw:
            return {"markdown": text, "source": source}
        html, meta = rd.render(text, repo_id)
        return {"html": html, "meta": meta, "source": source}

    value, state, age = cache.CACHE.get_or_compute(
        f"readme:{repo_id}", TTL_README, compute, force=refresh
    )
    resp = _cached(value, state, age)
    resp.headers["X-Cache"] = state  # keep explicit for clients
    return resp
