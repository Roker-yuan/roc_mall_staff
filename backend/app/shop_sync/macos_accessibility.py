"""Small, process-scoped AX adapter for the native macOS Qianniu collector.

Revalidate the target before input. Only dates use the temporary pasteboard.
macOS frameworks are lazy-loaded so other platforms can import/test the adapter.
"""

from __future__ import annotations

import logging
import math
import re
import subprocess
import time
from pathlib import Path
from threading import Event

from app import computer_use
from app.macos_desktop import WindowGestures
from app.shop_sync.quick_accountant import QuickAccountantError


def load_frameworks():
    try:
        import AppKit
        import ApplicationServices
        import Quartz
        import Vision
    except ImportError as exc:
        raise QuickAccountantError("Mac 千牛采集组件缺失，请安装新版 ZHERON") from exc
    for module, symbols in (
        (
            ApplicationServices,
            (
                "AXIsProcessTrusted",
                "AXUIElementCopyAttributeValue",
                "AXUIElementSetAttributeValue",
                "AXUIElementPerformAction",
                "AXUIElementCreateApplication",
                "AXUIElementCopyActionNames",
                "AXValueGetValue",
            ),
        ),
        (
            Quartz,
            (
                "CGEventPostToPid",
                "CGEventCreateKeyboardEvent",
                "CGEventKeyboardSetUnicodeString",
                "CGEventCreateMouseEvent",
                "CGEventSetIntegerValueField",
            ),
        ),
        (AppKit, ("NSWorkspace",)),
        (Vision, ("VNRecognizeTextRequest", "VNImageRequestHandler")),
    ):
        if not all(hasattr(module, symbol) for symbol in symbols):
            raise QuickAccountantError("Mac 千牛采集组件不完整，请安装新版 ZHERON")
    return ApplicationServices, AppKit, Quartz


