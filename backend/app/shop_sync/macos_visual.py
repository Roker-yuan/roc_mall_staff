"""Local-only Qianniu window capture, Apple Vision OCR and process-scoped input."""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize

from app.shop_sync.quick_accountant import QuickAccountantError


def text_key(value):
    return re.sub(r"\s+", "", normalize("NFKC", value)).casefold()


def date_key(value):
    return re.sub(r"[-/:\s]", "", normalize("NFKC", value))


# Apple Vision's accurate CPU recognizer reports 0.5 even for the exact synthetic
# Chinese fixture on macOS. Keep its score unchanged; reliability comes from
# exact task values, unique targets, and a fresh agreeing capture before input.
MIN_CONFIDENCE = 0.5


UI_PHRASES = (
    "数据导出二次验证",
    "请输入数据导出密码",
    "请输入导出密码",
    "请输入密码",
    "合并至主订单",
    "不导出退款",
    "开始导出",
    "前往我的应用",
    "我的应用",
    "快计师财务",
    "快计师",
    "交易管理",
    "订单管理",
    "主订单",
    "子订单",
    "付款时间",
    "下单时间",
    "成交时间",
    "发货时间",
    "起始时间",
    "结束时间",
    "筛选",
    "导出",
    "确定",
    "服务",
)


