from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.db.models import User
from app.desktop_release import (
    ReleaseAsset,
    UpdateError,
    desktop_build,
    download_installer,
    latest_release,
    open_installer,
    verified_installer,
)
from app.paths import user_data_dir
from app.security.auth import get_current_user
from app.security.permissions import is_admin_user

router = APIRouter(prefix="/api/desktop-updates", tags=["desktop-updates"])
CurrentUser = Annotated[User, Depends(get_current_user)]
logger = logging.getLogger(__name__)
_lock = Lock()


class StartUpdate(BaseModel):
    version: str = Field(min_length=1, max_length=64)


class AvailableRelease(BaseModel):
    version: str
    published_at: str | None
    prerelease: bool
    update_available: bool


class ProductInfo(BaseModel):
    version: str | None
    edition: str
    can_update: bool
    latest: AvailableRelease | None
    message: str | None = None


class DownloadStatus(BaseModel):
    status: Literal["downloading", "ready", "failed"]
    version: str
    received: int
    total: int
    message: str | None = None


@dataclass
class Download:
    owner: str
    asset: ReleaseAsset
    path: Path
    received: int = 0
    status: Literal["downloading", "ready", "failed"] = "downloading"
    message: str | None = None

    def snapshot(self) -> DownloadStatus:
        return DownloadStatus(
            status=self.status, version=self.asset.tag, received=self.received,
            total=self.asset.size, message=self.message,
        )


_download: Download | None = None


def _local_request(request: Request) -> bool:
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        return False
    origin = request.headers.get("origin")
    return request.url.hostname in {"127.0.0.1", "localhost", "::1"} and (
        origin is None or origin == f"{request.url.scheme}://{request.url.netloc}"
    )


def _require_install_access(request: Request, user: CurrentUser) -> User:
    if not is_admin_user(user) or not _local_request(request) or not desktop_build().asset_name:
        raise HTTPException(403, "请在 StaffDeck 桌面端使用管理员账号更新。")
    return user


InstallerUser = Annotated[User, Depends(_require_install_access)]


@router.get("/info", response_model=ProductInfo)
def product_info(request: Request, user: CurrentUser):
    build = desktop_build()
    info = ProductInfo(version=build.version or None, edition=build.edition, can_update=False, latest=None)
    name = build.asset_name
    if not name:
        info.message = "当前构建不支持应用内更新。"
        return info
    info.can_update = is_admin_user(user) and _local_request(request)
    try:
        release = latest_release(name)
    except UpdateError as exc:
        info.message = str(exc)
        return info
    if release is None:
        info.message = "发布渠道暂无适用于这台电脑的安装包。"
    else:
        info.latest = AvailableRelease(
            version=release.tag, published_at=release.published_at,
            prerelease=release.prerelease, update_available=release.version > build.version_key,
        )
    return info


def _receive(job: Download) -> None:
    def progress(received: int) -> None:
        with _lock:
            job.received = received

    try:
        download_installer(job.asset, job.path, progress)
    except UpdateError as exc:
        with _lock:
            job.status = "failed"
            job.message = str(exc)
    except Exception:
        logger.exception("Unexpected desktop update download failure")
        with _lock:
            job.status = "failed"
            job.message = "更新下载失败，请重试。"
    else:
        with _lock:
            job.status = "ready"


@router.post("/download", response_model=DownloadStatus, status_code=202)
def start_download(body: StartUpdate, user: InstallerUser):
    global _download
    build = desktop_build()
    assert build.asset_name
    try:
        asset = latest_release(build.asset_name)
    except UpdateError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not asset or body.version != asset.tag or asset.version <= build.version_key:
        raise HTTPException(409, "可更新版本已变化，请重新检查更新。")
    with _lock:
        if _download and _download.status == "downloading":
            if _download.owner == user.id and _download.asset == asset:
                return _download.snapshot()
            raise HTTPException(409, "已有更新正在下载，请稍后再试。")
        destination = user_data_dir() / "updates" / str(asset.version) / asset.name
        job = _download = Download(user.id, asset, destination)
        Thread(target=_receive, args=(job,), daemon=True, name="staffdeck-update").start()
        return job.snapshot()


@router.get("/download", response_model=DownloadStatus | None)
def download_status(user: InstallerUser):
    with _lock:
        return _download.snapshot() if _download and _download.owner == user.id else None


@router.post("/install")
def launch_native_installer(body: StartUpdate, user: InstallerUser):
    with _lock:
        job = _download
        if not job or job.owner != user.id or job.status != "ready" or job.asset.tag != body.version:
            raise HTTPException(409, "请先下载并校验安装包。")
        if not verified_installer(job.path, job.asset):
            job.status = "failed"
            job.message = "安装包校验失败，请重新下载。"
            raise HTTPException(409, job.message)
        try:
            open_installer(job.path)
        except (OSError, UpdateError, subprocess.SubprocessError) as exc:
            raise HTTPException(500, "无法打开安装包，请关闭其他安装窗口后重试。") from exc
    return {"opened": True}
