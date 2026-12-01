"""Hugging Face Hub integration (server-side; token never leaves the server).

Search / model info / account / raw README fetch. All HfApi calls go through
`_api()` so the token is applied consistently. Field access is defensive via
getattr — the Hub client's model info shape varies across versions.
"""

from __future__ import annotations

import httpx
from huggingface_hub import HfApi

from .config import Config

HF_BASE = "https://huggingface.co"

_QUANT_HINT_RE = None  # compiled lazily


def _quant_hint(filename: str) -> str | None:
    """Best-effort quant tag from a filename (Q4_K_M, IQ3_XS, FP8, BF16, …)."""
    import re

    global _QUANT_HINT_RE
    if _QUANT_HINT_RE is None:
        _QUANT_HINT_RE = re.compile(
            r"\b(I?[QF]\d[_A-Z0-9]*|FP[0-9]+|BF16|F16|F32|INT[48]|MLX|4bit|8bit|bnb-[0-9]+bit)\b"
        )
    m = _QUANT_HINT_RE.search(filename)
    return m.group(1) if m else None


class Hub:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._api = HfApi(token=cfg.hf_token) if cfg.hf_token else HfApi()

    # -- account ------------------------------------------------------------

    def whoami(self) -> dict:
        try:
            info = self._api.whoami()
        except Exception as e:  # noqa: BLE001 — surfaced to the caller as a note
            return {"authenticated": False, "error": str(e)[:200]}
        name = info.get("name") or info.get("fullname")
        return {
            "authenticated": True,
            "name": name,
            "type": info.get("type"),
            "avatar": (info.get("avatar") or {}).get("url")
            if isinstance(info.get("avatar"), dict)
            else info.get("avatar"),
            "has_token": bool(self.cfg.hf_token),
        }

    # -- discovery ----------------------------------------------------------

    def search(self, q: str, author: str | None = None, limit: int = 25) -> list[dict]:
        kwargs = dict(
            search=q,
            limit=min(limit, 100),
            sort="downloads",
            expand=["downloads", "likes", "gated", "pipeline_tag", "lastModified", "tags"],
        )
        if author:
            kwargs["author"] = author
        try:
            results = list(self._api.list_models(**kwargs))
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"hub search failed: {e}") from e
        out = []
        for m in results:
            out.append(
                {
                    "id": getattr(m, "id", None) or getattr(m, "modelId", None),
                    "downloads": getattr(m, "downloads", 0) or 0,
                    "likes": getattr(m, "likes", 0) or 0,
                    "pipeline_tag": getattr(m, "pipeline_tag", None),
                    "gated": getattr(m, "gated", None),
                    "last_modified": str(getattr(m, "last_modified", "") or ""),
                    "tags": (getattr(m, "tags", None) or [])[:8],
                }
            )
        return out

    def trending(self, limit: int = 20) -> list[dict]:
        try:
            results = list(
                self._api.list_models(
                    sort="trendingScore",
                    limit=limit,
                    expand=["downloads", "likes", "gated", "pipeline_tag", "lastModified", "tags"],
                )
            )
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"hub trending failed: {e}") from e
        return [
            {
                "id": getattr(m, "id", None) or getattr(m, "modelId", None),
                "downloads": getattr(m, "downloads", 0) or 0,
                "likes": getattr(m, "likes", 0) or 0,
                "pipeline_tag": getattr(m, "pipeline_tag", None),
                "gated": getattr(m, "gated", None),
                "last_modified": str(getattr(m, "last_modified", "") or ""),
                "tags": (getattr(m, "tags", None) or [])[:8],
            }
            for m in results
        ]

    # -- model info ---------------------------------------------------------

    def model_info(self, repo_id: str, with_files: bool = True) -> dict:
        try:
            info = self._api.model_info(repo_id, files_metadata=with_files)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"hub model info failed for {repo_id}: {e}") from e
        files = []
        total = 0
        for s in getattr(info, "siblings", None) or []:
            name = getattr(s, "rfilename", None)
            if not name:
                continue
            size = getattr(s, "size", None)
            if size is None:
                lfs = getattr(s, "lfs", None)
                size = lfs.get("size") if isinstance(lfs, dict) else None
            size = size or 0
            total += size
            files.append({"name": name, "size": size, "quant": _quant_hint(name)})
        return {
            "id": getattr(info, "id", None) or repo_id,
            "author": getattr(info, "author", None),
            "downloads": getattr(info, "downloads", 0) or 0,
            "likes": getattr(info, "likes", 0) or 0,
            "gated": getattr(info, "gated", None),
            "pipeline_tag": getattr(info, "pipeline_tag", None),
            "last_modified": str(getattr(info, "last_modified", "") or ""),
            "tags": (getattr(info, "tags", None) or [])[:24],
            "files": files,
            "total_size": total,
        }

    # -- raw README ----------------------------------------------------------

    def fetch_readme(self, repo_id: str) -> str | None:
        headers = {}
        if self.cfg.hf_token:
            headers["Authorization"] = f"Bearer {self.cfg.hf_token}"
        try:
            r = httpx.get(
                f"{HF_BASE}/{repo_id}/resolve/main/README.md",
                headers=headers,
                follow_redirects=True,
                timeout=20,
            )
            if r.status_code == 200 and r.text.strip():
                return r.text
        except httpx.HTTPError:
            pass
        return None
