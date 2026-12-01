"""Configuration: paths, ports, token resolution.

Precedence for every setting: environment (HF_CONSOLE_*) → config.toml (repo root,
gitignored) → built-in defaults.

The HF token additionally falls back to the user's legacy CSV at
/trunk/ai/scripts/HF_TOKEN (rows of `name, value`), so their existing token storage
keeps working without duplicating secrets.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LIBRARY_ROOT = Path("/trunk/ai/huggingface/models")
LEGACY_TOKEN_CSV = Path("/trunk/ai/scripts/HF_TOKEN")


@dataclass
class Config:
    library_root: Path = DEFAULT_LIBRARY_ROOT
    extra_roots: list[Path] = field(default_factory=list)
    host: str = "127.0.0.1"
    port: int = 8790
    db_path: Path = REPO_ROOT / "data" / "console.db"
    web_dir: Path = REPO_ROOT / "web"
    hf_token: str | None = None
    api_key: str | None = None
    max_concurrent_downloads: int = 2
    download_workers: int = 8  # per-download parallelism (legacy scripts use 8)


def _read_config_toml() -> dict:
    path = REPO_ROOT / "config.toml"
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def _token_from_legacy_csv(path: Path = LEGACY_TOKEN_CSV) -> str | None:
    """Parse the legacy `name, value` CSV, returning the first hf_… token found."""
    try:
        import csv

        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.reader(f):
                if len(row) >= 2 and row[1].strip().startswith("hf_"):
                    return row[1].strip()
    except OSError:
        pass
    return None


def resolve_token(cfg_toml: dict) -> str | None:
    token = os.environ.get("HF_TOKEN") or os.environ.get("HF_CONSOLE_TOKEN")
    if token:
        return token.strip()
    token = cfg_toml.get("token") or cfg_toml.get("hf_token")
    if token:
        return str(token).strip()
    return _token_from_legacy_csv()


def load_config() -> Config:
    toml = _read_config_toml()

    def pick(key: str, default):
        env = os.environ.get(f"HF_CONSOLE_{key.upper()}")
        if env is not None and env != "":
            return env
        if key in toml:
            return toml[key]
        return default

    cfg = Config()
    cfg.library_root = Path(pick("library_root", str(DEFAULT_LIBRARY_ROOT)))
    extra = pick("extra_roots", [])
    cfg.extra_roots = [Path(p) for p in extra] if isinstance(extra, list) else []
    cfg.host = str(pick("host", cfg.host))
    cfg.port = int(pick("port", cfg.port))
    cfg.db_path = Path(pick("db_path", str(cfg.db_path)))
    cfg.api_key = os.environ.get("HF_CONSOLE_API_KEY") or toml.get("api_key") or None
    cfg.max_concurrent_downloads = int(
        pick("max_concurrent_downloads", cfg.max_concurrent_downloads)
    )
    cfg.download_workers = int(pick("download_workers", cfg.download_workers))
    cfg.hf_token = resolve_token(toml)
    return cfg
