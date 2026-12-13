from types import SimpleNamespace
from unittest.mock import Mock
from threading import Thread

import pytest

from app import computer_use as cu
from app.shop_sync.macos_accessibility import MacAX
from app.shop_sync.macos_visual import Frame, Word
from app.shop_sync.quick_accountant import QuickAccountantError
from app.shop_sync.quick_accountant_visual import VisualQuickAccountant


def test_manual_handoff_and_stop():
    with cu.DesktopSession("org", "run", {"app"}) as session:
        assert not cu.lookup("other", "run")
        with pytest.raises(cu.Interrupted):
            with cu.DesktopSession("org", "other", {"app"}):
                pass
        session.control("manual")
        def resume():
            with session.condition:
                session.condition.wait_for(lambda: session.state == "manual", timeout=1)
                session.control("resume")
        t = Thread(target=resume)
        t.start()
        session.checkpoint("step")
        t.join()
        session.control("stop")
        with pytest.raises(cu.Interrupted):
            cu.guard()
    assert session.state == "stopped"
    assert cu.current() is None


def test_unstable_view_and_failed_verification_never_replay():
    with cu.DesktopSession("org", "run", {"app"}) as session:
        perform = Mock()
        assert not session.execute("test", iter(range(6)).__next__, str, perform, bool)
        perform.assert_not_called()
        assert not session.execute("test", lambda: 0, str, perform, bool)
        perform.assert_called_once()


@pytest.mark.parametrize("pid,window,ok", [(7, "shop", True), (9, "shop", False), (7, "other", False)])
def test_live_focus(pid, window, ok):
    driver = MacAX.__new__(MacAX)
    driver.application = SimpleNamespace(processIdentifier=lambda: 7)
    driver.target_window = "shop"
    driver.ax = SimpleNamespace(
        AXUIElementCreateSystemWide=lambda: "system", AXUIElementCreateApplication=lambda pid: "app",
        AXUIElementGetPid=lambda ref, _: (0, pid),
        AXUIElementCopyAttributeValue=lambda ref, key, _: (0, {
            "AXFocusedApplication": "focused", "AXFrontmost": not ok, "AXFocusedWindow": window,
        }.get(key)))
    if ok:
        driver.assert_frontmost()
    else:
        with pytest.raises(QuickAccountantError):
            driver.assert_frontmost()


@pytest.mark.parametrize("answer", ["订单列表", "导出"])
def test_vision_only_selects_known_navigation(answer):
    source = Frame([Word(label, .9, .1, .3, .1, .05) for label in ("订单列表", "private")], (0,0,600,400))
    dest = Frame([], source.bounds)
    visual = Mock()
    visual.capture.side_effect = [source, source, source, dest, dest]
    with cu.DesktopSession("org", "run", {"app"}) as session:
        session.observe(source, ("订单列表",))
        session.model = Mock(return_value=answer)
        nav = VisualQuickAccountant(Mock(), visual)
        if answer == "订单列表":
            nav.navigate_orders(lambda f: f is dest, session)
            visual.click.assert_called_once_with(answer)
        else:
            with pytest.raises(QuickAccountantError):
                nav.navigate_orders(lambda f: f is dest, session)
            visual.click.assert_not_called()
        assert "private" not in str(session.model.call_args)
    assert not session.preview


