"""Download queue: background workers, live progress, cancel, disk pre-check.

Semantics intentionally mirror the legacy /trunk/ai/scripts/hf_bulk_download_v2.py:
  - target = <library_root>/<provider>/<model>[/<quant>]  (org-less repos → misc/)
  - quant  → allow_patterns = [f"*{quant}*"] + ["*.json", "*.md", "*.txt"]
  - no quant → full snapshot
  - max_workers = 8 per download, hf_transfer when available (env set in
    server/__init__.py)

Hard rule (AGENTS.md §2): every download is pre-checked against free disk space
and refused when it would not fit. The hosting dataset is 99% full.
"""

from __future__ import annotations

import os
import queue
import shutil
import threading
import time
from pathlib import Path

from huggingface_hub import snapshot_download
from tqdm import tqdm

from . import cache
from . import library as lib
from .config import Config
from .db import Database
from .hub import Hub
from .system import disk_usage_for


class JobCancelled(Exception):
    pass


def _split_repo(repo_id: str) -> tuple[str, str]:
    if "/" not in repo_id:
        return "misc", repo_id
    provider, model = repo_id.split("/", 1)
    return provider, model


def _target_dir(root: Path, repo_id: str, quant: str | None) -> Path:
    provider, model = _split_repo(repo_id)
    d = root / provider / model
    if quant:
        d = d / quant
    return d


