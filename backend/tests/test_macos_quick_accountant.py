from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from app.shop_sync.macos_accessibility import AXNode, MacAX, shop_in_window
from app.shop_sync.quick_accountant import QuickAccountantError
from app.shop_sync.quick_accountant_macos import (
    MacQuickAccountantWindow,
    fingerprint,
    workbook_ready,
)


def node(driver, ref):
    return AXNode(driver, ref)


def fake_ax(nodes):
    def get(ref, key, _):
        return (0, nodes[ref][key]) if key in nodes[ref] else (-1, None)

    def put(ref, key, value):
        nodes[ref][key] = value
        return 0

    driver = SimpleNamespace(
        ax=SimpleNamespace(
            AXUIElementCopyAttributeValue=get,
            AXUIElementSetAttributeValue=put,
            AXUIElementPerformAction=Mock(return_value=0),
            AXUIElementCopyActionNames=lambda ref, _: (
                0,
                nodes[ref].get(
                    "actions",
                    ["AXPress"]
                    if nodes[ref].get("AXRole") in ("AXButton", "AXLink", "AXMenuItem")
                    else [],
                ),
            ),
        ),
        assert_frontmost=Mock(),
        key=Mock(),
        type_text=Mock(),
    )
    return driver


@pytest.mark.parametrize("pressable", [False, True])
def test_installed_app_image_and_text_resolve_to_one_card(pressable):
    nodes = {
        "window": {"AXRole": "AXWindow", "AXChildren": ["card"]},
        "card": {
            "AXRole": "AXGroup",
            "AXPosition": (100, 200),
            "AXChildren": ["icon", "title"],
            "actions": ["AXPress"] if pressable else [],
        },
        "icon": {"AXRole": "AXImage", "AXDescription": "快计师"},
        "title": {"AXRole": "AXStaticText", "AXValue": "快计师"},
    }
    driver = fake_ax(nodes)
    driver.click_navigation = Mock()
    window = node(driver, "window")
    card = window.navigation(("快计师",), allow_text=True)
    assert card.ref == "card"
    card.navigate(window)
    if pressable:
        driver.ax.AXUIElementPerformAction.assert_called_once_with("card", "AXPress")
        driver.click_navigation.assert_not_called()
    else:
        driver.click_navigation.assert_called_once_with(card, window)
        driver.ax.AXUIElementPerformAction.assert_not_called()


def test_app_navigation_ignores_hidden_disabled_and_noninteractive_heading():
    driver = fake_ax(
        {
            "window": {"AXRole": "AXWindow", "AXChildren": ["hidden", "disabled", "heading"]},
            "hidden": {"AXRole": "AXImage", "AXDescription": "快计师", "AXHidden": True},
            "disabled": {"AXRole": "AXButton", "AXTitle": "快计师", "AXEnabled": False},
            "heading": {"AXRole": "AXStaticText", "AXValue": "我的应用"},
        }
    )
    window = node(driver, "window")
    assert window.navigation(("快计师",), allow_text=True) is None
    assert window.navigation(("我的应用",)) is None


def test_ambiguous_app_cards_never_click_arbitrary_entry():
    driver = fake_ax(
        {
            "window": {"AXRole": "AXWindow", "AXChildren": ["a", "b"]},
            "a": {"AXRole": "AXImage", "AXDescription": "快计师"},
            "b": {"AXRole": "AXLink", "AXTitle": "快计师财务"},
        }
    )
    with pytest.raises(QuickAccountantError, match="多个相同应用入口"):
        node(driver, "window").navigation(("快计师", "快计师财务"), allow_text=True)
    driver.ax.AXUIElementPerformAction.assert_not_called()


def test_my_apps_popover_is_preferred_over_service_recommendations():
    driver = fake_ax(
        {
            "window": {"AXRole": "AXWindow", "AXChildren": ["recommendation", "popover"]},
            "recommendation": {"AXRole": "AXLink", "AXTitle": "快计师"},
            "popover": {"AXRole": "AXGroup", "AXChildren": ["heading", "installed"]},
            "heading": {"AXRole": "AXStaticText", "AXValue": "我的应用"},
            "installed": {"AXRole": "AXLink", "AXTitle": "快计师"},
        }
    )
    target = node(driver, "window").navigation(
        ("快计师",), allow_text=True, prefer_scopes=("我的应用",)
    )
    assert target.ref == "installed"