class AXNode:
    def __init__(self, driver, ref):
        self.driver, self.ref = driver, ref

    def get(self, attribute, default=None):
        code, value = self.driver.ax.AXUIElementCopyAttributeValue(self.ref, attribute, None)
        return value if code == 0 and value is not None else default

    def set(self, attribute, value):
        if self.driver.ax.AXUIElementSetAttributeValue(self.ref, attribute, value) != 0:
            raise QuickAccountantError("千牛未接受页面操作，请确认窗口可用后补跑")

    @property
    def role(self):
        return self.get("AXRole", "")

    @property
    def name(self):
        return str(self.get("AXTitle") or self.get("AXDescription") or self.get("AXValue", ""))

    @property
    def value(self):
        return str(self.get("AXValue", ""))

    def labels(self):
        return {
            str(self.get(key, ""))
            for key in ("AXTitle", "AXDescription", "AXHelp", "AXPlaceholderValue", "AXValue")
        }

    def children(self):
        refs = list(self.get("AXChildren", []))
        refs.extend(self.get("AXSheets", []))
        if self.role == "AXApplication":
            refs.extend(self.get("AXWindows", []))
        return [AXNode(self.driver, ref) for ref in refs]

    def walk(self, depth=22):
        for node, _ in self.walk_paths(depth):
            yield node

    def walk_paths(self, depth=22):
        pending = [(self, ())]
        seen = set()
        count = 0
        while pending:
            node, parents = pending.pop()
            # AX trees may contain parent aliases and repeated sheets.
            marker = node.ref
            if marker in seen:
                continue
            seen.add(marker)
            if node.get("AXHidden", False):
                continue
            count += 1
            if count > 12000:
                raise QuickAccountantError("千牛页面控件过多，请关闭多余标签后补跑")
            yield node, parents
            if len(parents) < depth:
                pending.extend((child, (*parents, node)) for child in reversed(node.children()))

    def actions(self):
        code, names = self.driver.ax.AXUIElementCopyActionNames(self.ref, None)
        return set(names or ()) if code == 0 else set()

    def navigation(self, labels, *, allow_text=False, prefer_scopes=(), require_scope=False):
        """Resolve named native cards as well as web links, without arbitrary text clicks."""
        labels = set(labels)
        matches = {}
        for node, parents in self.walk_paths():
            if not labels.intersection(node.labels()) or not node.get("AXEnabled", True):
                continue
            target = node
            # Card labels/images often have no action; their immediate group does.
            for parent in reversed(parents[-3:]):
                if parent.role not in ("AXGroup", "AXButton", "AXLink", "AXMenuItem"):
                    break
                texts = {
                    text.strip()
                    for child in parent.walk(depth=3)
                    if child.role in ("AXStaticText", "AXImage", "AXButton", "AXLink")
                    for text in child.labels()
                    if text.strip()
                }
                if texts - labels:
                    break
                if "AXPress" in parent.actions():
                    target = parent
                    break
                if parent.role == "AXGroup" and parent.get("AXPosition") is not None:
                    target = parent
                    break
            if (
                target.role == "AXStaticText"
                and not allow_text
                and "AXPress" not in target.actions()
            ):
                continue  # Section headings are not navigation controls.
            scope = 0
            for index, parent in enumerate(parents):
                if parent.role not in ("AXGroup", "AXPopover", "AXMenu"):
                    continue
                if set(prefer_scopes).intersection(parent.labels()) or any(
                    child.role == "AXStaticText" and set(prefer_scopes).intersection(child.labels())
                    for child in parent.children()
                ):
                    scope = index + 1
            if require_scope and not scope:
                continue
            old = matches.get(target.ref)
            if old is None or scope > old[1]:
                matches[target.ref] = (target, scope)
        if matches:
            best_scope = max(scope for _, scope in matches.values())
            matches = {
                ref: target for ref, (target, scope) in matches.items() if scope == best_scope
            }
        if len(matches) > 1:
            raise QuickAccountantError(
                "千牛显示了多个相同应用入口，请保留一个应用面板或打开快计师后补跑"
            )
        return next(iter(matches.values()), None)

    def navigate(self, window):
        if not self.get("AXEnabled", True):
            raise QuickAccountantError("千牛应用入口不可用，请完成当前弹窗后补跑")
        if "AXPress" in self.actions():
            self.press()
        else:
            # Only the bounded, semantically resolved navigation target permits this fallback.
            self.driver.click_navigation(self, window)

    def find(self, *, label=None, roles=(), identifier=None):
        matches = [
            node
            for node in self.walk()
            if (not roles or node.role in roles)
            and (label is None or label in node.labels())
            and (
                identifier is None
                or identifier in (node.get("AXIdentifier"), node.get("AXDOMIdentifier"))
            )
            and not node.get("AXHidden", False)
        ]
        if len(matches) > 1:
            raise QuickAccountantError("千牛页面出现多个同名控件，请关闭重复页面后补跑")
        return matches[0] if matches else None

    def press(self):
        computer_use.guard()
        self.driver.assert_frontmost()
        if not self.get("AXEnabled", True):
            raise QuickAccountantError("千牛页面控件不可用，请完成当前弹窗后补跑")
        if self.driver.ax.AXUIElementPerformAction(self.ref, "AXPress") != 0:
            raise QuickAccountantError("千牛未提供此控件的操作能力，请在客户端打开对应页面后补跑")

    def text(self, value, *, secret=False):
        self.driver.assert_frontmost()
        if not self.get("AXEnabled", True):
            raise QuickAccountantError("千牛输入框不可用，请补跑")
        self.set("AXFocused", True)
        if not self.get("AXFocused", False):
            raise QuickAccountantError("无法聚焦千牛输入框，请打开对应店铺后补跑")
        code = self.driver.ax.AXUIElementSetAttributeValue(self.ref, "AXValue", value)
        if code != 0:
            self.driver.key(0, command=True)  # Command+A, targeted only to Qianniu's PID.
            self.driver.type_text(value)
        self.driver.key(48)  # Tab commits framework-backed text fields.
        if not secret:
            deadline = time.monotonic() + 2
            while self.value != value:
                if time.monotonic() >= deadline:
                    raise QuickAccountantError("千牛未保留输入的内容，未提交导出")
                time.sleep(0.05)


