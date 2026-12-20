"""Local administrator API for the built-in video library."""
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.video_engine import engine
from app.api.desktop_updates import _local_request
from app.security.permissions import require_tenant_admin


def _local_only(request: Request) -> None:
    if not _local_request(request):
        raise HTTPException(403, "视频创作仅支持本机访问")


router = APIRouter(
    prefix="/api/enterprise/clipforge", tags=["clipforge"],
    dependencies=[Depends(_local_only), Depends(require_tenant_admin)],
)


def _connect(request: Request, response: Response, *, start: bool) -> dict:
    owner = f"{request.url.scheme}://{request.url.netloc}"
    try:
        result, secret = engine.connect(owner, start=start)
    except (ValueError, OSError, sqlite3.Error):
        return {"state": "database_error"}
    response.headers["Cache-Control"] = "no-store"
    if secret:
        response.set_cookie(f"zh_video_{result['port']}", secret, httponly=True, samesite="strict")
    return result


@router.get("/status")
def video_status(request: Request, response: Response) -> dict:
    return _connect(request, response, start=False)


@router.post("/launch")
def open_video_library(request: Request, response: Response) -> dict:
    return _connect(request, response, start=True)


@router.post("/close")
def close_video_library(request: Request, response: Response) -> dict:
    port = engine.stop(f"{request.url.scheme}://{request.url.netloc}")
    if port:
        response.delete_cookie(f"zh_video_{port}", httponly=True, samesite="strict")
    return {"state": "offline"}