def test_navigation_does_not_click_an_unrelated_parent_action():
    driver = fake_ax(
        {
            "window": {"AXRole": "AXWindow", "AXChildren": ["board"]},
            "board": {
                "AXRole": "AXGroup",
                "AXChildren": ["title", "other"],
                "actions": ["AXPress"],
            },
            "title": {"AXRole": "AXStaticText", "AXValue": "快计师"},
            "other": {"AXRole": "AXLink", "AXTitle": "购买"},
        }
    )
    target = node(driver, "window").navigation(("快计师",), allow_text=True)
    assert target.ref == "title"
    driver.ax.AXUIElementPerformAction.assert_not_called()


def test_native_app_opens_only_through_application_center_and_my_apps(tmp_path):
    task = collector(tmp_path)
    nodes = {
        "window": {"AXRole": "AXWindow", "AXChildren": ["center", "service", "outside"]},
        "center": {"AXRole": "AXButton", "AXDescription": "应用中心"},
        "service": {"AXRole": "AXButton", "AXTitle": "服务"},
        "outside": {"AXRole": "AXButton", "AXTitle": "快计师"},
        "panel": {"AXRole": "AXGroup", "AXChildren": ["heading", "card"]},
        "heading": {"AXRole": "AXStaticText", "AXValue": "我的应用"},
        "card": {"AXRole": "AXGroup", "AXChildren": ["icon", "title"], "actions": ["AXPress"]},
        "icon": {"AXRole": "AXImage", "AXDescription": "快计师"},
        "title": {"AXRole": "AXStaticText", "AXValue": "快计师"},
        "page": {"AXRole": "AXWebArea", "AXTitle": "快计师财务"},
    }
    driver = fake_ax(nodes)
    actions = []

    def press(ref, _):
        actions.append(ref)
        nodes["window"]["AXChildren"] = [{"center": "panel", "card": "page"}[ref]]
        return 0

    driver.ax.AXUIElementPerformAction.side_effect = press
    task.window = node(driver, "window")
    assert task._open_quick_accountant().ref == "page"
    assert actions == ["center", "card"]
    driver.type_text.assert_not_called()


def test_app_panel_load_wait_does_not_navigate_back_to_visible_service(tmp_path, monkeypatch):
    task = collector(tmp_path)
    nodes = {
        "window": {"AXRole": "AXWindow", "AXChildren": ["apps", "service"]},
        "apps": {"AXRole": "AXButton", "AXDescription": "应用中心"},
        "service": {"AXRole": "AXButton", "AXTitle": "服务"},
        "panel": {"AXRole": "AXGroup", "AXTitle": "我的应用", "AXChildren": ["card"]},
        "card": {"AXRole": "AXButton", "AXTitle": "快计师"},
        "page": {"AXRole": "AXWebArea", "AXTitle": "快计师"},
    }
    driver = fake_ax(nodes)
    actions = []

    def press(ref, _):
        actions.append(ref)
        nodes["window"]["AXChildren"] = ["service"] if ref == "apps" else ["page"]
        return 0

    def wait(find, seconds, message=""):
        if actions == ["apps"]:
            assert not find(), "Visible service entry must not end the wait for installed apps"
            nodes["window"]["AXChildren"].append("panel")
        result = find()
        assert result
        return result

    driver.ax.AXUIElementPerformAction.side_effect = press
    task.window = node(driver, "window")
    monkeypatch.setattr(task, "_wait", wait)
    assert task._open_quick_accountant().ref == "page"
    assert actions == ["apps", "card"]


