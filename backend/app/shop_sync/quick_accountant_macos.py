"""Native Qianniu quick-accountant export on macOS, using process-scoped AX."""

from __future__ import annotations

import logging
import re
import shutil
import traceback
import time
from pathlib import Path
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile

from app.shop_sync.macos_accessibility import MacAX, shop_in_window
from app.shop_sync.models import shop_name_key
from app import computer_use
from app.shop_sync.quick_accountant import QuickAccountantError, QuickAccountantWindow
from app.shop_sync.reports import ReportError
from app.shop_sync.storage import StorageError

logger = logging.getLogger("staffdeck.shop_sync.quick_accountant_macos")
FIELDS = ("AXTextField", "AXTextArea", "AXComboBox")
BUTTONS = ("AXButton", "AXLink", "AXMenuItem")


def export_orders(request, waiting_for_password, password=None):
    try:
        from objc import autorelease_pool
    except ImportError as exc:
        raise QuickAccountantError("Mac 千牛采集组件缺失，请安装新版 ZHERON") from exc
    try:
        with autorelease_pool():
            return MacQuickAccountantWindow(request, waiting_for_password).export(password)
    except computer_use.Interrupted:
        raise
    except (QuickAccountantError, ReportError, StorageError):
        raise
    except Exception as exc:  # noqa: BLE001 - native bridge errors must not disclose input values
        frames = [
            f"{Path(frame.filename).name}:{frame.lineno}"
            for frame in traceback.extract_tb(exc.__traceback__)[-6:]
        ]
        logger.error(
            "Mac 千牛采集异常 type=%s task=%s frames=%s",
            type(exc).__name__,
            request.get("runId"),
            frames,
        )
        raise QuickAccountantError(
            "Mac 千牛页面操作未完成，请重新打开对应店铺的快计师后补跑"
        ) from None


def workbook_ready(path):
    if not path.is_file() or not path.stat().st_size:
        return False
    if path.stat().st_size > 25 * 1024 * 1024:
        raise QuickAccountantError("快计师报表超过 25 MB，请缩小日期范围后重新采集")
    try:
        with ZipFile(path) as archive:
            return "xl/workbook.xml" in archive.namelist() and archive.testzip() is None
    except (OSError, BadZipFile):
        return False


def fingerprint(path):
    try:
        info = path.stat()
        return info.st_size, info.st_mtime_ns, info.st_ino
    except OSError:
        return None


