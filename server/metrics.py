"""Metrics aggregates — merges event history (db) with live library + host state."""

from __future__ import annotations

import time

from . import library as lib
from . import system as sysinfo
from .db import Database


def summary(db: Database, library_root) -> dict:
    scan = lib.scan_library(library_root)
    usage = sysinfo.disk_usage_for(str(library_root))

    providers_top = sorted(
        scan["providers"], key=lambda p: p["bytes"], reverse=True
    )[:12]

    return {
        "generated_at": time.time(),
        "library": {
            "root": scan["root"],
            "totals": scan["totals"],
            "providers_top": [
                {"name": p["name"], "bytes": p["bytes"], "model_count": p["model_count"]}
                for p in providers_top
            ],
        },
        "disk": {
            "free_bytes": usage["free_bytes"],
            "total_bytes": usage["total_bytes"],
            "used_bytes": usage["used_bytes"],
            "used_pct": round(usage["used_bytes"] / usage["total_bytes"] * 100, 1)
            if usage["total_bytes"]
            else None,
        },
        "usage": {
            "top": db.usage_top(10),
            "recent": db.usage_recent(20),
        },
        "downloads": {
            "series_30d": db.downloads_series(30),
            "recent": db.download_recent(20),
        },
        "deletes_recent": db.deletes_recent(10),
    }