@pytest.mark.parametrize(
    "position,focused,target_pid,hover",
    [
        ((100, 200), True, 200, False),
        ((100, 200), True, 200, True),
        ((1300, 200), True, 200, False),
        ((100, 200), False, 200, False),
        ((100, 200), True, 201, False),
    ],
)
def test_navigation_pointer_requires_the_visible_qianniu_target(position, focused, target_pid, hover):
    nodes = {
        "window": {"AXPosition": (0, 0), "AXSize": (1200, 800)},
        "card": {"AXPosition": position, "AXSize": (100, 60)},
    }
    driver = MacAX.__new__(MacAX)
    driver.ax = fake_ax(nodes).ax
    driver.ax.AXValueGetValue = lambda raw, kind, _: (True, raw)
    driver.ax.AXUIElementCreateSystemWide = Mock(return_value="system")
    driver.ax.AXUIElementCopyElementAtPosition = Mock(return_value=(0, "hit"))
    driver.ax.AXUIElementGetPid = Mock(return_value=(0, target_pid))
    driver.assert_frontmost = Mock()
    if not focused:
        driver.assert_frontmost.side_effect = QuickAccountantError("千牛失去焦点")
    driver.application = SimpleNamespace(processIdentifier=lambda: 200)
    driver.quartz = SimpleNamespace(
        kCGEventMouseMoved=5,
        kCGEventLeftMouseDown=1,
        kCGEventLeftMouseUp=2,
        kCGMouseButtonLeft=0,
        kCGMouseEventClickState=1,
        kCGHIDEventTap=0,
        CGEventCreateMouseEvent=Mock(return_value="event"),
        CGWarpMouseCursorPosition=Mock(return_value=0),
        CGEventSetFlags=Mock(),
        CGEventSetIntegerValueField=Mock(),
        CGEventPost=Mock(),
    )
    if position == (100, 200) and focused and target_pid == 200:
        driver.click_navigation(node(driver, "card"), node(driver, "window"), hover=hover)
        assert [call.args[1] for call in driver.quartz.CGEventCreateMouseEvent.call_args_list] == (
            [5] if hover else [5, 1, 2]
        )
        assert driver.quartz.CGEventCreateMouseEvent.call_args_list[0].args[2] == (150, 230)
    else:
        with pytest.raises(QuickAccountantError):
            driver.click_navigation(node(driver, "card"), node(driver, "window"), hover=hover)
        driver.quartz.CGEventPost.assert_not_called()


@pytest.mark.parametrize(
    "title,expected",
    [
        ("测试店:客服-千牛工作台", True),
        ("测试店-千牛工作台", True),
        ("测试店", True),
        ("其他测试店:客服-千牛工作台", False),
        ("测试店2-千牛工作台", False),
        ("千牛登录", False),
    ],
)
def test_exact_shop_window_identity(title, expected):
    assert shop_in_window(title, "测试店") is expected


def test_ax_tree_cycles_and_dom_identifier():
    driver = fake_ax(
        {
            "root": {"AXChildren": ["field"], "AXSheets": ["field"]},
            "field": {"AXChildren": ["root"], "AXDOMIdentifier": "user-info-dropdown"},
        }
    )
    root = node(driver, "root")
    assert len(list(root.walk())) == 2
    assert root.find(identifier="user-info-dropdown").ref == "field"


def test_untitled_web_area_is_identified_by_its_owned_account_and_navigation(tmp_path):
    task = collector(tmp_path)
    driver = fake_ax({
        "window": {"AXRole": "AXWindow", "AXChildren": ["document"]},
        "document": {"AXRole": "AXWebArea", "AXChildren": ["account", "trades"]},
        "account": {"AXRole": "AXButton", "AXDOMIdentifier": "user-info-dropdown", "AXTitle": "测试店"},
        "trades": {"AXRole": "AXLink", "AXTitle": "交易管理"},
    })
    task.window = node(driver, "window")
    assert task._document().ref == "document"
    task._check_shop(task._document())


def test_optional_web_accessibility_is_enabled_without_system_permission_changes():
    driver = MacAX.__new__(MacAX)
    driver.ax = SimpleNamespace(AXUIElementSetAttributeValue=Mock(return_value=-25205))
    driver.app_node = Mock(return_value=SimpleNamespace(ref="qianniu"))
    driver.prepare_content("application")
    assert [call.args[1] for call in driver.ax.AXUIElementSetAttributeValue.call_args_list] == [
        "AXManualAccessibility", "AXEnhancedUserInterface",
    ]


