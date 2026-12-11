"""Native Qianniu quick-accountant export on macOS, using process-scoped AX."""

from __future__ import annotations

import logging
import re
import shutil
import traceback
from pathlib import Path
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile

from app.shop_sync.macos_accessibility import MacAX, shop_in_window
from app.shop_sync.models import shop_name_key
from app.shop_sync.quick_accountant import QuickAccountantError, QuickAccountantWindow

logger = logging.getLogger(__name__)
FIELDS = ("AXTextField", "AXTextArea", "AXComboBox")
BUTTONS = ("AXButton", "AXLink", "AXMenuItem")


def export_orders(request, waiting_for_password, password=None):
    try:
        from Foundation import NSAutoreleasePool
    except ImportError as exc:
        raise QuickAccountantError("Mac 千牛采集组件缺失，请安装新版 StaffDeck") from exc
    pool = NSAutoreleasePool.alloc().init()
    try:
        return MacQuickAccountantWindow(request, waiting_for_password).export(password)
    except QuickAccountantError:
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
    finally:
        pool.drain()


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
        self.checkpoint = Path(request["reportCheckpoint"])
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
        self.driver.activate(self.application, window or self.window)
        self._wait(lambda: self._frontmost(), 3, "无法激活千牛，请解锁 Mac 并打开对应店铺后补跑")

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
        document = self._document()
        if document:
            return document
        # Only semantic controls inside the already verified shop workbench are used.
        aliases = ("快计师", "快计师财务")
        entries = ("前往我的应用", "我的应用", "服务")
        visited = set()

        def app_card():
            return self.window.navigation(aliases, allow_text=True, prefer_scopes=("我的应用",))

        app = app_card()
        for _ in range(len(entries)):
            if app:
                break
            entry = None
            for label in entries:
                if label not in visited:
                    entry = self.window.navigation((label,))
                    if entry:
                        visited.add(label)
                        if label != "服务":
                            visited.update(entries)  # Wait for the app panel; never navigate back.
                        break
            if not entry:
                raise QuickAccountantError(
                    "千牛未提供可操作的应用入口，请在客户端手动打开该店铺的快计师后补跑"
                )
            entry.navigate(self.window)

            # Current Mac Qianniu exposes installed apps as image/text cards. It need not
            # contain the Windows-only "搜索本地应用" field; wait for the real card instead.
            def ready():
                document = self._document()
                card = app_card()
                if document or card:
                    return True
                return any(
                    self.window.navigation((label,)) for label in entries if label not in visited
                )

            self._wait(
                ready,
                12,
                "千牛未能识别快计师应用卡片，请在「我的应用」打开快计师后补跑；这不代表未订购或未授权",
            )
            document = self._document()
            if document:
                return document
            app = app_card()
        if not app:
            raise QuickAccountantError(
                "千牛已打开应用页面，但未识别到快计师入口，请手动打开快计师后补跑"
            )
        app.navigate(self.window)
        return self._wait(
            self._document,
            20,
            "千牛未提供可读取的快计师页面控件。可手动按本任务付款日期导出 Excel，再使用采集记录中的「导入报表」归档",
        )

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
        expected = f"/tpay_time/{self.start}/{self.end}/TRADE"
        self._wait(
            lambda: re.search(re.escape(expected) + r"(?=$|[/&])", self._route(document)),
            15,
            "快计师未确认付款日期和主订单筛选，未提交导出。请检查客户端页面后补跑",
        )
        self._click(document.find(identifier="mono-background-download-btn"))
        return self._wait(
            lambda: document.find(identifier="mono-background-download-modal"),
            10,
            "快计师未打开导出主订单窗口",
        )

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
        field, confirm = prompt
        field.text(password, secret=True)
        confirm.press()
        self._wait(
            lambda: not self._password_prompt(document),
            8,
            "快计师导出密码验证未通过，请检查这家店铺的导出设置后补跑",
        )

    def _close_export_dialog(self, document, dialog):
        # A close button is required; never guess coordinates relative to the window.
        close = dialog.find(label="关闭", roles=("AXButton",))
        if not close:
            raise QuickAccountantError("请在千牛关闭旧的快计师导出窗口后补跑")
        close.press()
        self._wait(
            lambda: not document.find(identifier="mono-background-download-modal"),
            4,
            "快计师旧导出窗口尚未关闭",
        )

    def _save_dialog(self):
        candidates = [
            node
            for node in self.driver.app_node(self.application).walk()
            if node.role in ("AXSheet", "AXDialog")
            and (
                node.find(label="存储", roles=("AXButton",))
                or node.find(label="保存", roles=("AXButton",))
                or node.find(label="Save", roles=("AXButton",))
            )
        ]
        if len(candidates) > 1:
            raise QuickAccountantError("千牛存在多个保存窗口，请关闭多余窗口后补跑")
        return candidates[0] if candidates else None

    def _save_to_destination(self, dialog):
        self.driver.assert_frontmost()
        self.driver.key(5, command=True, shift=True)  # Go to folder in the owned NSSavePanel.
        root = self.driver.app_node(self.application)
        folder = self._wait(
            lambda: (
                root.find(identifier="goToDirectoryTextField")
                or root.find(identifier="goToDirectoryComboBox")
                or root.find(label="前往文件夹：", roles=FIELDS)
                or root.find(label="Go to the folder:", roles=FIELDS)
            ),
            4,
            "千牛保存窗口未提供目录输入框，请手动保存到采集目录后补跑",
        )
        folder.text(str(self.destination.parent))
        self.driver.key(36)
        filename = self._wait(
            lambda: (
                dialog.find(identifier="saveAsNameTextField")
                or dialog.find(label="存储为：", roles=FIELDS)
                or dialog.find(label="Save As:", roles=FIELDS)
            ),
            4,
            "千牛保存窗口未提供文件名输入框",
        )
        filename.text(self.destination.name)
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
        link.press()
        handled = False
        stable = {}

        def saved():
            nonlocal handled
            if workbook_ready(self.destination):
                return True
            dialog = self._save_dialog()
            if dialog and not handled:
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
        return VisualQuickAccountant(self).export(password)

    def export(self, password=None):
        previous = self.driver.workspace.frontmostApplication()
        minimized = bool(self.window.get("AXMinimized", False))
        hidden = bool(self.application.isHidden())
        try:
            self._activate()
            logger.info("Mac 千牛采集：打开快计师，任务 %s", self.request["runId"])
            try:
                document = self._open_quick_accountant()
                self._check_shop(document)
            except QuickAccountantError:
                return self._visual_export(password)
            before = self._read_checkpoint()
            prompt = self._password_prompt(document)
            dialog = document.find(identifier="mono-background-download-modal")
            link = self._report_after(dialog, before) if dialog and before is not None else None
            if not link and prompt:
                expected = f"/tpay_time/{self.start}/{self.end}/TRADE"
                if before is None or expected not in self._route(document) or not dialog:
                    raise QuickAccountantError("快计师已有其他导出验证，请关闭该弹窗后补跑")
                link = self._finish_export(document, dialog, before, prompt, password)
            if not link:
                if dialog:
                    self._close_export_dialog(document, dialog)
                logger.info("Mac 千牛采集：核对店铺和付款日期，任务 %s", self.request["runId"])
                try:
                    dialog = self._filter_orders(document)
                except QuickAccountantError:
                    return self._visual_export(password)
                document = self._wait(self._document, 10, "快计师页面已关闭，请补跑")
                link = self._report_after(dialog, before) if before is not None else None
                link = link or self._generate(document, dialog, password)
            self._check_shop(document)
            logger.info("Mac 千牛采集：下载并校验报表，任务 %s", self.request["runId"])
            self._save(link)
            self._check_shop(document)
            return {"status": "ok", "identity": self.request["identity"], "filename": "report.xlsx"}
        finally:
            # Do not steal focus if the user switched to another app during collection.
            try:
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
