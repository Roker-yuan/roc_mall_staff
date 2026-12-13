import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.shop_sync.macos_visual import (
    Frame,
    add_password_input,
    close_glyph,
    payment_field_words,
    export_options,
    ledger_stamp,
    ledger_timestamps,
    order_controls,
    VisualWindow,
    Word,
    password_rectangle,
    text_key,
    text_ranges,
)
from app.shop_sync.quick_accountant import QuickAccountantError
from app.shop_sync.quick_accountant_visual import VisualQuickAccountant


def word(text, x=0.2, y=0.12, confidence=0.99):
    return Word(text, confidence, x, y, 0.10, 0.02)


def test_shop_must_match_main_header_not_sidebar_or_report_filename():
    assert Frame([word("测试店:客服")], (0, 0, 1200, 800)).contains_shop("测试店")
    assert not Frame([word("其他店"), word("测试店", x=0.01)], (0, 0, 1200, 800)).contains_shop(
        "测试店"
    )
    assert not Frame([word("测试店", y=0.6)], (0, 0, 1200, 800)).contains_shop("测试店")
    assert not Frame([word("测试店", confidence=0.4)], (0, 0, 1200, 800)).contains_shop("测试店")
    assert Frame([word("测试店", confidence=0.5)], (0, 0, 1200, 800)).contains_shop("测试店")


def test_date_receipts_are_scoped_to_their_field_and_normalize_slashes():
    start, end = word("起始时间", 0.5, 0.4), word("结束时间", 0.75, 0.4)
    frame = Frame(
        [word("2026/12/10 00:00:00", 0.5, 0.4), word("2026/12/11 23:59:59", 0.75, 0.4)],
        (0, 0, 1200, 800),
    )
    assert frame.value_at(start, "2026-12-10 00:00:00")
    assert not frame.value_at(start, "2026-12-11 23:59:59")
    assert frame.value_at(end, "2026-12-11 23:59:59")


def test_ambiguous_or_low_confidence_targets_never_guess():
    frame = Frame([word("开始导出"), word("开始导出", x=0.5)], (0, 0, 1200, 800))
    with pytest.raises(QuickAccountantError, match="多个"):
        frame.find("开始导出")
    assert Frame([word("开始导出", confidence=0.4)], (0, 0, 1200, 800)).find("开始导出") is None


def test_payment_values_are_read_in_separate_crops(monkeypatch):
    payment = word("付款时间", .207, .272)
    wrong = word("2020-12-11 00:00:00", .247, .275, .5)
    end = word("结束时间", .312, .275)
    bounds = (0, 0, 2560, 1328)
    start = word("2026-12-11 00:00:00", .248, .275)
    ocr = Mock(side_effect=[[start], [end]])
    monkeypatch.setattr("app.shop_sync.macos_visual.recognize", ocr)

    assert payment_field_words(None, Frame([wrong, end], bounds)) == []
    ocr.assert_not_called()
    assert payment_field_words(None, Frame([payment, wrong, end], bounds)) == [start, end]
    for call, field in zip(ocr.call_args_list, (start, end)):
        x, y, width, height = call.kwargs["region"]
        assert x < field.x < x + width and y < field.y < y + height


def test_order_controls_crop_must_match_the_payment_form(monkeypatch):
    frame = Frame([word("主订单 v ②", .128, .274, .3), word("付款时间", .208, .272)], (0, 0, 2560, 1328))

    def recognize(path, *, region):
        if region[2] == .14:
            return [word("筛选", .128, .36)]
        return [word("导出", .128, .39, .3), word("导出", .24, .39, .9)]

    monkeypatch.setattr("app.shop_sync.macos_visual.recognize", recognize)
    controls = order_controls(None, frame)
    assert {control.text for control in controls} == {"筛选", "导出"}
    assert all(control.reliable for control in controls)
    assert order_controls(None, Frame([word("主订单")], frame.bounds)) == []


def test_export_options_need_the_title_and_start_button_in_the_same_dialog(monkeypatch):
    title = word("导出主订单", .405, .118, .3)
    start = word("开始导出", .428, .294)
    option = word("不导出退款", .456, .215, .3)
    bounds = (0, 0, 2560, 1328)
    monkeypatch.setattr("app.shop_sync.macos_visual.recognize", Mock(return_value=[option]))

    assert export_options(None, Frame([title], bounds)) == []
    recovered = export_options(None, Frame([title, start], bounds))
    assert [entry.text for entry in recovered] == [title.text, option.text]
    assert all(entry.reliable for entry in recovered)


