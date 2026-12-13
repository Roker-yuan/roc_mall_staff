"""Local-only Qianniu window capture, Apple Vision OCR and process-scoped input."""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from unicodedata import normalize

from app import computer_use
from app.shop_sync.quick_accountant import QuickAccountantError


def text_key(value):
    return re.sub(r"\s+", "", normalize("NFKC", value)).casefold()


def date_key(value):
    return re.sub(r"[-/:\s]", "", normalize("NFKC", value))


# Apple Vision's accurate CPU recognizer reports 0.5 even for the exact synthetic
# Chinese fixture on macOS. Keep its score unchanged; reliability comes from
# exact task values, unique targets, and a fresh agreeing capture before input.
MIN_CONFIDENCE = 0.5
LEDGER_DAY = r"20\d{2}[-/]\d{2}[-/]\d{2}"
LEDGER_CLOCK = r"\d{2}:\d{2}:\d{2}"
LEDGER_TIMESTAMP = re.compile(rf"{LEDGER_DAY}\s+{LEDGER_CLOCK}")


UI_PHRASES = (
    "数据导出二次验证",
    "请输入数据导出密码",
    "请输入导出密码",
    "请输入密码",
    "合并至主订单",
    "不导出退款",
    "开始导出",
    "导出主订单",
    "前往我的应用",
    "我的应用",
    "快计师财务",
    "快计师",
    "交易管理",
    "订单管理",
    "订单查询",
    "订单列表",
    "交易订单",
    "订单明细",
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
    scoped_control: bool = False

    @property
    def reliable(self):
        return self.confidence >= MIN_CONFIDENCE or self.scoped_control


@dataclass
class Frame:
    words: list[Word]
    bounds: tuple[float, float, float, float]

    def find(self, label):
        found = [
            w
            for w in self.words
            if w.reliable and text_key(w.text) == text_key(label)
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
                and field.x - 0.015 <= w.x <= field.x + 0.025
            ),
            key=lambda w: w.x,
        )
        return date_key(expected) in date_key("".join(w.text for w in line))


def recognize(path: Path, *, region=None):
    import Vision
    from Foundation import NSURL

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_(["zh-Hans", "en-US"])
    request.setUsesLanguageCorrection_(False)
    request.setUsesCPUOnly_(True)
    request.setMinimumTextHeight_(0.004)  # Small desktop labels on large/Retina displays.
    url = NSURL.fileURLWithPath_(str(path))
    x, y, width, height = region or (0, 0, 1, 1)
    if region:
        import Quartz

        source = Quartz.CGImageSourceCreateWithURL(url, None)
        image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
        image_width, image_height = Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)
        crop = Quartz.CGImageCreateWithImageInRect(image, Quartz.CGRectMake(
            x * image_width, y * image_height, width * image_width, height * image_height,
        ))
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(crop, {})
    else:
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, {})

    def word(text, confidence, box, is_line=True):
        return Word(
            text, confidence, x + box.origin.x * width,
            y + (1 - box.origin.y - box.size.height) * height,
            box.size.width * width, box.size.height * height, is_line,
        )

    ok, _ = handler.performRequests_error_([request], None)
    if not ok:
        raise QuickAccountantError("Mac 本机文字识别失败，未执行页面操作")
    words = []
    for observation in request.results() or ():
        candidates = observation.topCandidates_(1)
        if candidates:
            candidate, box = candidates[0], observation.boundingBox()
            words.append(word(str(candidate.string()), float(candidate.confidence()), box))
            text = str(candidate.string())
            for start, end, label in text_ranges(text):
                offset = len(text[:start].encode("utf-16-le")) // 2
                length = len(text[start:end].encode("utf-16-le")) // 2
                rectangle, error = candidate.boundingBoxForRange_error_((offset, length), None)
                if rectangle is not None and error is None:
                    words.append(word(label, float(candidate.confidence()), rectangle.boundingBox(), False))
    return words


