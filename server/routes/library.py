"""Library routes: browse, detail, usage events, README rendering, deletion."""

from __future__ import annotations

import shutil
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import library as lib
from .. import readme as rd
from ..library import model_dir, quant_dir, resolve_within

router = APIRouter(prefix="/api/library", tags=["library"])


class UsageIn(BaseModel):
    kind: str = "load"
    quant: str | None = None
    engine: str | None = None
    note: str | None = None


@router.get("")
def get_library(request: Request):
    return lib.scan_library(request.app.state.cfg.library_root)


@router.get("/models/{provider}/{model}")
def get_model(provider: str, model: str, request: Request):
    root = request.app.state.cfg.library_root
    mdir = model_dir(root, provider, model)
    if mdir is None:
        raise HTTPException(404, f"model not found: {provider}/{model}")
    m = lib.scan_model(mdir, provider)
    m["usage"] = request.app.state.db.usage_for_model(provider, model)
    return m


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
    if quant_dir(root, provider, model, quant) is None:
        raise HTTPException(404, f"quant not found: {provider}/{model}/{quant}")
    return _do_delete(request, [provider, model, quant], confirm)


@router.get("/models/{provider}/{model}/readme")
def get_readme(provider: str, model: str, request: Request, raw: bool = False):
    root = request.app.state.cfg.library_root
    mdir = model_dir(root, provider, model)
    repo_id = f"{provider}/{model}"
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