def test_visual_app_card_is_scoped_to_lower_left_my_apps_panel():
    card = word("快计师", .05, .91)
    frame = Frame(
        [word("我的应用", .04, .8), card, word("快计师", .8, .25)], (0, 0, 2560, 1328),
    )
    assert VisualQuickAccountant.installed_card(frame) == card


def test_cold_visual_route_switches_to_workbench_and_uses_installed_card(tmp_path):
    task = owner(tmp_path)
    workbench = Mock(value="0")
    center = Mock()
    task.window = Mock()
    task.window.find.side_effect = lambda *, label, roles: {"工作台": workbench, "应用中心": center}[label]
    task.driver = Mock()
    task._make_control_visible = Mock()
    bounds = (0, 0, 2560, 1328)
    popup = Frame([word("我的应用", .04, .80), word("快计师", .05, .91)], bounds)
    page = Frame([word("交易管理", .13, .25)], bounds)
    visual = Mock()
    visual.capture.return_value = page
    visual.capture_apps.side_effect = [Frame([], bounds), popup]

    VisualQuickAccountant(task, visual).ready()

    workbench.press.assert_called_once_with()
    task.driver.click_navigation.assert_called_once_with(center, task.window, hover=True)
    assert visual.click_word.call_args.args == (popup.words[1], popup)
    assert visual.click_word.call_args.kwargs["resolve"](popup) == popup.words[1]
    visual.check_shop.assert_called_once_with(page)


def test_close_glyph_uses_the_observed_cross_and_rejects_blank_tab():
    def pixel(x, y):
        return 0.95 if abs(abs(x - 18) - abs(y)) < .2 and abs(y) <= 3 else 0.25

    x, y = close_glyph(pixel, 180, 36)
    assert abs(x - 162) < 1 and abs(y - 18) < 1
    assert close_glyph(lambda x, y: 0.25, 180, 36) is None


def test_visual_click_reacquires_a_moved_target_before_dispatch(monkeypatch):
    monkeypatch.setattr("app.shop_sync.macos_visual.time.sleep", lambda _: None)
    original, moved = word("筛选", .2, .3), word("筛选", .4, .3)
    bounds = (0, 0, 1000, 800)
    window = VisualWindow.__new__(VisualWindow)
    window.window_info = Mock(return_value=(5, bounds))
    window.driver = Mock()
    window.capture = Mock(side_effect=[Frame([moved], bounds), Frame([moved], bounds)])

    window.click_word(original, Frame([original], bounds))

    window.driver.pointer.assert_called_once_with((450, 248))


def test_line_tokenization_does_not_confuse_order_amount_or_password_with_actions():
    tokens = [
        text_key(value)
        for _, _, value in text_ranges("主订单 付款时间 主订单金额 请输入导出密码 确定")
    ]
    assert tokens.count("主订单") == 1
    assert "付款时间" in tokens and "确定" in tokens
    assert "导出" not in tokens


def test_password_confirmation_reacquires_both_buttons_after_input(monkeypatch):
    words = [word("数据导出二次验证", .407, .179)]
    cancel = word("取消", .592, .349)
    confirm = word("确定", .615, .349)
    ocr = Mock(return_value=[cancel, confirm])
    monkeypatch.setattr("app.shop_sync.macos_visual.recognize", ocr)

    add_password_input(None, words, (0, 0, 2560, 938))

    assert words[1:] == [cancel, confirm]
    x, y, width, height = ocr.call_args.kwargs["region"]
    assert x < cancel.x < confirm.x < x + width and y < confirm.y < y + height


def test_secure_field_requires_complete_rectangle_next_to_caption():
    label = Word("请输入数据导出密码", 0.99, 0.1, 0.2, 0.15, 0.02)

    def pixel(x, y):
        return (
            (0.9, 0.9, 0.9)
            if ((x in (260, 450) and 195 <= y <= 230) or (y in (195, 230) and 260 <= x <= 450))
            else (1, 1, 1)
        )

    field = password_rectangle(label, 1000, 1000, pixel)
    assert field and field.text == "__secure_export_input__"
    assert field.x == 0.26
    assert password_rectangle(label, 1000, 1000, lambda x, y: (1, 1, 1)) is None


