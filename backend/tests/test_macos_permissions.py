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
    assert item.draggingFrame().size == (52, 52)
    mask = guide.icon.draggingSession_sourceOperationMaskForDraggingContext_(None, 0)
    assert not mask & permissions.kit.NSDragOperationMove


def test_help_only_expands_on_request_and_updates_on_grant():
    permissions.kit.NSApplication.sharedApplication()
    guide = permissions.PermissionGuide(None)
    guide._build(permissions.NSBundle.mainBundle().bundleURL())
    guide._refresh((True, False))
    assert guide.progress.stringValue() == "已开启 1 / 2"
    assert guide.rows[0][1].isHidden() and not guide.rows[1][1].isHidden()
    assert guide.icon.isHidden()
    guide.help.performClick_(None)
    guide._refresh((True, False))
    assert not guide.icon.isHidden()
    assert all(view.isHidden() for view in guide.normal)
    guide._refresh((True, True))
    assert guide.help.isHidden() and guide.restart_button.isHidden()
    assert guide.icon.isHidden() and guide.dismiss.title() == "完成"
    assert all(not view.isHidden() for view in guide.success)


def test_place_guide_beside_settings_or_disable_floating():
    frame = permissions.kit.NSMakeRect(0, 0, 1440, 900)
    for bounds in [(5, 728), (720, 1430)]:
        x, y, fits = permissions.guide_position(frame, bounds, 428, 506)
        assert fits and (x >= bounds[1] or x + 428 <= bounds[0])
        assert 0 <= y <= 900 - 506
    assert not permissions.guide_position(frame, (330, 1100), 428, 506)[2]


def test_system_example_links_to_pending_pane_without_changing_access(monkeypatch):
    permissions.kit.NSApplication.sharedApplication()
    guide = permissions.PermissionGuide(None)
    guide._build(permissions.NSBundle.mainBundle().bundleURL())
    panes = []
    monkeypatch.setattr(guide, "_settings", panes.append)
    for status, index in [((False, True), 0), ((True, False), 1)]:
        guide._refresh(status)
        assert guide.example_title.stringValue().endswith(permissions.PANES[index][0])
        guide.actions.showExample_(guide.toggle)
        assert guide.status == status
        assert panes[-1] == index
        guide.plus.performClick_(None)
        assert not guide.icon.isHidden()


def test_glass_fallback(monkeypatch):
    permissions.kit.NSApplication.sharedApplication()
    lookup = permissions.objc.lookUpClass

    def old_system(name):
        if name == "NSGlassEffectView":
            raise permissions.objc.nosuchclass_error(name)
        return lookup(name)

    monkeypatch.setattr(permissions.objc, "lookUpClass", old_system)
    guide = permissions.PermissionGuide(None)
    guide._build(permissions.NSBundle.mainBundle().bundleURL())
    assert isinstance(guide.surface, permissions.kit.NSVisualEffectView)


def test_drag_highlight_respects_motion_and_completion(monkeypatch):
    permissions.kit.NSApplication.sharedApplication()
    guide = permissions.PermissionGuide(None)
    guide._build(permissions.NSBundle.mainBundle().bundleURL())
    guide._refresh((True, False))
    reduced = False
    monkeypatch.setattr(permissions, "reduce_motion", lambda: reduced)
    guide.actions.toggleHelp_(None)
    pulse = guide.halo.animationForKey_("breathe")
    assert pulse.autoreverses() and pulse.duration() == 1.25
    reduced = True
    guide._pulse(True)
    assert guide.halo.animationForKey_("breathe") is None
    assert guide.halo.opacity() > 0 and not guide.icon.isHidden()
    reduced = False
    guide._pulse(True)
    assert guide.halo.animationForKey_("breathe") is not None
    guide._refresh((True, True))
    assert guide.halo.animationForKey_("breathe") is None
    assert guide.dismiss.tone == "primary"