def test_duplicate_controls_rejected_before_input():
    driver = fake_ax(
        {
            "r": {"AXChildren": ["a", "b"]},
            "a": {"AXRole": "AXButton", "AXTitle": "确定"},
            "b": {"AXRole": "AXButton", "AXTitle": "确定"},
        }
    )
    with pytest.raises(QuickAccountantError, match="多个同名"):
        node(driver, "r").find(label="确定", roles=("AXButton",))
    driver.ax.AXUIElementPerformAction.assert_not_called()


def test_no_secret_typing_when_qianniu_not_focused():
    driver = fake_ax({"field": {"AXEnabled": True}})
    driver.assert_frontmost.side_effect = QuickAccountantError("千牛失去焦点")
    with pytest.raises(QuickAccountantError, match="失去焦点"):
        node(driver, "field").text("Fixture123", secret=True)
    driver.type_text.assert_not_called()
    assert "AXValue" not in driver.ax.AXUIElementCopyAttributeValue("field", "unused", None)


def test_missing_accessibility_permission_is_actionable(monkeypatch):
    from app.shop_sync import macos_accessibility

    ax = SimpleNamespace(AXIsProcessTrusted=lambda: False)
    monkeypatch.setattr(macos_accessibility, "load_frameworks", lambda: (ax, None, None))
    with pytest.raises(QuickAccountantError, match="辅助功能.*ZHERON"):
        MacAX()


