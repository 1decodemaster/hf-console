"""hf-console CLI — terminal client for the hf-console API.

Every command prints human output by default and exact JSON with --json
(agent contract, AGENTS.md §6). --json works as a global option (before the
command) or per command (after it).
"""

from __future__ import annotations

import json
import sys
import time
from typing import Annotated

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.theme import Theme as RichTheme

from .client import ApiClient, ApiError
from .theme import rich_theme

app = typer.Typer(
    name="hf-console",
    help="Manage the local Hugging Face model library via the hf-console API.",
    no_args_is_help=True,
)
console = Console(theme=RichTheme(rich_theme()))

STATE = {"json": False}

# per-command --json: works after the command as well as the global option
JsonFlag = Annotated[bool, typer.Option("--json", help="JSON output")]
UrlOpt = Annotated[str | None, typer.Option("--url", envvar="HF_CONSOLE_URL")]


def is_json(flag: bool = False) -> bool:
    STATE["json"] = STATE["json"] or bool(flag)
    return STATE["json"]


def out_json(data) -> None:
    console.print_json(json.dumps(data, default=str))


def emit(data, render_fn) -> None:
    if STATE["json"]:
        out_json(data)
    else:
        render_fn(data)


def human_bytes(n: float | int | None) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1000 or unit == "PB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1000
    return f"{n:.1f} PB"


def fail(e: ApiError) -> None:
    if STATE["json"]:
        out_json({"error": {"status": e.status, "detail": e.detail}})
    else:
        console.print(f"[danger]✗ {e.detail}[/danger]")
    raise typer.Exit(1)


def split_repo(repo: str) -> tuple[str, str]:
    if "/" not in repo:
        console.print("[danger]✗ repo must be PROVIDER/MODEL[/danger]")
        raise typer.Exit(1)
    provider, name = repo.split("/", 1)
    return provider, name


def get_client(url: str | None) -> ApiClient:
    try:
        c = ApiClient(url=url)
        c.health()
        return c
    except ApiError as e:
        fail(e)
        raise  # unreachable


# --------------------------------------------------------------------------- #
# meta
# --------------------------------------------------------------------------- #


