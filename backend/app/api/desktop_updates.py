from __future__ import annotations

import json
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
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
from app import macos_update
from app.paths import user_data_dir
from app.security.auth import get_current_user
from app.security.permissions import is_admin_user

router = APIRouter(prefix="/api/desktop-updates", tags=["desktop-updates"])
CurrentUser = Annotated[User, Depends(get_current_user)]
logger = logging.getLogger(__name__)
_lock = Lock()
_restarting = False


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
    status: Literal["downloading", "preparing", "ready", "failed"]
    version: str
    received: int
    total: int
    restart_ready: bool = False
    message: str | None = None


@dataclass
class Download:
    owner: str
    asset: ReleaseAsset
    path: Path
    received: int = 0
    status: Literal["downloading", "preparing", "ready", "failed"] = "downloading"
    message: str | None = None
    prepared: macos_update.PreparedUpdate | None = None

    def snapshot(self) -> DownloadStatus:
        return DownloadStatus(
            status=self.status, version=self.asset.tag, received=self.received,
            total=self.asset.size, message=self.message,
            restart_ready=self.status == "ready" and self.prepared is not None,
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
        raise HTTPException(403, "请在 ZHERON 桌面端使用管理员账号更新。")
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
        if desktop_build().edition == "macos":
            with _lock:
                job.status = "preparing"
            job.prepared = macos_update.prepare_update(job.path, job.asset)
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
    return _begin_download(asset, user.id)


def _begin_download(asset: ReleaseAsset, owner: str) -> DownloadStatus:
    global _download
    with _lock:
        if _download and _download.status in ("downloading", "preparing"):
            if _download.owner == owner and _download.asset == asset:
                return _download.snapshot()
            raise HTTPException(409, "已有更新正在下载，请稍后再试。")
        if _restarting:
            raise HTTPException(409, "正在重启，请稍候。")
        if (_download and _download.status == "ready" and _download.prepared
                and _download.owner == owner and _download.asset.sha256 == asset.sha256
                and _download.asset.tag == asset.tag):
            return _download.snapshot()
        destination = user_data_dir() / "updates" / str(asset.version) / asset.name
        job = _download = Download(owner, asset, destination)
        if desktop_build().edition != "macos" and verified_installer(destination, asset):
            job.received = asset.size
            job.status = "ready"
        else:
            Thread(target=_receive, args=(job,), daemon=True, name="staffdeck-update").start()
        return job.snapshot()



@router.get("/download", response_model=DownloadStatus | None)
def download_status(user: InstallerUser):
    with _lock:
        return _download.snapshot() if _download and _download.owner == user.id else None


@router.post("/install")
def launch_native_installer(body: StartUpdate, user: InstallerUser, background: BackgroundTasks):
    global _restarting
    with _lock:
        if _restarting:
            raise HTTPException(409, "正在重启，请稍候。")
        job = _download
        if not job or job.owner != user.id or job.status != "ready" or job.asset.tag != body.version:
            raise HTTPException(409, "请先下载并校验安装包。")
        if desktop_build().edition != "macos" and not verified_installer(job.path, job.asset):
            job.status = "failed"
            job.message = "安装包校验失败，请重新下载。"
            raise HTTPException(409, job.message)
        try:
            if desktop_build().edition == "macos":
                if job.prepared is None:
                    raise HTTPException(409, "更新尚未准备完成。")

                # The response must reach the web view before AppKit shuts down.
                request_exit = macos_update.prepare_restart(job.prepared)
                background.add_task(request_exit)
                _restarting = True
            else:
                open_installer(job.path)
        except UpdateError as exc:
            job.status = "failed"
            job.message = str(exc)
            raise HTTPException(500, str(exc)) from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(500, "无法打开安装包，请关闭其他安装窗口后重试。") from exc
    return {"opened": True}


_preferences_lock = Lock()
_auto_stop = Event()
_auto_wake = Event()
_auto_thread: Thread | None = None


class UpdatePreferences(BaseModel):
    auto_download: bool = False


class UpdatePreferencesRead(UpdatePreferences):
    can_configure: bool


def _read_preferences() -> dict:
    try:
        value = json.loads((user_data_dir() / "updates" / "preferences.json").read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


@router.get("/preferences", response_model=UpdatePreferencesRead)
def update_preferences(request: Request, user: CurrentUser):
    with _preferences_lock:
        value = _read_preferences()
    return UpdatePreferencesRead(
        auto_download=value.get("auto_download") is True,
        can_configure=bool(is_admin_user(user) and _local_request(request) and desktop_build().asset_name),
    )


@router.put("/preferences", response_model=UpdatePreferencesRead)
def save_update_preferences(body: UpdatePreferences, user: InstallerUser):
    with _preferences_lock:
        path = user_data_dir() / "updates" / "preferences.json"
        temporary = path.with_suffix(".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps({"auto_download": body.auto_download, "owner": user.id}), encoding="utf-8")
            os.replace(temporary, path)
        except OSError as exc:
            raise HTTPException(503, "无法保存更新设置，请重试。") from exc
    _auto_wake.set()
    return UpdatePreferencesRead(auto_download=body.auto_download, can_configure=True)


def _auto_update_once() -> None:
    with _preferences_lock:
        value = _read_preferences()
    build = desktop_build()
    owner = value.get("owner")
    if value.get("auto_download") is not True or not isinstance(owner, str) or not owner or not build.asset_name:
        return
    with _lock:
        if _download and _download.status in ("downloading", "preparing"):
            return
    asset = latest_release(build.asset_name)
    if not asset or asset.version <= build.version_key:
        return
    # Re-read consent after the network request in case the switch was turned off.
    with _preferences_lock:
        if _read_preferences() != value:
            return
    if not _auto_stop.is_set():
        _begin_download(asset, owner)


def _auto_update_loop() -> None:
    while not _auto_stop.is_set():
        try:
            _auto_update_once()
        except (UpdateError, HTTPException):
            logger.info("Automatic update check deferred")
        except Exception:
            logger.exception("Automatic update check failed")
        _auto_wake.wait(6 * 60 * 60)
        _auto_wake.clear()


def start_auto_updates() -> None:
    global _auto_thread
    if _auto_thread is None or not _auto_thread.is_alive():
        _auto_stop.clear()
        _auto_wake.clear()
        _auto_thread = Thread(target=_auto_update_loop, name="staffdeck-auto-update", daemon=True)
        _auto_thread.start()


def stop_auto_updates() -> None:
    _auto_stop.set()
    _auto_wake.set()
    if _auto_thread:
        _auto_thread.join(timeout=2)
