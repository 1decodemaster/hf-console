"""SQLite state: download jobs, usage events, download events.

Single connection with a lock — load here is trivial (one user, one box) and this
keeps the code dependency-free. DB lives at data/console.db (gitignored).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,
    repo_id       TEXT NOT NULL,
    quant         TEXT,
    target_dir    TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'queued',  -- queued|downloading|done|failed|cancelled
    total_bytes   INTEGER NOT NULL DEFAULT 0,
    done_bytes    INTEGER NOT NULL DEFAULT 0,
    files_done    INTEGER NOT NULL DEFAULT 0,
    files_total   INTEGER NOT NULL DEFAULT 0,
    current_file  TEXT,
    error         TEXT,
    created_at    REAL NOT NULL,
    started_at    REAL,
    finished_at   REAL
);
CREATE TABLE IF NOT EXISTS usage_events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    provider  TEXT NOT NULL,
    model     TEXT NOT NULL,
    quant     TEXT,
    kind      TEXT NOT NULL,
    engine    TEXT,
    note      TEXT
);
CREATE TABLE IF NOT EXISTS download_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL NOT NULL,
    repo_id    TEXT NOT NULL,
    quant      TEXT,
    bytes      INTEGER,
    duration_s REAL,
    speed_bps  REAL,
    status     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delete_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    provider    TEXT NOT NULL,
    model       TEXT,
    quant       TEXT,
    freed_bytes INTEGER,
    path        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS serves (
    id          TEXT PRIMARY KEY,
    repo_id     TEXT NOT NULL,
    quant       TEXT,
    script_path TEXT NOT NULL,
    container   TEXT,
    port        INTEGER,
    gpu_ids     TEXT,
    image       TEXT,
    runtime     TEXT,
    state       TEXT NOT NULL DEFAULT 'launching', -- launching|up|failed|stopped
    detail      TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # -- jobs ---------------------------------------------------------------

    def create_job(
        self,
        repo_id: str,
        quant: str | None,
        target_dir: str,
        total_bytes: int,
        files_total: int,
    ) -> str:
        job_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO jobs (id, repo_id, quant, target_dir, status,"
                " total_bytes, files_total, created_at)"
                " VALUES (?,?,?,?, 'queued', ?, ?, ?)",
                (job_id, repo_id, quant, target_dir, total_bytes, files_total, time.time()),
            )
            self._conn.commit()
        return job_id

    def update_job(self, job_id: str, **fields) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))
            self._conn.commit()

    def add_job_bytes(self, job_id: str, n: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET done_bytes = done_bytes + ? WHERE id = ?", (n, job_id)
            )
            self._conn.commit()

    def find_active_job(self, repo_id: str, quant: str | None) -> dict | None:
        """An existing queued/downloading job for the same repo+quant (dedupe)."""
        row = self._conn.execute(
            "SELECT * FROM jobs WHERE repo_id = ? AND quant IS ?"
            " AND status IN ('queued','downloading')"
            " ORDER BY created_at DESC LIMIT 1",
            (repo_id, quant),
        ).fetchone()
        return dict(row) if row else None

    def get_job(self, job_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list_jobs(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def reconcile_stale_jobs(self) -> int:
        """Mark jobs interrupted by a restart as failed. Returns count."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE jobs SET status='failed', error='interrupted by server restart',"
                " finished_at=? WHERE status IN ('queued','downloading')",
                (time.time(),),
            )
            self._conn.commit()
        return cur.rowcount

    # -- events -------------------------------------------------------------

    def record_usage(
        self,
        provider: str,
        model: str,
        quant: str | None,
        kind: str,
        engine: str | None = None,
        note: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO usage_events (ts, provider, model, quant, kind, engine, note)"
                " VALUES (?,?,?,?,?,?,?)",
                (time.time(), provider, model, quant, kind, engine, note),
            )
            self._conn.commit()

    def record_download(
        self,
        repo_id: str,
        quant: str | None,
        nbytes: int,
        duration_s: float,
        speed_bps: float,
        status: str,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO download_events (ts, repo_id, quant, bytes, duration_s,"
                " speed_bps, status) VALUES (?,?,?,?,?,?,?)",
                (time.time(), repo_id, quant, nbytes, duration_s, speed_bps, status),
            )
            self._conn.commit()

    def record_delete(
        self, provider: str, model: str, quant: str | None, freed_bytes: int, path: str
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO delete_events (ts, provider, model, quant, freed_bytes, path)"
                " VALUES (?,?,?,?,?,?)",
                (time.time(), provider, model, quant, freed_bytes, path),
            )
            self._conn.commit()

    def deletes_recent(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM delete_events ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def usage_for_model(self, provider: str, model: str) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS uses, MAX(ts) AS last_used FROM usage_events"
                " WHERE provider=? AND model=?",
                (provider, model),
            ).fetchone()
        return {"uses": row["uses"] or 0, "last_used": row["last_used"]}

    def usage_top(self, limit: int = 10) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT provider, model, COUNT(*) AS uses, MAX(ts) AS last_used"
                " FROM usage_events GROUP BY provider, model ORDER BY uses DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def usage_recent(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM usage_events ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def downloads_series(self, days: int = 30) -> list[dict]:
        with self._lock:
            since = time.time() - days * 86400
            rows = self._conn.execute(
                "SELECT date(ts, 'unixepoch') AS day, COUNT(*) AS count,"
                " COALESCE(SUM(bytes), 0) AS bytes"
                " FROM download_events WHERE ts > ? GROUP BY day ORDER BY day",
                (since,),
            ).fetchall()
        return [dict(r) for r in rows]

    def download_recent(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM download_events ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    # -- serves (run.sh launcher handles) ------------------------------------

    def create_serve(
        self,
        repo_id: str,
        quant: str | None,
        script_path: str,
        container: str | None,
        port: int | None,
        gpu_ids: str | None,
        image: str | None,
        runtime: str | None,
        detail: str | None = None,
    ) -> str:
        serve_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO serves (id, repo_id, quant, script_path, container,"
                " port, gpu_ids, image, runtime, state, detail, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?, 'launching', ?, ?, ?)",
                (serve_id, repo_id, quant, script_path, container, port, gpu_ids,
                 image, runtime, detail, time.time(), time.time()),
            )
            self._conn.commit()
        return serve_id

    def update_serve(self, serve_id: str, **fields) -> None:
        if not fields:
            return
        fields.setdefault("updated_at", time.time())
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(
                f"UPDATE serves SET {cols} WHERE id = ?", (*fields.values(), serve_id)
            )
            self._conn.commit()

    def get_serve(self, serve_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM serves WHERE id = ?", (serve_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_serves(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM serves ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def active_serve(self, repo_id: str, quant: str | None) -> dict | None:
        """A launching/up serve for the same repo+quant (launch dedupe)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM serves WHERE repo_id = ? AND quant IS ?"
                " AND state IN ('launching','up')"
                " ORDER BY created_at DESC LIMIT 1",
                (repo_id, quant),
            ).fetchone()
        return dict(row) if row else None

    # -- kv -----------------------------------------------------------------

    def kv_set(self, key: str, value) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
            self._conn.commit()

    def kv_get(self, key: str, default=None):
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except (ValueError, TypeError):
            return default


def open_db(path: Path) -> Database:
    return Database(path)
