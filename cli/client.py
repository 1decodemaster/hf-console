"""HTTP client for the hf-console API. The CLI never touches the library directly."""

from __future__ import annotations

import os

import httpx

DEFAULT_URL = "http://127.0.0.1:8790"


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        self.status = status
        self.detail = detail
        super().__init__(f"[{status}] {detail}")


def _config_api_key() -> str | None:
    """Fall back to the repo's config.toml (same box as the server)."""
    try:
        import tomllib
        from pathlib import Path

        p = Path(__file__).resolve().parent.parent / "config.toml"
        if p.is_file():
            with open(p, "rb") as f:
                key = tomllib.load(f).get("api_key")
            return str(key) if key else None
    except (OSError, ValueError):
        pass
    return None


def resolve_url(explicit: str | None = None) -> str:
    return (
        explicit
        or os.environ.get("HF_CONSOLE_URL")
        or DEFAULT_URL
    ).rstrip("/")


class ApiClient:
    def __init__(self, url: str | None = None, api_key: str | None = None):
        self.base = resolve_url(url)
        key = api_key or os.environ.get("HF_CONSOLE_API_KEY") or _config_api_key()
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._http = httpx.Client(base_url=self.base, headers=headers, timeout=60.0)

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            r = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise ApiError(0, f"cannot reach {self.base}: {e}") from e
        if r.status_code >= 400:
            body: dict = {}
            try:
                body = r.json()
            except ValueError:
                pass
            detail = body.get("detail", r.text[:200])
            err = ApiError(r.status_code, detail)
            err.body = body  # 409 responses carry the full preflight payload
            raise err
        if not r.content:
            return {}
        return r.json()

    def get(self, path: str, **kwargs) -> dict:
        return self._request("GET", path, **kwargs)

    def post(self, path: str, json_body: dict | None = None) -> dict:
        return self._request("POST", path, json=json_body)

    def delete(self, path: str, params: dict | None = None) -> dict:
        return self._request("DELETE", path, params=params)

    # -- typed helpers -------------------------------------------------------

    def health(self) -> dict:
        return self.get("/api/health")

    def whoami(self) -> dict:
        return self.get("/api/hub/whoami")

    def library(self) -> dict:
        return self.get("/api/library")

    def model(self, provider: str, name: str) -> dict:
        return self.get(f"/api/library/models/{provider}/{name}")

    def readme(self, provider: str, name: str, raw: bool = False) -> dict:
        return self.get(
            f"/api/library/models/{provider}/{name}/readme", params={"raw": raw}
        )

    def search(self, q: str, author: str | None = None, limit: int = 25) -> list[dict]:
        params = {"q": q, "limit": limit}
        if author:
            params["author"] = author
        return self.get("/api/hub/search", params=params)["results"]

    def trending(self, limit: int = 20) -> list[dict]:
        return self.get("/api/hub/trending", params={"limit": limit})["results"]

    def download(self, repo_id: str, quant: str | None = None) -> dict:
        return self.post("/api/hub/download", {"repo_id": repo_id, "quant": quant})

    def jobs(self) -> list[dict]:
        return self.get("/api/jobs")["jobs"]

    def cancel(self, job_id: str) -> dict:
        return self.post(f"/api/jobs/{job_id}/cancel")

    def retry(self, job_id: str) -> dict:
        return self.post(f"/api/jobs/{job_id}/retry")

    def delete_model(self, provider: str, name: str, confirm: str) -> dict:
        return self.delete(
            f"/api/library/models/{provider}/{name}", params={"confirm": confirm}
        )

    def delete_quant(self, provider: str, name: str, quant: str, confirm: str) -> dict:
        return self.delete(
            f"/api/library/models/{provider}/{name}/quants/{quant}",
            params={"confirm": confirm},
        )

    def record_usage(
        self,
        provider: str,
        name: str,
        kind: str = "load",
        quant: str | None = None,
        engine: str | None = None,
        note: str | None = None,
    ) -> dict:
        return self.post(
            f"/api/library/models/{provider}/{name}/usage",
            {"kind": kind, "quant": quant, "engine": engine, "note": note},
        )

    def metrics(self) -> dict:
        return self.get("/api/metrics/summary")

    def system(self) -> dict:
        return self.get("/api/system")

    def serve_info(self, provider: str, name: str, quant: str | None = None) -> dict:
        params = {"quant": quant} if quant else {}
        return self.get(
            f"/api/library/models/{provider}/{name}/serve", params=params
        )

    def serve_run(
        self, provider: str, name: str, quant: str | None = None, force: bool = False
    ) -> dict:
        return self.post(
            f"/api/library/models/{provider}/{name}/serve",
            {"quant": quant, "force": force},
        )

    def serves(self) -> list[dict]:
        return self.get("/api/serves")["serves"]

    def running(self) -> list[dict]:
        return self.get("/api/serves/running")["running"]

    def serve_stop(self, serve_id: str) -> dict:
        return self.post(f"/api/serves/{serve_id}/stop")

    def serve_stop_repo(self, provider: str, name: str, quant: str | None = None) -> dict:
        return self.post(
            f"/api/library/models/{provider}/{name}/serve/stop",
            {"quant": quant},
        )

    def serve_logs(self, serve_id: str, tail: int = 100) -> dict:
        return self.get(f"/api/serves/{serve_id}/logs", params={"tail": tail})
