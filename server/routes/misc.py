"""Metrics + system + misc routes."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api", tags=["metrics", "system"])


@router.get("/metrics/summary")
def metrics_summary(request: Request, refresh: bool = False):
    from .. import cache
    from .. import metrics as metrics_mod

    value, state, age = cache.CACHE.get_or_compute(
        cache.KEY_SUMMARY,
        10,
        lambda: metrics_mod.summary(
            request.app.state.db, request.app.state.cfg.library_root
        ),
        force=refresh,
    )
    return JSONResponse(
        content=value, headers={"X-Cache": state, "X-Cache-Age": f"{age:.0f}"}
    )


@router.get("/system")
def system(request: Request):
    snap = request.app.state.system()  # callable → fresh snapshot per request
    # attach library disk usage context
    from .. import library as lib
    from ..system import disk_usage_for

    snap["library_disk"] = disk_usage_for(str(request.app.state.cfg.library_root))
    scan = lib.scan_library(request.app.state.cfg.library_root)
    snap["library_disk"]["used_by_models_bytes"] = scan["totals"]["bytes"]
    return snap


@router.get("/theme")
def theme(request: Request):
    return request.app.state.theme
