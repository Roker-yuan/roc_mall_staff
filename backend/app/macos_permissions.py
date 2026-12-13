"""Native permission guide for the packaged macOS Qianniu collector."""

import AppKit as kit
import ApplicationServices
import objc
import Quartz
from Foundation import NSBundle, NSTimer, NSURL

PANES = (
    ("辅助功能", "操作千牛菜单、筛选日期并导出报表", "Privacy_Accessibility"),
    ("录屏与系统录音", "仅用于识别千牛窗口画面", "Privacy_ScreenCapture"),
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


class GuideSurface(kit.NSView):
    def drawRect_(self, rect):
        self.fill.setFill()
        kit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            self.bounds(), self.radius, self.radius,
        ).fill()

    def hitTest_(self, point):
        return None


class GuideButton(kit.NSButton):
    def focusRingMaskBounds(self):
        return self.bounds()

    def drawFocusRingMask(self):
        kit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 16, 16).fill()

    def drawRect_(self, rect):
        if self.tone != "quiet":
            pill = kit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 16, 16)
            color = TEAL if self.tone == "primary" else kit.NSColor.controlBackgroundColor().colorWithAlphaComponent_(0.65)
            color.setFill()
            pill.fill()
            if self.isHighlighted():
                kit.NSColor.blackColor().colorWithAlphaComponent_(0.12).setFill()
                pill.fill()
        width = min(self.bounds().size.width, self.cell().cellSize().width + 2)
        frame = kit.NSInsetRect(self.bounds(), (self.bounds().size.width - width) / 2, 0)
        self.cell().drawWithFrame_inView_(frame, self)

    def resetCursorRects(self):
        self.addCursorRect_cursor_(self.bounds(), kit.NSCursor.pointingHandCursor())


class ZheronDragIcon(kit.NSImageView, protocols=[objc.protocolNamed("NSDraggingSource")]):
    def acceptsFirstMouse_(self, event):
        return True

    def drawRect_(self, rect):
        # Transparent hit area over both the label and the icon.
        pass

    def resetCursorRects(self):
        self.addCursorRect_cursor_(self.bounds(), kit.NSCursor.openHandCursor())

    def mouseDown_(self, event):
        # Keep clicks local. Start a drag only after the pointer moves.
        pass

    @objc.python_method
    def drag_item(self):
        item = kit.NSDraggingItem.alloc().initWithPasteboardWriter_(self.bundle_url)
        item.setDraggingFrame_contents_(((4, 1), (52, 52)), self.image())
        return item

    def mouseDragged_(self, event):
        self.beginDraggingSessionWithItems_event_source_([self.drag_item()], event, self)

    def draggingSession_sourceOperationMaskForDraggingContext_(self, session, context):
        return kit.NSDragOperationCopy | kit.NSDragOperationGeneric | kit.NSDragOperationLink


def glass_content(panel):
    bounds = panel.contentView().bounds()
    panel.setOpaque_(False)
    panel.setBackgroundColor_(kit.NSColor.clearColor())
    panel.setHasShadow_(True)
    try:
        glass_type = objc.lookUpClass("NSGlassEffectView")
    except objc.nosuchclass_error:
        glass_type = None
    if glass_type and not kit.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency():
        glass = glass_type.alloc().initWithFrame_(bounds)
        glass.setCornerRadius_(12.0)
        surface = kit.NSView.alloc().initWithFrame_(bounds)
        glass.setContentView_(surface)
        panel.setContentView_(glass)
        return surface
    surface = kit.NSVisualEffectView.alloc().initWithFrame_(bounds)
    surface.setMaterial_(kit.NSVisualEffectMaterialPopover)
    surface.setBlendingMode_(kit.NSVisualEffectBlendingModeBehindWindow)
    surface.setState_(kit.NSVisualEffectStateActive)
    panel.setContentView_(surface)
    return surface


def reduce_motion():
    return kit.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion()


