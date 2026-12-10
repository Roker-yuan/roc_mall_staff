"""Verified report migration. Only database-owned archives and matching downloads move."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

from sqlmodel import Session, select

from app.shop_sync.models import ShopReport
from app.shop_sync.storage import (
    StorageError,
    _lock,
    configure_storage,
    copy_archive,
    storage_directories,
)

_state_lock = Lock()
_jobs: dict[str, dict] = {}
logger = logging.getLogger(__name__)
ACTIVE = {"scanning", "copying", "verifying", "switching", "cleaning"}


def status(root: Path) -> dict | None:
    with _state_lock:
        if str(root) in _jobs:
            return dict(_jobs[str(root)])
    try:
        saved = json.loads((root / "storage-migration.json").read_text(encoding="utf-8"))
        if saved.get("status") in ACTIVE:
            saved.update(
                status="failed",
                message="上次迁移被中断，请重试。已校验的文件可复用，原目录索引仍保留。",
            )
        return saved
    except (OSError, ValueError, AttributeError):
        return None


def active(root: Path) -> bool:
    return bool((status(root) or {}).get("status") in ACTIVE)


def _update(root: Path, **values):
    with _state_lock:
        _jobs[str(root)].update(values)
        current = dict(_jobs[str(root)])
    temporary = root / "storage-migration.tmp"
    try:
        root.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(current, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, root / "storage-migration.json")
    except OSError:
        pass  # The in-memory status remains available if the metadata disk is full.


def _digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _owned_file(path: Path, directory: Path):
    if not path.resolve().is_relative_to(directory.resolve()) or path.is_symlink():
        raise StorageError("报表路径包含外部链接，未迁移。请先检查存储目录")
    return path.is_file()


def _plan(root: Path, target: Path, engine):
    directories = storage_directories(root)
    for directory in directories:
        if target != directory.resolve() and target.is_relative_to(directory.resolve()):
            raise StorageError("新位置不能是原存储目录的子文件夹，请选择其他位置")
    with Session(engine) as db:
        reports = db.exec(select(ShopReport)).all()
    entries = []
    hashes = {report.sha256 for report in reports}
    for report in sorted(reports, key=lambda row: (row.run_id, row.kind)):
        relative = Path(report.run_id) / f"{report.kind}-{report.sha256}{report.extension}"
        found = False
        for directory in directories:
            source = directory / relative
            if _owned_file(source, directory):
                actual = _digest(source)
                if actual != report.sha256:
                    raise StorageError("原报表校验失败，未切换存储位置。请检查报表完整性")
                found = True
                if source.resolve() != target / relative:
                    entries.append((source, relative, actual, directory))
        if not found:
            raise StorageError("部分已归档报表的原文件不存在，请连接原磁盘或修复文件后再迁移")
    # Recognize only the exact filename format produced by save_report_to_device.
    pattern = re.compile(
        r"(?:tmall|douyin|jd|pinduoduo)-[a-z_]+-\d{4}-\d{2}-\d{2}-\d{4}-\d{2}-\d{2}(?: \((?:\d+|迁移)\))*\.(?:csv|xls|xlsx|zip)$"
    )
    for directory in directories:
        downloads = directory / "downloads"
        if not downloads.exists():
            continue
        for source in sorted(downloads.iterdir()):
            if pattern.fullmatch(source.name) and _owned_file(source, directory):
                digest = _digest(source)
                if digest in hashes and source.resolve().parent != target / "downloads":
                    entries.append((source, Path("downloads") / source.name, digest, directory))
    return entries


def perform(root: Path, destination: str | None, engine):
    """Run synchronously in tests, or on the migration thread in the application."""
    target = Path(destination).expanduser() if destination else root / "reports"
    stage = None
    staged = []
    with _lock:  # Imports and manual report saves wait; reads and progress polling continue.
        try:
            if not target.is_absolute() or target == Path(target.anchor):
                raise StorageError("请选择完整的文件夹路径，不要选择磁盘根目录")
            target = target.resolve()
            entries = _plan(root, target, engine)
            target.mkdir(parents=True, exist_ok=True)
            required = {}
            for source, relative, digest, _ in entries:
                final = target / relative
                if not final.is_file() or final.is_symlink() or _digest(final) != digest:
                    required[(str(relative), digest)] = source.stat().st_size
            if shutil.disk_usage(target).free < sum(required.values()):
                raise StorageError("目标磁盘空间不足，未迁移或切换存储位置")
            _update(root, total=len(entries), completed=0, status="copying")
            job_id = status(root)["id"]
            stage = target / f".staffdeck-migration-{job_id}"
            if stage.is_symlink():
                raise StorageError("迁移临时目录包含外部链接，请选择其他位置")
            stage.mkdir(exist_ok=True)
            planned = {}
            outputs = {}
            transfers = []
            for index, (source, relative, digest, directory) in enumerate(entries):
                final = target / relative
                if not final.resolve().is_relative_to(target):
                    raise StorageError("目标目录包含外部链接，未迁移或切换位置")
                while final.exists() or final in planned:
                    if (planned.get(final) == digest) or (
                        final.is_file() and not final.is_symlink() and _digest(final) == digest
                    ):
                        break
                    if relative.parts[0] != "downloads":
                        raise StorageError(
                            "目标位置有同名但内容不同的报表，未覆盖文件，请选择其他位置"
                        )
                    final = final.with_name(f"{final.stem} (迁移){final.suffix}")
                if final not in planned and not final.exists():
                    temporary = stage / str(index)
                    if temporary.is_symlink():
                        raise StorageError("迁移临时文件包含外部链接，请选择其他位置")
                    if not temporary.is_file() or _digest(temporary) != digest:
                        copy_archive(source, temporary)
                    staged.append(temporary)
                    _update(root, status="verifying")
                    if _digest(temporary) != digest or _digest(source) != digest:
                        raise StorageError("迁移校验失败，原文件已保留，请重试")
                    transfers.append((temporary, final, digest))
                planned[final] = digest
                outputs[source] = final
                _update(root, completed=index + 1, status="copying")
            # Publish only verified files. Existing identical files are reused on retries.
            for temporary, final, digest in transfers:
                final.parent.mkdir(parents=True, exist_ok=True)
                if final.exists():
                    if final.is_symlink() or _digest(final) != digest:
                        raise StorageError("目标报表在迁移期间发生变化，原文件已保留，请重试")
                    temporary.unlink()
                else:
                    temporary.replace(final)
            _update(root, status="switching", completed=len(entries))
            configure_storage(root, str(target))
            _update(root, status="cleaning")
            remaining = 0
            for source, relative, digest, directory in entries:
                try:
                    # Resolve the same destination choice used when duplicate downloads were renamed.
                    final = outputs[source]
                    if not final.is_file() or final.is_symlink() or _digest(final) != digest:
                        remaining += 1
                        continue
                    if _owned_file(source, directory) and _digest(source) == digest:
                        source.unlink()
                        parent = source.parent
                        while parent != directory and parent.is_relative_to(directory):
                            try:
                                parent.rmdir()
                            except OSError:
                                break
                            parent = parent.parent
                    else:
                        remaining += 1
                except (OSError, StorageError):
                    remaining += 1
            message = f"迁移完成，共处理 {len(entries)} 份报表。"
            if remaining:
                message += f"{remaining} 份旧副本未能清理，原目录索引已保留。"
            _update(root, status="completed", message=message, remaining=remaining)
        except (OSError, StorageError) as exc:
            _update(
                root,
                status="failed",
                message=str(exc)
                if isinstance(exc, StorageError)
                else "迁移未完成，请检查目录权限和磁盘连接后重试。原报表仍保留。",
            )
        except Exception:
            logger.exception("Report storage migration failed")
            _update(
                root, status="failed", message="迁移未完成，原目录索引已保留，请重试或查看日志。"
            )
        finally:
            for file in staged:
                try:
                    file.unlink(missing_ok=True)
                except OSError:
                    pass
            if stage:
                try:
                    stage.rmdir()
                except OSError:
                    pass


def start(root: Path, destination: str | None, engine) -> dict:
    previous = status(root) or {}
    with _state_lock:
        if _jobs.get(str(root), {}).get("status") in ACTIVE:
            raise StorageError("已有报表迁移正在进行，请等待完成")
        retry_id = (
            previous.get("id", "")
            if previous.get("destination") == (destination or str(root / "reports"))
            else ""
        )
        job = {
            "id": retry_id if re.fullmatch(r"[0-9a-f]{32}", retry_id) else uuid4().hex,
            "status": "scanning",
            "total": 0,
            "completed": 0,
            "destination": destination or str(root / "reports"),
            "message": "正在检查已有报表…",
        }
        _jobs[str(root)] = job
        snapshot = dict(job)
    _update(root)
    Thread(
        target=perform,
        args=(root, destination, engine),
        daemon=True,
        name="report-storage-migration",
    ).start()
    return snapshot
