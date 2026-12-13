"""Reusable, window-scoped Mac gestures for trusted desktop workflows."""
import time

from app.computer_use import Interrupted, current


class WindowGestures:
    """Accept live AX controls only. Never accept coordinates from a model."""

    def _point(self, control):
        session = current()
        if not session or str(self.application.bundleIdentifier()) not in session.app_names:
            raise Interrupted("当前任务未授权此应用")
        self.assert_frontmost()
        if control.driver is not self or control.get("AXWindow") != self.target_window:
            raise Interrupted("控件不属于当前授权窗口")
        x, y, width, height = self.rectangle(control)
        point = (x + width / 2, y + height / 2)
        if width <= 0 or height <= 0 or self.hit(point) != control.ref:
            raise Interrupted("目标控件已变化或被遮挡")
        return point

    def scroll(self, control, lines):
        if type(lines) is not int or not 1 <= abs(lines) <= 12:
            raise ValueError("每次滚动 1 至 12 行")
        q = self.quartz
        point = self._point(control)
        event = q.CGEventCreateScrollWheelEvent(None, q.kCGScrollEventUnitLine, 1, lines)
        if event is None:
            raise Interrupted("无法创建滚动事件")
        q.CGEventSetLocation(event, point)
        q.CGEventPostToPid(self.application.processIdentifier(), event)

    def double_click(self, control):
        point = self._point(control)
        for count in (1, 2):
            if self._point(control) != point:
                raise Interrupted("双击目标已移动")
            self._gesture(point, point, count=count)

    def drag(self, source, destination):
        start, end = self._point(source), self._point(destination)
        if start == end or start != self._point(source) or end != self._point(destination):
            raise Interrupted("拖动目标不稳定")
        self._gesture(start, end, count=1)

    def _gesture(self, start, end, *, count):
        q = self.quartz
        pid = self.application.processIdentifier()

        def event(kind, point):
            value = q.CGEventCreateMouseEvent(None, kind, point, q.kCGMouseButtonLeft)
            if value is None:
                raise Interrupted("无法创建窗口操作事件")
            q.CGEventSetFlags(value, 0)
            q.CGEventSetIntegerValueField(value, q.kCGMouseEventClickState, count)
            return value

        release = event(q.kCGEventLeftMouseUp, start)
        q.CGEventPostToPid(pid, event(q.kCGEventLeftMouseDown, start))
        try:
            if start != end:
                for index in range(1, 13):
                    self.assert_frontmost()
                    point = tuple(a + (b - a) * index / 12 for a, b in zip(start, end))
                    if self.hit(point) is None:
                        raise Interrupted("拖动路径已离开授权应用")
                    q.CGEventPostToPid(pid, event(q.kCGEventLeftMouseDragged, point))
                    q.CGEventSetLocation(release, point)
                    time.sleep(.016)
        finally:
            q.CGEventPostToPid(pid, release)
