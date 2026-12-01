"""Offline verification (AGENTS.md §5): config, theme, db, scanner, system, readme.

    uv run python -m server.smoke

Never writes to the library root. Safe to run any time.
"""

from __future__ import annotations

import tempfile
import traceback
from pathlib import Path

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str):
    def deco(fn):
        def run():
            try:
                detail = fn() or "ok"
                CHECKS.append((name, True, str(detail)))
            except Exception as e:  # noqa: BLE001
                CHECKS.append((name, False, f"{e}\n{traceback.format_exc(limit=3)}"))

        return run

    return deco


@check("config")
def _config():
    from .config import load_config

    cfg = load_config()
    assert cfg.library_root.exists(), f"library root missing: {cfg.library_root}"
    return f"root={cfg.library_root} token={'yes' if cfg.hf_token else 'no'}"


@check("theme")
def _theme():
    from common.theme import css_variables, load_theme

    theme = load_theme()
    css = css_variables(theme)
    assert "--c-accent:" in css
    return f"scheme={theme.get('scheme')} vars={css.count('--c-')}"


@check("db")
def _db():
    from .db import Database

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "test.db")
        jid = db.create_job("org/repo", "Q8_0", "/tmp/x", 100, 3)
        assert db.get_job(jid)["repo_id"] == "org/repo"
        db.record_usage("org", "repo", None, "load", "test")
        assert db.usage_for_model("org", "repo")["uses"] == 1
        db.record_delete("org", "repo", "Q8_0", 100, "/tmp/x")
        assert len(db.deletes_recent()) == 1
    return "create/usage/delete roundtrip ok"


@check("library-scan")
def _scan():
    from .config import load_config
    from . import library as lib

    cfg = load_config()
    scan = lib.scan_library(cfg.library_root)
    t = scan["totals"]
    assert t["providers"] > 0, "no providers found — is the root right?"
    # spot check: every model has quants and non-negative bytes
    for m in scan["models"][:5]:
        assert m["quants"], f"{m['repo_id']} has no quants"
    return f"{t['providers']} providers / {t['models']} models / {t['bytes'] / 1e12:.2f} TB"


@check("library-paths")
def _paths():
    from .config import load_config
    from . import library as lib

    cfg = load_config()
    scan = lib.scan_library(cfg.library_root)
    m = scan["models"][0]
    p = lib.model_dir(cfg.library_root, m["provider"], m["name"])
    assert p is not None and p.is_dir()
    assert lib.model_dir(cfg.library_root, "..", "etc") is None, "traversal must fail"
    assert lib.resolve_within(cfg.library_root, "..") is None
    return f"resolve ok for {m['repo_id']}; traversal rejected"


@check("system")
def _system():
    from . import system as sysinfo

    snap = sysinfo.system_snapshot()
    gpus = snap["gpus"]
    n = len([g for g in gpus if "error" not in g])
    mounts = len(snap["disks"]["mounts"])
    return f"{n} gpu(s), {mounts} mounts, mem={snap['cpu_ram'].get('mem_total_bytes', 0) / 1e9:.0f}GB"


@check("readme")
def _readme():
    from . import readme as rd

    html, meta = rd.render(
        "# Test\n\n![img](images/x.png)\n\n<script>alert(1)</script>\n",
        "org/repo",
    )
    assert "resolve/main/images/x.png" in html, "image URL not rewritten"
    assert "<script>" not in html, "raw HTML must be escaped"
    return "rewrite + sanitize ok"


@check("hub-import")
def _hub():
    from .hub import Hub  # noqa: F401

    return "imports ok (no network call)"


def main() -> int:
    for fn in (_config, _theme, _db, _scan, _paths, _system, _readme, _hub):
        fn()
    width = max(len(n) for n, _, _ in CHECKS)
    failed = 0
    for name, ok, detail in CHECKS:
        mark = "PASS" if ok else "FAIL"
        first = detail.splitlines()[0] if detail else ""
        print(f"{mark}  {name.ljust(width)}  {first}")
        if not ok:
            failed += 1
            print("     " + detail.replace("\n", "\n     "))
    print(f"\n{len(CHECKS) - failed}/{len(CHECKS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
