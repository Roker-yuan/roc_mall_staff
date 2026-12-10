"""Small, process-scoped AX adapter for the native macOS Qianniu collector.

No screenshots, global keyboard input, shell interpolation, or clipboard access.
macOS frameworks are lazy-loaded so other platforms can import/test the adapter.
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from app.shop_sync.quick_accountant import QuickAccountantError


def load_frameworks():
    try:
        import AppKit
        import ApplicationServices
        import Quartz
    except ImportError as exc:
        raise QuickAccountantError("Mac 千牛采集组件缺失，请安装新版 StaffDeck") from exc
    for module, symbols in (
        (
            ApplicationServices,
            (
                "AXIsProcessTrusted",
                "AXUIElementCopyAttributeValue",
                "AXUIElementSetAttributeValue",
                "AXUIElementPerformAction",
                "AXUIElementCreateApplication",
            ),
        ),
        (
            Quartz,
            ("CGEventPostToPid", "CGEventCreateKeyboardEvent", "CGEventKeyboardSetUnicodeString"),
        ),
        (AppKit, ("NSWorkspace",)),
    ):
        if not all(hasattr(module, symbol) for symbol in symbols):
            raise QuickAccountantError("Mac 千牛采集组件不完整，请安装新版 StaffDeck")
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
        pending = [(self, 0)]
        seen = set()
        count = 0
        while pending:
            node, level = pending.pop()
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
            yield node
            if level < depth:
                pending.extend((child, level + 1) for child in reversed(node.children()))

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


class MacAX:
    APP_NAMES = ("Aliworkbench.app", "千牛.app")

    def __init__(self):
        self.ax, self.kit, self.quartz = load_frameworks()
        if not self.ax.AXIsProcessTrusted():
            raise QuickAccountantError(
                "请在 macOS 系统设置 → 隐私与安全性 → 辅助功能中允许 StaffDeck，"
                "然后重新打开 StaffDeck 并补跑。无需授权屏幕录制"
            )
        self.workspace = self.kit.NSWorkspace.sharedWorkspace()
        self.application = None

    @classmethod
    def is_qianniu(cls, application):
        url = application.bundleURL()
        return bool(
            url
            and Path(str(url.path())).name.casefold() in {name.casefold() for name in cls.APP_NAMES}
        )

    def applications(self):
        return [app for app in self.workspace.runningApplications() if self.is_qianniu(app)]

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

    def windows(self, application):
        return [AXNode(self, ref) for ref in self.app_node(application).get("AXWindows", [])]

    def activate(self, application, window):
        self.application = application
        if window.get("AXMinimized", False):
            window.set("AXMinimized", False)
        if application.isHidden():
            application.unhide()
        application.activateWithOptions_(self.kit.NSApplicationActivateIgnoringOtherApps)
        self.ax.AXUIElementPerformAction(window.ref, "AXRaise")

    def assert_frontmost(self):
        current = self.workspace.frontmostApplication()
        if (
            not self.application
            or not current
            or current.processIdentifier() != self.application.processIdentifier()
        ):
            raise QuickAccountantError("千牛失去焦点，已暂停页面输入，请补跑")

    def key(self, code, *, command=False, shift=False):
        self.assert_frontmost()
        flags = (self.quartz.kCGEventFlagMaskCommand if command else 0) | (
            self.quartz.kCGEventFlagMaskShift if shift else 0
        )
        for down in (True, False):
            event = self.quartz.CGEventCreateKeyboardEvent(None, code, down)
            if event is None:
                raise QuickAccountantError("无法创建千牛输入事件，请检查辅助功能授权后重试")
            self.quartz.CGEventSetFlags(event, flags)
            self.quartz.CGEventPostToPid(self.application.processIdentifier(), event)

    def type_text(self, text):
        self.assert_frontmost()
        # Export passwords are ASCII; dates, paths and search text use UTF-16 lengths.
        for offset in range(0, len(text), 16):
            chunk = text[offset : offset + 16]
            for down in (True, False):
                event = self.quartz.CGEventCreateKeyboardEvent(None, 0, down)
                if event is None:
                    raise QuickAccountantError("无法创建千牛输入事件，请检查辅助功能授权后重试")
                self.quartz.CGEventKeyboardSetUnicodeString(
                    event, len(chunk.encode("utf-16-le")) // 2, chunk
                )
                self.quartz.CGEventPostToPid(self.application.processIdentifier(), event)


def shop_in_window(title, shop):
    """Only accept a workbench title that identifies the exact requested shop."""
    from app.shop_sync.models import shop_name_key

    title = shop_name_key(title)
    account = re.split(r"[-—–]千牛(?:工作台)?$", title, maxsplit=1)[0]
    return (account.partition(":")[0] == shop and account != title) or title == shop