class DownloadManager:
    def __init__(self, db: Database, cfg: Config, hub: Hub):
        self.db = db
        self.cfg = cfg
        self.hub = hub
        self._queue: queue.Queue[str] = queue.Queue()
        self._cancel: set[str] = set()
        self._live: dict[str, dict] = {}  # job_id → {ts, bytes} for speed sampling
        self._size_cache: dict[str, tuple[float, int]] = {}  # job_id → (ts, actual_bytes)
        self._workers: list[threading.Thread] = []
        self._stop = threading.Event()

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        for i in range(max(1, self.cfg.max_concurrent_downloads)):
            t = threading.Thread(target=self._worker_loop, name=f"dl-worker-{i}", daemon=True)
            t.start()
            self._workers.append(t)

    def stop(self) -> None:
        self._stop.set()

    # -- public API ------------------------------------------------------------

    def enqueue(self, repo_id: str, quant: str | None = None) -> dict:
        """Pre-check hub info + disk space, then queue. Returns the job record.

        Idempotent per (repo_id, quant): if an active job already exists for the
        same pair, it is returned instead of spawning a duplicate (double-click,
        second tab, CLI retry).
        """
        repo_id = repo_id.strip()
        if not repo_id:
            raise ValueError("repo_id is required")

        existing = self.db.find_active_job(repo_id, quant)
        if existing:
            view = self.job_view(existing) or {}
            view["deduplicated"] = True
            return view

        info = self.hub.model_info(repo_id, with_files=True)

        # files that would actually be downloaded, given the quant filter
        patterns = None
        if quant:
            patterns = [f"*{quant}*"] + ["*.json", "*.md", "*.txt"]
            import fnmatch

            files = [
                f
                for f in info["files"]
                if any(fnmatch.fnmatch(f["name"], p) for p in patterns)
            ]
            weight_exts = (".gguf", ".safetensors", ".bin", ".pt", ".pth", ".onnx")
            if not any(f["name"].lower().endswith(weight_exts) for f in files):
                known = sorted({f["quant"] for f in info["files"] if f["quant"]})
                raise ValueError(
                    f"no weight files in {repo_id} match quant '{quant}'. "
                    f"Known quants: {known}"
                )
        else:
            files = info["files"]
        expected = sum(f["size"] for f in files)

        target = _target_dir(self.cfg.library_root, repo_id, quant)
        usage = disk_usage_for(str(target.parent))
        headroom = int(expected * 1.05)
        if headroom > usage["free_bytes"]:
            raise ValueError(
                f"insufficient disk space: need ~{headroom / 1e9:.1f} GB, "
                f"only {usage['free_bytes'] / 1e9:.1f} GB free on {target.parent}"
            )

        job_id = self.db.create_job(repo_id, quant, str(target), expected, len(files))
        self.db.update_job(job_id, error=None)
        self._queue.put(job_id)
        return self.job_view(self.db.get_job(job_id))

    def cancel(self, job_id: str) -> dict:
        job = self.db.get_job(job_id)
        if not job:
            raise KeyError(f"unknown job {job_id}")
        if job["status"] == "queued":
            # never entered a worker's tqdm loop — mark cancelled right away
            self.db.update_job(
                job_id, status="cancelled", error="cancelled before start",
                finished_at=time.time(),
            )
        elif job["status"] == "downloading":
            self._cancel.add(job_id)
            self.db.update_job(job_id, error="cancel requested")
        return self.job_view(self.db.get_job(job_id))

    def retry(self, job_id: str) -> dict:
        job = self.db.get_job(job_id)
        if not job:
            raise KeyError(f"unknown job {job_id}")
        if job["status"] in ("queued", "downloading"):
            raise ValueError("job is still active")
        return self.enqueue(job["repo_id"], job["quant"])

    def list_jobs(self) -> list[dict]:
        return [self.job_view(j) for j in self.db.list_jobs()]

    def health(self) -> dict:
        """Worker/queue liveness for diagnosability (no py-spy needed next time)."""
        return {
            "queue_depth": self._queue.qsize(),
            "workers_alive": sum(1 for t in self._workers if t.is_alive()),
            "workers_total": len(self._workers),
        }

    # -- progress shaping ------------------------------------------------------

    def job_view(self, job: dict | None) -> dict | None:
        if job is None:
            return None
        status = job["status"]
        done = job["done_bytes"]
        # reconcile with reality while a download is running (tqdm hooks can
        # over/under-report; the directory is the source of truth)
        if status == "downloading":
            now = time.time()
            cached = self._size_cache.get(job["id"])
            if not cached or now - cached[0] > 2.0:
                actual, actual_files = lib.dir_stats(Path(job["target_dir"]))
                self._size_cache[job["id"]] = (now, actual, actual_files)
            else:
                actual, actual_files = cached[1], cached[2]
            done = max(done, actual)
            files_done = max(job["files_done"], actual_files)
        else:
            files_done = job["files_done"]

        total = max(job["total_bytes"], 1)
        pct = min(round(done / total * 100, 1), 100.0)

        speed = None
        eta = None
        live = self._live.get(job["id"])
        now = time.time()
        if status == "downloading":
            if live and now > live["ts"]:
                speed = max(0.0, (done - live["bytes"]) / (now - live["ts"]))
            self._live[job["id"]] = {"ts": now, "bytes": done}
            if speed and speed > 0 and done < total:
                eta = (total - done) / speed

        return {
            "id": job["id"],
            "repo_id": job["repo_id"],
            "quant": job["quant"],
            "target_dir": job["target_dir"],
            "status": status,
            "total_bytes": job["total_bytes"],
            "done_bytes": done,
            "pct": pct,
            "speed_bps": round(speed) if speed else None,
            "eta_s": round(eta) if eta else None,
            "files_done": files_done,
            "files_total": job["files_total"],
            "current_file": job["current_file"],
            "error": job["error"],
            "created_at": job["created_at"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
        }

    # -- worker ----------------------------------------------------------------

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._run_job(job_id)
            except Exception as e:  # noqa: BLE001 — record and keep the worker alive
                self.db.update_job(
                    job_id, status="failed", error=str(e)[:500], finished_at=time.time()
                )
                job = self.db.get_job(job_id)
                if job:
                    self.db.record_download(
                        job["repo_id"], job["quant"], job["done_bytes"],
                        0.0, 0.0, "failed",
                    )
            finally:
                self._cancel.discard(job_id)

    def _run_job(self, job_id: str) -> None:
        job = self.db.get_job(job_id)
        if not job:
            return
        if job["status"] != "queued":
            return  # stale queue entry (cancelled/deduped while waiting)
        repo_id, quant = job["repo_id"], job["quant"]
        target = Path(job["target_dir"])
        target.mkdir(parents=True, exist_ok=True)

        manager = self
        files_done = {"n": job["files_done"]}

        class JobTqdm(tqdm):
            """Per-file progress hook wired into the job record."""

            def update(self, n=1):
                if n and job_id in manager._cancel:
                    raise JobCancelled()
                if n:
                    manager.db.add_job_bytes(job_id, n)
                return super().update(n)

            def close(self):
                if not self.disable:
                    files_done["n"] += 1
                    manager.db.update_job(job_id, files_done=files_done["n"])
                return super().close()

        started = time.time()
        self.db.update_job(job_id, status="downloading", started_at=started, error=None)

        kwargs = {
            "repo_id": repo_id,
            "local_dir": str(target),
            "max_workers": self.cfg.download_workers,
            "tqdm_class": JobTqdm,
        }
        if self.cfg.hf_token:
            kwargs["token"] = self.cfg.hf_token
        if quant:
            kwargs["allow_patterns"] = [f"*{quant}*"] + ["*.json", "*.md", "*.txt"]

        try:
            snapshot_download(**kwargs)
        except JobCancelled:
            self.db.update_job(
                job_id, status="cancelled", error="cancelled", finished_at=time.time()
            )
            self.db.record_download(repo_id, quant, job["done_bytes"], time.time() - started, 0.0, "cancelled")
            cache.invalidate_repo(repo_id)
            return
        except Exception as e:  # noqa: BLE001
            msg = str(e)[:500]
            self.db.update_job(job_id, status="failed", error=msg, finished_at=time.time())
            self.db.record_download(repo_id, quant, job["done_bytes"], time.time() - started, 0.0, "failed")
            cache.invalidate_repo(repo_id)
            return

        duration = time.time() - started
        final_bytes, final_files = lib.dir_stats(target)
        self.db.update_job(
            job_id,
            status="done",
            done_bytes=final_bytes,
            files_done=final_files,
            finished_at=time.time(),
            current_file=None,
        )
        self.db.record_download(
            repo_id,
            quant,
            final_bytes,
            duration,
            final_bytes / duration if duration > 0 else 0.0,
            "done",
        )
        cache.invalidate_repo(repo_id)