class MacDesktop(WindowGestures):
    APP_NAMES = ()
    BUNDLE_IDS = frozenset()

    def __init__(self):
        self.ax, self.kit, self.quartz = load_frameworks()
        if not self.ax.AXIsProcessTrusted():
            raise QuickAccountantError(
                "请在 macOS 系统设置 → 隐私与安全性 → 辅助功能中允许 ZHERON，"
                "然后重新打开 ZHERON 并补跑。可视化兜底还需要首次授权屏幕录制"
            )
        self.workspace = self.kit.NSWorkspace.sharedWorkspace()
        self.application = None

    @classmethod
    def accepts_application(cls, application):
        url = application.bundleURL()
        return bool(
            url
            and str(application.bundleIdentifier()) in cls.BUNDLE_IDS
            and Path(str(url.path())).name.casefold() in {name.casefold() for name in cls.APP_NAMES}
        )

    def applications(self):
        return [app for app in self.workspace.runningApplications() if self.accepts_application(app)]

    def launch(self):
        paths = [
            base / name
            for base in (Path("/Applications"), Path.home() / "Applications")
            for name in self.APP_NAMES
            if (base / name).is_dir()
        ]
        if len(paths) != 1:
            raise QuickAccountantError("未找到唯一的千牛客户端，请安装千牛并手动打开对应店铺后补跑")
        try:
            subprocess.run(
                ["/usr/bin/open", "-a", str(paths[0])], check=True, timeout=15, capture_output=True
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise QuickAccountantError("无法启动千牛客户端，请手动打开后补跑") from exc

    def app_node(self, application):
        return AXNode(self, self.ax.AXUIElementCreateApplication(application.processIdentifier()))

    def prepare_content(self, application):
        # Chromium/Qt clients can keep their web accessibility tree disabled until
        # an assistive client explicitly requests it. Unsupported attributes are optional.
        root = self.app_node(application)
        for attribute in ("AXManualAccessibility", "AXEnhancedUserInterface"):
            self.ax.AXUIElementSetAttributeValue(root.ref, attribute, True)

    def windows(self, application):
        return [AXNode(self, ref) for ref in self.app_node(application).get("AXWindows", [])]

    def activate(self, application, window):
        session = computer_use.current()
        if not self.accepts_application(application) or (session and str(application.bundleIdentifier()) not in session.app_names):
            raise QuickAccountantError("当前任务未授权操作此应用")
        self.application = application
        self.target_window = window.ref
        if window.get("AXMinimized", False):
            window.set("AXMinimized", False)
        if application.isHidden():
            application.unhide()
        # AppKit activation belongs on the desktop main loop. Expire queued
        # callbacks if the CLI worker has no main loop or the task was stopped.
        from Foundation import NSOperationQueue, NSThread

        done = Event()

        def request():
            try:
                if done.is_set() or (session and session.state != "running"):
                    return
                host = self.kit.NSApp()
                if host and host.isActive() and hasattr(host, "yieldActivationToApplication_"):
                    host.yieldActivationToApplication_(application)
                application.activateWithOptions_(0)
            except Exception as exc:
                logging.getLogger("staffdeck.shop_sync.macos_accessibility").warning("AppKit activation failed: %s", type(exc).__name__)
            finally:
                done.set()

        if NSThread.isMainThread():
            request()
        else:
            NSOperationQueue.mainQueue().addOperationWithBlock_(request)
            if not done.wait(0.8):
                done.set()
        computer_use.guard()
        root = self.app_node(application)
        front = self.ax.AXUIElementSetAttributeValue(root.ref, "AXFrontmost", True)
        raised = self.ax.AXUIElementPerformAction(window.ref, "AXRaise")
        logging.getLogger("staffdeck.shop_sync.macos_accessibility").info("Qianniu activation AXFrontmost=%s AXRaise=%s", front, raised)

    def assert_frontmost(self):
        computer_use.guard()
        if not self.application:
            raise QuickAccountantError("未选择千牛工作台")
        root = self.app_node(self.application)
        system = AXNode(self, self.ax.AXUIElementCreateSystemWide())
        focused = system.get("AXFocusedApplication")
        # A live conflicting PID always wins over a stale app-level flag.
        if focused is not None:
            ok = self.ax.AXUIElementGetPid(focused, None) == (0, self.application.processIdentifier())
        else:
            ok = root.get("AXFrontmost", False)
        if not ok:
            raise QuickAccountantError("千牛失去焦点，已暂停页面输入，请补跑")
        active = root.get("AXFocusedWindow")
        target = getattr(self, "target_window", None)
        if active is not None and target is not None and active != target:
            if active not in AXNode(self, target).get("AXSheets", []):
                raise QuickAccountantError("当前窗口与任务店铺窗口不一致，请切回目标工作台")

    def rectangle(self, node):
        values = []
        for name, kind in (("AXPosition", 1), ("AXSize", 2)):
            reference = node.get(name)
            if reference is None:
                raise QuickAccountantError("千牛未提供控件位置")
            ok, value = self.ax.AXValueGetValue(reference, kind, None)
            if not ok:
                raise QuickAccountantError("无法读取千牛控件位置")
            values.extend(float(number) for number in value)
        if len(values) != 4 or not all(math.isfinite(number) for number in values):
            raise QuickAccountantError("千牛控件位置无效")
        return tuple(values)

    def click_navigation(self, target, window, *, hover=False):
        """Click an AX-provided card rectangle, scoped to the verified Qianniu process."""
        self.assert_frontmost()
        if window.get("AXMinimized", False) or window.get("AXSheets", []):
            raise QuickAccountantError("千牛窗口被最小化或有待处理弹窗，请处理后补跑")

        x, y, width, height = self.rectangle(target)
        wx, wy, ww, wh = self.rectangle(window)
        if not (
            2 <= width <= 600
            and 2 <= height <= 200
            and wx <= x
            and wy <= y
            and x + width <= wx + ww
            and y + height <= wy + wh
        ):
            raise QuickAccountantError("千牛应用卡片不在店铺窗口内，请重新打开应用面板后补跑")
        point = (x + width / 2, y + height / 2)
        self.pointer(point, hover=hover)

    def hit(self, point):
        status, target = self.ax.AXUIElementCopyElementAtPosition(
            self.ax.AXUIElementCreateSystemWide(), *point, None,
        )
        if status == 0 and self.ax.AXUIElementGetPid(target, None) == (
            0, self.application.processIdentifier(),
        ):
            return target
        return None

    def move_window(self, window, point):
        self.assert_frontmost()
        window.set("AXPosition", self.ax.AXValueCreate(1, point))

    def resize_window(self, window, size):
        self.assert_frontmost()
        window.set("AXSize", self.ax.AXValueCreate(2, size))

    def pointer(self, point, *, hover=False, expected=None):
        q = self.quartz
        kinds = [q.kCGEventMouseMoved]
        if not hover:
            kinds.extend((q.kCGEventLeftMouseDown, q.kCGEventLeftMouseUp))
        for kind in kinds:
            # Always pair a posted down with an up, even if cancellation
            # arrives or the window changes between the two events.
            if kind == q.kCGEventLeftMouseUp:
                q.CGEventPost(q.kCGHIDEventTap, release)
                continue
            self.assert_frontmost()
            target = self.hit(point)
            if target is None:
                raise QuickAccountantError("千牛目标被其他窗口遮挡，未执行点击")
            if expected is not None and target != expected:
                raise QuickAccountantError("千牛页签已变化，未执行关闭")
            if hover and q.CGWarpMouseCursorPosition(point) != 0:
                raise QuickAccountantError("无法移动光标到千牛应用中心")
            event = q.CGEventCreateMouseEvent(None, kind, point, q.kCGMouseButtonLeft)
            if event is None:
                raise QuickAccountantError("无法创建千牛输入事件，请检查辅助功能权限")
            q.CGEventSetFlags(event, 0)
            q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, 1)
            if kind == q.kCGEventLeftMouseDown:
                release = q.CGEventCreateMouseEvent(None, q.kCGEventLeftMouseUp, point, q.kCGMouseButtonLeft)
                if release is None:
                    raise QuickAccountantError("无法创建鼠标释放事件")
                q.CGEventSetFlags(release, 0)
                q.CGEventSetIntegerValueField(release, q.kCGMouseEventClickState, 1)
            q.CGEventPost(q.kCGHIDEventTap, event)

    def key(self, code, *, command=False, shift=False, system_dialog=False):
        self.assert_frontmost()
        flags = (self.quartz.kCGEventFlagMaskCommand if command else 0) | (
            self.quartz.kCGEventFlagMaskShift if shift else 0
        )
        for down in (True, False):
            event = self.quartz.CGEventCreateKeyboardEvent(None, code, down)
            if event is None:
                raise QuickAccountantError("无法创建千牛输入事件，请检查辅助功能授权后重试")
            self.quartz.CGEventSetFlags(event, flags)
            if system_dialog:
                self.quartz.CGEventPost(self.quartz.kCGHIDEventTap, event)
            else:
                self.quartz.CGEventPostToPid(self.application.processIdentifier(), event)

    def type_text(self, text):
        self.assert_frontmost()
        # Export passwords are ASCII; dates, paths and search text use UTF-16 lengths.
        for offset in range(0, len(text), 16):
            self.assert_frontmost()
            chunk = text[offset : offset + 16]
            for down in (True, False):
                event = self.quartz.CGEventCreateKeyboardEvent(None, 0, down)
                if event is None:
                    raise QuickAccountantError("无法创建千牛输入事件，请检查辅助功能授权后重试")
                self.quartz.CGEventKeyboardSetUnicodeString(
                    event, len(chunk.encode("utf-16-le")) // 2, chunk
                )
                self.quartz.CGEventPostToPid(self.application.processIdentifier(), event)

    def type_date(self, text):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", text):
            raise QuickAccountantError("付款日期格式无效，未输入")
        self.assert_frontmost()
        pasteboard = self.kit.NSPasteboard.generalPasteboard()
        change_count = pasteboard.changeCount()
        saved = []
        for item in pasteboard.pasteboardItems() or ():
            copy = self.kit.NSPasteboardItem.alloc().init()
            for kind in item.types():
                data = item.dataForType_(kind)
                if data is None or not copy.setData_forType_(data, kind):
                    raise QuickAccountantError("无法保留剪贴板内容，未输入付款日期")
            saved.append(copy)
        if change_count != pasteboard.changeCount():
            raise QuickAccountantError("剪贴板已变化，未输入付款日期")
        owned = pasteboard.clearContents()
        try:
            if not pasteboard.setString_forType_(text, self.kit.NSPasteboardTypeString):
                raise QuickAccountantError("无法准备付款日期输入")
            owned = pasteboard.changeCount()
            self.key(9, command=True)
            time.sleep(0.4)
        finally:
            if pasteboard.changeCount() == owned:
                pasteboard.clearContents()
                if saved:
                    pasteboard.writeObjects_(saved)


class MacAX(MacDesktop):
    APP_NAMES = ("Aliworkbench.app", "千牛.app")
    BUNDLE_IDS = frozenset({"VJGTV94XY8.com.taobao.sellerplatform"})


def shop_in_window(title, shop):
    """Only accept a workbench title that identifies the exact requested shop."""
    from app.shop_sync.models import shop_name_key

    title = shop_name_key(title)
    account = re.split(r"[-—–]千牛(?:工作台)?$", title, maxsplit=1)[0]
    return (account.partition(":")[0] == shop and account != title) or title == shop
