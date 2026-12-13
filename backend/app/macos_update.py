"""Prepare a Mac update while the UI is alive, then hand off to the signed helper."""

import json
import logging
import os
import plistlib
import select
import shutil
import subprocess
import sys
import tempfile
import weakref
from collections.abc import Callable
from pathlib import Path

from app.branding import RELEASE_METADATA
from app.desktop_release import ReleaseAsset, UpdateError, desktop_build, verified_installer

logger = logging.getLogger(__name__)


def _validate_bundle(bundle: Path, asset: ReleaseAsset) -> None:
    contents = bundle / "Contents"
    executable = contents / "MacOS/zheron"
    if bundle.is_symlink() or executable.is_symlink() or not os.access(executable, os.X_OK):
        raise UpdateError("安装包中没有可运行的 ZHERON。")
    with (contents / "Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    metadata = json.loads((contents / "Resources" / RELEASE_METADATA).read_text(encoding="utf-8"))
    if (info.get("CFBundleIdentifier") != "ai.staffdeck.desktop"
            or info.get("CFBundleExecutable") != "zheron"
            or metadata.get("version") != asset.tag or metadata.get("edition") != "macos"):
        raise UpdateError("安装包的应用标识或版本不匹配。")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", bundle],
                   check=True, timeout=120)


def _stage_bundle(image: Path, stage: Path, asset: ReleaseAsset) -> None:
    # Mount only a private, verified copy. Never detach a user's existing volume.
    with tempfile.TemporaryDirectory(prefix="zheron-dmg-") as tmp:
        copy = Path(tmp) / "update.dmg"
        shutil.copy2(image, copy)
        if not verified_installer(copy, asset):
            raise UpdateError("安装包校验失败，请重新下载。")
        mount = Path(tmp) / "volume"
        subprocess.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen",
                        "-mountpoint", mount, copy], check=True, timeout=120, stdin=subprocess.DEVNULL)
        try:
            source = mount / "ZHERON.app"
            if source.is_symlink() or not source.is_dir():
                raise UpdateError("安装包中缺少 ZHERON.app。")
            candidate = stage / "ZHERON.app"
            subprocess.run(["/usr/bin/ditto", source, candidate], check=True, timeout=180)
        finally:
            subprocess.run(["/usr/bin/hdiutil", "detach", mount], check=True, timeout=60)
    _validate_bundle(candidate, asset)


def _signed_hash(bundle: Path) -> bytes:
    result = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", bundle],
                            capture_output=True, check=True, timeout=15)
    return next(line for line in result.stderr.splitlines() if line.startswith(b"CDHash="))


class PreparedUpdate:
    def __init__(self, target: Path, stage: Path, asset: ReleaseAsset):
        self.target = target
        self.stage = stage
        self.asset = asset
        self.cleanup = weakref.finalize(self, shutil.rmtree, stage, ignore_errors=True)
        self.signature = _signed_hash(stage / "ZHERON.app")


def prepare_update(image: Path, asset: ReleaseAsset) -> PreparedUpdate:
    build = desktop_build()
    executable = Path(sys.executable).resolve()
    target = executable.parents[2]
    if (build.edition != "macos" or asset.name != build.asset_name or asset.version <= build.version_key
            or target.suffix != ".app" or executable != target / "Contents/MacOS/zheron"):
        raise UpdateError("请从已安装的 ZHERON 桌面应用执行更新。")
    try:
        stage = Path(tempfile.mkdtemp(prefix=".zheron-update-", dir=target.parent))
    except OSError as exc:
        raise UpdateError("无法写入应用目录，请将 ZHERON 安装到可写的应用程序目录后重试。") from exc
    try:
        _stage_bundle(image, stage, asset)
        return PreparedUpdate(target, stage, asset)
    except Exception as exc:
        shutil.rmtree(stage, ignore_errors=True)
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError("无法准备更新，请检查磁盘空间、安装包和应用目录权限后重试。") from exc


def prepare_restart(update: PreparedUpdate) -> Callable[[], None]:
    import AppKit
    from PyObjCTools import AppHelper

    target, stage = update.target, update.stage
    try:
        # The staged bundle may have been idle for hours. Recheck its seal
        # and compare the signed code directory against the verified image.
        bundle = stage / "ZHERON.app"
        _validate_bundle(bundle, update.asset)
        if _signed_hash(bundle) != update.signature:
            raise UpdateError("待更新的应用已变化，请重新准备更新。")
        helper = target / "Contents/Helpers/ZheronUpdater"
        process = subprocess.Popen(
            [helper, str(os.getpid()), target, stage], cwd="/", start_new_session=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        with process.stdin, process.stdout:
            if not select.select([process.stdout], [], [], 10)[0] or process.stdout.readline() != b"ready\n":
                raise UpdateError("更新程序未能启动，当前应用将保持打开。")
            process.stdin.write(b"Y")
            process.stdin.flush()
        update.cleanup.detach()  # The native helper now owns the stage.
        # Normal AppKit termination also stops the packaged collection worker.
        def request_exit():
            AppHelper.callAfter(lambda: AppKit.NSApplication.sharedApplication().terminate_(None))

        return request_exit
    except Exception as exc:
        logger.exception("Could not restart for desktop update")
        update.cleanup()
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError("无法准备更新，请检查磁盘空间、安装包和应用目录权限后重试。") from exc
