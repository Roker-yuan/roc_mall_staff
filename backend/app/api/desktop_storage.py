from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.api.desktop_updates import _local_request
from app.db import get_session
from app.db.models import User
from app.paths import user_data_dir
from app.security.auth import get_current_user
from app.security.permissions import is_admin_user
from app.shop_sync import storage_migration
from app.shop_sync.storage import StorageError, configure_storage, storage_directory

router = APIRouter(prefix="/api/desktop-storage", tags=["desktop-storage"])
CurrentUser = Annotated[User, Depends(get_current_user)]


def require_local_storage_access(request: Request, user: CurrentUser):
    if not is_admin_user(user) or not _local_request(request):
        raise HTTPException(403, "请在本机 StaffDeck 使用管理员账号配置存储位置")
    return user


StorageUser = Annotated[User, Depends(require_local_storage_access)]


class StorageSettings(BaseModel):
    directory: str
    default_directory: str
    can_configure: bool
    can_save_locally: bool
    can_browse: bool = False
    migration: dict | None = None


class StorageWrite(BaseModel):
    directory: str | None = Field(default=None, max_length=4096)


def settings() -> StorageSettings:
    import sys

    root = user_data_dir() / "shop-sync"
    return StorageSettings(
        directory=str(storage_directory(root)),
        default_directory=str(root / "reports"),
        can_configure=True,
        can_save_locally=True,
        can_browse=sys.platform in {"win32", "darwin"},
        migration=storage_migration.status(root),
    )


@router.get("", response_model=StorageSettings)
def read_storage(request: Request, user: CurrentUser):
    if not is_admin_user(user) or not _local_request(request):
        return StorageSettings(
            directory="", default_directory="", can_configure=False, can_save_locally=False
        )
    try:
        return settings()
    except StorageError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.put("", response_model=StorageSettings)
def write_storage(body: StorageWrite, user: StorageUser):
    from app.shop_sync.storage import _lock

    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "正在迁移或归档报表，请稍后再更改存储位置")
    try:
        if storage_migration.active(user_data_dir() / "shop-sync"):
            raise HTTPException(409, "已有报表迁移正在进行，请等待完成")
        configure_storage(
            user_data_dir() / "shop-sync", body.directory.strip() if body.directory else None
        )
        return settings()
    except StorageError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        _lock.release()


@router.get("/migration")
def migration_status(user: StorageUser):
    return storage_migration.status(user_data_dir() / "shop-sync")


@router.post("/migration", status_code=202)
def start_migration(
    body: StorageWrite, user: StorageUser, db: Annotated[Session, Depends(get_session)]
):
    try:
        return storage_migration.start(
            user_data_dir() / "shop-sync",
            body.directory.strip() if body.directory else None,
            db.get_bind(),
        )
    except StorageError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/browse")
def browse_storage(user: StorageUser):
    from app.desktop_folders import choose_directory

    try:
        return {"directory": choose_directory()}
    except StorageError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/open")
def open_storage(user: StorageUser, downloads: bool = False):
    import os
    import subprocess
    import sys

    try:
        path = storage_directory(user_data_dir() / "shop-sync")
        if downloads:
            path = path / "downloads"
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(path))
        elif sys.platform == "darwin":
            subprocess.run(
                ["/usr/bin/open", str(path)], check=True, timeout=10, capture_output=True
            )
        else:
            raise StorageError("请在桌面端打开存储文件夹")
        return {"opened": True}
    except (OSError, subprocess.SubprocessError, StorageError) as exc:
        raise HTTPException(422, "无法打开存储文件夹，请检查目录是否可用") from exc