def payment_field_words(path, frame, expected=("", "")):
    anchors = [
        word for word in frame.words if word.reliable and text_key(word.text) == "付款时间"
    ]
    if len(anchors) != 1:
        return []
    payment = anchors[0]
    _, _, width, height = frame.bounds
    fields = []
    for offset, placeholder, value in zip((76, 238), ("起始时间", "结束时间"), expected):
        found = None
        for dx, dy, crop_width, crop_height in ((0, -8, 150, 34), (4, -9, 144, 34), (14, -12, 145, 43)):
            x = payment.x + (offset + dx) / width
            y = payment.y + dy / height
            w, h = crop_width / width, crop_height / height
            if not (0 <= x < x + w <= 1 and 0 <= y < y + h <= 1):
                continue
            candidates = [
                word for word in recognize(path, region=(x, y, w, h))
                if word.reliable and (
                    text_key(word.text) == placeholder or LEDGER_TIMESTAMP.fullmatch(word.text.strip())
                )
            ]
            if len(candidates) != 1:
                continue
            candidate = candidates[0]
            found = found or candidate
            if not value or text_key(candidate.text) == placeholder or date_key(candidate.text) == date_key(value):
                found = candidate
                break
        if found:
            fields.append(found)
    return fields


def order_controls(path, frame):
    """Read small order controls in the area below the verified payment filter."""
    reliable_labels = {text_key(word.text) for word in frame.words if word.reliable}
    if reliable_labels.intersection(("导出主订单", "开始导出")):
        return []
    anchors = [word for word in frame.words if word.reliable and text_key(word.text) == "付款时间"]
    if len(anchors) != 1:
        return []
    payment = anchors[0]
    order = [
        word for word in frame.words
        if word.is_line and text_key(word.text).startswith(("主订单", "子订单"))
        and abs(word.y - payment.y) < 0.012 and 0 < payment.x - word.x < 0.15
    ]
    if len(order) != 1:
        return []
    labels = {"筛选", "导出"} - reliable_labels
    if not labels:
        return []
    origin = order[0]
    # Quantize the crop margins so small OCR shifts do not change token segmentation.
    x, y = round(max(0, origin.x - 0.03), 2), round(origin.y + 0.05, 2)
    if x + 0.14 > 1 or y + 0.14 > 1:
        return []
    controls = []
    crop = recognize(path, region=(x, y, 0.14, 0.14))
    for label in ("筛选", "导出"):
        if label not in labels:
            continue

        def matching(words):
            return [
                word for word in words if word.confidence >= 0.3 and text_key(word.text) == label
                and abs(word.x - origin.x) < 0.03
            ]

        matches = matching(crop)
        if not matches and label == "导出":
            # Exclude the neighboring action labels so Vision segments the export link.
            matches = matching(recognize(
                path, region=(round(max(0, origin.x - 0.018), 2), y + 0.02, 0.05, 0.07),
            ))
            if not matches:
                filters = [
                    word for word in (*frame.words, *controls)
                    if word.reliable and text_key(word.text) == "筛选"
                    and abs(word.x - origin.x) < 0.03 and word.y > origin.y
                ]
                if len(filters) == 1:
                    _, _, width, height = frame.bounds
                    region = (
                        max(0, origin.x - 2 / width), filters[0].y + 29 / height,
                        46 / width, 27 / height,
                    )
                    if region[0] + region[2] <= 1 and region[1] + region[3] <= 1:
                        matches = matching(recognize(path, region=region))
        if len(matches) == 1:
            controls.append(replace(matches[0], scoped_control=True))
    return controls


def export_options(path, frame):
    start = [w for w in frame.words if w.reliable and text_key(w.text) == "开始导出"]
    if len(start) != 1:
        return []
    button = start[0]
    _, _, width, height = frame.bounds
    x, y = max(0, button.x - 100 / width), max(0, button.y - 245 / height)
    region = (x, y, min(1 - x, 538 / width), min(1 - y, 210 / height))
    labels = {"合并至主订单", "不导出退款"} - {
        text_key(word.text) for word in frame.words if word.reliable
    }
    crop = recognize(path, region=region)
    headings = [
        w for w in crop
        if w.reliable and text_key(w.text) == "导出主订单"
    ] or [
        w for w in frame.words
        if text_key(w.text) == "导出主订单" and w.confidence >= 0.3
        and 0 < button.y - w.y < 0.38 and abs(button.x - w.x) < 0.09
    ]
    if len(headings) != 1:
        return []
    title = headings[0]
    options = []
    if not any(w.reliable and text_key(w.text) == "导出主订单" for w in frame.words):
        options.append(replace(title, scoped_control=True))
    for label in labels:
        matches = [
            w for w in crop
            if w.confidence >= 0.3 and text_key(w.text) == label and title.y < w.y < button.y
        ]
        if len(matches) == 1:
            options.append(replace(matches[0], scoped_control=True))
    return options