def test_secure_field_accepts_rounded_border_but_rejects_two_inputs():
    label = Word("请输入数据导出密码", 0.99, 0.1, 0.2, 0.15, 0.02)

    def pixel(x, y):
        edge = (x in (260, 450) and 201 <= y <= 224) or (y in (195, 230) and 266 <= x <= 444)
        return (0.9, 0.9, 0.9) if edge else (1, 1, 1)

    field = password_rectangle(label, 1000, 1000, pixel)
    assert field and field.x == 0.26 and field.y == 0.195


def test_missing_capture_permission_requires_one_time_os_grant(monkeypatch):
    monkeypatch.setitem(sys.modules, "Vision", SimpleNamespace())
    owner = SimpleNamespace(
        driver=SimpleNamespace(quartz=SimpleNamespace(CGPreflightScreenCaptureAccess=lambda: False))
    )
    with pytest.raises(QuickAccountantError, match="首次授权"):
        VisualWindow(owner)


def test_native_failure_automatically_runs_visual_export_and_restores_window(tmp_path):
    from app.shop_sync.quick_accountant_macos import MacQuickAccountantWindow

    task = MacQuickAccountantWindow.__new__(MacQuickAccountantWindow)
    task.request = {"runId": "routing"}
    previous = SimpleNamespace(processIdentifier=lambda: 10, activateWithOptions_=Mock())
    task.driver = SimpleNamespace(workspace=SimpleNamespace(frontmostApplication=lambda: previous))
    task.application = SimpleNamespace(processIdentifier=lambda: 20, isHidden=lambda: False)
    task.window = Mock()
    task.window.get.return_value = True
    task._activate = Mock()
    task._frontmost = lambda: True
    task._close_quick_tab = Mock()
    task._open_quick_accountant = Mock(side_effect=QuickAccountantError("no controls"))
    task._visual_export = Mock(return_value={"status": "ok", "filename": "report.xlsx"})
    assert task.export("FixtureSaved123")["status"] == "ok"
    task._visual_export.assert_called_once_with("FixtureSaved123")
    assert task._close_quick_tab.call_count == 2
    task.window.set.assert_called_with("AXMinimized", True)
    previous.activateWithOptions_.assert_called_once()


class FixtureVisual:
    def __init__(self, owner, wrong_shop=False, wrong_date=False):
        self.owner, self.wrong_shop, self.wrong_date = owner, wrong_shop, wrong_date
        self.stage = "orders"
        self.values = {"start": "起始时间", "end": "结束时间"}
        self.actions = []
        self.report_count = 0

    def capture(self):
        words = [
            word("其他店" if self.wrong_shop else "测试店"),
            word("交易管理", 0.4, 0.2),
            word("订单管理", 0.2, 0.25),
            word("主订单", 0.2, 0.35),
            word("付款时间", 0.4, 0.35),
            word(self.values["start"], 0.52, 0.35),
            word(self.values["end"], 0.75, 0.35),
            word("筛选", 0.2, 0.5),
            word("导出", 0.2, 0.55),
        ]
        if self.stage == "export":
            words += [
                word("开始导出", 0.4, 0.7),
                word("合并至主订单", 0.2, 0.65),
                word("不导出退款", 0.4, 0.65),
            ]
        if self.stage == "password":
            words += [
                word("数据导出二次验证", 0.4, 0.4),
                word("请输入导出密码", 0.4, 0.5),
                word("取消", 0.55, 0.6),
                word("确定", 0.6, 0.6),
            ]
        if self.stage in ("export", "report"):
            words += [
                word(self.owner.prefix + f"{number:03}.xlsx", 0.2, 0.7 + number * 0.03)
                for number in range(1, self.report_count + 1)
            ]
        return Frame(words, (0, 0, 1200, 800))

    def check_shop(self, frame=None):
        if not (frame or self.capture()).contains_shop(self.owner.shop):
            raise QuickAccountantError("店铺不一致")

    def click(self, label, *, resolve=None):
        frame = self.capture()
        assert (resolve(frame) if resolve else frame.find(label)), label
        self.actions.append(label)
        if label == "确定":
            self.report_count += 1
        self.stage = {"导出": "export", "开始导出": "password", "确定": "report"}.get(
            label, self.stage
        )

    def fill(self, field, value, frame, *, secret=False, resolve=None):
        if secret:
            assert self.stage == "password"
            self.actions.append("saved_password_entered")
        else:
            self.values["start" if field.x < 0.7 else "end"] = (
                "2026-01-01 00:00:00" if self.wrong_date else value
            )


