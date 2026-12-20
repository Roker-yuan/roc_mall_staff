"""One-time import into a profile-owned library. Never upgrade the source in place."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile


def legacy_library() -> Path | None:
    if sys.platform == "win32":
        roaming = os.getenv("APPDATA")
        return Path(roaming) / "clipforge" / "data" if roaming else None
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "clipforge" / "data"
    return Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "clipforge" / "data"


def _manifest(root: Path) -> dict[Path, tuple[int, int]]:
    result = {}
    for current, dirs, files in os.walk(root, onerror=_raise):
        folder = Path(current)
        for name in dirs + files:
            path = folder / name
            meta = path.lstat()
            if path.is_symlink() or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Unsupported link in video library")
            key = path.relative_to(root)
            if name in files and str(key) != "sqlite.db-shm":
                result[key] = (meta.st_size, meta.st_mtime_ns)
    return result


def _raise(error: OSError) -> None:
    raise error


def _paths(source: Path, target: Path):
    for old, new in ((str(source), str(target)), (source.as_posix(), target.as_posix()),
                     (source.as_uri(), target.as_uri())):
        yield old, new
        yield json.dumps(old, ensure_ascii=False)[1:-1], json.dumps(new, ensure_ascii=False)[1:-1]


def _snapshot(source: Path, target: Path, staging: Path) -> None:
    # Back up a private copy including the WAL. Even a read-only SQLite connection
    # may otherwise touch the original shared-memory file.
    raw = staging / "sqlite.db"
    snapshot = staging / ".snapshot"
    with closing(sqlite3.connect(raw)) as src, closing(sqlite3.connect(snapshot)) as db:
        src.backup(db)
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA trusted_schema=OFF")
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
        if ("projects",) not in tables:
            raise ValueError("Unrecognized video database")
        for (name,) in tables:
            table = '"' + name.replace('"', '""') + '"'
            for row in db.execute(f"PRAGMA table_info({table})").fetchall():
                if row[2].upper() != "TEXT":
                    continue
                column = '"' + row[1].replace('"', '""') + '"'
                for old, new in set(_paths(source, target)):
                    db.execute(f"UPDATE {table} SET {column}=replace({column},?,?) WHERE instr({column},?)>0",
                               (old, new, old))
        db.commit()
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Invalid video database")
    for suffix in ("-wal", "-shm"):
        Path(str(raw) + suffix).unlink(missing_ok=True)
    snapshot.replace(raw)


def prepare_library(target: Path, source: Path | None) -> None:
    if target.is_dir():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if source is None or not source.exists():
        target.mkdir()
        return
    source = source.absolute()
    if target.resolve().is_relative_to(source.resolve()):
        raise ValueError("Destination inside source")
    before = _manifest(source)
    # Media is copied once. The database also needs space for the WAL snapshot.
    required = sum(size for size, _ in before.values()) + sum(
        size for name, (size, _) in before.items() if name.name.startswith("sqlite.db")
    )
    if shutil.disk_usage(target.parent).free < required:
        raise OSError("Insufficient space for video import")
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".video-import-") as temp:
        staging = Path(temp) / "library"
        staging.mkdir()
        for name in before:
            dest = staging / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source / name, dest)
            if dest.stat().st_size != before[name][0]:
                raise OSError("Incomplete video import")
        if before != _manifest(source):
            raise OSError("Video library changed during import")
        if (staging / "sqlite.db").exists():
            _snapshot(source, target, staging)
        for file in (staging / "settings").glob("*.json"):
            data = file.read_text(encoding="utf-8")
            for old, new in set(_paths(source, target)):
                data = data.replace(old, new)
            json.loads(data)
            file.write_text(data, encoding="utf-8")
        staging.rename(target)