@app.command()
def status(
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Server health + configuration summary."""
    is_json(json_flag)
    c = get_client(url)
    data = c.health()
    who = c.whoami()

    def render(d):
        auth = who.get("authenticated")
        whoami = (
            f"[success]{who.get('name')}[/success]" if auth else "[warning]anonymous[/warning]"
        )
        console.print(
            Panel(
                f"server:    [accent]{d['version']}[/accent] @ {c.base}\n"
                f"library:   {d['library_root']}\n"
                f"hub auth:  {whoami}",
                title="hf-console",
                border_style="accent",
            )
        )

    emit(data | {"whoami": who}, render)


@app.command()
def account(
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Hugging Face account linked to the server's token."""
    is_json(json_flag)
    c = get_client(url)
    emit(c.whoami(), lambda d: console.print(
        Panel(
            f"name: {d.get('name') or '—'}\ntype: {d.get('type') or '—'}\n"
            f"token: {'yes' if d.get('has_token') else 'no'}",
            title="hub account",
            border_style="accent",
        )
    ))


# --------------------------------------------------------------------------- #
# library
# --------------------------------------------------------------------------- #


@app.command()
def list(
    provider: str = typer.Argument(None, help="filter to one provider"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """List models in the local library (optionally one provider)."""
    is_json(json_flag)
    c = get_client(url)
    data = c.library()
    models = [
        m for m in data["models"] if provider is None or m["provider"] == provider
    ]
    if provider and not models:
        fail(ApiError(404, f"no models for provider '{provider}'"))

    def render(d):
        t = Table(box=None, header_style="accent")
        t.add_column("provider", style="muted")
        t.add_column("model")
        t.add_column("quants", style="info")
        t.add_column("size", justify="right")
        t.add_column("files", justify="right", style="muted")
        for m in d["models"]:
            t.add_row(
                m["provider"],
                m["name"],
                ", ".join(m["quants"]) or "—",
                human_bytes(m["bytes"]),
                str(m["file_count"]),
            )
        console.print(t)
        console.print(
            f"[muted]{len(d['models'])} model(s), "
            f"{human_bytes(sum(m['bytes'] for m in d['models']))} — "
            f"library root {data['root']}[/muted]"
        )

    emit({"totals": data["totals"], "models": models}, render)


@app.command()
def tree(
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Providers → models → quants overview with sizes."""
    is_json(json_flag)
    c = get_client(url)
    data = c.library()

    def render(d):
        t = Table(box=None, header_style="accent")
        t.add_column("provider")
        t.add_column("models", justify="right")
        t.add_column("size", justify="right")
        for p in sorted(d["providers"], key=lambda x: -x["bytes"]):
            t.add_row(p["name"], str(p["model_count"]), human_bytes(p["bytes"]))
        console.print(t)

    emit(data, render)


@app.command()
def show(
    repo: str = typer.Argument(..., help="PROVIDER/MODEL as in the library"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Model detail: quants, sizes, paths, metadata, usage."""
    is_json(json_flag)
    provider, name = split_repo(repo)
    c = get_client(url)
    try:
        data = c.model(provider, name)
    except ApiError as e:
        fail(e)

    def render(m):
        meta = m.get("meta") or {}
        lines = [
            f"repo:      [accent]{m['repo_id']}[/accent]",
            f"path:      {m['path']}",
            f"size:      {human_bytes(m['bytes'])} across {m['file_count']} files",
            f"arch:      {', '.join(meta.get('architectures', []) or ['—'])}",
            f"type:      {meta.get('model_type', '—')}   "
            f"license: {meta.get('license', '—')}",
            f"used:      {m['usage']['uses']} time(s)",
        ]
        console.print(Panel("\n".join(lines), title=m["name"], border_style="accent"))
        t = Table(box=None, header_style="accent")
        t.add_column("quant")
        t.add_column("size", justify="right")
        t.add_column("files", justify="right")
        t.add_column("weights")
        t.add_column("path", style="muted", overflow="fold")
        for qname, q in m["quant_details"].items():
            t.add_row(
                qname,
                human_bytes(q["bytes"]),
                str(q["file_count"]),
                ", ".join(q["weight_files"][:3])
                + (" …" if len(q["weight_files"]) > 3 else ""),
                q["path"],
            )
        console.print(t)

    emit(data, render)


@app.command()
def readme(
    repo: str = typer.Argument(..., help="PROVIDER/MODEL"),
    raw: bool = typer.Option(False, "--raw", help="print markdown source"),
    html: bool = typer.Option(False, "--html", help="print rendered HTML"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Model card (README), rendered in the terminal like the Hub page."""
    is_json(json_flag)
    provider, name = split_repo(repo)
    c = get_client(url)
    try:
        if html:
            data = c.readme(provider, name)
        else:
            data = c.readme(provider, name, raw=True)
    except ApiError as e:
        fail(e)
    if STATE["json"]:
        out_json(data)
    elif html:
        console.print(data["html"])
    else:
        meta = data.get("meta") or {}
        if meta:
            chips = "  ".join(
                f"[muted]{k}:[/muted] {v}" for k, v in list(meta.items())[:5]
            )
            console.print(chips + "\n")
        console.print(Markdown(data["markdown"]))


# --------------------------------------------------------------------------- #
# hub discovery + downloads
# --------------------------------------------------------------------------- #


@app.command()
def search(
    query: str = typer.Argument(..., help="search text"),
    author: str = typer.Option(None, "--author", help="filter by org/author"),
    limit: int = typer.Option(15, "--limit"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Search Hugging Face models."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.search(query, author, limit)
    except ApiError as e:
        fail(e)

    def render(d):
        t = Table(box=None, header_style="accent")
        t.add_column("model")
        t.add_column("downloads", justify="right")
        t.add_column("likes", justify="right")
        t.add_column("pipeline", style="info")
        t.add_column("gated", justify="center")
        for r in d["results"]:
            t.add_row(
                r["id"],
                f"{r['downloads']:,}",
                str(r["likes"]),
                r.get("pipeline_tag") or "—",
                "🔒" if r.get("gated") else "",
            )
        console.print(t)

    emit({"results": data}, render)


@app.command()
def trending(
    limit: int = typer.Option(10, "--limit"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Trending models on the Hub."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.trending(limit)
    except ApiError as e:
        fail(e)

    def render(d):
        for m in d["results"]:
            console.print(
                f"[accent]{m['id']}[/accent]  [muted]↓{m['downloads']:,} ★{m['likes']}[/muted]"
            )

    emit({"results": data}, render)


@app.command()
def download(
    repo: str = typer.Argument(..., help="HF repo id, e.g. Qwen/Qwen3.8-27B"),
    quant: str = typer.Option(None, "--quant", "-q", help="quantization variant"),
    wait: bool = typer.Option(False, "--wait", help="poll until the job finishes"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Download a model into the library (disk pre-checked server-side)."""
    is_json(json_flag)
    c = get_client(url)
    try:
        job = c.download(repo, quant)
    except ApiError as e:
        fail(e)

    def render(j):
        dedupe = (
            "\n[warning]already in progress — returned existing job[/warning]"
            if j.get("deduplicated")
            else ""
        )
        console.print(
            Panel(
                f"job:     [accent]{j['id']}[/accent]\n"
                f"target:  {j['target_dir']}\n"
                f"status:  {j['status']}{dedupe}",
                title=f"download {j['repo_id']}"
                + (f" ({j['quant']})" if j["quant"] else ""),
                border_style="success",
            )
        )

    emit(job, render)
    if wait:
        _watch(c, job["id"])


def _watch(c: ApiClient, job_id: str, interval: float = 1.5) -> None:
    last = None
    while True:
        jobs = {j["id"]: j for j in c.jobs()}
        j = jobs.get(job_id)
        if j is None:
            console.print("[danger]job disappeared[/danger]")
            raise typer.Exit(1)
        if j["status"] != last:
            console.print(
                f"[muted]{time.strftime('%H:%M:%S')}[/muted] "
                f"{j['status']}: {j['pct']:.1f}% "
                f"{human_bytes(j['done_bytes'])}/{human_bytes(j['total_bytes'])}"
                + (f" @ {human_bytes(j['speed_bps'])}/s" if j.get("speed_bps") else "")
                + (f" — {j['current_file']}" if j.get("current_file") else "")
            )
            last = j["status"]
        if j["status"] in ("done", "failed", "cancelled"):
            if STATE["json"]:
                out_json(j)
            if j["status"] != "done":
                console.print(f"[danger]✗ {j.get('error')}[/danger]")
                raise typer.Exit(1)
            console.print("[success]✓ complete[/success]")
            return
        time.sleep(interval)


@app.command()
def jobs(
    watch: bool = typer.Option(False, "--watch", "-w", help="keep polling"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Download jobs (active + history)."""
    is_json(json_flag)
    c = get_client(url)
    data = c.jobs()

    def render(js):
        t = Table(box=None, header_style="accent")
        t.add_column("id", style="muted")
        t.add_column("repo")
        t.add_column("quant")
        t.add_column("status")
        t.add_column("progress", justify="right")
        for j in js["jobs"]:
            style = {
                "done": "success",
                "failed": "danger",
                "cancelled": "warning",
            }.get(j["status"], "info")
            t.add_row(
                j["id"],
                j["repo_id"],
                j["quant"] or "—",
                f"[{style}]{j['status']}[/{style}]",
                f"{j['pct']:.0f}% {human_bytes(j['done_bytes'])}/{human_bytes(j['total_bytes'])}",
            )
        console.print(t)

    emit({"jobs": data}, render)


@app.command()
def cancel(
    job_id: str,
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Cancel a queued/running download job."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.cancel(job_id)
    except ApiError as e:
        fail(e)
    emit(data, lambda j: console.print(
        f"[warning]job {j['id']} → {j['status']}[/warning]"
    ))


@app.command()
def retry(
    job_id: str,
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Retry a failed/cancelled job (creates a new job)."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.retry(job_id)
    except ApiError as e:
        fail(e)
    emit(data, lambda j: console.print(
        f"[success]new job {j['id']} for {j['repo_id']}[/success]"
    ))


@app.command()
def delete(
    repo: str = typer.Argument(..., help="PROVIDER/MODEL"),
    quant: str = typer.Option(None, "--quant", "-q", help="delete one quant variant only"),
    yes: bool = typer.Option(False, "--yes", "-y", help="skip interactive confirm"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Delete a model (or one quant) from the library. Frees disk. CAREFUL."""
    is_json(json_flag)
    provider, name = split_repo(repo)
    c = get_client(url)
    leaf = quant if quant else name
    if not yes:
        answer = typer.prompt(
            f"Type '{leaf}' to confirm deleting {repo}"
            + (f"/{quant}" if quant else ""),
        )
        if answer.strip() != leaf:
            console.print("[warning]aborted — confirmation did not match[/warning]")
            raise typer.Exit(1)
    try:
        data = (
            c.delete_quant(provider, name, quant, confirm=leaf)
            if quant
            else c.delete_model(provider, name, confirm=leaf)
        )
    except ApiError as e:
        fail(e)
    emit(data, lambda d: console.print(
        f"[success]✓ deleted {d['deleted']} — freed {d['freed_gb']} GB[/success]"
    ))


@app.command()
def use(
    repo: str = typer.Argument(..., help="PROVIDER/MODEL"),
    quant: str = typer.Option(None, "--quant", "-q"),
    kind: str = typer.Option("load", "--kind", help="load|reference|benchmark|export"),
    engine: str = typer.Option(None, "--engine", help="e.g. vllm, llama.cpp"),
    note: str = typer.Option(None, "--note"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Record a usage event (what the metrics dashboard counts)."""
    is_json(json_flag)
    provider, name = split_repo(repo)
    c = get_client(url)
    try:
        data = c.record_usage(
            provider, name, kind=kind, quant=quant, engine=engine, note=note
        )
    except ApiError as e:
        fail(e)
    emit(data, lambda d: console.print(
        f"[success]✓ usage recorded ({kind})[/success]"
    ))


# --------------------------------------------------------------------------- #
# metrics + system
# --------------------------------------------------------------------------- #


@app.command()
def metrics(
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Usage/download metrics + disk posture."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.metrics()
    except ApiError as e:
        fail(e)

    def render(d):
        disk = d["disk"]
        used_pct = disk.get("used_pct") or 0
        console.print(
            Panel(
                f"free: {human_bytes(disk['free_bytes'])} / "
                f"{human_bytes(disk['total_bytes'])}  "
                f"[{'danger' if used_pct > 95 else 'warning' if used_pct > 85 else 'success'}]"
                f"{used_pct}% used[/]",
                title="disk",
                border_style="accent",
            )
        )
        if d["usage"]["top"]:
            t = Table(box=None, header_style="accent", title="most used models")
            t.add_column("model")
            t.add_column("uses", justify="right")
            for u in d["usage"]["top"][:10]:
                t.add_row(f"{u['provider']}/{u['model']}", str(u["uses"]))
            console.print(t)
        if d["downloads"]["series_30d"]:
            t = Table(box=None, header_style="accent", title="downloads (recent days)")
            t.add_column("day")
            t.add_column("count", justify="right")
            t.add_column("bytes", justify="right")
            for row in d["downloads"]["series_30d"][-10:]:
                t.add_row(row["day"], str(row["count"]), human_bytes(row["bytes"]))
            console.print(t)

    emit(data, render)


@app.command()
def system(
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Host snapshot: GPUs (+ consumers), disks, CPU/RAM."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.system()
    except ApiError as e:
        fail(e)

    def render(d):
        for g in d["gpus"]:
            if "error" in g:
                console.print(f"[warning]gpu: {g['error']}[/warning]")
                continue
            mem = f"{g['mem_used_mb'] / 1024:.1f}/{g['mem_total_mb'] / 1024:.0f} GB"
            console.print(
                f"[accent]GPU {g['index']}[/accent] {g['name']}  "
                f"mem {mem}  util {g['util_pct']:.0f}%  "
                f"{g['temp_c']:.0f}°C  {g['power_w']:.0f}W"
            )
            for p in g["procs"]:
                console.print(
                    f"   [warning]└ pid {p['pid']}[/warning] {p['cmd']} "
                    f"({p['mem_mb'] / 1024:.1f} GB)"
                )
        t = Table(box=None, header_style="accent", title="disks")
        t.add_column("mount")
        t.add_column("fs", style="muted")
        t.add_column("size", justify="right")
        t.add_column("used", justify="right")
        t.add_column("use%", justify="right")
        for m in d["disks"]["mounts"]:
            if not m["interesting"]:
                continue
            color = (
                "danger" if m["use_pct"] > 95
                else "warning" if m["use_pct"] > 85
                else "success"
            )
            t.add_row(
                m["mount"],
                m["filesystem"],
                human_bytes(m["size_bytes"]),
                human_bytes(m["used_bytes"]),
                f"[{color}]{m['use_pct']}%[/]",
            )
        console.print(t)
        cr = d["cpu_ram"]
        console.print(
            f"[muted]cpu:[/muted] {cr.get('model', '?')} ({cr.get('cores')} cores)  "
            f"[muted]ram:[/muted] {human_bytes(cr.get('mem_total_bytes'))} "
            f"({cr.get('mem_used_pct', 0)}% used)  "
            f"[muted]load:[/muted] {', '.join(str(x) for x in cr.get('load', []))}"
        )

    emit(data, render)


# --------------------------------------------------------------------------- #
# serve launchers (run.sh + pensive.metadata)
# --------------------------------------------------------------------------- #


def _render_preflight(pf: dict) -> None:
    plan = pf.get("plan", {})
    decision = pf.get("decision", "?")
    style = {"ready": "success", "confirm": "warning", "deny": "danger"}.get(
        decision, "accent"
    )
    body = (
        f"decision: [{style}]{decision}[/{style}]\n"
        f"runtime:  {plan.get('runtime') or '?'} · tier {plan.get('tier')}\n"
        f"where:    GPU {','.join(map(str, plan.get('gpus') or [])) or '—'}"
        f" · port {plan.get('port') or '—'}"
        f" · container {plan.get('container') or '—'}\n"
        f"endpoint: {plan.get('endpoint') or '—'}\n"
        f"ram:      {plan.get('ram_available_gb')} GB available"
        + (f" (needs ≥ {plan['ram_required_gb']:.0f} GB)" if plan.get("ram_required_gb") else "")
    )
    for r in pf.get("reasons", []):
        body += f"\n[warning]• {r}[/warning]"
    for w in pf.get("warnings", []):
        body += f"\n[muted]⚠ {w}[/muted]"
    console.print(Panel(body, title="pre-flight", border_style=style))
    gpus = plan.get("gpus_detail") or []
    if gpus:
        t = Table(box=None, header_style="accent")
        t.add_column("gpu", justify="right")
        t.add_column("free", justify="right")
        t.add_column("status")
        t.add_column("held by", style="muted")
        for g in gpus:
            chosen = g["index"] in (plan.get("gpus") or [])
            st = "[success]▶ chosen[/]" if chosen else (
                "idle" if g["idle"] else ("partial" if g["fits"] else "[danger]insufficient[/]")
            )
            t.add_row(str(g["index"]), f"{g['free_gb']} GB", st, g.get("held_by") or "—")
        console.print(t)


@app.command("serve-info")
def serve_info(
    repo: str = typer.Argument(..., help="HF repo id, e.g. sarvamai/sarvam-30b-gguf"),
    quant: str = typer.Option(None, "--quant", "-q", help="quant variant owning the launcher"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Pre-flight a model's run.sh launcher: decision + where it would run."""
    is_json(json_flag)
    provider, name = split_repo(repo)
    c = get_client(url)
    try:
        data = c.serve_info(provider, name, quant)
    except ApiError as e:
        fail(e)
    if is_json():
        out_json(data)
    else:
        _render_preflight(data["preflight"])


@app.command()
def serve(
    repo: str = typer.Argument(..., help="HF repo id with a published launcher"),
    quant: str = typer.Option(None, "--quant", "-q", help="quant variant owning the launcher"),
    force: bool = typer.Option(False, "--force", help="proceed through confirm-level preflight"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Launch a model's run.sh (server decides GPU args from pensive.metadata)."""
    is_json(json_flag)
    provider, name = split_repo(repo)
    c = get_client(url)
    try:
        data = c.serve_run(provider, name, quant, force)
    except ApiError as e:
        if e.status == 409 and getattr(e, "body", {}).get("preflight"):
            if is_json():
                out_json(e.body)
            else:
                _render_preflight(e.body["preflight"])
                console.print(
                    "[warning]409 — rerun with --force to proceed through a "
                    "confirm-level decision (deny cannot be forced)[/warning]"
                )
        else:
            fail(e)
        raise typer.Exit(1)

    if is_json():
        out_json(data)
        return
    s = data.get("submitted_to") or {}
    if data.get("ok"):
        console.print(
            Panel(
                f"submitted to GPU {','.join(map(str, s.get('gpus') or [])) or '—'}"
                f" · port {s.get('port')} · container {s.get('container')}\n"
                f"endpoint: http://<host>:{s.get('port')}/v1\n"
                f"serve id: [accent]{data['serve']['id']}[/accent]"
                f" (state {data['serve']['state']})",
                title=f"serving {repo}",
                border_style="success",
            )
        )
    else:
        console.print(f"[danger]✗ launcher failed (see: hf-console serve-logs {data['serve']['id']})[/danger]")
        console.print(data.get("launch_output") or "")
        raise typer.Exit(1)


@app.command("serves")
def serves(
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """All serve handles with live docker/HTTP state."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.serves()
    except ApiError as e:
        fail(e)

    def render(d):
        rows = d["serves"]
        t = Table(box=None, header_style="accent")
        t.add_column("id", style="muted")
        t.add_column("state")
        t.add_column("model")
        t.add_column("where")
        t.add_column("started", style="muted")
        for s in rows:
            color = {"up": "success", "launching": "accent", "failed": "danger"}.get(
                s["state"], "muted"
            )
            t.add_row(
                s["id"],
                f"[{color}]{s['state']}[/]",
                s["repo_id"] + (f" ({s['quant']})" if s.get("quant") else ""),
                f"GPU {s.get('gpu_ids') or '—'} · :{s.get('port') or '—'} · {s.get('container') or '—'}",
                time.strftime("%Y-%m-%d %H:%M", time.localtime(s["created_at"])),
            )
        console.print(t)

    emit({"serves": data}, render)


@app.command("serve-stop")
def serve_stop(
    serve_id: str = typer.Argument(..., help="serve id from `hf-console serves`"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Stop a serve (launcher's own --stop; removes its container only)."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.serve_stop(serve_id)
    except ApiError as e:
        fail(e)
    if is_json():
        out_json(data)
    else:
        ok = data.get("ok")
        console.print(
            f"[{'success' if ok else 'danger'}]{'✓ stopped' if ok else '✗ stop failed'}[/]"
            f" — {data.get('serve', {}).get('container')}"
        )
        if not ok:
            console.print(data.get("output") or "")
            raise typer.Exit(1)


@app.command("serve-logs")
def serve_logs(
    serve_id: str = typer.Argument(...),
    tail: int = typer.Option(100, "--tail", help="last N lines"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Tail a serve's logs (docker logs; launcher output as fallback)."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.serve_logs(serve_id, tail)
    except ApiError as e:
        fail(e)
    if is_json():
        out_json(data)
    else:
        console.print(f"[muted]source: {data.get('source')}[/muted]")
        console.print(data.get("logs") or "(empty)")


@app.command("running")
def running(
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Models currently serving (docker-discovered via pensive.metadata)."""
    is_json(json_flag)
    c = get_client(url)
    try:
        data = c.running()
    except ApiError as e:
        fail(e)

    def render(d):
        rows = d["running"]
        if not rows:
            console.print("[muted]nothing serving right now[/muted]")
            return
        t = Table(box=None, header_style="accent")
        t.add_column("model")
        t.add_column("where")
        t.add_column("endpoint")
        t.add_column("state")
        t.add_column("tracked", style="muted")
        for s in rows:
            t.add_row(
                s["repo_id"] + (f" ({s['quant']})" if s.get("quant") else ""),
                f"GPU {','.join(map(str, s.get('gpu_ids') or [])) or '—'}"
                f" · :{s.get('port') or '—'} · {s.get('container') or '—'}",
                (s.get("endpoint") or "—").replace("<host>", "…"),
                "[success]up[/]" if s.get("http_up") else "loading",
                "console" if s.get("managed") else "external",
            )
        console.print(t)

    emit({"running": data}, render)


@app.command("serve-stop")
def serve_stop(
    target: str = typer.Argument(..., help="serve id, or PROVIDER/MODEL to stop a discovered serve"),
    quant: str = typer.Option(None, "--quant", "-q", help="quant variant (repo form only)"),
    url: UrlOpt = None,
    json_flag: JsonFlag = False,
):
    """Stop a serve — by console id, or by PROVIDER/MODEL (container name is
    resolved from that model's own pensive.metadata; --stop verb preferred)."""
    is_json(json_flag)
    c = get_client(url)
    if "/" in target:
        provider, name = split_repo(target)
        try:
            data = c.serve_stop_repo(provider, name, quant)
        except ApiError as e:
            fail(e)
    else:
        try:
            data = c.serve_stop(target)
        except ApiError as e:
            fail(e)
    if is_json():
        out_json(data)
        return
    ok = data.get("ok")
    console.print(
        f"[{'success' if ok else 'danger'}]{'✓ stopped' if ok else '✗ stop failed'}[/]"
        f" — {data.get('container')}"
    )
    if data.get("serve"):
        console.print(f"[muted]console serve {data['serve']['id']} → {data['serve']['state']}[/muted]")
    if not ok:
        console.print(data.get("output") or "")
        raise typer.Exit(1)


def run() -> None:
    try:
        app()
    except ApiError as e:  # safety net
        fail(e)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    run()