def test_native_dispatch_does_not_use_web_browser(monkeypatch):
    from app.shop_sync import quick_accountant, quick_accountant_macos

    export = Mock(return_value={"filename": "report.xlsx"})
    monkeypatch.setattr(quick_accountant, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(quick_accountant_macos, "export_orders", export)
    waiting = Mock()
    assert quick_accountant.export_orders({"runId": "a"}, waiting, "Fixture123") == {
        "filename": "report.xlsx"
    }
    export.assert_called_once_with({"runId": "a"}, waiting, "Fixture123")


def collector(tmp_path):
    task = MacQuickAccountantWindow.__new__(MacQuickAccountantWindow)
    task.request = {"runId": "fixture", "identity": "shop-identity"}
    task.shop = "测试店"
    task.start, task.end = "2026-12-05 00:00:00", "2026-12-05 23:59:59"
    task.destination = tmp_path / "staging" / "report.xlsx"
    task.destination.parent.mkdir()
    task.downloads = tmp_path / "Downloads"
    task.downloads.mkdir()
    task.prefix = "主订单_付款2026-12-05至2026-12-05_测试店_"
    task.waiting_for_password = Mock()
    return task


def test_wrong_shop_never_submits_export(tmp_path):
    task = collector(tmp_path)
    document = Mock()
    document.find.return_value = SimpleNamespace(name="其他店铺")
    with pytest.raises(QuickAccountantError, match="店铺.*不一致"):
        task._check_shop(document)


def test_changed_dates_must_be_confirmed_by_payment_route(tmp_path, monkeypatch):
    task = collector(tmp_path)
    document = Mock()
    document.get.return_value = "https://webview/application.html#trades?tpay_time/other-dates"
    task.driver = SimpleNamespace(key=Mock())
    monkeypatch.setattr(task, "_check_shop", Mock())
    monkeypatch.setattr(task, "_document", lambda: document)
    monkeypatch.setattr(task, "_button", Mock())
    monkeypatch.setattr(task, "_select", Mock())
    fields = {
        label: SimpleNamespace(value=value, text=Mock())
        for label, value in (("起始时间", task.start), ("结束时间", task.end))
    }
    document.find.side_effect = lambda **options: fields.get(options.get("label"))

    def wait(find, seconds, message=""):
        found = find()
        if not found and message:
            raise QuickAccountantError(message)
        return found

    monkeypatch.setattr(task, "_wait", wait)
    with pytest.raises(QuickAccountantError, match="未确认付款日期"):
        task._filter_orders(document)
    assert not any(
        call.kwargs.get("identifier") == "mono-background-download-btn"
        for call in document.find.call_args_list
    )


def test_manual_password_waiting_state_cleared_on_timeout(tmp_path, monkeypatch):
    task = collector(tmp_path)
    monkeypatch.setattr(task, "_check_shop", Mock())
    monkeypatch.setattr(task, "_wait", Mock(side_effect=QuickAccountantError("验证超时")))
    with pytest.raises(QuickAccountantError, match="验证超时"):
        task._verify_password(object(), (), None)
    assert [call.args for call in task.waiting_for_password.call_args_list] == [(True,), (False,)]


def test_restores_minimized_window_on_failure(tmp_path, monkeypatch):
    task = collector(tmp_path)
    previous = SimpleNamespace(processIdentifier=lambda: 100, activateWithOptions_=Mock())
    task.application = SimpleNamespace(processIdentifier=lambda: 200, isHidden=lambda: False)
    task.window = Mock()
    task.window.get.return_value = True
    task.driver = SimpleNamespace(workspace=SimpleNamespace(frontmostApplication=lambda: previous))
    monkeypatch.setattr(task, "_activate", Mock())
    monkeypatch.setattr(task, "_close_quick_tab", Mock())
    monkeypatch.setattr(
        task, "_open_quick_accountant", Mock(side_effect=QuickAccountantError("页面不可用"))
    )
    monkeypatch.setattr(task, "_frontmost", lambda: True)
    monkeypatch.setattr(task, "_visual_export", Mock(side_effect=task._open_quick_accountant.side_effect))
    with pytest.raises(QuickAccountantError, match="页面不可用"):
        task.export()
    task.window.set.assert_called_once_with("AXMinimized", True)
    previous.activateWithOptions_.assert_called_once_with(0)


def test_existing_download_not_archived_and_new_workbook_archived(tmp_path, monkeypatch):
    task = collector(tmp_path)
    link = SimpleNamespace(name=task.prefix + "001.xlsx", press=Mock())
    old = task.downloads / link.name
    with ZipFile(old, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook>old</workbook>")
    monkeypatch.setattr(task, "_activate", Mock())
    monkeypatch.setattr(task, "_save_dialog", lambda: None)

    def wait(find, *_):
        assert not find(), "An existing file must not satisfy this download"
        with ZipFile(old, "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook>new report</workbook>")
        assert not find(), "Wait for a stable complete file"
        assert find()

    monkeypatch.setattr(task, "_wait", wait)
    task._save(link)
    assert task.destination.read_bytes() == old.read_bytes()
    assert workbook_ready(task.destination)


def test_invalid_excel_not_accepted(tmp_path):
    path = tmp_path / "report.xlsx"
    path.write_text("<html>login required</html>")
    assert not workbook_ready(path)
    assert fingerprint(path) is not None


def test_multiple_matching_downloads_rejected(tmp_path, monkeypatch):
    task = collector(tmp_path)
    link = SimpleNamespace(name=task.prefix + "001.xlsx", press=Mock())
    monkeypatch.setattr(task, "_activate", Mock())
    monkeypatch.setattr(task, "_save_dialog", lambda: None)

    def wait(find, *_):
        (task.downloads / link.name).write_bytes(b"first")
        (task.downloads / (Path(link.name).stem + " (1).xlsx")).write_bytes(b"second")
        find()

    monkeypatch.setattr(task, "_wait", wait)
    with pytest.raises(QuickAccountantError, match="多份相同"):
        task._save(link)


def test_wrong_shop_native_windows_rejected(tmp_path, monkeypatch):
    task = collector(tmp_path)
    task.driver = SimpleNamespace(
        applications=lambda: ["qianniu"],
        windows=lambda app: [SimpleNamespace(name="其他店铺-千牛工作台", walk=lambda **kwargs: [])],
    )
    assert task._find_window() is None


def test_framework_symbols_on_actual_macos():
    import sys

    if sys.platform != "darwin":
        pytest.skip("Requires real macOS framework bridges")
    from app.shop_sync.macos_accessibility import load_frameworks

    ax, kit, quartz = load_frameworks()
    assert isinstance(bool(ax.AXIsProcessTrusted()), bool)
    assert kit.NSWorkspace.sharedWorkspace() is not None
    # Construct without posting events or requesting permissions on CI.
    event = quartz.CGEventCreateKeyboardEvent(None, 0, True)
    quartz.CGEventKeyboardSetUnicodeString(event, 2, "测试")
    point = ax.AXValueCreate(ax.kAXValueCGPointType, (100.0, 200.0))
    ok, value = ax.AXValueGetValue(point, ax.kAXValueCGPointType, None)
    assert ok and tuple(value) == (100.0, 200.0)
    event = quartz.CGEventCreateMouseEvent(
        None, quartz.kCGEventLeftMouseDown, tuple(value), quartz.kCGMouseButtonLeft
    )
    assert event is not None  # Construct only: never post mouse events on CI.


@pytest.mark.parametrize(
    "state,expected",
    [
        ("connected", True),
        ("required", True),
        ("unbound", False),
        ("open", False),
        ("requested", False),
    ],
)
def test_native_session_independent_from_browser_but_never_unbound(state, expected):
    from app.shop_sync.models import ReportKind, native_export_allowed

    shop = SimpleNamespace(identity="known", login_state=state, platform="tmall")
    assert native_export_allowed(shop, [ReportKind.QUICK_ACCOUNTANT_ORDERS]) is expected
    assert not native_export_allowed(shop, [ReportKind.QUICK_ACCOUNTANT_ORDERS, ReportKind.ORDERS])
    shop.identity = ""
    assert not native_export_allowed(shop, [ReportKind.QUICK_ACCOUNTANT_ORDERS])


@pytest.mark.parametrize("change", [None, "date", "prompt"])
def test_native_ax_export_flow_filters_verifies_downloads_and_restores(tmp_path, change):
    """Exercise the real collector against a synthetic native AX application tree."""
    nodes = {
        "app": {"AXRole": "AXApplication", "AXWindows": ["window"]},
        "window": {
            "AXRole": "AXWindow",
            "AXTitle": "测试店:客服-千牛工作台",
            "AXMinimized": True,
            "AXChildren": ["center"],
        },
        "center": {"AXRole": "AXButton", "AXDescription": "应用中心"},
        "apps": {"AXRole": "AXGroup", "AXTitle": "我的应用", "AXChildren": ["card"]},
        "card": {"AXRole": "AXButton", "AXTitle": "快计师"},
        "page": {
            "AXRole": "AXWebArea",
            "AXTitle": "订单管理 - 快计师",
            "AXChildren": [
                "shop",
                "trades",
                "start",
                "end",
                "order",
                "time",
                "filter",
                "export",
                "modal",
            ],
        },
        "shop": {
            "AXRole": "AXButton",
            "AXTitle": "测试店",
            "AXDOMIdentifier": "user-info-dropdown",
        },
        "trades": {"AXRole": "AXLink", "AXTitle": "交易管理"},
        "start": {"AXRole": "AXTextField", "AXPlaceholderValue": "起始时间", "AXValue": ""},
        "end": {"AXRole": "AXTextField", "AXPlaceholderValue": "结束时间", "AXValue": ""},
        "order": {"AXRole": "AXPopUpButton", "AXValue": "主订单"},
        "time": {"AXRole": "AXPopUpButton", "AXValue": "付款时间"},
        "filter": {"AXRole": "AXButton", "AXTitle": "筛选"},
        "export": {"AXRole": "AXButton", "AXDOMIdentifier": "mono-background-download-btn"},
        "modal": {
            "AXRole": "AXGroup",
            "AXDOMIdentifier": "mono-background-download-modal",
            "AXHidden": True,
            "AXChildren": ["merge", "refund", "generate"],
        },
        "merge": {"AXRole": "AXRadioButton", "AXTitle": "合并至主订单", "AXValue": 0},
        "refund": {"AXRole": "AXRadioButton", "AXTitle": "不导出退款", "AXValue": 0},
        "generate": {"AXRole": "AXButton", "AXTitle": "开始导出"},
        "password-panel": {
            "AXRole": "AXGroup",
            "AXChildren": ["password-title", "password", "confirm"],
        },
        "password-title": {"AXRole": "AXStaticText", "AXValue": "数据导出二次验证"},
        "password": {"AXRole": "AXTextField", "AXSubrole": "AXSecureTextField"},
        "confirm": {"AXRole": "AXButton", "AXTitle": "确定"},
        "report": {
            "AXRole": "AXLink",
            "AXTitle": "主订单_付款2026-12-05至2026-12-05_测试店_001.xlsx",
        },
    }
    driver = fake_ax(nodes)
    app = SimpleNamespace(processIdentifier=lambda: 200, isHidden=lambda: False)
    previous = SimpleNamespace(processIdentifier=lambda: 100, activateWithOptions_=Mock())
    driver.workspace = SimpleNamespace(frontmostApplication=lambda: previous)
    driver.applications = lambda: [app]
    driver.windows = lambda _: [node(driver, "window")]
    driver.app_node = lambda _: node(driver, "app")
    driver.activate = lambda app, window: window.set("AXMinimized", False)
    driver.launch = Mock()
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    actions = []

    def press(ref, action):
        actions.append(ref)
        if ref == "center":
            nodes["window"]["AXChildren"].append("apps")
        elif ref == "card":
            nodes["window"]["AXChildren"] = ["page"]
        elif ref == "filter":
            nodes["page"]["AXURL"] = (
                "https://webview/application.html#trades?/tpay_time/"
                + nodes["start"]["AXValue"]
                + "/"
                + nodes["end"]["AXValue"]
                + "/TRADE"
            )
        elif ref == "export":
            nodes["modal"]["AXHidden"] = False
        elif ref in ("merge", "refund"):
            nodes[ref]["AXValue"] = 1
        elif ref == "generate":
            assert nodes["merge"]["AXValue"] == nodes["refund"]["AXValue"] == 1
            nodes["page"]["AXChildren"].append("password-panel")
        elif ref == "confirm":
            assert nodes["password"]["AXValue"] == "Fixture123"
            nodes["page"]["AXChildren"].remove("password-panel")
            nodes["modal"]["AXChildren"].append("report")
        elif ref == "report":
            with ZipFile(downloads / nodes["report"]["AXTitle"], "w") as archive:
                archive.writestr("xl/workbook.xml", "<workbook />")
        return 0

    driver.ax.AXUIElementPerformAction.side_effect = press
    staging = tmp_path / "staging"
    staging.mkdir()
    request = {
        "runId": "native-flow",
        "identity": "bound-id",
        "shopName": "测试店",
        "startDate": "2026-12-05",
        "endDate": "2026-12-05",
        "destination": str(staging),
        "reportCheckpoint": str(tmp_path / "checkpoint.json"),
    }
    waiting = Mock()
    task = MacQuickAccountantWindow(request, waiting, driver=driver)
    task.downloads = downloads
    task._close_quick_tab = lambda: actions.append("cleanup")

    def archive(result):
        assert result["filename"] == "report.xlsx"
        assert workbook_ready(staging / "report.xlsx")
        actions.append("archive")

    request["archive_download"] = archive
    from app.computer_use import DesktopSession, Interrupted
    if change:
        with pytest.raises(Interrupted), DesktopSession("tenant", "changed", {"app"}) as session:
            checkpoint = session.checkpoint

            def mutate(label=None):
                checkpoint(label)
                if label == "导出并验证密码" and change == "date":
                    nodes["page"]["AXURL"] = nodes["page"]["AXURL"].replace("2026-12-05", "2026-12-03")
                if label == "核对千牛工作台" and "generate" in actions and change == "prompt":
                    nodes["password-panel"]["AXChildren"].remove("password")

            session.checkpoint = mutate
            task.export("Fixture123")
        assert actions.count("generate") == int(change == "prompt")
        assert "AXValue" not in nodes["password"]
        assert "confirm" not in actions and "archive" not in actions
        return
    with DesktopSession("tenant", "native-flow", {"app"}) as session:
        assert task.export("Fixture123") == {
            "status": "ok",
            "identity": "bound-id",
            "filename": "report.xlsx",
        }
    assert session.state == "finished"
    assert session.events[-3:] == ["校验并归档", "关闭快计师页签", "任务结束"]
    assert "Fixture123" not in str(session.snapshot())
    assert workbook_ready(staging / "report.xlsx")
    assert nodes["window"]["AXMinimized"] is True
    assert (
        actions.index("cleanup")
        < actions.index("center")
        < actions.index("card")
        < actions.index("filter")
        < actions.index("generate")
        < actions.index("confirm")
        < actions.index("report")
        < actions.index("archive")
    )
    assert actions[-1] == "cleanup"
    assert request["startDate"] + " 00:00:00" == nodes["start"]["AXValue"]
    assert request["endDate"] + " 23:59:59" == nodes["end"]["AXValue"]
    waiting.assert_not_called()
    driver.launch.assert_not_called()


@pytest.mark.parametrize("fail", [False, True])
def test_native_bridge_cleanup_and_sanitized_errors(monkeypatch, caplog, fail):
    import sys

    from app.shop_sync import quick_accountant_macos

    from unittest.mock import MagicMock

    pool = MagicMock()
    monkeypatch.setitem(sys.modules, "objc", SimpleNamespace(autorelease_pool=lambda: pool))
    instance = Mock()
    instance.export.return_value = {"filename": "report.xlsx"}
    if fail:
        instance.export.side_effect = RuntimeError("bridge error including Fixture123")
    monkeypatch.setattr(
        quick_accountant_macos, "MacQuickAccountantWindow", Mock(return_value=instance)
    )
    if fail:
        with pytest.raises(QuickAccountantError, match="页面操作未完成") as error:
            quick_accountant_macos.export_orders({"runId": "a"}, Mock(), "Fixture123")
        assert "Fixture123" not in str(error.value) and "Fixture123" not in caplog.text
    else:
        assert quick_accountant_macos.export_orders({"runId": "a"}, Mock()) == {
            "filename": "report.xlsx"
        }
    pool.__exit__.assert_called_once()


@pytest.mark.parametrize("case", ["same", "nested", "unrelated", "other_field", "key_failure"])
def test_directory_confirmation_scope_is_temporary(tmp_path, case):
    nodes = {
        "app": {"AXFocusedWindow": "save" if case == "same" else "sheet"},
        "save": {"AXIdentifier": "save-panel"},
        "sheet": {"AXIdentifier": "other" if case == "unrelated" else "GoToWindow",
                  "AXChildren": ["other" if case == "other_field" else "field"]},
        "field": {"AXRole": "AXTextField", "AXIdentifier": "PathTextField"},
        "other": {"AXRole": "AXTextField", "AXIdentifier": "PathTextField"},
    }
    driver = fake_ax(nodes)
    driver.target_window = "save"
    task = MacQuickAccountantWindow.__new__(MacQuickAccountantWindow)
    task.driver = driver
    task.destination = tmp_path / "report.xlsx"

    def check():
        if driver.target_window != nodes["app"]["AXFocusedWindow"]:
            raise QuickAccountantError("wrong window")

    def key(code, *, system_dialog):
        check()
        assert code == 36 and system_dialog
        assert nodes["field"]["AXValue"] == str(tmp_path)
        if case == "key_failure":
            raise QuickAccountantError("failed")

    driver.assert_frontmost.side_effect = check
    driver.key.side_effect = key
    args = node(driver, "app"), node(driver, "field")
    if case in ("same", "nested"):
        task._confirm_directory(*args)
        driver.key.assert_called_once()
    else:
        with pytest.raises(QuickAccountantError):
            task._confirm_directory(*args)
        if case != "key_failure":
            driver.key.assert_not_called()
            assert "AXValue" not in nodes["field"]
    assert driver.target_window == "save"