class PermissionGuide:
    def __init__(self, restart):
        self.restart = restart
        self.panel = None
        self.timer = None
        self.opened_pane = None

    def show(self, *, automatic=False):
        status = permission_status()
        if automatic and all(status):
            return
        if self.panel is None:
            self._build(NSBundle.mainBundle().bundleURL())
        self.panel.setLevel_(kit.NSNormalWindowLevel)
        self.panel.setFloatingPanel_(False)
        self.expanded = False
        self.opened_pane = None
        self._refresh(status)
        self.panel.makeKeyAndOrderFront_(None)
        kit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        if self.timer is None:
            self.timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                1.5, True, self._tick,
            )

    def _tick(self, timer):
        if not self.panel.isVisible():
            self.halo.removeAnimationForKey_("breathe")
            timer.invalidate()
            self.timer = None
            return
        status = permission_status()
        if status != self.status:
            self._refresh(status)
        elif self.expanded:
            self._pulse(True)

    def _pulse(self, active):
        if not active or reduce_motion():
            self.halo.removeAnimationForKey_("breathe")
            return
        if self.halo.animationForKey_("breathe") is not None:
            return
        pulse = Quartz.CABasicAnimation.animationWithKeyPath_("opacity")
        pulse.setFromValue_(0.25)
        pulse.setToValue_(1.0)
        pulse.setDuration_(1.25)
        pulse.setAutoreverses_(True)
        pulse.setRepeatCount_(float("inf"))
        pulse.setTimingFunction_(Quartz.CAMediaTimingFunction.functionWithName_(Quartz.kCAMediaTimingFunctionEaseInEaseOut))
        self.halo.addAnimation_forKey_(pulse, "breathe")

    def _refresh(self, status):
        done = all(status)
        if done or getattr(self, "status", None) != status:
            self.expanded = False
        self.status = status
        self.focus = next((i for i, state in enumerate(status) if not state), 0)
        if self.opened_pane is not None and not status[self.opened_pane]:
            self.focus = self.opened_pane
        self.example_title.setStringValue_("隐私与安全性  ›  " + PANES[self.focus][0])
        self.progress.setStringValue_(f"已开启 {status.count(True)} / 2")
        for state, (label, button), (symbol, name) in zip(status, self.rows, self.symbols):
            label.setStringValue_({True: "已授权", False: "待开启", None: "检测失败"}[state])
            label.setHidden_(state is False)
            label.setFrameOrigin_((208 if state is None else 304, button.frame().origin.y + (16 if state is None else 5)))
            label.setTextColor_(kit.NSColor.systemOrangeColor() if state is None else ACCENT)
            button.setEnabled_(state is not True)
            button.setHidden_(state is True)
            symbol.setImage_(image("checkmark.circle.fill" if state else name))
        for item in self.example_header:
            item.setHidden_(done)
        for item in self.normal:
            item.setHidden_(done or self.expanded)
        for item in self.extra:
            item.setHidden_(done or not self.expanded)
        for item in self.success:
            item.setHidden_(not done)
        self._pulse(self.expanded and not done)
        self.help.setHidden_(done)
        self.help.setTitle_("返回开关说明" if self.expanded else "列表里找不到 ZHERON？")
        self.dismiss.setTitle_("完成" if done else "稍后设置")
        self.restart_button.setHidden_(done)
        self.check.setHidden_(done)
        self.note.setStringValue_(
            "已开启但仍未生效？请保存工作后重启 ZHERON。" if self.focus == self.opened_pane == 1 else
            "如系统提示重启，请保存工作后点「退出并重新打开」。" if self.focus == 1 else
            "如需确认，请使用触控 ID 或 Mac 登录密码。"
        )
        self.hint.setHidden_(not done)
        self.dismiss.tone = "primary" if done else "quiet"
        self.dismiss.setContentTintColor_(kit.NSColor.whiteColor() if done else kit.NSColor.secondaryLabelColor())
        self.dismiss.setFrameOrigin_((318 if done else 12, 13))
        self.dismiss.setNeedsDisplay_(True)

    def _settings(self, index):
        self.opened_pane = index
        self._refresh(self.status)
        workspace = kit.NSWorkspace.sharedWorkspace()
        prefix = "x-apple.systempreferences:com.apple.preference.security?"
        if not workspace.openURL_(NSURL.URLWithString_(prefix + PANES[index][2])):
            workspace.openURL_(NSURL.URLWithString_(prefix + "Privacy"))
        self.panel.setFloatingPanel_(True)
        self.panel.setLevel_(kit.NSFloatingWindowLevel)
        NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.65, False, self._place_beside_settings)

    def _place_beside_settings(self, timer):
        if not self.panel.isVisible():
            return
        # Window geometry only. No screenshots or accessibility access required.
        frame = self.panel.screen().visibleFrame()
        bounds = settings_bounds()
        width, height = self.panel.frame().size
        x, y, fits = guide_position(frame, bounds, width, height)
        self.panel.setFrameOrigin_((x, y))
        # On small displays let Settings come to the front instead of covering its controls.
        if not fits:
            self.panel.setFloatingPanel_(False)
            self.panel.setLevel_(kit.NSNormalWindowLevel)

    def _build(self, bundle_url):
        style = (kit.NSWindowStyleMaskTitled | kit.NSWindowStyleMaskClosable
                 | kit.NSWindowStyleMaskFullSizeContentView)
        panel = kit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (428, 506)), style, kit.NSBackingStoreBuffered, False,
        )
        panel.setTitle_("ZHERON · 采集权限")
        panel.setTitleVisibility_(kit.NSWindowTitleHidden)
        panel.setTitlebarAppearsTransparent_(True)
        panel.setReleasedWhenClosed_(False)
        panel.setHidesOnDeactivate_(False)
        panel.setMovableByWindowBackground_(True)
        panel.center()
        view = glass_content(panel)
        self.surface = view
        self.actions = ZheronGuideActions.alloc().init()
        self.actions.guide = self

        def add(item, x, y, w, h):
            item.setFrame_(((x, y), (w, h)))
            view.addSubview_(item)
            return item

        def label(text, x, y, width, size=13, weight=0, color=None):
            field = kit.NSTextField.labelWithString_(text)
            field.setFont_(kit.NSFont.systemFontOfSize_weight_(size, weight))
            field.setTextColor_(color or kit.NSColor.labelColor())
            return add(field, x, y, width, size + 7)

        def button(title, x, y, width, action, primary=False):
            control = kit.NSButton.buttonWithTitle_target_action_(title, self.actions, action)
            if action == "toggleHelp:":
                control.setBordered_(False)
                control.setContentTintColor_(kit.NSColor.controlAccentColor())
            if primary:
                control.setBezelColor_(kit.NSColor.controlAccentColor())
            control.setFont_(kit.NSFont.systemFontOfSize_weight_(13, 0.23))
            return add(control, x, y, width, 32)

        def picture(name, x, y, size):
            icon = kit.NSImageView.alloc().init()
            icon.setImage_(image(name))
            icon.setImageScaling_(kit.NSImageScaleProportionallyUpOrDown)
            icon.setContentTintColor_(ACCENT)
            return add(icon, x, y, size, size)

        def box(x, y, w, h, radius, fill):
            item = GuideSurface.alloc().init()
            item.radius = radius
            item.fill = fill
            return add(item, x, y, w, h)

        secondary = kit.NSColor.secondaryLabelColor()
        frost = kit.NSColor.controlBackgroundColor().colorWithAlphaComponent_(0.48)
        inset = kit.NSColor.controlBackgroundColor().colorWithAlphaComponent_(0.7)
        app_icon = kit.NSWorkspace.sharedWorkspace().iconForFile_(bundle_url.path())
        label("千牛采集权限", 24, 440, 260, 23, 0.4)
        self.progress = label("", 316, 445, 90, 13, 0.23, ACCENT)
        self.progress.setAlignment_(kit.NSTextAlignmentRight)
        label("开启这两项权限，让 ZHERON 为你采集订单报表。", 24, 413, 388, 13, 0, secondary)

        box(20, 269, 388, 134, 16, frost)
        self.rows, self.symbols = [], []
        for index, (title, purpose, _) in enumerate(PANES):
            y = 350 - 64 * index
            box(34, y + 3, 34, 34, 9, TINT)
            name = ("accessibility", "display")[index]
            symbol = picture(name, 40, y + 9, 22)
            self.symbols.append((symbol, name))
            label(title, 78, y + 19, 125, 15, 0.35)
            label(purpose, 78, y - 3, 226, 12, 0, secondary)
            state = label("", 211, y + 19, 90, 13, 0.25, ACCENT)
            state.setAlignment_(kit.NSTextAlignmentCenter)
            control = button("打开设置…", 296, y + 4, 104, "openPane:", True)
            control.setAccessibilityLabel_("打开" + title + "设置")
            control.setTag_(index)
            self.rows.append((state, control))
        box(78, 336, 319, 1, 0, kit.NSColor.separatorColor())

        self.example_title = label("", 23, 233, 316, 13, 0.28)
        example = label("操作示意", 320, 233, 85, 11, 0, secondary)
        example.setAlignment_(kit.NSTextAlignmentRight)
        self.example_header = [self.example_title, example]

        def example_switch(small=False):
            switch = kit.NSSwitch.alloc().init()
            if small:
                switch.setControlSize_(kit.NSControlSizeSmall)
            switch.setState_(kit.NSControlStateValueOn)
            switch.setTarget_(self.actions)
            switch.setAction_("showExample:")
            switch.setAccessibilityLabel_("开关示意，点击前往系统设置")
            return switch

        self.toggle = example_switch()
        self.plus = button("＋", 28, 153, 36, "toggleHelp:")
        self.plus.setAccessibilityLabel_("显示添加应用的操作说明")
        preview = kit.NSImageView.imageViewWithImage_(app_icon)
        preview.setImageScaling_(kit.NSImageScaleProportionallyUpOrDown)
        self.normal = [
            box(20, 155, 388, 75, 13, frost),
            add(kit.NSImageView.imageViewWithImage_(app_icon), 32, 192, 28, 28),
            label("ZHERON", 67, 195, 135, 14, 0.22),
            add(self.toggle, 349, 192, 44, 28),
            box(32, 183, 364, 1, 0, kit.NSColor.separatorColor()),
            self.plus,
            label("−", 68, 159, 28, 15, 0, secondary),
            label("在系统设置中找到 ZHERON，打开右侧开关。", 23, 127, 382, 13, 0.25),
        ]
        view.addSubview_positioned_relativeTo_(self.plus, kit.NSWindowAbove, None)
        self.help = button("列表里找不到 ZHERON？", 106, 64, 216, "toggleHelp:")
        icon = ZheronDragIcon.alloc().init()
        icon.bundle_url = bundle_url
        icon.setImage_(app_icon)
        icon.setImageScaling_(kit.NSImageScaleProportionallyUpOrDown)
        icon.setToolTip_("按住并拖到系统设置的应用列表中")
        icon.setAccessibilityLabel_("可拖动的 ZHERON 应用图标")
        self.icon = icon
        self.extra = [
            box(20, 155, 388, 75, 13, frost),
            box(32, 166, 120, 52, 12, inset),
            add(preview, 36, 170, 44, 44),
            label("拖动我", 85, 182, 63, 13, 0.3, ACCENT),
            add(icon, 32, 165, 120, 54),
            picture("arrow.right", 164, 181, 22),
            box(200, 162, 194, 61, 10, inset),
            add(kit.NSImageView.imageViewWithImage_(app_icon), 211, 194, 22, 22),
            label("ZHERON", 239, 194, 92, 12, 0.22),
            add(example_switch(True), 345, 193, 40, 24),
            box(209, 188, 174, 1, 0, kit.NSColor.separatorColor()),
            label("＋", 212, 163, 26, 16, 0.35, kit.NSColor.controlAccentColor()),
            label("−", 242, 163, 24, 16, 0, secondary),
            label("把左侧图标拖到系统设置窗口的列表里，再打开开关。", 23, 128, 386, 13, 0.24),
            label("也可点系统列表下方的「＋」，在应用程序里选择 ZHERON。", 23, 106, 386, 12, 0, secondary),
        ]
        # Animate only the outline. The text, icon and drag hit area stay still.
        icon.setWantsLayer_(True)
        self.halo = Quartz.CALayer.layer()
        self.halo.setFrame_(((0, 0), (120, 54)))
        self.halo.setCornerRadius_(13)
        self.halo.setBorderColor_(TEAL.CGColor())
        self.halo.setBorderWidth_(1.6)
        self.halo.setBackgroundColor_(kit.NSColor.clearColor().CGColor())
        self.halo.setShadowColor_(TEAL.CGColor())
        self.halo.setShadowRadius_(6)
        self.halo.setShadowOffset_((0, 0))
        self.halo.setShadowOpacity_(0.65)
        self.halo.setOpacity_(0.8)
        icon.layer().setMasksToBounds_(False)
        icon.layer().addSublayer_(self.halo)
        self.note = label("", 23, 105, 384, 12, 0, secondary)
        self.normal.append(self.note)
        self.success = [
            picture("checkmark.circle.fill", 193, 185, 42),
            label("权限已就绪", 42, 144, 344, 18, 0.35),
            label("下次启动时将自动跳过此引导。", 42, 117, 344, 13, 0, secondary),
        ]
        for field in self.success[1:]:
            field.setAlignment_(kit.NSTextAlignmentCenter)
        self.hint = label("现在可以在「店铺采集」中采集千牛报表。", 24, 71, 382, 12, 0, secondary)
        self.hint.setAlignment_(kit.NSTextAlignmentCenter)
        box(20, 57, 388, 1, 0, kit.NSColor.separatorColor())

        def footer(title, action, x, width, tone, symbol=None):
            control = GuideButton.alloc().initWithFrame_(((x, 13), (width, 32)))
            control.tone = tone
            control.setTitle_(title)
            control.setTarget_(self.actions)
            control.setAction_(action)
            control.setBordered_(False)
            control.setFont_(kit.NSFont.systemFontOfSize_weight_(13, 0.25))
            control.setContentTintColor_(kit.NSColor.whiteColor() if tone == "primary" else kit.NSColor.labelColor())
            if symbol:
                control.setImage_(image(symbol))
                control.setImagePosition_(kit.NSImageLeft)
            view.addSubview_(control)
            return control

        self.dismiss = footer("稍后设置", "dismissGuide:", 12, 90, "quiet")
        self.check = footer("重新检测", "checkAgain:", 157, 108, "secondary", "arrow.clockwise")
        self.restart_button = footer("重启 ZHERON", "restartApp:", 275, 133, "primary", "power")
        self.panel = panel


