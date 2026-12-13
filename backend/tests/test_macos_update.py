import json
import plistlib
import subprocess
import sys
import time
from pathlib import Path

import pytest
from packaging.version import Version

from app import macos_update as updater
from app.desktop_release import ReleaseAsset, UpdateError

ASSET = ReleaseAsset("v0.1.9-beta.21", Version("0.1.9b21"), "ZHERON-macos-arm64.dmg",
                     "", 1, "0" * 64, None, True)


def test_rejects_corrupted_disk_image_before_attach(tmp_path, monkeypatch):
    image = tmp_path / "test.dmg"
    image.write_bytes(b"x")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("must not mount"))
    with pytest.raises(UpdateError, match="校验失败"):
        updater._stage_bundle(image, tmp_path, ASSET)


def test_rejects_wrong_version_before_launch(tmp_path):
    contents = tmp_path / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    exe = contents / "MacOS/zheron"
    exe.touch(mode=0o755)
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": "ai.staffdeck.desktop", "CFBundleExecutable": "zheron",
    }))
    (contents / "Resources/zheron-release.json").write_text(json.dumps({
        "version": "v0.1.9-beta.18", "edition": "macos",
    }))
    with pytest.raises(UpdateError, match="版本不匹配"):
        updater._validate_bundle(tmp_path, ASSET)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS helper")
def test_native_helper_waits_for_exit_and_reopens_updated_app(tmp_path):
    target = tmp_path / "Test Zheron.app"
    helper = target / "Contents/Helpers/ZheronUpdater"
    helper.parent.mkdir(parents=True)
    source = Path(__file__).parents[2] / "packaging/macos_updater.m"
    subprocess.run(["clang", "-fobjc-arc", "-framework", "AppKit", source, "-o", helper], check=True)
    stage = tmp_path / ".zheron-update-test"
    contents = stage / "ZHERON.app/Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": "ai.staffdeck.testupdate", "CFBundleExecutable": "test",
        "CFBundlePackageType": "APPL", "LSBackgroundOnly": True,
    }))
    marker = tmp_path / "launched"
    subprocess.run(["clang", "-x", "c", "-", "-o", contents / "MacOS/test"],
                   input='#include <stdio.h>\nint main(){return fclose(fopen(' +
                   json.dumps(str(marker)) + ', "w"));}', text=True, check=True)
    parent = """
import os, subprocess, sys
p = subprocess.Popen([sys.argv[1], str(os.getpid()), *sys.argv[2:]], start_new_session=True,
                     cwd='/', stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None)
assert p.stdout.readline() == b'ready\\n', p.wait()
p.stdin.write(b'Y')
p.stdin.close()
print("ready", flush=True)
sys.stdin.readline()
"""
    with subprocess.Popen([sys.executable, "-c", parent, helper, target, stage],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as host:
        assert host.stdout.readline().strip() == "ready"
        time.sleep(0.25)
        assert helper.exists() and not marker.exists()
        host.communicate("\n", timeout=5)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline and (not marker.exists() or stage.exists()):
        time.sleep(0.1)
    assert (target / "Contents/MacOS/test").exists()
    assert marker.exists() and not stage.exists()
