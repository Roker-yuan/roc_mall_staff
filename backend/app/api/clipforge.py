"""Discover the current Windows user's independently installed ClipForge."""
import json
import os
import re
from http.client import HTTPConnection, HTTPException as ProtocolError
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.desktop_updates import _local_request
from app.security.permissions import require_tenant_admin


def _local_only(request: Request) -> None:
    if not _local_request(request):
        raise HTTPException(403, "视频创作仅支持本机访问")


router = APIRouter(
    prefix="/api/enterprise/clipforge", tags=["clipforge"],
    dependencies=[Depends(_local_only), Depends(require_tenant_admin)],
)


def _installed() -> Path | None:
    root = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not root:
        return None
    exe = Path(root) / "Programs" / "clipforge" / "ClipForge.exe"
    return exe if exe.is_file() else None


def _probe(root: Path) -> dict:
    # Only the launch record is required. Do not scan ports or return logs or local paths.
    with (root / "logs" / "server.log").open("rb") as stream:
        record = re.search(rb"\[main\] fork [^\r\n]*?pid=(\d+) port=(\d{1,5})\b", stream.read(32768))
    if not record or not 1024 <= (port := int(record[2])) <= 65535:
        return {}
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        if response.status != 200:
            return {}
        info = json.loads(response.read(65536))
        if not isinstance(info, dict) or not isinstance(info.get("paths"), dict):
            return {}
        if Path(info["paths"].get("dataDir", "")) != root / "data":
            return {}
        db = info.get("db")
        if not isinstance(db, dict) or db.get("status") != "ok" or db.get("migrationError"):
            return {"state": "database_error"}
        return {"state": "ready", "port": port}
    finally:
        connection.close()


@router.get("/status")
def clipforge_status() -> dict:
    root = os.environ.get("APPDATA")
    if root:
        try:
            result = _probe(Path(root) / "clipforge")
            if result:
                return result
        except (OSError, ProtocolError, TypeError, ValueError):
            pass
    return {"state": "offline", "can_launch": bool(_installed())}


@router.post("/launch")
def launch_clipforge() -> dict:
    status = clipforge_status()
    if status["state"] != "offline":
        return status
    exe = _installed()
    if not exe:
        raise HTTPException(404, "请先安装并打开 ClipForge 桌面版")
    try:
        os.startfile(str(exe))
    except OSError as exc:
        raise HTTPException(503, "请从 Windows 开始菜单打开 ClipForge") from exc
    return {"state": "starting"}