TEAL = kit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.035, 0.45, 0.42, 1)
TINT = TEAL.colorWithAlphaComponent_(0.075)
ACCENT = kit.NSColor.colorWithName_dynamicProvider_(
    "ZheronTeal", lambda appearance: kit.NSColor.systemMintColor()
    if appearance.bestMatchFromAppearancesWithNames_([kit.NSAppearanceNameAqua, kit.NSAppearanceNameDarkAqua])
    == kit.NSAppearanceNameDarkAqua else TEAL,
)


def image(name):
    return kit.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)


def settings_bounds():
    apps = kit.NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.systempreferences")
    pids = {app.processIdentifier() for app in apps}
    windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or []
    for window in windows:
        if window.get("kCGWindowOwnerPID") in pids and window.get("kCGWindowLayer") == 0:
            b = window["kCGWindowBounds"]
            if b["Width"] > 350 and b["Height"] > 300:
                return b["X"], b["X"] + b["Width"]
    return None


def guide_position(frame, bounds, width, height):
    left = frame.origin.x + 12
    right = frame.origin.x + frame.size.width - width - 12
    y = frame.origin.y + max(0, (frame.size.height - height) / 2)
    if not bounds:
        return left, y, False
    start, end = bounds
    if end + 12 <= right:
        return end + 12, y, True
    if start - 12 >= left + width:
        return start - 12 - width, y, True
    return (left if start - left >= right + width - end else right), y, False


class ZheronGuideActions(kit.NSObject):
    def openPane_(self, sender):
        self.guide._settings(sender.tag())

    def showExample_(self, sender):
        sender.setState_(kit.NSControlStateValueOn)
        self.guide._settings(self.guide.focus)

    def toggleHelp_(self, sender):
        self.guide.expanded = not self.guide.expanded
        self.guide._refresh(self.guide.status)

    def dismissGuide_(self, sender):
        self.guide.panel.close()

    def checkAgain_(self, sender):
        self.guide._refresh(permission_status())

    def restartApp_(self, sender):
        self.guide.restart(sender)