def test_native_activation_dispatches_to_main_loop_before_ax(monkeypatch):
    pytest.importorskip("Foundation")
    from app.shop_sync.macos_accessibility import AXNode
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import Foundation

    queued = Event()
    callback = []
    def enqueue(fn):
        callback.append(fn)
        queued.set()
    monkeypatch.setattr(Foundation, "NSOperationQueue", SimpleNamespace(
        mainQueue=lambda: SimpleNamespace(addOperationWithBlock_=enqueue)))
    driver = MacAX.__new__(MacAX)
    app = Mock()
    app.isHidden.return_value = False
    app.bundleURL.return_value.path.return_value = "/Applications/Aliworkbench.app"
    app.bundleIdentifier.return_value = next(iter(MacAX.BUNDLE_IDS))
    host = Mock()
    driver.kit = SimpleNamespace(NSApp=lambda: host)
    driver.ax = Mock()
    driver.ax.AXUIElementCopyAttributeValue.return_value = (0, False)
    def start():
        with cu.DesktopSession("tenant", "activation", MacAX.BUNDLE_IDS):
            driver.activate(app, AXNode(driver, "window"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(start)
        assert queued.wait(1)
        callback[0]()
        job.result()
    host.yieldActivationToApplication_.assert_called_once_with(app)
    app.activateWithOptions_.assert_called_once_with(0)
    driver.ax.AXUIElementPerformAction.assert_called_once_with("window", "AXRaise")
    with cu.DesktopSession("tenant", "wrong", {"other"}), pytest.raises(QuickAccountantError):
        driver.activate(app, AXNode(driver, "wrong"))


def test_multimodal_wire_format_is_layout_only(monkeypatch):
    pytest.importorskip("AppKit")
    from app import desktop_vision
    from app.llm import client
    from app.db.models import ModelConfig
    from app.llm.model_config_resolver import snapshot_model_config
    import base64
    import json

    model = ModelConfig(id="id", tenant_id="tenant", name="test", model="fixture", api_key_encrypted="stub")
    monkeypatch.setattr(desktop_vision, "resolve_model_config_for_runtime",
                        lambda *_: snapshot_model_config(model))
    monkeypatch.setattr(client, "decrypt_secret", lambda _: "test-only")
    mock = Mock()
    mock.return_value = SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content="订单查询"), finish_reason="stop")])
    monkeypatch.setattr(client.ChatCompletionsDriver, "complete", mock)
    db = Mock()
    db.exec.return_value.first.return_value = model.id
    with cu.DesktopSession("org", "vision", {"app"}) as session:
        session.observe(Frame([Word("订单查询", .95, .1, .1, .1, .1),
                               Word("private", .95, .3, .3, .1, .1)], (0, 0, 600, 500)), ("订单查询",))
        assert desktop_vision.navigator(db, "tenant")(session.preview, ("订单查询",)) == "订单查询"
    messages = mock.call_args.args[0]["messages"]
    assert "private" not in json.dumps(messages)
    image = next(part for m in messages if isinstance(m["content"], list)
                 for part in m["content"] if part["type"] == "image_url")
    assert base64.b64decode(image["image_url"]["url"].split(",")[1]).startswith(b"\x89PNG")


def test_gestures_are_window_scoped_and_release_on_abort(monkeypatch):
    monkeypatch.setattr("app.macos_desktop.time.sleep", lambda _: None)
    driver = MacAX.__new__(MacAX)
    driver.application = SimpleNamespace(bundleIdentifier=lambda: "fixture", processIdentifier=lambda: 37)
    driver.target_window = "shop"
    driver.assert_frontmost = Mock(side_effect=cu.guard)
    driver.quartz = q = Mock()
    q.kCGEventLeftMouseDown, q.kCGEventLeftMouseUp, q.kCGEventLeftMouseDragged = 1, 2, 3
    q.CGEventCreateMouseEvent.side_effect = lambda _, kind, *args: kind
    driver.rectangle = lambda c: (c.ref, 10, 20, 20)
    driver.hit = lambda p: p[0] - 10
    start = SimpleNamespace(driver=driver, get=lambda key: "shop", ref=10)
    end = SimpleNamespace(driver=driver, get=lambda key: "shop", ref=130)
    other = SimpleNamespace(driver=driver, get=lambda key: "other", ref=40)
    with cu.DesktopSession("org", "drag", {"fixture"}) as session:
        with pytest.raises(cu.Interrupted):
            driver.scroll(other, 1)
        q.CGEventPostToPid.assert_not_called()
        driver.scroll(start, 3)
        driver.double_click(start)
        assert q.CGEventPostToPid.call_count == 5
        def post(pid, kind):
            assert pid == 37
            if kind == 3:
                session.control("stop")
        q.CGEventPostToPid.side_effect = post
        with pytest.raises(cu.Interrupted):
            driver.drag(start, end)
        q.CGEventPostToPid.assert_called_with(37, 2)


def test_pause_timeout_never_performs_next_action():
    with cu.DesktopSession("org", "timeout", {"app"}, timeout=0) as session:
        session.control("pause")
        perform = Mock()
        with pytest.raises(cu.Interrupted):
            session.execute("test", Mock(), Mock(), perform, Mock())
        perform.assert_not_called()
