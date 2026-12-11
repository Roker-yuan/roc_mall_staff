import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.shop_sync.macos_visual import (
    Frame,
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


def test_line_tokenization_does_not_confuse_order_amount_or_password_with_actions():
    tokens = [
        text_key(value)
        for _, _, value in text_ranges("主订单 付款时间 主订单金额 请输入导出密码 确定")
    ]
    assert tokens.count("主订单") == 1
    assert "付款时间" in tokens and "确定" in tokens
    assert "导出" not in tokens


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
    task._open_quick_accountant = Mock(side_effect=QuickAccountantError("no controls"))
    task._visual_export = Mock(return_value={"status": "ok", "filename": "report.xlsx"})
    assert task.export("FixtureSaved123")["status"] == "ok"
    task._visual_export.assert_called_once_with("FixtureSaved123")
    task.window.set.assert_called_with("AXMinimized", True)
    previous.activateWithOptions_.assert_called_once()


class FixtureVisual:
    def __init__(self, owner, wrong_shop=False, wrong_date=False):
        self.owner, self.wrong_shop, self.wrong_date = owner, wrong_shop, wrong_date
        self.stage = "orders"
        self.values = {"start": "起始时间", "end": "结束时间"}
        self.actions = []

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
                word("确定", 0.6, 0.6),
            ]
        if self.stage == "report":
            words += [word(self.owner.prefix + "001.xlsx", 0.2, 0.7)]
        return Frame(words, (0, 0, 1200, 800))

    def check_shop(self, frame=None):
        if not (frame or self.capture()).contains_shop(self.owner.shop):
            raise QuickAccountantError("店铺不一致")

    def click(self, label, **kwargs):
        assert self.capture().find(label), label
        self.actions.append(label)
        self.stage = {"导出": "export", "开始导出": "password", "确定": "report"}.get(
            label, self.stage
        )

    def fill(self, field, value, frame, *, secret=False):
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
        raise QuickAccountantError(message)

    result._wait = wait
    result._save = Mock()
    return result


def test_complete_visual_fallback_filters_verifies_generates_and_downloads(tmp_path, monkeypatch):
    monkeypatch.setattr("app.shop_sync.quick_accountant_visual.time.sleep", lambda _: None)
    task = owner(tmp_path)
    visual = FixtureVisual(task)
    result = VisualQuickAccountant(task, visual).export("FixtureSaved123")
    assert result == {"status": "ok", "identity": "bound-shop", "filename": "report.xlsx"}
    assert (
        visual.actions.index("筛选")
        < visual.actions.index("开始导出")
        < visual.actions.index("saved_password_entered")
    )
    link = task._save.call_args.args[0]
    assert link.name == task.prefix + "001.xlsx"
    # Retry resumes the same generated report instead of submitting another export.
    VisualQuickAccountant(task, visual).export("FixtureSaved123")
    assert visual.actions.count("开始导出") == 1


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

    def download(word, frame):
        assert text_key(word.text) == text_key(task.prefix + "001.xlsx")
        # Ignore an existing file for another shop, including the same date range.
        (task.downloads / "主订单_付款2026-12-10至2026-12-10_其他店_001.xlsx").write_bytes(b"other")
        with ZipFile(task.downloads / (task.prefix + "001.xlsx"), "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook/>")

    visual.click_word = download
    result = VisualQuickAccountant(task, visual).export("FixtureSaved123")
    assert result["status"] == "ok"
    assert (
        task.destination.read_bytes() == (task.downloads / (task.prefix + "001.xlsx")).read_bytes()
    )
    assert task._download_candidates is original


def test_date_input_uses_ansi_key_events_and_rejects_other_input(monkeypatch):
    from app.shop_sync.macos_accessibility import MacAX

    monkeypatch.setattr("app.shop_sync.macos_accessibility.time.sleep", lambda _: None)
    driver = MacAX.__new__(MacAX)
    driver.key = Mock()
    driver.type_date("2026-12-10 00:00:00")
    assert driver.key.call_count == 19
    assert [call.kwargs["shift"] for call in driver.key.call_args_list].count(True) == 2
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
        VisualQuickAccountant(task, visual).export("FixtureSaved123")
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
