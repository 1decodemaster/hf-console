"""FastAPI app factory + uvicorn entrypoint (server.main:app)."""

from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .config import Config, REPO_ROOT, load_config
from .db import Database
from .hub import Hub
from .jobs import DownloadManager
from .routes import all_routers
from .system import system_snapshot

__version__ = "0.1.0"


def _auth_dependency(cfg: Config):
    async def verify(authorization: str | None = Header(default=None)):
        if cfg.api_key and authorization != f"Bearer {cfg.api_key}":
            raise HTTPException(401, "missing or invalid API key")

    return verify


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or load_config()
    db = Database(cfg.db_path)
    hub = Hub(cfg)
    manager = DownloadManager(db, cfg, hub)
    theme = _load_theme()
    verify = _auth_dependency(cfg)

    app = FastAPI(
        title="hf-console",
        description="Management console for the local Hugging Face model library.",
        version=__version__,
    )
    app.state.cfg = cfg
    app.state.db = db
    app.state.hub = hub
    app.state.manager = manager
    app.state.theme = theme
    app.state.system = system_snapshot  # callable → fresh snapshot per request

    @app.on_event("startup")
    def _startup():
        interrupted = db.reconcile_stale_jobs()
        manager.start()
        if interrupted:
            print(f"[hf-console] reconciled {interrupted} interrupted job(s) at startup")

    @app.on_event("shutdown")
    def _shutdown():
        manager.stop()

    @app.get("/api/health", tags=["meta"], dependencies=[Depends(verify)])
    def health():
        return {
            "ok": True,
            "version": __version__,
            "library_root": str(cfg.library_root),
            "authenticated_hub": bool(cfg.hf_token),
        }

    for router in all_routers:
        app.include_router(router, dependencies=[Depends(verify)])

    _mount_web(app, cfg, theme)
    return app


def _load_theme() -> dict:
    from common.theme import load_theme

    return load_theme()


def _mount_web(app: FastAPI, cfg: Config, theme: dict) -> None:
    web_dir = cfg.web_dir
    index_path = web_dir / "index.html"
    if not index_path.is_file():
        return

    from common.theme import css_variables

    html = index_path.read_text(encoding="utf-8")
    html = html.replace("/*__THEME__*/", css_variables(theme))

    if (web_dir / "app.css").is_file():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

    # generated scene samples (scripts/generate-samples.py) — direct file access
    samples_dir = REPO_ROOT / "data" / "samples"
    if samples_dir.is_dir():
        app.mount("/samples", StaticFiles(directory=str(samples_dir)), name="samples")

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        return HTMLResponse(html)

    @app.get("/{spa_path:path}", include_in_schema=False)
    def spa_fallback(spa_path: str) -> HTMLResponse:
        # single-page app: unknown non-API paths render the shell; API typos stay JSON
        if spa_path.startswith("api/") or spa_path == "api":
            raise HTTPException(404, f"no such API route: /{spa_path}")
        return HTMLResponse(html)


app = create_app()
