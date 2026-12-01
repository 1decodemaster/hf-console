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


def resolve_url(explicit: str | None = None) -> str:
    return (
        explicit
        or os.environ.get("HF_CONSOLE_URL")
        or DEFAULT_URL
    ).rstrip("/")


class ApiClient:
    def __init__(self, url: str | None = None, api_key: str | None = None):
        self.base = resolve_url(url)
        key = api_key or os.environ.get("HF_CONSOLE_API_KEY")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._http = httpx.Client(base_url=self.base, headers=headers, timeout=60.0)

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            r = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise ApiError(0, f"cannot reach {self.base}: {e}") from e
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text[:200])
            except ValueError:
                detail = r.text[:200]
            raise ApiError(r.status_code, detail)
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
