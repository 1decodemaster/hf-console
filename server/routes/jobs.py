"""Download-queue routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
def list_jobs(request: Request):
    return {
        "jobs": request.app.state.manager.list_jobs(),
        "queue": request.app.state.manager.health(),
    }


@router.post("/{job_id}/cancel")
def cancel(job_id: str, request: Request):
    try:
        return request.app.state.manager.cancel(job_id)
    except KeyError:
        raise HTTPException(404, f"unknown job {job_id}")


@router.post("/{job_id}/retry")
def retry(job_id: str, request: Request):
    try:
        return request.app.state.manager.retry(job_id)
    except KeyError:
        raise HTTPException(404, f"unknown job {job_id}")
    except ValueError as e:
        raise HTTPException(400, str(e))