def owner(tmp_path):
    result = SimpleNamespace(
        request={
            "runId": "visual-task",
            "identity": "bound-shop",
            "shopName": "测试店",
            "startDate": "2026-12-10",
            "endDate": "2026-12-10",
        },
        shop="测试店",
        start="2026-12-10 00:00:00",
        end="2026-12-10 23:59:59",
        prefix="主订单_付款2026-12-10至2026-12-10_测试店_",
        checkpoint=tmp_path / "checkpoint.json",
    )

    def wait(find, seconds, message=""):
        for _ in range(4):
            if found := find():
                return found
        if message:
            raise QuickAccountantError(message)
        return None

    result._wait = wait
    result._save = Mock()
    return result


def test_complete_visual_fallback_filters_verifies_generates_and_downloads(tmp_path, monkeypatch):
    monkeypatch.setattr("app.shop_sync.quick_accountant_visual.time.sleep", lambda _: None)
    task = owner(tmp_path)
    visual = FixtureVisual(task)
    from app.computer_use import DesktopSession
    with DesktopSession("tenant", "visual-flow", {"app"}) as session:
        result = VisualQuickAccountant(task, visual).export("FixtureSaved123", already_opened=True)
    assert "本机验证导出密码" in session.events
    assert "FixtureSaved123" not in str(session.snapshot())
    assert result == {"status": "ok", "identity": "bound-shop", "filename": "report.xlsx"}
    assert (
        visual.actions.index("筛选")
        < visual.actions.index("开始导出")
        < visual.actions.index("saved_password_entered")
    )
    link = task._save.call_args.args[0]
    assert link.name == task.prefix + "001.xlsx"
    task.checkpoint.write_text('{"before": []}')
    visual.stage = "orders"
    VisualQuickAccountant(task, visual).export("FixtureSaved123", already_opened=True)
    assert visual.actions.count("筛选") == visual.actions.count("开始导出") == 2
    assert task._save.call_args.args[0].name == task.prefix + "002.xlsx"


def test_slow_order_navigation_waits_for_the_payment_form(monkeypatch, tmp_path):
    monkeypatch.setattr("app.shop_sync.quick_accountant_visual.time.sleep", lambda _: None)
    task = owner(tmp_path)
    visual = FixtureVisual(task)
    original = visual.capture
    loading = 3

    def capture():
        nonlocal loading
        if "交易管理" not in visual.actions or loading:
            if "交易管理" in visual.actions:
                loading -= 1
            return Frame([word("测试店"), word("交易管理", .22, .12)], (0, 0, 1200, 800))
        return original()

    visual.capture = capture
    VisualQuickAccountant(task, visual).export("FixtureSaved123", already_opened=True)
    assert visual.actions.count("交易管理") == 1
    assert "订单管理" not in visual.actions
    task._save.assert_called_once()


def test_wrapped_report_filename_is_joined_without_using_update_time_column(tmp_path):
    task = owner(tmp_path)
    frame = Frame(
        [
            word("主订单_付款2026-12-10至2026-12-10_测", 0.4, 0.5),
            word("试店_001.xlsx", 0.4, 0.53),
            word("2026-12-11 09:00:00", 0.65, 0.5),
        ],
        (0, 0, 1200, 800),
    )
    entries = VisualQuickAccountant(task, Mock()).reports(frame)
    assert list(entries.values()) == [task.prefix + "001.xlsx"]


def test_ledger_crop_recovers_only_the_missing_timestamp_for_the_requested_period(monkeypatch):
    period = "主订单_付款2026-12-10至2026-12-10_"
    receipt = word("2026-12-13 00:46:37", .523, .364)
    completion = word("2026-12-13 00:46:41", .575, .367)
    frame = Frame(
        [
            word(period + "测试店_", .404, .364),
            word("提交时间", .525, .342),
            word("完成时间", .574, .342),
            receipt,
        ],
        (0, 0, 2560, 1328),
    )
    ocr = Mock(return_value=[receipt, completion])
    monkeypatch.setattr("app.shop_sync.macos_visual.recognize", ocr)

    assert ledger_timestamps(None, frame, "主订单_付款2026-12-11至2026-12-11_") == []
    ocr.assert_not_called()
    assert ledger_timestamps(None, frame, period) == [completion]


