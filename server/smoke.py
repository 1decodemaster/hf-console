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


@check("serve-decision")
def _serve_decision():
    """Pre-flight decision matrix on synthetic host facts (no GPU calls)."""
    from . import serve as svc

    meta = {
        "schema": "pensive.metadata/1",
        "serve": {"runtime": "llama.cpp", "image": "img", "container": "c1",
                  "port": 8097, "run_command": "./run.sh <gpu_id>",
                  "gpu": {"count": 1, "tp": 1, "vram_per_gpu_gb": 21.2}},
        "status": {"tier": "proven"},
        "requires": {"gpus_free": 1, "min_gpu_free_gb_per_gpu": 26,
                     "min_host_ram_avail_gb": 4, "port_free": 8097,
                     "exclusive": True},
    }
    gpu = lambda used, total=73415, idx=0, procs=None: {  # noqa: E731
        "index": idx, "mem_used_mb": used, "mem_total_mb": total, "procs": procs or [],
    }
    ok_args = dict(ram_available_bytes=8e9, weights_present=True, port_busy=False,
                   container_state=None, active_serve=None)

    # 1 GPU needed, 1 idle available → ready on that GPU, arg passed
    d = svc.decide(meta, gpus=[gpu(65260), gpu(500, idx=1)], **ok_args)
    assert d["decision"] == "ready" and d["plan"]["gpus"] == [1], d
    assert d["plan"]["gpu_arg"] == "1" and d["plan"]["pass_gpu_arg"], d

    # needs more GPUs than qualify → deny with per-GPU breakdown
    d = svc.decide(meta, gpus=[gpu(65260), gpu(60000, idx=1)], **ok_args)
    assert d["decision"] == "deny" and "Free up a GPU" in d["reasons"][0], d

    # partially-used GPU with enough free VRAM + exclusive recipe → confirm
    d = svc.decide(meta, gpus=[gpu(40000)], **ok_args)  # ~32.7 GB free
    assert d["decision"] == "confirm" and "partially-used" in d["reasons"][0], d

    # same but recipe not exclusive → ready with a sharing warning
    meta_ne = {**meta, "requires": {**meta["requires"], "exclusive": False}}
    d = svc.decide(meta_ne, gpus=[gpu(40000)], **ok_args)
    assert d["decision"] == "ready" and any("sharing" in w for w in d["warnings"]), d

    # insufficient host RAM → deny
    d = svc.decide(meta, gpus=[gpu(0)], **{**ok_args, "ram_available_bytes": 1e9})
    assert d["decision"] == "deny" and "RAM" in d["reasons"][0], d

    # port already in use → deny
    d = svc.decide(meta, gpus=[gpu(0)], **{**ok_args, "port_busy": True})
    assert d["decision"] == "deny" and "port 8097" in d["reasons"][0], d

    # container already running → deny (existing serve untouched)
    d = svc.decide(meta, gpus=[gpu(0)], **{**ok_args, "container_state": "running"})
    assert d["decision"] == "deny" and "already running" in d["reasons"][0], d

    # blocked tier → confirm with the reason surfaced
    meta_b = {**meta, "status": {"tier": "blocked", "blocked_reason": "needs more RAM"}}
    d = svc.decide(meta_b, gpus=[gpu(0)], **ok_args)
    assert d["decision"] == "confirm" and "blocked" in d["reasons"][0], d

    # multi-GPU recipe: no gpu arg, needs both GPUs
    meta2 = {**meta, "serve": {**meta["serve"], "run_command": "./run.sh",
             "gpu": {"count": 2, "tp": 2, "vram_per_gpu_gb": 66}},
             "requires": {**meta["requires"], "gpus_free": 2, "min_gpu_free_gb_per_gpu": 70}}
    d = svc.decide(meta2, gpus=[gpu(1000), gpu(1000, idx=1)], **ok_args)
    assert d["decision"] == "ready" and d["plan"]["gpus"] == [0, 1], d
    assert not d["plan"]["pass_gpu_arg"] and d["plan"]["gpu_arg"] is None, d

    # console already tracking a serve for this model → deny (dedupe)
    d = svc.decide(meta, gpus=[gpu(0)], **{**ok_args, "active_serve": {"id": "abc", "state": "up", "container": "c1"}})
    assert d["decision"] == "deny" and "already serving" in d["reasons"][0], d
    return "ready/confirm/deny matrix + multi-GPU + dedupe ok"


@check("serve-launcher")
def _serve_launcher():
    """Launcher discovery on a synthetic library: quant-dir pair, root pair,
    inference/run.sh exclusion, broken metadata refusal."""
    import shutil as sh
    import tempfile

    from . import serve as svc

    tmp = Path(tempfile.mkdtemp(prefix="hfc-serve-test-"))
    try:
        # quant-dir pair (sarvam shape)
        q = tmp / "provA" / "m1" / "Q4_K_M"
        q.mkdir(parents=True)
        (q / "run.sh").write_text("#!/bin/bash\n")
        (q / "pensive.metadata").write_text('{"schema": "pensive.metadata/1", "serve": {"port": 8097}}')
        (q / "w.gguf").write_bytes(b"x")
        # upstream inference/run.sh must NOT count
        inf = tmp / "provA" / "m1" / "inference"
        inf.mkdir()
        (inf / "run.sh").write_text("#!/bin/bash\n")
        # root-level pair
        r = tmp / "provB" / "m2"
        r.mkdir(parents=True)
        (r / "run.sh").write_text("#!/bin/bash\n")
        (r / "pensive.metadata").write_text('{"schema": "pensive.metadata/1"}')

        found = svc.find_launcher(tmp / "provA" / "m1", "Q4_K_M")
        assert found and found["dir"].endswith("/Q4_K_M"), found
        assert found["metadata"]["serve"]["port"] == 8097
        # requesting the model root of m1 (no quant) finds nothing — pair lives in the quant dir
        assert svc.find_launcher(tmp / "provA" / "m1", None) is None
        # inference/run.sh never matches
        assert svc.find_launcher(tmp / "provA" / "m1", "inference") is None
        found_r = svc.find_launcher(tmp / "provB" / "m2", "root")
        assert found_r and found_r["dir"] == str(r), found_r
        # broken metadata → not a launcher
        (r / "pensive.metadata").write_text("{broken")
        assert svc.find_launcher(tmp / "provB" / "m2", "root") is None
        # weight detection
        assert svc.has_weight_files(q) and not svc.has_weight_files(r)
        # port probe sanity on a definitely-free high port
        assert not svc.port_in_use(59999)
    finally:
        sh.rmtree(tmp, ignore_errors=True)
    return "quant/root pairs found, inference/run.sh excluded, broken JSON refused"


