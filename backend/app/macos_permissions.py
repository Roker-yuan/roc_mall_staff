"""Native permission guide for the packaged macOS Qianniu collector."""

import AppKit as kit
import ApplicationServices
import objc
import Quartz
from Foundation import NSBundle, NSTimer, NSURL

PANES = (
    ("辅助功能", "操作千牛菜单、筛选日期并导出报表", "Privacy_Accessibility"),
    ("屏幕与系统音频录制", "在无法读取控件时识别千牛窗口画面", "Privacy_ScreenCapture"),
)


def permission_status():
    # Use the collector's non-prompting checks. Never infer access from a drop.
    result = []
    for module, name in (
        (ApplicationServices, "AXIsProcessTrusted"),
        (Quartz, "CGPreflightScreenCaptureAccess"),
    ):
        try:
            result.append(bool(getattr(module, name)()))
        except Exception:
            result.append(None)
    return tuple(result)


class ZheronDragIcon(kit.NSImageView, protocols=[objc.protocolNamed("NSDraggingSource")]):
    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        # Keep clicks local. Start a drag only after the pointer moves.
        pass

    @objc.python_method
    def drag_item(self):
        item = kit.NSDraggingItem.alloc().initWithPasteboardWriter_(self.bundle_url)
        item.setDraggingFrame_contents_(self.bounds(), self.image())
        return item

    def mouseDragged_(self, event):
        self.beginDraggingSessionWithItems_event_source_([self.drag_item()], event, self)

    def draggingSession_sourceOperationMaskForDraggingContext_(self, session, context):
        return kit.NSDragOperationCopy | kit.NSDragOperationGeneric | kit.NSDragOperationLink


class PermissionGuide:
    def __init__(self, restart):
        self.restart = restart
        self.panel = None
        self.timer = None

    def show(self, *, automatic=False):
        status = permission_status()
        if automatic and all(status):
            return
        if self.panel is None:
            self._build(NSBundle.mainBundle().bundleURL())
        self._refresh(status)
        self.panel.makeKeyAndOrderFront_(None)
        kit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        if self.timer is None:
            self.timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                1.5, True, self._tick,
            )

    def _tick(self, timer):
        if not self.panel.isVisible():
            timer.invalidate()
            self.timer = None
            return
        self._refresh(permission_status())

    def _refresh(self, status):
        for state, (label, button) in zip(status, self.rows):
            label.setStringValue_({True: "已授权", False: "待授权", None: "检测失败"}[state])
            label.setTextColor_(kit.NSColor.systemGreenColor() if state else kit.NSColor.systemOrangeColor())
            button.setEnabled_(state is not True)
        self.hint.setStringValue_(
            "权限已就绪，可以关闭此窗口。" if all(status)
            else "已打开开关但仍显示待授权？请保存工作后重启 ZHERON。"
        )

    def _settings(self, index):
        workspace = kit.NSWorkspace.sharedWorkspace()
        prefix = "x-apple.systempreferences:com.apple.preference.security?"
        if not workspace.openURL_(NSURL.URLWithString_(prefix + PANES[index][2])):
            workspace.openURL_(NSURL.URLWithString_(prefix + "Privacy"))
        # Leave room for System Settings and keep the drag source accessible.
        frame = self.panel.screen().visibleFrame()
        self.panel.setFrameTopLeftPoint_((frame.origin.x + 12, frame.origin.y + frame.size.height - 32))

    def _build(self, bundle_url):
        panel = kit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (444, 406)), kit.NSWindowStyleMaskTitled | kit.NSWindowStyleMaskClosable,
            kit.NSBackingStoreBuffered, False,
        )
        panel.setTitle_("ZHERON · 采集权限")
        panel.setReleasedWhenClosed_(False)
        panel.setFloatingPanel_(True)
        panel.setLevel_(kit.NSFloatingWindowLevel)
        panel.setHidesOnDeactivate_(False)
        panel.center()
        view = panel.contentView()
        self.actions = ZheronGuideActions.alloc().init()
        self.actions.guide = self

        def label(text, x, y, width, size=13, bold=False, secondary=False):
            field = kit.NSTextField.labelWithString_(text)
            field.setFrame_(((x, y), (width, size + 6)))
            field.setFont_((kit.NSFont.boldSystemFontOfSize_ if bold else kit.NSFont.systemFontOfSize_)(size))
            if secondary:
                field.setTextColor_(kit.NSColor.secondaryLabelColor())
            view.addSubview_(field)
            return field

        def button(text, x, y, width, action):
            control = kit.NSButton.buttonWithTitle_target_action_(text, self.actions, action)
            control.setFrame_(((x, y), (width, 32)))
            view.addSubview_(control)
            return control

        label("允许 ZHERON 自动采集", 22, 359, 400, 21, True)
        label("仅千牛自动采集需要这些权限，可稍后在应用菜单中设置。", 22, 333, 410, secondary=True)
        self.rows = []
        for index, (title, purpose, _) in enumerate(PANES):
            y = 285 - index * 66
            label(title, 22, y, 165, 15, True)
            state = label("", 188, y, 82)
            label(purpose, 22, y - 21, 280, 12, secondary=True)
            control = button("打开设置", 310, y - 15, 116, "openPane:")
            control.setTag_(index)
            self.rows.append((state, control))

        icon = ZheronDragIcon.alloc().initWithFrame_(((22, 104), (64, 64)))
        icon.bundle_url = bundle_url
        icon.setImage_(kit.NSWorkspace.sharedWorkspace().iconForFile_(bundle_url.path()))
        icon.setImageScaling_(kit.NSImageScaleProportionallyUpOrDown)
        icon.setToolTip_("拖动 ZHERON.app 到系统设置的权限列表")
        view.addSubview_(icon)
        self.icon = icon
        label("将左侧图标拖到权限列表，打开开关", 98, 139, 338, 15, True)
        label("已有 ZHERON 时直接开启。也可点「+」添加应用。", 98, 114, 338, 12, secondary=True)
        self.hint = label("", 22, 68, 408, 13, secondary=True)
        button("关闭", 16, 16, 80, "dismissGuide:")
        button("重新检测", 193, 16, 104, "checkAgain:")
        button("重启 ZHERON", 298, 16, 130, "restartApp:")
        self.panel = panel


class ZheronGuideActions(kit.NSObject):
    def openPane_(self, sender):
        self.guide._settings(sender.tag())

    def dismissGuide_(self, sender):
        self.guide.panel.close()

    def checkAgain_(self, sender):
        self.guide._refresh(permission_status())

    def restartApp_(self, sender):
        self.guide.restart(sender)
