from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    # 开发态：backend/ 目录（app/paths.py 的上上级）
    return Path(__file__).resolve().parents[1]


def resource_dir() -> Path:
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS"))
    return app_root()


def user_data_dir() -> Path:
    # Existing installations keep their data location: DB rows and MCP clients
    # may contain absolute paths. A brand change must not create an empty account.
    override = os.environ.get("ULTRARAG_DATA_DIR", "").strip()
    if override:
        base = Path(override).expanduser()
    elif sys.platform == "darwin":
        base = compatible_data_directory(Path.home() / "Library" / "Application Support")
    elif sys.platform == "win32":
        base = compatible_data_directory(Path(os.environ.get("APPDATA", Path.home())))
    else:
        base = compatible_data_directory(Path.home() / ".local" / "share")
    base.mkdir(parents=True, exist_ok=True)
    return base


def compatible_data_directory(parent: Path, *, shop_sync: bool = False) -> Path:
    suffix = "ShopSync" if shop_sync else ""
    legacy = parent / f"StaffDeck{suffix}"
    # Prefer the existing store even when both names exist. This avoids splitting
    # shop identity, export-password keys and archive history during an upgrade.
    return legacy if legacy.is_dir() else parent / f"ZHERON{suffix}"