@check("serve-metadata-live")
def _serve_metadata_live():
    """Parse every real pensive.metadata in the library (read-only) and verify
    the fields the decision engine relies on."""
    from .config import load_config

    cfg = load_config()
    root = cfg.library_root
    found = []
    if root.is_dir():
        for provider in root.iterdir():
            if not provider.is_dir():
                continue
            for model in provider.iterdir():
                for d in (model, *([p for p in model.iterdir() if p.is_dir()] if model.is_dir() else [])):
                    mp = d / "pensive.metadata"
                    if mp.is_file():
                        meta = svc_read(mp)
                        if meta:
                            found.append((f"{provider.name}/{model.name}", meta))
    assert len(found) >= 8, f"expected ≥8 published launchers, found {len(found)}"
    for repo, meta in found:
        for key in ("serve", "requires", "status"):
            assert key in meta, f"{repo}: missing '{key}'"
        rc = meta["serve"].get("run_command", "")
        n = int(meta["requires"].get("gpus_free", 1))
        assert ("<gpu_id>" in rc) == (n == 1), f"{repo}: run_command/gpus_free mismatch ({rc!r}, {n})"
    tiers = sorted({m["status"].get("tier") for _, m in found})
    return f"{len(found)} launchers parsed; tiers={tiers}"


def svc_read(path: Path):
    import json

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and str(data.get("schema", "")).startswith("pensive.metadata/") else None
    except (OSError, ValueError):
        return None


@check("serve-discovery")
def _serve_discovery():
    """Running-serve discovery with injected probes (no docker calls)."""
    import json as _json
    import shutil as sh
    import tempfile

    from . import serve as svc

    tmp = Path(tempfile.mkdtemp(prefix="hfc-disc-test-"))
    try:
        # quant-dir launcher, container up per injected probe
        qa = tmp / "provA" / "ma" / "Q4_K_M"
        qa.mkdir(parents=True)
        (qa / "run.sh").write_text("#!/bin/bash\n")
        (qa / "pensive.metadata").write_text(_json.dumps({
            "schema": "pensive.metadata/1",
            "serve": {"runtime": "llama.cpp", "container": "c-up", "port": 8097},
            "status": {"tier": "proven"},
        }))
        # root launcher, container exited → must be filtered out
        rb = tmp / "provB" / "mb"
        rb.mkdir(parents=True)
        (rb / "run.sh").write_text("#!/bin/bash\n")
        (rb / "pensive.metadata").write_text(_json.dumps({
            "schema": "pensive.metadata/1",
            "serve": {"runtime": "vllm", "container": "c-down", "port": 8098},
            "status": {"tier": "blocked"},
        }))
        # root launcher without run.sh — still discoverable (stop falls back to docker)
        rc_dir = tmp / "provC" / "mc"
        rc_dir.mkdir(parents=True)
        (rc_dir / "pensive.metadata").write_text(_json.dumps({
            "schema": "pensive.metadata/1",
            "serve": {"runtime": "vllm", "container": "c-up2", "port": 0},
            "status": {"tier": "proven"},
        }))

        states = {"c-up": "running", "c-up2": "running", "c-down": "exited"}
        rows = svc.discover_running(
            tmp, [],
            state_probe=lambda n: states.get(n),
            http_probe_fn=lambda p: False,
            gpu_probe=lambda name, gpus: [1],
            managed=lambda repo, q: {"id": "abc123"} if repo == "provC/mc" else None,
        )
        assert len(rows) == 2, rows
        by_repo = {r["repo_id"]: r for r in rows}
        a = by_repo["provA/ma"]
        assert a["quant"] == "Q4_K_M" and a["container"] == "c-up", a
        assert a["gpu_ids"] == [1] and a["managed"] is False and a["script"], a
        c_ = by_repo["provC/mc"]
        assert c_["quant"] is None and c_["managed"] is True and c_["serve_id"] == "abc123", c_
        assert c_["script"] is None, "no run.sh → docker fallback expected"
        assert "provB/mb" not in by_repo, "exited container must not appear"
    finally:
        sh.rmtree(tmp, ignore_errors=True)
    return "discovery: quant derivation, managed flag, exited filtered, docker-fallback shape"


def main() -> int:
    for fn in (_config, _theme, _db, _scan, _paths, _system, _readme,
               _delete_root_variant, _response_cache, _hub,
               _serve_decision, _serve_launcher, _serve_metadata_live,
               _serve_discovery):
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