def test_ledger_reads_wrapped_timestamps_without_using_the_next_row():
    row = word("报表", .407, .516)
    submitted = word("提交时间", .523, .484)
    day = word("2026-12-13", .520, .516)
    clock = word("11:07:00", .523, .544)
    next_clock = word("11:04:00", .523, .623)
    completion_clock = word("11:07:04", .573, .540)

    assert ledger_stamp([day, clock, next_clock, completion_clock], row, submitted, 938) == (
        "2026-12-13 11:07:00"
    )
    assert ledger_stamp([day, next_clock, completion_clock], row, submitted, 938) is None


def test_pending_report_already_in_the_ledger_is_excluded_after_it_completes(tmp_path):
    task = VisualQuickAccountant(owner(tmp_path), Mock())
    words = [
        word("提交时间", .5, .4),
        word("完成时间", .65, .4),
        word("主订单_付款2026-12-10至2026-12-10_文件名被截断", .3, .5),
        word("2026-12-11 09:00:00", .5, .5),
    ]
    bounds = (0, 0, 1200, 800)
    pending = Frame(words, bounds)
    completed = Frame([*words, word("2026-12-11 09:01:00", .65, .5)], bounds)

    assert task.report_entries(pending) == {}
    assert set(task.report_entries(pending, include_pending=True)) == set(task.report_entries(completed))
    assert list(task.report_entries(completed)) == ["submission:20261211090000"]


def test_visual_link_uses_existing_download_verification_and_copies_new_workbook(
    tmp_path, monkeypatch
):
    from types import MethodType
    from zipfile import ZipFile

    from app.shop_sync.quick_accountant_macos import MacQuickAccountantWindow

    monkeypatch.setattr("app.shop_sync.quick_accountant_visual.time.sleep", lambda _: None)
    task = owner(tmp_path)
    task.downloads = tmp_path / "Downloads"
    task.downloads.mkdir()
    task.destination = tmp_path / "report.xlsx"
    task._activate = Mock()
    task._save_dialog = lambda: None
    task._save = MethodType(MacQuickAccountantWindow._save, task)
    def original(_):  # Restore this method even if downloading fails.
        return {}
    task._download_candidates = original
    visual = FixtureVisual(task)

    def download(word, frame, *, resolve):
        assert resolve(frame) == word
        assert text_key(word.text) == text_key(task.prefix + "001.xlsx")
        # Ignore an existing file for another shop, including the same date range.
        (task.downloads / "主订单_付款2026-12-10至2026-12-10_其他店_001.xlsx").write_bytes(b"other")
        with ZipFile(task.downloads / (task.prefix + "001.xlsx"), "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook/>")

    visual.click_word = download
    from app.computer_use import DesktopSession
    with DesktopSession("tenant", "visual-flow", {"app"}) as session:
        result = VisualQuickAccountant(task, visual).export("FixtureSaved123", already_opened=True)
    assert "本机验证导出密码" in session.events
    assert "FixtureSaved123" not in str(session.snapshot())
    assert result["status"] == "ok"
    assert (
        task.destination.read_bytes() == (task.downloads / (task.prefix + "001.xlsx")).read_bytes()
    )
    assert task._download_candidates is original


def test_date_input_pastes_one_date_and_restores_clipboard(monkeypatch):
    from app.shop_sync.macos_accessibility import MacAX

    monkeypatch.setattr("app.shop_sync.macos_accessibility.time.sleep", lambda _: None)
    driver = MacAX.__new__(MacAX)
    driver.key = Mock()
    driver.assert_frontmost = Mock()
    item = Mock()
    item.types.return_value = ["public.utf8-plain-text"]
    copy = Mock()
    pasteboard = Mock()
    pasteboard.pasteboardItems.return_value = [item]
    pasteboard.changeCount.side_effect = [1, 1, 3, 3]
    pasteboard.clearContents.return_value = 2
    driver.kit = SimpleNamespace(
        NSPasteboard=SimpleNamespace(generalPasteboard=lambda: pasteboard),
        NSPasteboardItem=SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: copy)),
        NSPasteboardTypeString="public.utf8-plain-text",
    )
    driver.type_date("2026-12-10 00:00:00")
    driver.key.assert_called_once_with(9, command=True)
    copy.setData_forType_.assert_called_once_with(item.dataForType_.return_value, "public.utf8-plain-text")
    pasteboard.setString_forType_.assert_called_once_with("2026-12-10 00:00:00", "public.utf8-plain-text")
    pasteboard.writeObjects_.assert_called_once_with([copy])
    driver.key.reset_mock()
    with pytest.raises(QuickAccountantError):
        driver.type_date("invalid")
    driver.key.assert_not_called()


