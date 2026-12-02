"""Server-side response cache for slowly-changing pages.

Pattern: TTL + stale-while-revalidate. Cacheable endpoints answer instantly
from the cached value; when the entry is expired, the STALE value is served
and a background thread recomputes; `force=True` recomputes synchronously.

What is cacheable (slowly-changing):
  library, model detail, rendered README, metrics summary
What is NEVER cached (must be live):
  /api/system (GPU/processes), /api/jobs (queue), /api/hub/* (live hub queries)

Invalidation is event-driven (downloads finishing, deletes, usage events);
TTL is only a backstop. Keys:
  library | summary | model:<provider>/<model> | readme:<provider>/<model>
"""

from __future__ import annotations

import threading
import time


class TTLCache:
    def __init__(self):
        self._data: dict[str, dict] = {}  # key → {value, ts, computing}
        self._lock = threading.Lock()

    def get_or_compute(self, key: str, ttl: float, compute, force: bool = False):
        """Returns (value, state, age_seconds); state ∈ HIT|MISS|STALE."""
        now = time.time()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                entry = {"value": None, "ts": 0.0, "computing": False}
                self._data[key] = entry
            age = now - entry["ts"]
            if entry["value"] is not None and age < ttl and not force:
                return entry["value"], "HIT", age
            if force or entry["value"] is None:
                entry["computing"] = True  # synchronous compute below
            else:
                # stale: serve immediately, refresh in background (once)
                if not entry["computing"]:
                    entry["computing"] = True
                    threading.Thread(
                        target=self._recompute, args=(key, compute), daemon=True
                    ).start()
                return entry["value"], "STALE", age
        value = compute()
        with self._lock:
            entry = self._data[key]
            entry["value"] = value
            entry["ts"] = time.time()
            entry["computing"] = False
        return value, "MISS", 0.0

    def _recompute(self, key: str, compute) -> None:
        try:
            value = compute()
            with self._lock:
                entry = self._data.get(key)
                if entry is not None:
                    entry["value"] = value
                    entry["ts"] = time.time()
        except Exception:  # noqa: BLE001 — keep serving the stale value
            pass
        finally:
            with self._lock:
                entry = self._data.get(key)
                if entry is not None:
                    entry["computing"] = False

    def invalidate(self, *prefixes: str) -> None:
        """Drop entries whose key starts with any prefix; no args = clear all."""
        with self._lock:
            if not prefixes:
                self._data.clear()
                return
            for prefix in prefixes:
                for key in [k for k in self._data if k.startswith(prefix)]:
                    del self._data[key]

    def stats(self) -> dict:
        with self._lock:
            return {"entries": len(self._data)}


CACHE = TTLCache()

# keys
KEY_LIBRARY = "library"
KEY_SUMMARY = "summary"


def invalidate_repo(repo_id: str) -> None:
    """A repo's on-disk content changed (download finished/deleted)."""
    CACHE.invalidate(KEY_LIBRARY, KEY_SUMMARY, f"model:{repo_id}", f"readme:{repo_id}")


def invalidate_summary() -> None:
    CACHE.invalidate(KEY_SUMMARY)