class MacQuickAccountantWindow(QuickAccountantWindow):
    def __init__(self, request, waiting_for_password, driver=None):
        self.request = request
        self.waiting_for_password = waiting_for_password
        self.shop = shop_name_key(request["shopName"])
        self.start = f"{request['startDate']} 00:00:00"
        self.end = f"{request['endDate']} 23:59:59"
        self.prefix = shop_name_key(
            f"主订单_付款{request['startDate']}至{request['endDate']}_{request['shopName']}_"
        )
        self.destination = Path(request["destination"]) / "report.xlsx"
        self.driver = driver or MacAX()
        self.downloads = Path.home() / "Downloads"
        self.application = None
        apps = self.driver.applications()
        if not apps:
            self.driver.launch()
        self.window = self._wait(
            self._find_window,
            20,
            "请在千牛客户端登录任务所选店铺，保留一个该店铺的工作台窗口后补跑",
        )

    @staticmethod
    def _wait(find, seconds, message=""):
        session = computer_use.current()
        if not session:
            return QuickAccountantWindow._wait(find, seconds, message)
        deadline = time.monotonic() + seconds - session.paused_seconds
        while True:
            session.checkpoint()
            if result := find():
                return result
            if time.monotonic() - session.paused_seconds >= deadline:
                if message:
                    raise QuickAccountantError(message)
                return None
            time.sleep(0.35)

    def _original_window(self):
        original = self.application
        try:
            window = self._find_window()
            if not window or window.ref != self.window.ref or self.application != original:
                raise computer_use.Interrupted("任务店铺窗口发生变化，已停止操作，请补跑")
            return window
        finally:
            self.application = original

    def _resume(self):
        self.driver.activate(self.application, self._original_window())
        if not QuickAccountantWindow._wait(self._frontmost, 3):
            raise computer_use.Interrupted("无法恢复任务窗口，请切回原店铺后补跑")

    def _find_window(self):
        matches = []
        for app in self.driver.applications():
            for window in self.driver.windows(app):
                named = shop_in_window(window.name, self.shop)
                # Some Mac versions keep a generic window title but expose the shop header.
                if not named:
                    named = any(
                        node.role == "AXStaticText" and shop_name_key(node.name) == self.shop
                        for node in window.walk(depth=12)
                    )
                if named:
                    matches.append((app, window))
        if len(matches) > 1:
            raise QuickAccountantError("所选店铺开了多个千牛窗口，请保留一个已登录窗口后补跑")
        if matches:
            self.application, window = matches[0]
            return window
        return None

    def _activate(self, window=None):
        computer_use.step("核对千牛工作台")
        for attempt in range(2):
            if attempt:
                computer_use.step("重新定位店铺窗口")
                self.window = self._original_window()
            self.driver.activate(self.application, window or self.window)
            if self._wait(self._frontmost, 3):
                return
        self.driver.assert_frontmost()

    def _frontmost(self):
        try:
            self.driver.assert_frontmost()
            return True
        except QuickAccountantError:
            return False

    @staticmethod
    def _click(control):
        if not control:
            raise QuickAccountantError("千牛未显示所需控件，请在客户端确认快计师页面已加载后补跑")
        if control.role == "AXRadioButton" and control.value in ("1", "True"):
            return
        control.press()
        if control.role == "AXRadioButton" and control.value not in ("1", "True"):
            raise QuickAccountantError("快计师未确认导出选项，未提交导出")

    @staticmethod
    def _find(root, kind="Control", **properties):
        roles = {
            "RadioButtonControl": ("AXRadioButton",),
            "ButtonControl": BUTTONS,
            "EditControl": FIELDS,
            "TextControl": ("AXStaticText",),
        }.get(kind, ())
        return root.find(
            label=properties.get("Name"), roles=roles, identifier=properties.get("AutomationId")
        )

    def _button(self, root, name):
        return root.find(label=name, roles=BUTTONS)

    def _document(self):
        matches = [
            node
            for node in self.window.walk()
            if node.role == "AXWebArea" and (
                "快计师" in node.name
                or (node.find(identifier="user-info-dropdown") is not None
                    and self._button(node, "交易管理") is not None)
            )
        ]
        if len(matches) > 1:
            raise QuickAccountantError("千牛打开了多个快计师页面，请保留一个后补跑")
        return matches[0] if matches else None

    def _open_quick_accountant(self):
        prepare = getattr(getattr(self, "driver", None), "prepare_content", None)
        if prepare:
            prepare(self.application)
        try:
            return self._navigate_quick_accountant()
        except QuickAccountantError:
            # Keep actionable diagnostics without storing the AX tree, accounts or page values.
            roles = {}
            try:
                for node in self.window.walk():
                    if any(label.startswith("快计师") for label in node.labels()):
                        roles[node.role] = roles.get(node.role, 0) + 1
            except Exception:  # noqa: BLE001 - diagnostics must preserve the original failure
                roles = {"unavailable": 1}
            logger.warning(
                "Mac 千牛应用入口未打开 task=%s candidate_roles=%s",
                self.request.get("runId"),
                roles,
            )
            raise

    def _navigate_quick_accountant(self):
        def installed_card():
            return self.window.navigation(
                ("快计师", "快计师财务"), allow_text=True,
                prefer_scopes=("我的应用",), require_scope=True,
            )

        card = installed_card()
        if not card:
            center = self.window.find(label="应用中心", roles=("AXButton",))
            if not center:
                raise QuickAccountantError("千牛未提供左下角应用中心")
            center.press()
            card = self._wait(installed_card, 3)
        if not card:
            raise QuickAccountantError("千牛未提供我的应用面板内的快计师控件")
        card.navigate(self.window)
        self._opened_from_my_apps = True

        return self._wait(self._document, 3, "千牛未提供可读取的快计师页面控件")

    def _check_shop(self, document):
        account = document.find(identifier="user-info-dropdown")
        if not account:
            raise QuickAccountantError(
                "无法识别快计师当前店铺，未提交导出。请确认该店铺快计师已加载"
            )
        if shop_name_key(account.name) != self.shop:
            raise QuickAccountantError("快计师当前店铺与任务所选店铺不一致，请切换后补跑")

    @staticmethod
    def _route(document):
        return unquote(str(document.get("AXURL", "")))

    def _select(self, document, label):
        selectors = [
            node
            for node in document.walk()
            if node.role in ("AXPopUpButton", "AXComboBox") and node.value == label
        ]
        if len(selectors) == 1:
            return  # Exact selected value already exposed by AX.
        alternatives = (
            {"主订单", "子订单"}
            if label == "主订单"
            else {"付款时间", "下单时间", "成交时间", "发货时间", "结束时间"}
        )
        options = [
            node
            for node in document.walk()
            if node.role in ("AXPopUpButton", "AXComboBox")
            and (
                node.value in alternatives
                or any(child.name == label for child in node.walk(depth=3))
            )
        ]
        if len(options) != 1:
            raise QuickAccountantError(f"无法确认快计师的「{label}」筛选，请在客户端选好后补跑")
        options[0].press()
        item = self._wait(
            lambda: self.window.find(label=label, roles=("AXMenuItem", "AXStaticText")),
            3,
            f"未找到「{label}」选项",
        )
        item.press()
        self._wait(lambda: options[0].value == label, 3, f"快计师未保留「{label}」筛选")

    def _filter_orders(self, document):
        self._check_shop(document)
        self._click(self._button(document, "交易管理"))
        document = self._wait(self._document, 12, "快计师订单管理未加载")
        self._wait(
            lambda: document.find(label="起始时间", roles=FIELDS), 12, "快计师日期筛选未加载"
        )
        self._select(document, "主订单")
        self._select(document, "付款时间")
        for label, value in (("起始时间", self.start), ("结束时间", self.end)):
            field = document.find(label=label, roles=FIELDS)
            if not field:
                raise QuickAccountantError(f"快计师未显示{label}输入框")
            field.text(value)
        for label, expected in (("起始时间", self.start), ("结束时间", self.end)):
            if document.find(label=label, roles=FIELDS).value != expected:
                raise QuickAccountantError("快计师未保留所选日期，未提交导出")
        self.driver.key(53)  # Escape closes a date picker/selector only in Qianniu.
        self._check_shop(document)
        self._click(self._button(document, "筛选"))
        self._wait(
            lambda: self._matches_payment_route(document),
            15,
            "快计师未确认付款日期和主订单筛选，未提交导出。请检查客户端页面后补跑",
        )
        self._click(document.find(identifier="mono-background-download-btn"))
        return self._wait(
            lambda: document.find(identifier="mono-background-download-modal"),
            10,
            "快计师未打开导出主订单窗口",
        )

    def _matches_payment_route(self, document):
        expected = f"/tpay_time/{self.start}/{self.end}/TRADE"
        return re.search(re.escape(expected) + r"(?=$|[/&])", self._route(document))

    def _reports(self, dialog):
        if not dialog:
            return {}
        result = {}
        for node in dialog.walk():
            name = shop_name_key(node.name)
            if node.role == "AXLink" and name.startswith(self.prefix) and name.endswith(".xlsx"):
                if name in result:
                    raise QuickAccountantError("发现重复的快计师报表链接，请关闭重复页面后补跑")
                result[name] = node
        return result

    def _password_prompt(self, document):
        for panel in document.walk():
            if panel.role not in ("AXDialog", "AXGroup", "AXSheet"):
                continue
            if not panel.find(label="数据导出二次验证", roles=("AXStaticText",)):
                continue
            fields = [
                node
                for node in panel.walk()
                if node.role == "AXTextField" and node.get("AXSubrole") == "AXSecureTextField"
            ]
            confirm = self._button(panel, "确定")
            if len(fields) == 1 and confirm:
                return fields[0], confirm
        return None

    def _verify_password(self, document, prompt, password):
        self._check_shop(document)
        if password is None:
            self.waiting_for_password(True)
            try:
                self._wait(
                    lambda: not self._password_prompt(document),
                    180,
                    "快计师导出验证超时，请完成验证后补跑",
                )
            finally:
                self.waiting_for_password(False)
            return
        self._activate()
        # Activation can include a manual handoff. Discard old field handles.
        document = self._document()
        if not document:
            raise computer_use.Interrupted("快计师页面已变化，未输入密码")
        self._check_shop(document)
        current = self._password_prompt(document)
        if not current or any(a.ref != b.ref for a, b in zip(prompt, current, strict=True)):
            raise computer_use.Interrupted("导出验证窗口已变化，未输入密码")
        field, confirm = current
        field.text(password, secret=True)
        confirm.press()
        self._wait(
            lambda: not self._password_prompt(document),
            8,
            "快计师导出密码验证未通过，请检查这家店铺的导出设置后补跑",
        )

    def _save_dialog(self):
        candidates = [
            node
            for node in self.driver.app_node(self.application).walk()
            if (node.role in ("AXSheet", "AXDialog") or (
                node.role == "AXWindow" and node.get("AXIdentifier") == "save-panel"
            ))
            and (
                node.find(label="存储", roles=("AXButton",))
                or node.find(label="保存", roles=("AXButton",))
                or node.find(label="Save", roles=("AXButton",))
            )
        ]
        if len(candidates) > 1:
            raise QuickAccountantError("千牛存在多个保存窗口，请关闭多余窗口后补跑")
        return candidates[0] if candidates else None

    def _save_to_destination(self, dialog, expected_prefix=None):
        # A standalone native save panel is its own focused window.
        if dialog.role == "AXWindow" and isinstance(self.driver, MacAX):
            original = self.driver.target_window
            self.driver.target_window = dialog.ref
            try:
                return self._save_panel(dialog, expected_prefix)
            finally:
                self.driver.target_window = original
        return self._save_panel(dialog, expected_prefix)

    def _confirm_directory(self, root, folder):
        # macOS can expose the Go To Folder sheet as a separate focused
        # window. Scope only this Return to its verified path field.
        original = self.driver.target_window
        focused = root.get("AXFocusedWindow")
        try:
            if focused is not None and focused != original:
                from app.shop_sync.macos_accessibility import AXNode

                sheet = AXNode(self.driver, focused)
                if sheet.get("AXIdentifier") == "GoToWindow":
                    field = sheet.find(identifier="PathTextField", roles=FIELDS)
                    if not field or field.ref != folder.ref:
                        raise QuickAccountantError("前往文件夹窗口与目录输入框不一致")
                    self.driver.target_window = focused
            self.driver.assert_frontmost()
            folder.set("AXFocused", True)
            folder.set("AXValue", str(self.destination.parent))
            if folder.value != str(self.destination.parent) or not folder.get("AXFocused", False):
                raise QuickAccountantError("千牛未保留自动保存路径或目录焦点")
            self.driver.key(36, system_dialog=True)
        finally:
            self.driver.target_window = original

    def _save_panel(self, dialog, expected_prefix):
        self.driver.assert_frontmost()

        def name_field():
            return (
                dialog.find(identifier="saveAsNameTextField")
                or dialog.find(label="存储为：", roles=FIELDS)
                or dialog.find(label="Save As:", roles=FIELDS)
            )

        filename = self._wait(name_field, 4, "千牛未提供原始报表文件名")
        if expected_prefix:
            if not shop_name_key(filename.value).startswith(shop_name_key(expected_prefix)):
                raise QuickAccountantError("千牛返回的下载文件与任务店铺或付款日期不一致")
        root = self.driver.app_node(self.application)
        if dialog.role == "AXWindow":
            self.driver.ax.AXUIElementPerformAction(dialog.ref, "AXRaise")
            self._wait(
                lambda: root.get("AXFocusedWindow") == dialog.ref, 3,
                "千牛保存面板未获得焦点",
            )
        filename.set("AXFocused", True)
        self.driver.key(5, command=True, shift=True, system_dialog=True)
        folder = self._wait(
            lambda: (
                root.find(identifier="goToDirectoryTextField")
                or root.find(identifier="goToDirectoryComboBox")
                or root.find(identifier="PathTextField")
                or root.find(label="前往文件夹：", roles=FIELDS)
                or root.find(label="Go to the folder:", roles=FIELDS)
            ),
            4,
            "千牛保存窗口未提供目录输入框，自动保存已暂停",
        )
        self._confirm_directory(root, folder)

        def destination_selected():
            where = dialog.find(identifier="where popup")
            return where and where.value == self.destination.parent.name

        self._wait(destination_selected, 5, "千牛保存面板未确认采集目录，已停止保存")
        filename = self._wait(
            name_field,
            4,
            "千牛保存窗口未提供文件名输入框",
        )
        filename.set("AXValue", self.destination.stem)
        if filename.value not in (self.destination.stem, self.destination.name):
            raise QuickAccountantError("千牛保存面板未确认采集文件名")
        save = dialog.find(label="存储", roles=("AXButton",)) or dialog.find(
            label="保存", roles=("AXButton",)
        )
        save = save or dialog.find(label="Save", roles=("AXButton",))
        self._click(save)

    def _download_candidates(self, link):
        # Match only the clicked report filename (allow browser duplicate suffix).
        name = Path(link.name).name
        if name != link.name or not name.lower().endswith(".xlsx"):
            raise QuickAccountantError("快计师报表文件名无效")
        pattern = re.compile(re.escape(name[:-5]) + r"(?: \(\d+\))?\.xlsx$", re.IGNORECASE)
        return {
            path: fingerprint(path)
            for path in self.downloads.glob("*.xlsx")
            if pattern.fullmatch(path.name) and not path.is_symlink()
        }

    def _save(self, link):
        self._activate()
        before = self._download_candidates(link)
        prefix = getattr(link, "expected_prefix", None)
        if not prefix or self._save_dialog() is None:
            link.press()
        handled = False
        stable = {}

        def saved():
            nonlocal handled
            if workbook_ready(self.destination):
                return True
            dialog = self._save_dialog()
            if dialog and not handled:
                if prefix:
                    self._save_to_destination(dialog, prefix)
                else:
                    self._save_to_destination(dialog)
                handled = True
                return False
            candidates = {
                path: mark
                for path, mark in self._download_candidates(link).items()
                if mark is not None and before.get(path) != mark
            }
            if len(candidates) > 1:
                raise QuickAccountantError("下载目录出现多份相同快计师报表，无法确认本次文件")
            for path, mark in candidates.items():
                if stable.get(path) == mark and workbook_ready(path):
                    shutil.copyfile(path, self.destination)
                    return workbook_ready(self.destination)
            stable.update(candidates)
            return False

        self._wait(saved, 60, "快计师报表未完成下载，请检查千牛保存窗口和下载目录权限后补跑")

    def _visual_export(self, password):
        from app.shop_sync.quick_accountant_visual import VisualQuickAccountant
        return VisualQuickAccountant(self).export(
            password, already_opened=self._opened_from_my_apps,
        )

    def _make_control_visible(self, control):
        self.driver.assert_frontmost()

        def visible():
            x, y, width, height = self.driver.rectangle(control)
            return self.driver.hit((x + width / 2, y + height / 2)) is not None

        if visible():
            return
        original = self.driver.rectangle(self.window)
        x, y, width, height = original
        q = self.driver.quartz
        error, screens, _ = q.CGGetDisplaysWithPoint((x + width / 2, y + height / 2), 8, None, None)
        if error or not screens:
            return
        screen = q.CGDisplayBounds(screens[0])
        top = screen.origin.y + self.driver.kit.NSStatusBar.systemStatusBar().thickness()
        try:
            if height <= screen.size.height - (top - screen.origin.y) and y - top >= 32:
                self.driver.move_window(self.window, (x, top))
                if self._wait(visible, 1):
                    return
            # A foreground overlay may cover the entire left side of the display.
            # Use the right-hand area while retaining a wide order form.
            right = screen.origin.x + screen.size.width
            pane_width = min(width, round(screen.size.width * 0.66))
            if pane_width < 900:
                raise QuickAccountantError("千牛目标被其他窗口遮挡")
            self.driver.resize_window(self.window, (pane_width, height))
            self.driver.move_window(self.window, (right - pane_width, top))
            self._wait(visible, 3, "千牛目标被其他窗口遮挡")
        finally:
            moved = self.driver.rectangle(self.window)
            if moved != original:
                original = self._window_move[0] if self._window_move else original
                self._window_move = original, moved

    def _quick_tab(self):
        return self.window.find(label="快计师财务", roles=("AXRadioButton",))

    def _close_quick_tab(self):
        from app.shop_sync.macos_visual import VisualWindow

        tab = self._quick_tab()
        if tab:
            self._make_control_visible(tab)
            tab = self._quick_tab()
            if not tab:
                return
            tab.press()
            VisualWindow(self).close_tab(tab)
            self._wait(lambda: self._quick_tab() is None, 5, "千牛快计师页签未关闭")
            logger.info("Mac 千牛采集：快计师页签已关闭，任务 %s", self.request["runId"])

    def export(self, password=None):
        previous = self.driver.workspace.frontmostApplication()
        minimized = bool(self.window.get("AXMinimized", False))
        hidden = bool(self.application.isHidden())
        self._window_move = None
        try:
            self._activate()
            if session := computer_use.current():
                session.on_resume = self._resume
            self._close_quick_tab()
            self._opened_from_my_apps = False
            try:
                logger.info("Mac 千牛采集：从我的应用打开快计师，任务 %s", self.request["runId"])
                try:
                    computer_use.step("我的应用 → 快计师")
                    document = self._open_quick_accountant()
                    self._check_shop(document)
                    computer_use.step("筛选付款日期")
                    dialog = self._filter_orders(document)
                except QuickAccountantError:
                    result = self._visual_export(password)
                else:
                    document = self._wait(self._document, 10, "快计师页面已关闭，请补跑")
                    if not password:
                        raise QuickAccountantError("请先在该店铺设置保存快计师导出密码")
                    computer_use.step("导出并验证密码")
                    # Recheck the live page after the last pause point before submission.
                    document = self._document()
                    if not document:
                        raise computer_use.Interrupted("快计师页面已关闭，未提交导出")
                    self._check_shop(document)
                    live_dialog = document.find(identifier="mono-background-download-modal")
                    if not live_dialog or live_dialog.ref != dialog.ref or not self._matches_payment_route(document):
                        raise computer_use.Interrupted("导出页面或付款日期已变化，未提交导出")
                    link = self._generate(document, live_dialog, password, persist_checkpoint=False)
                    self._check_shop(document)
                    computer_use.step("下载本次报表")
                    self._save(link)
                    self._check_shop(document)
                    result = {"status": "ok", "identity": self.request["identity"], "filename": "report.xlsx"}
                if archive := self.request.get("archive_download"):
                    computer_use.step("校验并归档")
                    archive(result)
            except computer_use.Interrupted:
                raise
            except Exception:
                try:
                    self._close_quick_tab()
                except QuickAccountantError:
                    logger.warning("失败后未能关闭快计师页签，任务 %s", self.request["runId"])
                raise
            computer_use.step("关闭快计师页签")
            self._close_quick_tab()
            return result
        finally:
            # Do not steal focus if the user switched to another app during collection.
            try:
                computer_use.guard()
                if self._window_move and self._frontmost():
                    original, moved = self._window_move
                    current = self.driver.rectangle(self.window)
                    if all(abs(observed - planned) <= 2 for observed, planned in zip(current, moved)):
                        self.driver.move_window(self.window, original[:2])
                        if moved[2:] != original[2:]:
                            self.driver.resize_window(self.window, original[2:])
                if minimized:
                    self.window.set("AXMinimized", True)
                if hidden:
                    self.application.hide()
                if (
                    self._frontmost()
                    and previous
                    and previous.processIdentifier() != self.application.processIdentifier()
                ):
                    previous.activateWithOptions_(0)
            except Exception:  # noqa: BLE001 - restoration must not mask an export failure
                logger.warning("无法恢复千牛窗口状态，任务 %s", self.request["runId"])