@pytest.mark.parametrize("wrong_shop,wrong_date", [(True, False), (False, True)])
def test_unverified_shop_or_dates_never_export_or_enter_password(
    tmp_path, monkeypatch, wrong_shop, wrong_date
):
    monkeypatch.setattr("app.shop_sync.quick_accountant_visual.time.sleep", lambda _: None)
    task = owner(tmp_path)
    visual = FixtureVisual(task, wrong_shop, wrong_date)
    with pytest.raises(QuickAccountantError):
        VisualQuickAccountant(task, visual).export("FixtureSaved123", already_opened=True)
    assert "开始导出" not in visual.actions and "saved_password_entered" not in visual.actions
    task._save.assert_not_called()


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires Apple Vision")
def test_real_apple_vision_reads_a_generated_image(tmp_path):
    from AppKit import (
        NSBezierPath,
        NSBitmapImageFileTypePNG,
        NSBitmapImageRep,
        NSColor,
        NSFont,
        NSFontAttributeName,
        NSForegroundColorAttributeName,
        NSImage,
        NSString,
    )

    from app.shop_sync.macos_visual import recognize

    image = NSImage.alloc().initWithSize_((900, 200))
    image.lockFocus()
    NSColor.whiteColor().set()
    NSBezierPath.fillRect_(((0, 0), (900, 200)))
    NSString.stringWithString_("EXPORT 2026-12-10").drawAtPoint_withAttributes_(
        (60, 80),
        {
            NSFontAttributeName: NSFont.systemFontOfSize_(36),
            NSForegroundColorAttributeName: NSColor.blackColor(),
        },
    )
    NSString.stringWithString_("主订单 付款时间 起始时间 结束时间").drawAtPoint_withAttributes_(
        (60, 30),
        {
            NSFontAttributeName: NSFont.systemFontOfSize_(26),
            NSForegroundColorAttributeName: NSColor.blackColor(),
        },
    )
    image.unlockFocus()
    bitmap = NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation())
    target = tmp_path / "ocr.png"
    bitmap.representationUsingType_properties_(
        NSBitmapImageFileTypePNG, {}
    ).writeToFile_atomically_(str(target), True)
    words = recognize(target)
    text = text_key("".join(w.text for w in words))
    assert "export" in text and "2026-12-10" in text
    assert all(0 <= w.x <= 1 and 0 <= w.y <= 1 for w in words)
    frame = Frame(words, (0, 0, 900, 200))
    assert all(
        frame.find(label) is not None for label in ("主订单", "付款时间", "起始时间", "结束时间")
    ), [(w.text, w.confidence, w.is_line) for w in words]  # Synthetic fixture only.


@pytest.mark.parametrize("changed", [True, False])
def test_handoff_before_visual_submit_rechecks_payment_filter(tmp_path, monkeypatch, changed):
    from app.computer_use import DesktopSession, Interrupted
    from threading import Thread

    monkeypatch.setattr("app.shop_sync.quick_accountant_visual.time.sleep", lambda _: None)
    task = owner(tmp_path)
    visual = FixtureVisual(task)
    original = visual.click
    with DesktopSession("tenant", "handoff", {"app"}, timeout=2) as session:
        def handoff():
            with session.condition:
                assert session.condition.wait_for(lambda: session.state == "manual", timeout=1)
                if changed:
                    visual.values["end"] = "2026-12-11 23:59:59"
                session.control("resume")

        helper = Thread(target=handoff)
        def click(label, **kwargs):
            original(label, **kwargs)
            if label == "不导出退款":
                session.control("manual")
                helper.start()

        visual.click = click
        export = VisualQuickAccountant(task, visual).export
        if changed:
            with pytest.raises(Interrupted, match="付款日期"):
                export("FixtureSaved123", already_opened=True)
            assert "开始导出" not in visual.actions
            assert "saved_password_entered" not in visual.actions
        else:
            assert export("FixtureSaved123", already_opened=True)["status"] == "ok"
            assert visual.actions.count("开始导出") == 1
        helper.join()
