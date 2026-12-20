"""Lifecycle of the local video service. It has no desktop UI of its own."""
from __future__ import annotations

import atexit
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time

from app.paths import app_root, is_frozen, user_data_dir
from app.video_library import legacy_library, prepare_library


def bundle_dir() -> Path:
    if not is_frozen():
        return app_root().parent / "packaging" / "build" / "video-engine"
    root = Path(sys.executable).parent
    if sys.platform == "darwin":
        root = root.parent / "Resources"
    return root / "video-engine"


def _lock_library(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / ".video.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise
    return lock


class VideoEngine:
    def __init__(self, *, import_existing: bool = True):
        self._import_existing = import_existing
        self._mutex = threading.Lock()
        self._child: subprocess.Popen | None = None
        self._lease = None
        self._port = 0
        self._secret = ""
        self._owner = ""

    def stop(self, owner: str | None = None) -> int | None:
        with self._mutex:
            if owner and owner != self._owner:
                return None
            port = self._port
            self._close()
            return port or None

    def _close(self) -> None:
        child, self._child = self._child, None
        if child:
            if child.stdin:
                child.stdin.close()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if self._lease:
            self._lease.close()
            self._lease = None
        self._secret = ""
        self._port = 0
        self._owner = ""

    def _health(self, library: Path) -> str:
        conn = HTTPConnection("127.0.0.1", self._port, timeout=2)
        try:
            conn.request("GET", "/api/health", headers={"X-Video-Health": self._secret})
            response = conn.getresponse()
            if response.status != 200:
                return "offline"
            info = json.loads(response.read(65536))
            if Path(info["paths"]["dataDir"]) != library:
                return "offline"
            db = info["db"]
            if db["status"] != "ok" or db.get("migrationError") or not info["ffmpeg"]["exists"]:
                return "database_error"
            return "ready"
        except (OSError, HTTPException, KeyError, TypeError, ValueError):
            return "offline"
        finally:
            conn.close()

    def connect(self, owner: str, *, start: bool) -> tuple[dict, str]:
        with self._mutex:
            if self._child and self._child.poll() is None:
                if owner != self._owner:
                    return {"state": "busy"}, ""
                return {"state": "ready", "port": self._port}, self._secret
            self._close()
            if not start:
                return {"state": "offline"}, ""
            root = bundle_dir()
            suffix = ".exe" if os.name == "nt" else ""
            node, ffmpeg, ffprobe = (root / (name + suffix) for name in ("node", "ffmpeg", "ffprobe"))
            if not all(p.is_file() for p in [node, ffmpeg, ffprobe, root / "host.cjs", root / "server.js"]):
                return {"state": "unavailable"}, ""
            library = user_data_dir().absolute() / "video"
            try:
                self._lease = _lock_library(library.parent)
            except OSError:
                return {"state": "busy"}, ""
            ready = False
            try:
                prepare_library(library, legacy_library() if self._import_existing else None)
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    self._port = sock.getsockname()[1]
                self._owner, self._secret = owner, secrets.token_urlsafe(32)
                # Never pass cloud credentials, signing material or NODE_OPTIONS to the engine.
                env = {key: os.environ[key] for key in (
                    "SYSTEMROOT", "WINDIR", "PATH", "HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "LANG",
                ) if key in os.environ}
                env.update(
                    HOSTNAME="127.0.0.1", PORT=str(self._port), NODE_ENV="production", NEXT_TELEMETRY_DISABLED="1",
                    APP_DATA_DIR=str(library), APP_MIGRATIONS_DIR=str(root / "drizzle"),
                    FFMPEG_PATH=str(ffmpeg), FFPROBE_PATH=str(ffprobe),
                    ZHERON_OWNER=owner, ZHERON_SESSION=self._secret,
                )
                self._child = subprocess.Popen(
                    [str(node), "host.cjs"], cwd=root, env=env, stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                deadline = time.monotonic() + 25
                while time.monotonic() < deadline and self._child.poll() is None:
                    state = self._health(library)
                    if state == "ready":
                        ready = True
                        return {"state": state, "port": self._port}, self._secret
                    if state == "database_error":
                        return {"state": state}, ""
                    time.sleep(0.15)
                return {"state": "offline"}, ""
            finally:
                if not ready:
                    self._close()


engine = VideoEngine()
atexit.register(engine.stop)
