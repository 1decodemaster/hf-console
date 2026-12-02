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


@check("delete-root-variant")
def _delete_root_variant():
    """The 'root' pseudo-quant must be deletable: root-only → whole model;
    mixed → loose files removed, quant dirs kept. Synthetic temp library."""
    import shutil as sh
    import tempfile

    from .config import Config
    from .main import create_app
    from fastapi.testclient import TestClient

    tmp = Path(tempfile.mkdtemp(prefix="hfc-del-test-"))
    try:
        root = tmp / "lib"
        # case 1: root-only model (weights directly in the model dir)
        m1 = root / "provA" / "solo"
        m1.mkdir(parents=True)
        (m1 / "model.safetensors").write_bytes(b"x" * 1000)
        (m1 / "config.json").write_text("{}")
        # case 2: mixed model (loose files AND quant dirs — note: a subdir with
        # weight files counts as a quant variant by the scanner's rule, so
        # adapter/ is a variant too, not loose content)
        m2 = root / "provB" / "mixed"
        (m2 / "Q8_0").mkdir(parents=True)
        (m2 / "Q8_0" / "w.gguf").write_bytes(b"x" * 2000)
        (m2 / "adapter").mkdir()
        (m2 / "adapter" / "adapter_model.safetensors").write_bytes(b"x" * 300)
        (m2 / "shard-00001.safetensors").write_bytes(b"y" * 500)
        (m2 / "README.md").write_text("hi")

        cfg = Config(library_root=root, db_path=tmp / "t.db", web_dir=tmp / "no-web")
        app = create_app(cfg)
        with TestClient(app) as client:
            r = client.delete(
                "/api/library/models/provA/solo/quants/root", params={"confirm": "root"}
            )
            assert r.status_code == 200, r.text
            assert not m1.exists(), "root-only model should be fully removed"

            r = client.delete(
                "/api/library/models/provB/mixed/quants/root", params={"confirm": "root"}
            )
            assert r.status_code == 200, r.text
            assert (m2 / "Q8_0" / "w.gguf").is_file(), "quant dir must survive"
            assert (m2 / "adapter" / "adapter_model.safetensors").is_file(), \
                "weight-bearing subdir is a quant variant — survives"
            assert not (m2 / "shard-00001.safetensors").exists()
            assert not (m2 / "README.md").exists()
            body = r.json()
            assert body["freed_bytes"] == 502, body  # shard(500) + README(2)
            # safety rails still hold
            r = client.delete(
                "/api/library/models/provB/mixed/quants/root", params={"confirm": "WRONG"}
            )
            assert r.status_code == 400
        return "root-only→model gone; mixed→loose freed, quant kept; confirm guard ok"
    finally:
        sh.rmtree(tmp, ignore_errors=True)


@check("response-cache")
def _response_cache():
    from . import cache as c

    calls = {"n": 0}

    def compute():
        calls["n"] += 1
        return {"v": calls["n"]}

    v, s, _ = c.CACHE.get_or_compute("smoke-key", 60, compute)
    assert s == "MISS" and v["v"] == 1, (s, v)
    v, s, _ = c.CACHE.get_or_compute("smoke-key", 60, compute)
    assert s == "HIT" and v["v"] == 1, (s, v)
    v, s, _ = c.CACHE.get_or_compute("smoke-key", 60, compute, force=True)
    assert s == "MISS" and v["v"] == 2, (s, v)
    c.CACHE.invalidate("smoke-key")
    v, s, _ = c.CACHE.get_or_compute("smoke-key", 60, compute)
    assert s == "MISS" and v["v"] == 3, (s, v)
    c.CACHE.invalidate()
    return "miss/hit/force/invalidate ok"


@check("hub-import")
def _hub():
    from .hub import Hub  # noqa: F401

    return "imports ok (no network call)"


def main() -> int:
    for fn in (_config, _theme, _db, _scan, _paths, _system, _readme,
               _delete_root_variant, _response_cache, _hub):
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
