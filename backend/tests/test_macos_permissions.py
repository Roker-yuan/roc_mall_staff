import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("Requires macOS AppKit", allow_module_level=True)

from app import macos_permissions as permissions


def test_non_prompting_checks(monkeypatch):
    monkeypatch.setattr(permissions.ApplicationServices, "AXIsProcessTrusted", lambda: True)
    monkeypatch.setattr(permissions.Quartz, "CGPreflightScreenCaptureAccess", lambda: False)
    assert permissions.permission_status() == (True, False)
    monkeypatch.setattr(permissions.Quartz, "CGPreflightScreenCaptureAccess", None)
    assert permissions.permission_status() == (True, None)


def test_guide_lifecycle_and_actions(monkeypatch):
    permissions.kit.NSApplication.sharedApplication()
    restarts = []
    guide = permissions.PermissionGuide(restarts.append)
    status = (True, True)
    monkeypatch.setattr(permissions, "permission_status", lambda: status)
    guide.show(automatic=True)
    assert guide.panel is None

    status = (False, True)
    guide.show(automatic=True)
    timer = guide.timer
    try:
        assert guide.panel.isVisible()
        assert guide.rows[0][1].isEnabled()
        assert not guide.rows[1][1].isEnabled()
        panes = []
        monkeypatch.setattr(guide, "_settings", panes.append)
        guide.rows[0][1].performClick_(None)
        assert panes == [0]
        status = (True, False)
        timer.fire()
        assert guide.rows[0][0].stringValue() == "已授权"
        assert guide.rows[1][1].isEnabled()
        status = (True, True)
        guide.actions.checkAgain_(None)
        assert all(label.stringValue() == "已授权" for label, _ in guide.rows)
        guide.show()
        assert guide.timer == timer
        guide.actions.restartApp_(None)
        assert restarts == [None]
    finally:
        guide.actions.dismissGuide_(None)
        timer.fire()
    assert not timer.isValid()
    assert guide.timer is None


def test_drag_exports_bundle_file_url(tmp_path):
    permissions.kit.NSApplication.sharedApplication()
    bundle = tmp_path / "知鹭 ZHERON.app"
    bundle.mkdir()
    guide = permissions.PermissionGuide(None)
    guide._build(permissions.NSURL.fileURLWithPath_(str(bundle)))
    item = guide.icon.drag_item()
    writer = item.item()
    assert writer.isFileURL()
    assert writer.path() == str(bundle)
    assert item.draggingFrame() == guide.icon.bounds()
    mask = guide.icon.draggingSession_sourceOperationMaskForDraggingContext_(None, 0)
    assert not mask & permissions.kit.NSDragOperationMove
