"""Device-local report storage, preserving access to previous archive locations."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from functools import wraps
from pathlib import Path
from threading import RLock

_lock = RLock()


class StorageError(RuntimeError):
    pass


def storage_write(function):
    @wraps(function)
    def locked(*args, **kwargs):
        with _lock:
            return function(*args, **kwargs)

    return locked


def _read(root: Path):
    try:
        value = json.loads((root / "storage.json").read_text(encoding="utf-8"))
        if not isinstance(value, dict) or not isinstance(
            value.get("previous_directories", []), list
        ):
            raise TypeError
        return value
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError) as exc:
        raise StorageError("无法读取存储配置，请检查 StaffDeck 数据目录权限") from exc


def storage_directory(root: Path) -> Path:
    value = _read(root).get("directory")
    return Path(value) if value else root / "reports"


def configure_storage(root: Path, directory: str | None) -> Path:
    target = Path(directory).expanduser() if directory else root / "reports"
    if not target.is_absolute() or target == Path(target.anchor):
        raise StorageError("请选择完整的文件夹路径，不要选择磁盘根目录")
    try:
        target = target.resolve()
        target.mkdir(parents=True, exist_ok=True)
        # Test actual writes rather than relying on os.access (not reliable for ACLs).
        with tempfile.TemporaryFile(dir=target) as probe:
            probe.write(b"StaffDeck storage probe")
            probe.flush()
    except OSError as exc:
        raise StorageError("无法写入此文件夹，请检查目录权限、磁盘空间或外接磁盘连接") from exc
    with _lock:
        settings = _read(root)
        previous = settings.get("previous_directories", [])
        old = str(storage_directory(root))
        if old != str(target) and old not in previous:
            previous.append(old)
        settings = {"directory": str(target), "previous_directories": previous}
        root.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=root, prefix="storage-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(settings, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, root / "storage.json")
        except OSError as exc:
            raise StorageError("无法保存存储配置，请检查 StaffDeck 数据目录权限") from exc
        finally:
            Path(temporary).unlink(missing_ok=True)
    return target


def archive_file(root: Path, run_id: str, filename: str, *, existing=True) -> Path:
    settings = _read(root)
    current = Path(settings["directory"]) if settings.get("directory") else root / "reports"
    if existing:
        directories = [
            current,
            *map(Path, settings.get("previous_directories", [])),
            root / "reports",
        ]
        for directory in directories:
            path = directory / run_id / filename
            if path.is_file():
                return path
    return current / run_id / filename


def storage_directories(root: Path) -> list[Path]:
    return list(
        dict.fromkeys(
            [
                storage_directory(root),
                *map(Path, _read(root).get("previous_directories", [])),
                root / "reports",
            ]
        )
    )


def copy_archive(source: Path, destination: Path) -> None:
    """Copy across disks, publishing the final name only after the copy completes."""
    temporary = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(
            dir=destination.parent, prefix=".staffdeck-", suffix=".part"
        )
        with os.fdopen(fd, "wb") as target, source.open("rb") as original:
            shutil.copyfileobj(original, target)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, destination)
    except OSError as exc:
        raise StorageError(
            "无法保存报表，请检查默认存储位置的权限、磁盘空间或磁盘连接后补跑"
        ) from exc
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)


def save_download(root: Path, source: Path, filename: str) -> Path:
    if Path(filename).name != filename or filename in {"", ".", ".."}:
        raise StorageError("报表文件名无效")
    with _lock:
        directory = storage_directory(root) / "downloads"
        destination = directory / filename
        counter = 1
        while destination.exists() or destination.is_symlink():
            destination = directory / f"{Path(filename).stem} ({counter}){Path(filename).suffix}"
            counter += 1
        copy_archive(source, destination)
        return destination
