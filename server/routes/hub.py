"""Hub routes: account, discovery, model info, download enqueueing."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter(prefix="/api/hub", tags=["hub"])


class DownloadIn(BaseModel):
    repo_id: str
    quant: str | None = None


@router.get("/whoami")
def whoami(request: Request):
    return request.app.state.hub.whoami()


@router.get("/search")
def search(q: str, request: Request, author: str | None = None, limit: int = 25):
    try:
        return {"results": request.app.state.hub.search(q, author, limit)}
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@router.get("/trending")
def trending(request: Request, limit: int = 20):
    try:
        return {"results": request.app.state.hub.trending(limit)}
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@router.get("/models/{repo_id:path}")
def model_info(repo_id: str, request: Request):
    try:
        return request.app.state.hub.model_info(repo_id, with_files=True)
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@router.post("/download")
def download(body: DownloadIn, request: Request):
    try:
        job = request.app.state.manager.enqueue(body.repo_id, body.quant)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return job