def text_ranges(text):
    """Split OCR lines using exact Vision substring rectangles, not guessed glyph widths."""
    used, result = set(), []
    patterns = [
        r"(?<![\u4e00-\u9fffA-Za-z])"
        + r"\s*".join(re.escape(char) for char in label)
        + r"(?![\u4e00-\u9fffA-Za-z])"
        for label in sorted(UI_PHRASES, key=len, reverse=True)
    ]
    patterns += [
        r"(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}:\d{2}",
        r"主订单_付款[^\n]+?\.xlsx",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            positions = set(range(match.start(), match.end()))
            if used.intersection(positions):
                continue
            used.update(positions)
            if match.group() != text:
                result.append((match.start(), match.end(), match.group()))
    return result


@dataclass(frozen=True)
class Word:
    text: str
    confidence: float
    x: float
    y: float
    width: float
    height: float
    is_line: bool = True


@dataclass
class Frame:
    words: list[Word]
    bounds: tuple[float, float, float, float]

    def find(self, label):
        found = [
            w
            for w in self.words
            if w.confidence >= MIN_CONFIDENCE and text_key(w.text) == text_key(label)
        ]
        if len(found) > 1:
            raise QuickAccountantError(
                f"可视化采集发现多个「{label}」，未点击，请关闭重复面板后重试"
            )
        return found[0] if found else None

    def contains_shop(self, shop):
        # Accept only an exact shop header (or its exact subaccount prefix).
        def header(text):
            value = text_key(text).removeprefix("快计师").lstrip("|·")
            return value.removesuffix("开通企业功能").partition(":")[0]

        return any(
            w.confidence >= MIN_CONFIDENCE
            and w.x * self.bounds[2] >= 100
            and 40 <= w.y * self.bounds[3] <= 240
            and header(w.text) == text_key(shop)
            for w in self.words
        )

    def value_at(self, field, expected):
        line = sorted(
            (
                w
                for w in self.words
                if w.confidence >= MIN_CONFIDENCE
                and abs((w.y + w.height / 2) - (field.y + field.height / 2)) < 0.025
                and field.x - 0.015 <= w.x <= field.x + 0.14
            ),
            key=lambda w: w.x,
        )
        return date_key(expected) in date_key("".join(w.text for w in line))


def recognize(path: Path):
    import Vision
    from Foundation import NSURL

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_(["zh-Hans", "en-US"])
    request.setUsesLanguageCorrection_(False)
    request.setUsesCPUOnly_(True)
    request.setMinimumTextHeight_(0.004)  # Small desktop labels on large/Retina displays.
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(
        NSURL.fileURLWithPath_(str(path)), {}
    )
    ok, _ = handler.performRequests_error_([request], None)
    if not ok:
        raise QuickAccountantError("Mac 本机文字识别失败，未执行页面操作")
    words = []
    for observation in request.results() or ():
        candidates = observation.topCandidates_(1)
        if candidates:
            candidate, box = candidates[0], observation.boundingBox()
            words.append(
                Word(
                    str(candidate.string()),
                    float(candidate.confidence()),
                    box.origin.x,
                    1 - box.origin.y - box.size.height,
                    box.size.width,
                    box.size.height,
                )
            )
            text = str(candidate.string())
            for start, end, label in text_ranges(text):
                offset = len(text[:start].encode("utf-16-le")) // 2
                length = len(text[start:end].encode("utf-16-le")) // 2
                rectangle, error = candidate.boundingBoxForRange_error_((offset, length), None)
                if rectangle is not None and error is None:
                    b = rectangle.boundingBox()
                    words.append(
                        Word(
                            label,
                            float(candidate.confidence()),
                            b.origin.x,
                            1 - b.origin.y - b.size.height,
                            b.size.width,
                            b.size.height,
                            False,
                        )
                    )
    return words


def password_rectangle(label, width, height, pixel):
    """Find a complete empty/light input border to the right of the observed label."""
    unit = max(6, int(label.height * height))
    cy = int((label.y + label.height / 2) * height)
    left = int((label.x + label.width) * width)

    def border(x, y):
        if not (0 <= x < width and 0 <= y < height):
            return False
        values = pixel(x, y)
        return 0.65 <= min(values) and max(values) < 0.985 and max(values) - min(values) < 0.08

    boxes = []
    for x in range(left, min(width, left + 4 * unit)):
        if not border(x, cy):
            continue
        top = bottom = cy
        while top > cy - 3 * unit and border(x, top - 1):
            top -= 1
        while bottom < cy + 3 * unit and border(x, bottom + 1):
            bottom += 1
        if not 0.7 * unit <= bottom - top <= 4 * unit:
            continue
        for right in range(x + 4 * unit, min(width, x + 32 * unit)):
            if not border(right, cy):
                continue
            samples = [x + int((right - x) * i / 12) for i in range(1, 12)]
            tops = [
                y
                for y in range(max(0, top - unit // 2), top + 1)
                if sum(border(px, y) for px in samples) >= 9
            ]
            bottoms = [
                y
                for y in range(bottom, min(height, bottom + unit // 2 + 1))
                if sum(border(px, y) for px in samples) >= 9
            ]
            if tops and bottoms and 1.3 * unit <= max(bottoms) - min(tops) <= 4 * unit:
                box = (x, min(tops), right, max(bottoms))
                if not any(abs(old[0] - x) < 3 and abs(old[2] - right) < 3 for old in boxes):
                    boxes.append(box)
    if len(boxes) != 1:
        return None
    x, y, right, bottom = boxes[0]
    return Word(
        "__secure_export_input__",
        min(0.95, label.confidence),
        x / width,
        y / height,
        (right - x) / width,
        (bottom - y) / height,
        False,
    )


def add_password_input(path, words, bounds):
    frame = Frame(words, bounds)
    if not frame.find("数据导出二次验证"):
        return
    label = frame.find("请输入数据导出密码")
    if not label:
        return
    from AppKit import NSBitmapImageRep, NSColorSpace
    from Foundation import NSData

    bitmap = NSBitmapImageRep.alloc().initWithData_(NSData.dataWithContentsOfFile_(str(path)))
    if bitmap is None:
        return

    def pixel(x, y):
        color = bitmap.colorAtX_y_(x, y).colorUsingColorSpace_(NSColorSpace.deviceRGBColorSpace())
        return (color.redComponent(), color.greenComponent(), color.blueComponent())

    target = password_rectangle(label, bitmap.pixelsWide(), bitmap.pixelsHigh(), pixel)
    if target:
        words.append(target)


class VisualWindow:
    def __init__(self, owner):
        self.owner, self.driver = owner, owner.driver
        try:
            import Vision  # noqa: F401 - check the bundled local OCR bridge
        except ImportError as exc:
            raise QuickAccountantError("Mac 可视化采集组件缺失，请更新 StaffDeck") from exc
        if not self.driver.quartz.CGPreflightScreenCaptureAccess():
            request = getattr(self.driver.quartz, "CGRequestScreenCaptureAccess", None)
            if request:
                request()  # The OS asks the user; never bypass or change system consent.
            if not self.driver.quartz.CGPreflightScreenCaptureAccess():
                raise QuickAccountantError(
                    "可视化自动采集需要首次授权：macOS 系统设置 → 隐私与安全性 → 屏幕与系统音频录制，"
                    "允许 StaffDeck 后重启应用并补跑；授权后由程序自动操作千牛，无需手动导出"
                )

    def window_info(self):
        self.driver.assert_frontmost()
        q = self.driver.quartz
        pid = self.owner.application.processIdentifier()
        windows = q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionOnScreenOnly, 0) or ()
        # Match the already verified shop window, never another app or another shop window.
        ax = self.driver.ax
        _, position = ax.AXValueGetValue(self.owner.window.get("AXPosition"), 1, None)
        _, size = ax.AXValueGetValue(self.owner.window.get("AXSize"), 2, None)
        expected = (*position, *size)
        matches = []
        for window in windows:
            if (
                int(window.get(q.kCGWindowOwnerPID, -1)) != pid
                or window.get(q.kCGWindowLayer, 0) != 0
            ):
                continue
            b = window[q.kCGWindowBounds]
            bounds = tuple(float(b[k]) for k in ("X", "Y", "Width", "Height"))
            if all(abs(a - b) <= 2 for a, b in zip(expected, bounds)):
                matches.append((int(window[q.kCGWindowNumber]), bounds))
        if len(matches) != 1:
            raise QuickAccountantError("无法唯一确定当前店铺的千牛画面，未执行可视化点击")
        return matches[0]

    def capture(self):
        number, bounds = self.window_info()
        with TemporaryDirectory(prefix="staffdeck-vision-") as directory:
            path = Path(directory) / "window.png"
            result = subprocess.run(
                ["/usr/sbin/screencapture", "-x", "-o", "-l", str(number), str(path)],
                capture_output=True,
                timeout=12,
                check=False,
            )
            if result.returncode or not path.is_file():
                raise QuickAccountantError("无法读取千牛窗口画面，请检查 StaffDeck 屏幕录制权限")
            words = recognize(path)
            add_password_input(path, words, bounds)
        if self.window_info() != (number, bounds):
            raise QuickAccountantError("千牛窗口位置已变化，已停止本次点击，请补跑")
        return Frame(words, bounds)

    def click_word(self, word, frame):
        current = self.capture()
        matches = [
            candidate
            for candidate in current.words
            if candidate.confidence >= MIN_CONFIDENCE
            and text_key(candidate.text) == text_key(word.text)
            and abs(candidate.x - word.x) < 0.01
            and abs(candidate.y - word.y) < 0.01
        ]
        if current.bounds != frame.bounds or len(matches) != 1:
            raise QuickAccountantError("点击前千牛画面已变化，未使用旧位置操作")
        word, frame = matches[0], current
        _, bounds = self.window_info()
        if bounds != frame.bounds or word.confidence < MIN_CONFIDENCE:
            raise QuickAccountantError("千牛画面已变化或识别不确定，未执行点击")
        x, y, width, height = bounds
        point = (x + (word.x + word.width / 2) * width, y + (word.y + word.height / 2) * height)
        if not (x < point[0] < x + width and y < point[1] < y + height):
            raise QuickAccountantError("识别位置超出店铺窗口，未执行点击")
        q = self.driver.quartz
        for kind in (q.kCGEventLeftMouseDown, q.kCGEventLeftMouseUp):
            self.driver.assert_frontmost()
            event = q.CGEventCreateMouseEvent(None, kind, point, q.kCGMouseButtonLeft)
            if event is None:
                raise QuickAccountantError("无法创建千牛可视化输入事件")
            q.CGEventSetFlags(event, 0)
            q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, 1)
            q.CGEventPostToPid(self.owner.application.processIdentifier(), event)

    def click(self, label, seconds=10):
        deadline = time.monotonic() + seconds
        while True:
            frame = self.capture()
            if word := frame.find(label):
                self.click_word(word, frame)
                time.sleep(0.4)
                return
            if time.monotonic() >= deadline:
                raise QuickAccountantError(f"可视化采集未识别到「{label}」，未继续操作")
            time.sleep(0.5)

    def fill(self, field, value, frame, *, secret=False):
        if secret:
            frame = self.capture()
            self.check_shop(frame)
            if not frame.find("数据导出二次验证"):
                raise QuickAccountantError("导出验证窗口发生变化，未输入密码")
        self.click_word(field, frame)
        self.driver.key(0, command=True)
        if not secret and re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", value):
            self.driver.type_date(value)
        else:
            self.driver.type_text(value)
        self.driver.key(48)
        if not secret:
            self.driver.key(53)
        time.sleep(0.4)

    def check_shop(self, frame=None):
        if not (frame or self.capture()).contains_shop(self.owner.request["shopName"]):
            raise QuickAccountantError("可视化识别无法核对完整店铺名称，未输入密码或提交导出")