def ledger_stamp(words, row, column, height):
    in_column = [
        word for word in words
        if word.is_line and word.reliable and abs(word.x - column.x) < 0.018
    ]
    on_row = [word for word in in_column if abs(word.y - row.y) < 0.012]
    times = {word.text.strip() for word in on_row if LEDGER_TIMESTAMP.fullmatch(word.text.strip())}
    for day in on_row:
        if not re.fullmatch(LEDGER_DAY, day.text.strip()):
            continue
        clocks = [
            word.text.strip() for word in in_column
            if 5 < (word.y - day.y) * height < 34 and re.fullmatch(LEDGER_CLOCK, word.text.strip())
        ]
        if len(clocks) == 1:
            times.add(f"{day.text.strip()} {clocks[0]}")
    normalized = {date_key(value): value for value in times}
    return next(iter(normalized.values())) if len(normalized) == 1 else None


def ledger_timestamps(path, frame, period):
    submitted, completed = frame.find("提交时间"), frame.find("完成时间")
    if not submitted or not completed or submitted.x >= completed.x:
        return []
    recovered = []
    height = frame.bounds[3]
    for row in frame.words:
        if not (
            row.is_line and row.reliable and text_key(row.text).startswith(period)
            and row.x < submitted.x and row.y > submitted.y
        ):
            continue

        missing = [
            column for column in (submitted, completed)
            if not ledger_stamp(frame.words, row, column, height)
        ]
        if not missing:
            continue
        x, y = max(0, submitted.x - 0.01), max(0, row.y - 13 / height)
        width, crop_height = min(1 - x, completed.x - x + 0.058), min(1 - y, 52 / height)
        crop = recognize(path, region=(x, y, width, crop_height))
        for column in missing:
            timestamp = ledger_stamp(crop, row, column, height)
            if not timestamp:
                continue
            existing = next(
                (word for word in crop if word.is_line and word.text.strip() == timestamp),
                None,
            )
            recovered.append(existing or Word(timestamp, MIN_CONFIDENCE, column.x, row.y, 0, 0))
    return recovered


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
    title = frame.find("数据导出二次验证")
    if not title:
        return
    cancel = frame.find("取消")
    _, _, width, height = bounds
    if not cancel:
        x, y = title.x + 430 / width, title.y + 132 / height
        w, h = 240 / width, 63 / height
        if x + w <= 1 and y + h <= 1:
            row = recognize(path, region=(x, y, w, h))
            pairs = [
                (left, right) for left in row for right in row
                if left.reliable and text_key(left.text) == "取消"
                and right.reliable and text_key(right.text) == "确定"
                and 0 < (right.x - left.x) * width < 140
                and abs(right.y - left.y) * height < 12
            ]
            if len(pairs) == 1:
                cancel, confirm = pairs[0]
                words.append(cancel)
                if not frame.find("确定"):
                    words.append(confirm)
    if cancel and not frame.find("确定") and 0 < cancel.y - title.y < 0.3:
        for x_offset, y_offset, crop_width, crop_height in (
            (54, -9, 50, 33),
            (-18, -12, 175, 52),
        ):
            x, y = cancel.x + x_offset / width, cancel.y + y_offset / height
            w, h = crop_width / width, crop_height / height
            if not (0 <= x < x + w <= 1 and 0 <= y < y + h <= 1):
                continue
            candidates = [
                word for word in recognize(path, region=(x, y, w, h))
                if word.confidence >= 0.3 and text_key(word.text) == "确定"
                and cancel.x < word.x and abs(cancel.y - word.y) < 0.022
            ]
            if len(candidates) == 1:
                words.append(replace(candidates[0], scoped_control=True))
                break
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


def close_glyph(pixel, width, height):
    """Find the two diagonal strokes in the right end of a native tab."""
    matches = []
    for row in range(-10, 11):
        y = row / 2
        for column in range(12, min(68, int(width * 2) - 12)):
            x = column / 2
            offsets = (-2.5, -1.5, 0, 1.5, 2.5)
            diagonal = [pixel(x + step, y + direction * step) for direction in (-1, 1) for step in offsets]
            axes = [pixel(x + step, y) for step in (-4, 4)] + [
                pixel(x, y + step) for step in (-4, 4)
            ]
            background = median(axes)
            if max(axes) - min(axes) > 0.16:
                continue
            for polarity in (-1, 1):
                contrast = [polarity * (value - background) for value in diagonal]
                if sum(value > 0.23 for value in contrast) >= 8:
                    matches.append((sum(contrast), x, y))
    if not matches:
        return None
    _, x, y = max(matches)
    if any(abs(x - cx) > 3 or abs(y - cy) > 3 for _, cx, cy in matches):
        return None
    return width - x, height / 2 + y


