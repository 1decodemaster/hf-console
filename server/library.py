"""Read-only scanner for the model library.

Layout contract (see docs/architecture.md):

    <root>/<provider>/<model>/[<quant>/]<files>

A first-level subdirectory of a model dir is a *quant variant* iff it contains
weight-like files. A model with weight files directly at its root gets the
pseudo-variant "root". Dotfiles are skipped everywhere. This module only ever
reads (os.scandir / stat) — writes happen exclusively in jobs.py (downloads)
and the delete endpoint (explicitly confirmed).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

WEIGHT_EXTS = {".gguf", ".safetensors", ".bin", ".pt", ".pth", ".onnx", ".ckpt"}
META_JSON_KEYS = ("architectures", "model_type", "torch_dtype", "dtype", "license")
FRONTMATTER_KEYS = ("license", "pipeline_tag", "library_name", "base_model", "tags")


def _is_weight_file(name: str) -> bool:
    return Path(name).suffix.lower() in WEIGHT_EXTS


def _walk_files(path: str, maxdepth: int = 4):
    """Yield (relpath, size) for all non-dot files under path, bounded depth.

    relpath is relative to `path` (posix-style). Used for both variant scans and
    root-bucket attribution.
    """
    base = path
    stack = [(path, "", 0)]
    while stack:
        current, prefix, depth = stack.pop()
        try:
            it = os.scandir(current)
        except OSError:
            continue
        with it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                rel = f"{prefix}/{entry.name}" if prefix else entry.name
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if depth < maxdepth:
                            stack.append((entry.path, rel, depth + 1))
                    elif entry.is_file(follow_symlinks=False):
                        yield rel, entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue


def _dir_has_weights(path: str, maxdepth: int = 2) -> bool:
    for rel, _ in _walk_files(path, maxdepth=maxdepth):
        if _is_weight_file(rel.rsplit("/", 1)[-1]):
            return True
    return False


def _parse_frontmatter(readme_path: Path) -> dict:
    """Extract a few simple `key: value` pairs from README YAML frontmatter."""
    meta: dict = {}
    try:
        with open(readme_path, "r", encoding="utf-8", errors="replace") as f:
            head = f.read(2048)
    except OSError:
        return meta
    if not head.startswith("---"):
        return meta
    for line in head.splitlines()[1:]:
        if line.strip() == "---":
            break
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip().strip("'\"")
        if key in FRONTMATTER_KEYS and value:
            meta[key] = value
    return meta


def _model_meta(model_dir: Path) -> dict:
    meta: dict = {}
    config_path = model_dir / "config.json"
    if config_path.is_file():
        try:
            with open(config_path, "r", encoding="utf-8", errors="replace") as f:
                cfg = json.load(f)
            for key in META_JSON_KEYS:
                if key in cfg and cfg[key]:
                    meta[key] = cfg[key]
        except (OSError, ValueError):
            pass
    # weight total from a safetensors index, if present
    try:
        for entry in os.scandir(model_dir):
            if entry.name.endswith("index.json") and entry.is_file():
                with open(entry.path, "r", encoding="utf-8", errors="replace") as f:
                    idx = json.load(f)
                total = idx.get("metadata", {}).get("total_size")
                if isinstance(total, int):
                    meta["weight_bytes"] = total
                break
    except (OSError, ValueError):
        pass
    meta.update(_parse_frontmatter(model_dir / "README.md"))
    return meta


def _launcher_flag(dir_path: Path) -> dict:
    """run.sh + pensive.metadata published side-by-side (pensive-ai-research
    push-to-pensive.sh convention). Two cheap stat calls per variant."""
    has_script = (dir_path / "run.sh").is_file()
    has_meta = (dir_path / "pensive.metadata").is_file()
    return {"run_script": has_script, "serve_meta": has_meta, "launcher": has_script and has_meta}


def _scan_variant(dir_path: Path) -> dict:
    files = list(_walk_files(str(dir_path), maxdepth=3))
    total = sum(size for _, size in files)
    weight_files = [
        rel.rsplit("/", 1)[-1] for rel, _ in files if _is_weight_file(rel.rsplit("/", 1)[-1])
    ]
    return {
        "path": str(dir_path),
        "bytes": total,
        "file_count": len(files),
        "weight_files": weight_files,
        "has_config": (dir_path / "config.json").is_file(),
        "launcher": _launcher_flag(dir_path),
    }


def _scan_model(model_dir: Path, provider: str) -> dict:
    variants: dict[str, dict] = {}
    quant_names: list[str] = []
    try:
        entries = list(os.scandir(model_dir))
    except OSError:
        entries = []
    for entry in entries:
        if not entry.is_dir(follow_symlinks=False) or entry.name.startswith("."):
            continue
        if _dir_has_weights(entry.path):
            quant_names.append(entry.name)
    for q in sorted(quant_names):
        variants[q] = _scan_variant(model_dir / q)

    # "root" variant = everything not inside a quant dir (model-dir files,
    # weights or not, plus non-quant subdirs) — nothing in the library is invisible
    quant_set = set(quant_names)
    root_files = [
        (rel, size)
        for rel, size in _walk_files(str(model_dir), maxdepth=3)
        if rel.split("/", 1)[0] not in quant_set
    ]
    if root_files:
        variants["root"] = {
            "path": str(model_dir),
            "bytes": sum(s for _, s in root_files),
            "file_count": len(root_files),
            "weight_files": [
                rel.rsplit("/", 1)[-1] for rel, _ in root_files if _is_weight_file(rel)
            ],
            "has_config": (model_dir / "config.json").is_file(),
            "launcher": _launcher_flag(model_dir),
        }

    total_bytes = sum(v["bytes"] for v in variants.values())
    file_count = sum(v["file_count"] for v in variants.values())
    try:
        last_modified = max(
            (os.stat(model_dir / q).st_mtime for q in variants), default=0
        )
    except OSError:
        last_modified = 0

    return {
        "provider": provider,
        "name": model_dir.name,
        "repo_id": f"{provider}/{model_dir.name}",
        "path": str(model_dir),
        "bytes": total_bytes,
        "file_count": file_count,
        "quants": sorted(variants.keys()),
        "quant_details": variants,
        "meta": _model_meta(model_dir),
        "has_readme": (model_dir / "README.md").is_file(),
        "runnable": any(v.get("launcher", {}).get("launcher") for v in variants.values()),
        "last_modified": last_modified,
    }


def scan_library(root: Path) -> dict:
    """Full library scan → JSON-able dict. Read-only; fast (~11k files ≈ instant)."""
    providers: dict[str, dict] = {}
    models: list[dict] = []
    if not root.is_dir():
        return {
            "root": str(root),
            "generated_at": time.time(),
            "totals": {"providers": 0, "models": 0, "bytes": 0, "files": 0},
            "providers": [],
            "models": [],
            "error": f"library root not found: {root}",
        }
    for entry in os.scandir(root):
        if not entry.is_dir(follow_symlinks=False) or entry.name.startswith("."):
            continue
        provider = entry.name
        p_models = []
        for m_entry in os.scandir(entry.path):
            if not m_entry.is_dir(follow_symlinks=False) or m_entry.name.startswith("."):
                continue
            m = _scan_model(Path(m_entry.path), provider)
            p_models.append(m)
            models.append(m)
        p_bytes = sum(m["bytes"] for m in p_models)
        providers[provider] = {
            "name": provider,
            "bytes": p_bytes,
            "model_count": len(p_models),
        }
    models.sort(key=lambda m: (m["provider"].lower(), m["name"].lower()))
    provider_list = sorted(providers.values(), key=lambda p: p["name"].lower())
    totals = {
        "providers": len(provider_list),
        "models": len(models),
        "bytes": sum(m["bytes"] for m in models),
        "files": sum(m["file_count"] for m in models),
    }
    return {
        "root": str(root),
        "generated_at": time.time(),
        "totals": totals,
        "providers": provider_list,
        "models": models,
    }


# --------------------------------------------------------------------------- #
# Path resolution + safety helpers (used by detail / delete / readme routes)
# --------------------------------------------------------------------------- #

# public alias — routes should use these, not the private scan internals
scan_model = _scan_model


def quant_subdirs(model_dir: Path) -> list[str]:
    """First-level subdirs that contain weight files (the quant variants on disk).

    The scanner's quant detection, exposed for the delete path — 'root' is the
    pseudo-variant for everything NOT in these dirs.
    """
    out = []
    try:
        entries = list(os.scandir(model_dir))
    except OSError:
        return out
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir(follow_symlinks=False) and _dir_has_weights(entry.path):
                out.append(entry.name)
        except OSError:
            continue
    return sorted(out)


def root_variant_files(model_dir: Path) -> list[tuple[str, int]]:
    """(relpath, size) attributed to the 'root' pseudo-variant — files NOT under
    a quant subdir (dotfiles skipped, matching the scanner's attribution)."""
    qdirs = set(quant_subdirs(model_dir))
    return [
        (rel, size)
        for rel, size in _walk_files(str(model_dir), maxdepth=3)
        if rel.split("/", 1)[0] not in qdirs
    ]


def resolve_within(root: Path, *parts: str) -> Path | None:
    """Resolve root/parts, guaranteeing the result stays strictly inside root.

    Returns None on traversal attempts, escaping symlinks, or missing leaf names.
    """
    if any(not p or "/" in p or "\\" in p or p.startswith(".") for p in parts):
        return None
    candidate = root.joinpath(*parts)
    root_real = root.resolve()
    try:
        real = candidate.resolve()
    except OSError:
        return None
    if real == root_real or root_real not in real.parents:
        return None
    if not real.exists():
        return None
    return real


def dir_size(path: Path | str, maxdepth: int = 4) -> int:
    """Public helper: total bytes of non-dot files under path (used by delete/jobs)."""
    return dir_stats(path, maxdepth=maxdepth)[0]


def dir_stats(path: Path | str, maxdepth: int = 4) -> tuple[int, int]:
    """(bytes, file_count) of non-dot files under path — used by delete/jobs."""
    files = list(_walk_files(str(path), maxdepth=maxdepth))
    return sum(size for _, size in files), len(files)


def model_dir(root: Path, provider: str, model: str) -> Path | None:
    p = resolve_within(root, provider, model)
    if p is not None and p.is_dir():
        return p
    return None


def quant_dir(root: Path, provider: str, model: str, quant: str) -> Path | None:
    p = resolve_within(root, provider, model, quant)
    if p is not None and p.is_dir():
        return p
    return None
