from __future__ import annotations

import ctypes
import json
import logging
import sys
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile

from app.shop_sync.models import shop_name_key


logger = logging.getLogger("staffdeck.shop_sync.quick_accountant")
APP_CENTER_URL = "https://qn.taobao.com/home.html/my-app-center/appcenter"
EXPORT_MODAL_ID = "mono-background-download-modal"


class QuickAccountantError(RuntimeError):
    pass


def export_orders(
    request: dict, waiting_for_password: Callable[[bool], None], password: str | None = None,
) -> dict:
    if sys.platform == "darwin":
        from app.shop_sync.quick_accountant_macos import export_orders as export_macos_orders

        return export_macos_orders(request, waiting_for_password, password)
    if sys.platform != "win32":
        raise QuickAccountantError("快计师采集需要 Windows 或 macOS 的千牛客户端")
    try:
        import uiautomation as ui
    except ImportError as exc:
        raise QuickAccountantError("采集机缺少快计师的 Windows UI 依赖，请安装店铺采集依赖") from exc

    with ui.UIAutomationInitializerInThread():
        return QuickAccountantWindow(ui, request, waiting_for_password).export(password)


class QuickAccountantWindow:
    def __init__(self, ui: Any, request: dict, waiting_for_password: Callable[[bool], None]):
        self.ui = ui
        self.request = request
        self.waiting_for_password = waiting_for_password
        self.shop = shop_name_key(request["shopName"])
        self.start = f'{request["startDate"]} 00:00:00'
        self.end = f'{request["endDate"]} 23:59:59'
        self.prefix = shop_name_key(f'主订单_付款{request["startDate"]}至{request["endDate"]}_{request["shopName"]}_')
        self.checkpoint = Path(request["reportCheckpoint"])
        self.destination = Path(request["destination"]) / "report.xlsx"
        self.window = self._wait(self._find_window, 8, "请在采集机的千牛客户端登录所选店铺，再补跑")

    @staticmethod
    def _wait(find, seconds: float, message: str = ""):
        until = time.monotonic() + seconds
        while True:
            result = find()
            if result:
                return result
            if time.monotonic() >= until:
                if message:
                    raise QuickAccountantError(message)
                return None
            time.sleep(0.35)

    @staticmethod
    def _find(root, kind="Control", Compare=None, **properties):
        def matches(control, depth):
            return not control.IsOffscreen and (Compare is None or Compare(control, depth))

        control = getattr(root, kind)(searchDepth=18, Compare=matches, **properties)
        return control if control.Exists(0, 0) else None

    @staticmethod
    def _value(control) -> str:
        value = control.GetValuePattern() if hasattr(control, "GetValuePattern") else None
        if value:
            return value.Value
        legacy = control.GetLegacyIAccessiblePattern()
        return legacy.Value if legacy else ""

    @staticmethod
    def _is_qianniu(pid: int) -> bool:
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            executable = ctypes.create_unicode_buffer(32768)
            length = ctypes.c_ulong(len(executable))
            ok = kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, executable, ctypes.byref(length))
            return bool(ok and Path(executable.value).name.casefold() == "aliworkbench.exe")
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))

    def _find_window(self):
        matches = []
        for window in self.ui.GetRootControl().GetChildren():
            name = shop_name_key(window.Name)
            account, separator, suffix = name.rpartition("-千牛工作台")
            if separator and not suffix and account.partition(":")[0] == self.shop and self._is_qianniu(window.ProcessId):
                matches.append(window)
        if len(matches) > 1:
            raise QuickAccountantError("所选店铺开了多个千牛窗口，请保留一个已登录窗口后补跑")
        return matches[0] if matches else None

    def _activate(self, window):
        handle = window.NativeWindowHandle
        if self.ui.IsIconic(handle):
            self.ui.ShowWindow(handle, self.ui.SW.Restore)
        if self.ui.GetForegroundWindow() == handle:
            return
        self.ui.SetForegroundWindow(handle)
        if self.ui.GetForegroundWindow() != handle:
            self._activate_from_foreground_thread(handle)
        if self.ui.GetForegroundWindow() != handle:
            # Give the interactive desktop an input event before retrying Windows activation.
            self.ui.SendKeys("{Alt}", waitTime=0)
            self.ui.SetForegroundWindow(handle)
        self._wait(lambda: self.ui.GetForegroundWindow() == handle, 3,
                   "无法激活千牛窗口，请确认 Windows 采集桌面已解锁后补跑")

    def _activate_from_foreground_thread(self, handle):
        user = ctypes.windll.user32
        foreground = ctypes.c_void_p(self.ui.GetForegroundWindow())
        thread = user.GetWindowThreadProcessId(foreground, None)
        current = ctypes.windll.kernel32.GetCurrentThreadId()
        if thread and thread != current and user.AttachThreadInput(current, thread, True):
            try:
                user.SetForegroundWindow(ctypes.c_void_p(handle))
            finally:
                user.AttachThreadInput(current, thread, False)

    def _document(self):
        return self._find(
            self.window, "DocumentControl", RegexName=r".*快计师.*",
            Compare=lambda item, _: self._value(item).startswith("https://webview/application.html#"),
        )

    def _app_center(self):
        return self._find(self.window, "DocumentControl", Name="千牛商家工作台",
                          Compare=lambda item, _: self._value(item) == APP_CENTER_URL)

    @staticmethod
    def _window_at(x, y):
        window_from_point = ctypes.windll.user32.WindowFromPoint
        window_from_point.argtypes = [wintypes.POINT]
        window_from_point.restype = wintypes.HWND
        return window_from_point(wintypes.POINT(x, y)) or 0

    def _point_in_window(self, x, y, handle):
        target = self._window_at(x, y)
        return target == handle or (target and self.ui.GetAncestor(target, 2) == handle)

    def _open_app_center(self):
        handle = self.window.NativeWindowHandle
        rect = self.ui.GetWindowRect(handle)
        dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(handle)) or 96

        def pixels(dip):
            return round(dip * dpi / 96)

        # Qt doesn't expose either control in UI Automation. Anchor to the
        # workbench's bottom-left sidebar and verify the owned popup before clicking it.
        if not rect or self.ui.GetForegroundWindow() != handle:
            raise QuickAccountantError("千牛工作台未就绪，无法打开我的应用")
        x, y = rect.left + pixels(52), rect.bottom - pixels(25)
        if not self._point_in_window(x, y, handle):
            raise QuickAccountantError("千牛工作台的我的应用入口被遮挡")
        self.ui.Click(x, y, waitTime=0)

        def app_menu_button():
            target = self._window_at(rect.left + pixels(220), rect.bottom - pixels(60))
            popup = self.ui.GetAncestor(target, 2) if target else 0
            if not popup or popup == handle or self.ui.GetAncestor(popup, 3) != handle:
                return None
            control = self.ui.ControlFromHandle(popup)
            bounds = self.ui.GetWindowRect(popup)
            if (not control or control.ClassName != self.window.ClassName or not bounds
                    or not pixels(305) <= bounds.width() <= pixels(335)
                    or not pixels(275) <= bounds.height() <= pixels(305)):
                return None
            point = ((bounds.left + bounds.right) // 2, bounds.bottom - pixels(42))
            return point if self._point_in_window(*point, popup) else None

        point = self._wait(app_menu_button, 3, "未找到千牛的我的应用菜单，请检查千牛客户端布局")
        if self.ui.GetForegroundWindow() != handle:
            raise QuickAccountantError("千牛工作台失去焦点，请补跑")
        self.ui.Click(*point, waitTime=0)
        return self._wait(self._app_center, 12, "千牛应用中心未加载，请确认所选店铺已登录后补跑")

    def _open_quick_accountant(self):
        document = self._document()
        if document:
            return document
        center = self._app_center() or self._open_app_center()
        search = self._wait(lambda: self._find(center, "EditControl", Name="搜索本地应用"), 12,
                            "千牛应用中心的搜索框未加载")
        self._activate(self.window)
        search.SetFocus()
        if not self._wait(lambda: search.HasKeyboardFocus, 2):
            self._click(search)
            self._wait(lambda: search.HasKeyboardFocus, 3, "无法聚焦千牛应用中心搜索框")
        if self.ui.GetForegroundWindow() != self.window.NativeWindowHandle:
            raise QuickAccountantError("千牛应用中心失去焦点，请补跑")
        self.ui.SendKeys("{Ctrl}a快计师", interval=0.025)
        self._wait(lambda: self._value(search) == "快计师", 3, "千牛应用中心未接受搜索词")
        app = self._wait(lambda: self._find(center, "TextControl", Name="快计师"), 10,
                         "店铺的应用中心未显示快计师，请检查应用是否已安装并授权")
        self._click(app)
        document = self._wait(self._document, 18, "千牛未打开快计师财务，请确认该店铺账号有应用权限后补跑")
        logger.info("从千牛应用中心打开快计师，任务 %s", self.request["runId"])
        return document

    def _check_shop(self, document):
        account = self._wait(
            lambda: self._find(document, "ButtonControl", AutomationId="user-info-dropdown"),
            8, "快计师店铺名称尚未加载，请确认当前页面已正常打开后补跑",
        )
        if shop_name_key(account.Name) != self.shop:
            raise QuickAccountantError("快计师当前店铺与任务所选店铺不一致，请切换到对应店铺后补跑")

    @staticmethod
    def _click(control):
        if not control or not control.IsEnabled:
            raise QuickAccountantError("快计师页面控件暂不可用，请检查客户端后补跑")
        control.Click(simulateMove=False, waitTime=0.15)

    def _button(self, root, name):
        return self._find(root, "ButtonControl", Name=name)

    def _fill_time(self, document, label, value):
        field = self._find(document, "EditControl", Name=label)
        if not field:
            raise QuickAccountantError(f"快计师未显示{label}输入框")
        self._activate(self.window)
        self._click(field)
        self.ui.SendKeys(f"{{Ctrl}}a{value}{{Tab}}", interval=0.025)

    def _filter_orders(self, document):
        self._check_shop(document)
        self._click(self._find(document, "HyperlinkControl", Name="交易管理"))
        document = self._wait(
            lambda: self._find(self.window, "DocumentControl", Name="订单管理 - 快计师",
                               Compare=lambda item, _: self._value(item).startswith("https://webview/application.html#")),
            12, "无法打开快计师订单管理",
        )
        self._check_shop(document)
        self._wait(lambda: self._find(document, "EditControl", Name="起始时间"), 12, "未加载快计师日期筛选")
        self._fill_time(document, "起始时间", self.start)
        self._fill_time(document, "结束时间", self.end)
        for label, expected in (("起始时间", self.start), ("结束时间", self.end)):
            field = self._find(document, "EditControl", Name=label)
            if not field or self._value(field) != expected:
                raise QuickAccountantError("快计师未保留所选日期，未提交导出")
        # Tab out of the end time opens the order-status selector. Close it before clicking 筛选.
        self.ui.SendKeys("{Esc}")
        self._click(self._button(document, "筛选"))
        expected_route = f"/tpay_time/{self.start}/{self.end}/TRADE"
        self._wait(lambda: expected_route in unquote(self._value(document)), 15,
                   "快计师未确认所选付款时间和主订单筛选，未提交导出")
        self._click(self._find(document, "ButtonControl", AutomationId="mono-background-download-btn"))
        return self._wait(
            lambda: self._find(document, AutomationId=EXPORT_MODAL_ID),
            10, "快计师未打开导出主订单窗口",
        )

    def _close_export_dialog(self, document, dialog):
        error = "无法关闭快计师上次的导出窗口，请检查客户端后补跑"
        title = self._find(dialog, "TextControl", Name="导出主订单",
                           AutomationId="trades-background-download-modal-label")
        if not title:
            raise QuickAccountantError(error)
        panel = title.GetParentControl().BoundingRectangle
        padding = title.BoundingRectangle.left - panel.left
        if padding <= 0:
            raise QuickAccountantError(error)
        # The X next to the title is visible but not exposed as a UIA button.
        offset = round(padding * 1.375)
        x, y = panel.right - offset, panel.top + offset
        self._activate(self.window)
        hit = self.ui.ControlFromPoint(x, y)
        if (not hit or hit.AutomationId != EXPORT_MODAL_ID
                or not self._point_in_window(x, y, self.window.NativeWindowHandle)):
            raise QuickAccountantError(error)
        self.ui.Click(x, y, waitTime=0)
        self._wait(lambda: not self._find(document, AutomationId=EXPORT_MODAL_ID), 4, error)

    def _reports(self, dialog):
        reports = {}
        if not dialog.Exists(0, 0) or dialog.IsOffscreen:
            return reports
        for link, _depth in self.ui.WalkControl(dialog, maxDepth=12):
            if link.ControlTypeName != "HyperlinkControl" or link.IsOffscreen:
                continue
            name = shop_name_key(link.Name)
            if name.startswith(self.prefix) and name.endswith(".xlsx"):
                reports[name] = link
        return reports

    def _read_checkpoint(self):
        try:
            value = json.loads(self.checkpoint.read_text(encoding="utf-8"))
            before = value["before"]
            if isinstance(before, list) and all(isinstance(name, str) for name in before):
                return set(before)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def _report_after(self, dialog, before):
        matches = {name: link for name, link in self._reports(dialog).items() if name not in before}
        if len(matches) > 1:
            raise QuickAccountantError("发现多份同日期的新快计师报表，无法确认本次导出的文件")
        return next(iter(matches.values()), None)

    def _password_prompt(self, document):
        field = self._find(document, "EditControl", Compare=lambda item, _: item.IsPassword)
        if field:
            panel = field.GetParentControl()
            for _ in range(7):
                if not panel or panel.ControlTypeName == "DocumentControl":
                    break
                title = self._find(panel, Name="数据导出二次验证")
                if title:
                    confirm = self._button(panel, "确定")
                    if confirm:
                        return field, confirm
                panel = panel.GetParentControl()
        return None

    def _verify_password(self, document, prompt, password):
        if password is None:
            self.waiting_for_password(True)
            try:
                self._wait(lambda: not self._password_prompt(document), 180,
                           "快计师导出密码验证超时，关闭旧弹窗后可补跑")
            finally:
                self.waiting_for_password(False)
            return

        self._activate(self.window)
        self._check_shop(document)
        field, confirm = prompt
        self._click(field)
        if not field.HasKeyboardFocus or self.ui.GetForegroundWindow() != self.window.NativeWindowHandle:
            raise QuickAccountantError("无法聚焦快计师导出密码输入框，请打开对应店铺后补跑")
        self.ui.SendKeys(f"{{Ctrl}}a{password}", interval=0)
        self._click(confirm)
        self._wait(lambda: not self._password_prompt(document), 8,
                   "快计师导出密码验证未通过，请检查天猫店铺设置后补跑")

    def _generate(self, document, dialog, password, *, persist_checkpoint=True):
        before = set(self._reports(dialog))
        if persist_checkpoint:
            temporary = self.checkpoint.with_suffix(".tmp")
            temporary.write_text(json.dumps({"before": sorted(before)}, ensure_ascii=False), encoding="utf-8")
            temporary.replace(self.checkpoint)
        for choice in ("合并至主订单", "不导出退款"):
            self._click(self._find(dialog, "RadioButtonControl", Name=choice))
        self._click(self._button(dialog, "开始导出"))

        def started():
            result = self._password_prompt(document) or self._report_after(dialog, before)
            if result:
                return result
            if self._button(document, "前往设置"):
                raise QuickAccountantError("快计师还未设置数据导出密码，请在快计师账号设置中完成后补跑")

        result = self._wait(started, 15, "快计师未出现数据导出验证或新报表，请检查客户端后补跑")
        if not isinstance(result, tuple):
            logger.info("快计师生成报表时未弹出二次验证，任务 %s", self.request["runId"])
            return result
        return self._finish_export(document, dialog, before, result, password)

    def _finish_export(self, document, dialog, before, prompt, password):
        self._verify_password(document, prompt, password)
        report = self._wait(lambda: self._report_after(dialog, before), 75,
                            "快计师未生成报表，请确认导出密码已验证后补跑")
        if password is not None:
            logger.info("快计师使用已保存密码通过二次验证并生成报表，任务 %s", self.request["runId"])
        return report

    def _save_dialog(self):
        handles = {self.ui.GetForegroundWindow()}
        handles.update(window.NativeWindowHandle for window in self.ui.GetRootControl().GetChildren())
        for handle in handles - {0}:
            if self.ui.GetWindowText(handle) not in {"另存为", "Save As"}:
                continue
            window = self.ui.ControlFromHandle(handle)
            if window and (window.ProcessId == self.window.ProcessId
                           or self.ui.GetAncestor(handle, 3) == self.window.NativeWindowHandle):
                return window
        return None

    def _save(self, link):
        self._activate(self.window)
        invoke = link.GetInvokePattern()
        if invoke:
            invoke.Invoke(waitTime=0)
        else:
            link.Click(ratioX=0.15, ratioY=0.17, simulateMove=False)
        dialog = self._wait(self._save_dialog, 35, "快计师未打开报表保存窗口")
        field = self._find(dialog, "EditControl", AutomationId="1001")
        if not field:
            field = self._find(dialog, "EditControl", RegexName=r"^(文件名|File name)")
        if not field:
            raise QuickAccountantError("无法把快计师报表保存到采集目录")
        self._activate(dialog)
        self._click(field)
        target = str(self.destination)
        keys = "".join({"{": "{{}", "}": "{}}"}.get(character, character) for character in target)
        # The Windows file dialog updates the actual filename only after keyboard input.
        self.ui.SendKeys("{Ctrl}a" + keys, interval=0.005)
        if self._value(field) != target:
            raise QuickAccountantError("另存为窗口未接受快计师报表采集路径")
        self._click(self._find(dialog, "ButtonControl", AutomationId="1"))

        def workbook_saved():
            if not self.destination.is_file() or self.destination.stat().st_size == 0:
                return False
            if self.destination.stat().st_size > 25 * 1024 * 1024:
                raise QuickAccountantError("快计师报表超过 25 MB，请缩小日期范围后重新采集")
            try:
                with ZipFile(self.destination) as archive:
                    return "xl/workbook.xml" in archive.namelist()
            except (BadZipFile, OSError):
                return False

        self._wait(workbook_saved, 45, "快计师 Excel 文件未完成下载")

    def export(self, password=None):
        handle = self.window.NativeWindowHandle
        previous = self.ui.GetForegroundWindow()
        was_minimized = self.ui.IsIconic(handle)
        try:
            return self._export(password)
        finally:
            if self.ui.GetForegroundWindow() == handle:
                if was_minimized:
                    self.ui.ShowWindow(handle, self.ui.SW.Minimize)
                elif previous and previous != handle:
                    self.ui.SetForegroundWindow(previous)

    def _export(self, password):
        self._activate(self.window)
        document = self._open_quick_accountant()
        self._check_shop(document)
        before = self._read_checkpoint()
        prompt = self._password_prompt(document)
        old_modal = self._find(document, AutomationId=EXPORT_MODAL_ID)
        link = self._report_after(old_modal, before) if old_modal and before is not None else None
        if not link and prompt:
            expected_route = f"/tpay_time/{self.start}/{self.end}/TRADE"
            if before is None or expected_route not in unquote(self._value(document)):
                raise QuickAccountantError("快计师已有其他导出验证窗口，请关闭后补跑")
            dialog = old_modal or document.Control(searchDepth=18, AutomationId=EXPORT_MODAL_ID)
            link = self._finish_export(document, dialog, before, prompt, password)
        if not link and old_modal:
            self._close_export_dialog(document, old_modal)
        if not link:
            dialog = self._filter_orders(document)
            document = self._wait(self._document, 10, "快计师订单管理页面已关闭，请打开后补跑")
            self._check_shop(document)
            link = self._wait(lambda: self._report_after(dialog, before), 12) if before is not None else None
            link = link or self._generate(document, dialog, password)
        self._save(link)
        self._check_shop(document)
        return {"status": "ok", "identity": self.request["identity"], "filename": self.destination.name}