class VisualWindow:
    def __init__(self, owner):
        self.owner, self.driver = owner, owner.driver
        try:
            import Vision  # noqa: F401 - check the bundled local OCR bridge
        except ImportError as exc:
            raise QuickAccountantError("Mac 可视化采集组件缺失，请更新 ZHERON") from exc
        if not self.driver.quartz.CGPreflightScreenCaptureAccess():
            request = getattr(self.driver.quartz, "CGRequestScreenCaptureAccess", None)
            if request:
                request()  # The OS asks the user; never bypass or change system consent.
            if not self.driver.quartz.CGPreflightScreenCaptureAccess():
                raise QuickAccountantError(
                    "可视化自动采集需要首次授权：macOS 系统设置 → 隐私与安全性 → 屏幕与系统音频录制，"
                    "允许 ZHERON 后重启应用并补跑；授权后由程序自动操作千牛，无需手动导出"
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

    @staticmethod
    def capture_window(number, path):
        result = subprocess.run(
            ["/usr/sbin/screencapture", "-x", "-o", "-l", str(number), str(path)],
            capture_output=True,
            timeout=12,
            check=False,
        )
        if result.returncode or not path.is_file():
            raise QuickAccountantError("无法读取千牛窗口画面，请检查 ZHERON 屏幕录制权限")

    def capture(self):
        computer_use.step(None)
        number, bounds = self.window_info()
        with TemporaryDirectory(prefix="staffdeck-vision-") as directory:
            path = Path(directory) / "window.png"
            self.capture_window(number, path)
            words = recognize(path)
            expected = (
                f"{self.owner.request['startDate']} 00:00:00", f"{self.owner.request['endDate']} 23:59:59",
            )
            for field in payment_field_words(path, Frame(words, bounds), expected):
                words = [
                    word for word in words
                    if not (
                        abs(word.x - field.x) < 0.02 and abs(word.y - field.y) < 0.018
                        and (text_key(word.text) in {"起始时间", "结束时间"}
                             or LEDGER_TIMESTAMP.fullmatch(word.text.strip()))
                    )
                ]
                words.append(field)
            words.extend(order_controls(path, Frame(words, bounds)))
            words.extend(export_options(path, Frame(words, bounds)))
            add_password_input(path, words, bounds)
            period = text_key(
                f"主订单_付款{self.owner.request['startDate']}至{self.owner.request['endDate']}_"
            )
            words.extend(ledger_timestamps(path, Frame(words, bounds), period))
        if self.window_info() != (number, bounds):
            raise QuickAccountantError("千牛窗口位置已变化，已停止本次点击，请补跑")
        frame = Frame(words, bounds)
        if session := computer_use.current():
            session.observe(frame, UI_PHRASES)
        return frame

    def close_tab(self, tab):
        from AppKit import NSBitmapImageRep, NSColorSpace
        from Foundation import NSData

        number, bounds = self.window_info()
        tx, ty, tw, th = rectangle = self.driver.rectangle(tab)
        wx, wy, ww, wh = bounds
        if not (26 <= tw <= ww and 20 <= th <= 80 and wx <= tx and wy <= ty
                and tx + tw <= wx + ww and ty + th <= wy + wh):
            raise QuickAccountantError("无法核对快计师页签位置")
        with TemporaryDirectory(prefix="staffdeck-vision-") as directory:
            path = Path(directory) / "tabs.png"
            self.capture_window(number, path)
            bitmap = NSBitmapImageRep.imageRepWithData_(NSData.dataWithContentsOfFile_(str(path)))
            if bitmap is None:
                raise QuickAccountantError("无法读取千牛页签画面")
            rgb = NSColorSpace.deviceRGBColorSpace()
            sx, sy = bitmap.pixelsWide() / ww, bitmap.pixelsHigh() / wh

            def pixel(x, y):
                return bitmap.colorAtX_y_(
                    round((tx + tw - wx - x) * sx), round((ty + th / 2 - wy + y) * sy),
                ).colorUsingColorSpace_(rgb).redComponent()

            point = close_glyph(pixel, tw, th)
        if not point or self.window_info() != (number, bounds) or self.driver.rectangle(tab) != rectangle:
            raise QuickAccountantError("未识别到快计师页签的关闭按钮")
        self.driver.pointer((tx + point[0], ty + point[1]), expected=tab.ref)

    def capture_apps(self):
        computer_use.step(None)
        number, bounds = self.window_info()
        q = self.driver.quartz
        above_main = q.CGWindowListCopyWindowInfo(
            q.kCGWindowListOptionOnScreenAboveWindow, number,
        ) or ()
        x, y, width, height = bounds
        pid = self.owner.application.processIdentifier()
        with TemporaryDirectory(prefix="staffdeck-vision-") as directory:
            path = Path(directory) / "apps.png"
            popups = []
            for window in above_main:
                if int(window.get(q.kCGWindowOwnerPID, -1)) != pid:
                    continue
                b = window[q.kCGWindowBounds]
                bx, by, bw, bh = (float(b[k]) for k in ("X", "Y", "Width", "Height"))
                if not (
                    x <= bx < x + min(140, width / 4)
                    and y + height / 3 < by < y + height
                    and 100 <= bw <= min(660, width)
                    and 75 <= bh <= min(550, height)
                    and bx + bw <= x + width and by + bh <= y + height + 2
                ):
                    continue
                popup_id = int(window[q.kCGWindowNumber])
                self.capture_window(popup_id, path)
                popup = recognize(path)
                path.unlink()
                if not any(text_key(word.text) == "我的应用" for word in popup):
                    continue
                popups.append([
                    replace(
                        word, x=(bx - x + word.x * bw) / width, y=(by - y + word.y * bh) / height,
                        width=word.width * bw / width, height=word.height * bh / height,
                    )
                    for word in popup
                ])
            if len(popups) > 1:
                raise QuickAccountantError("千牛显示多个「我的应用」面板，未点击")
            if popups:
                words = popups[0]
            else:
                self.capture_window(number, path)
                region = (0, 0.4, min(0.55, 690 / width), 0.6)
                words = recognize(path, region=region)
        if self.window_info() != (number, bounds):
            raise QuickAccountantError("千牛窗口位置已变化，已停止本次点击，请补跑")
        frame = Frame(words, bounds)
        if session := computer_use.current():
            session.observe(frame, UI_PHRASES)
        return frame

    def click_word(self, word, frame, *, capture=None, resolve=None):
        computer_use.step(None)
        capture = capture or self.capture
        if resolve is None:
            label = word.text
            resolve = lambda observed: observed.find(label)
        previous = (word, frame.bounds)
        for _ in range(5):
            current = capture()
            candidate = resolve(current)
            if candidate and candidate.reliable:
                if previous:
                    prior, prior_bounds = previous
                    if (
                        current.bounds == prior_bounds
                        and abs(candidate.x - prior.x) < 0.01
                        and abs(candidate.y - prior.y) < 0.01
                        and self.window_info()[1] == current.bounds
                    ):
                        word, bounds = candidate, current.bounds
                        break
                previous = (candidate, current.bounds)
            else:
                previous = None
            time.sleep(0.25)
        else:
            raise QuickAccountantError("千牛画面持续变化，未能重新定位当前操作")
        x, y, width, height = bounds
        point = (x + (word.x + word.width / 2) * width, y + (word.y + word.height / 2) * height)
        if not (x < point[0] < x + width and y < point[1] < y + height):
            raise QuickAccountantError("识别位置超出店铺窗口，未执行点击")
        self.driver.pointer(point)

    def click(self, label, seconds=10, *, resolve=None):
        resolver = resolve or (lambda frame: frame.find(label))
        session = computer_use.current()
        deadline = time.monotonic() + seconds - (session.paused_seconds if session else 0)
        while True:
            computer_use.step(None)
            frame = self.capture()
            if word := resolver(frame):
                self.click_word(word, frame, resolve=resolver)
                time.sleep(0.4)
                return
            if time.monotonic() - (session.paused_seconds if session else 0) >= deadline:
                raise QuickAccountantError(f"可视化采集未识别到「{label}」，未继续操作")
            time.sleep(0.5)

    def fill(self, field, value, frame, *, secret=False, resolve=None):
        self.click_word(field, frame, resolve=resolve)
        self.driver.key(0, command=True)
        if not secret and re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", value):
            self.driver.type_date(value)
            return
        else:
            self.driver.type_text(value)
        if not secret:
            self.driver.key(48)
            self.driver.key(53)
        time.sleep(0.4)

    def check_shop(self, frame=None):
        if not (frame or self.capture()).contains_shop(self.owner.request["shopName"]):
            raise QuickAccountantError("可视化识别无法核对完整店铺名称，未输入密码或提交导出")
