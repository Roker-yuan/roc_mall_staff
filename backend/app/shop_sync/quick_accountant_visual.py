"""Visual fallback owns the complete export, password verification and download task."""

from __future__ import annotations

import json
import logging
import re
import time
from types import SimpleNamespace

from app.shop_sync.macos_visual import MIN_CONFIDENCE, VisualWindow, text_key
from app.shop_sync.quick_accountant import QuickAccountantError

logger = logging.getLogger(__name__)


class VisualQuickAccountant:
    def __init__(self, owner, visual=None):
        self.owner = owner
        self.visual = visual or VisualWindow(owner)

    def phase(self, name):
        logger.info("Mac 可视化采集 task=%s phase=%s", self.owner.request["runId"], name)

    def ready(self):
        for _ in range(5):
            frame = self.visual.capture()
            if frame.find("交易管理"):
                self.visual.check_shop(frame)
                return
            # Icon artwork and its caption can both OCR as 快计师. Prefer a unique
            # caption, rather than confusing two text boxes for two installed apps.
            cards = [
                w
                for w in frame.words
                if w.confidence >= MIN_CONFIDENCE
                and text_key(w.text).rstrip(".…") in ("快计师", "快计师财务")
            ]
            captions = [w for w in cards if text_key(w.text).endswith((".", "…"))]
            if len(captions) == 1:
                self.visual.click_word(captions[0], frame)
                time.sleep(1)
                continue
            if (
                len(cards) == 2
                and abs(cards[0].x - cards[1].x) < 0.04
                and abs(cards[0].y - cards[1].y) < 0.08
            ):
                self.visual.click_word(max(cards, key=lambda w: w.y), frame)
                time.sleep(1)
                continue
            entry = next(
                (
                    label
                    for label in ("快计师财务", "快计师", "前往我的应用", "我的应用")
                    if frame.find(label)
                ),
                None,
            )
            if not entry:
                # The service card caption may be truncated, but arbitrary prefix matching
                # is not allowed for other controls.
                cards = [
                    w
                    for w in frame.words
                    if w.confidence >= MIN_CONFIDENCE and text_key(w.text).rstrip(".…") == "快计师"
                ]
                if len(cards) == 1:
                    self.visual.click_word(cards[0], frame)
                else:
                    self.visual.click("服务")
            else:
                self.visual.click(entry)
            time.sleep(1)
        raise QuickAccountantError(
            "可视化采集未能打开快计师，已停止自动导航；请查看本机采集日志中的执行阶段"
        )

    def filtered(self):
        self.visual.check_shop()

        def order_form(frame):
            start, end = self.date_fields(frame)
            return frame.find("筛选") and (start or end)

        if not order_form(self.visual.capture()):
            self.visual.click("交易管理")
            if not order_form(self.visual.capture()):
                self.visual.click("订单管理")
        frame = self.visual.capture()
        self.visual.check_shop(frame)
        for label in ("主订单", "付款时间"):
            if not frame.find(label):
                alternatives = (
                    ("子订单",) if label == "主订单" else ("下单时间", "成交时间", "发货时间")
                )
                current = [name for name in alternatives if frame.find(name)]
                if len(current) != 1:
                    raise QuickAccountantError(f"可视化采集无法确定「{label}」筛选控件，未提交导出")
                self.visual.click(current[0])
                self.visual.click(label)
                frame = self.visual.capture()
                if not frame.find(label):
                    raise QuickAccountantError(f"可视化采集未保留「{label}」筛选，未提交导出")
        start, end = self.date_fields(frame)
        if not start or not end:
            raise QuickAccountantError("可视化采集未识别到付款日期输入框，未提交导出")
        self.visual.fill(start, self.owner.start, frame)
        frame = self.visual.capture()
        _, end = self.date_fields(frame)
        if not end:
            raise QuickAccountantError("付款结束日期输入框发生变化，未提交导出")
        self.visual.fill(end, self.owner.end, frame)
        checked = self.visual.capture()
        if not (
            checked.value_at(start, self.owner.start) and checked.value_at(end, self.owner.end)
        ):
            raise QuickAccountantError("可视化采集未确认完整付款日期，未提交导出")
        self.visual.check_shop(checked)
        self.visual.click("筛选")
        time.sleep(1)
        checked = self.visual.capture()
        if not (
            checked.value_at(start, self.owner.start)
            and checked.value_at(end, self.owner.end)
            and checked.find("主订单")
            and checked.find("付款时间")
        ):
            raise QuickAccountantError("筛选后付款日期发生变化，未提交导出")
        self.visual.click("导出")
        self.owner._wait(
            lambda: self.visual.capture().find("开始导出"),
            12,
            "可视化采集未确认订单导出窗口，未生成报表",
        )

    @staticmethod
    def date_fields(frame):
        start, end = frame.find("起始时间"), frame.find("结束时间")
        anchor = frame.find("付款时间")
        if not anchor:
            return None, None
        values = sorted(
            (
                word
                for word in frame.words
                if word.confidence >= MIN_CONFIDENCE
                and re.match(r"^(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}", word.text)
                and word.x > anchor.x
                and abs(word.y - anchor.y) < 0.025
            ),
            key=lambda word: word.x,
        )
        tokens = [word for word in values if not word.is_line]
        if tokens:
            values = tokens
        if not start and values and (end or len(values) == 2):
            start = values[0]
        if not end and values and (start or len(values) == 2):
            end = values[-1]
        if start and end and start.x >= end.x:
            return None, None
        return start, end

    def report_entries(self, frame):
        result = {}
        period = text_key(
            f"主订单_付款{self.owner.request['startDate']}至{self.owner.request['endDate']}_"
        )
        lines = [word for word in frame.words if word.is_line and word.confidence >= MIN_CONFIDENCE]
        for word in lines:
            name = word.text
            if not text_key(name).startswith(period):
                continue
            last = word
            for _ in range(5):
                if text_key(name).endswith(".xlsx"):
                    break
                following = sorted(
                    (
                        w
                        for w in lines
                        if abs(w.x - word.x) < 0.02
                        and 0.3 * last.height < w.y - last.y < 2.5 * last.height
                    ),
                    key=lambda w: w.y,
                )
                if not following:
                    break
                last = following[0]
                name += last.text
            key = text_key(name)
            if (
                word.confidence >= MIN_CONFIDENCE
                and key.startswith(text_key(self.owner.prefix))
                and key.endswith(".xlsx")
            ):
                if key in result:
                    raise QuickAccountantError("画面中有重复的报表链接，未下载不确定文件")
                result[key] = (name, word)
        return result

    def reports(self, frame):
        return {key: entry[0] for key, entry in self.report_entries(frame).items()}

    def password(self, password):
        frame = self.visual.capture()
        if not frame.find("数据导出二次验证"):
            return
        self.visual.check_shop(frame)
        if not password:
            raise QuickAccountantError("请先在该店铺设置保存快计师导出密码，再补跑自动采集")
        placeholder = next(
            (
                frame.find(label)
                for label in ("__secure_export_input__", "请输入导出密码", "请输入密码")
                if frame.find(label)
            ),
            None,
        )
        if not placeholder:
            raise QuickAccountantError(
                "无法可靠识别导出密码输入框，未输入密码；请检查可视化识别阶段"
            )
        self.visual.fill(placeholder, password, frame, secret=True)
        self.visual.click("确定")
        self.owner._wait(
            lambda: not self.visual.capture().find("数据导出二次验证"),
            10,
            "快计师导出密码验证未通过，请更新店铺中保存的导出密码",
        )

    def export(self, password):
        self.phase("open_application")
        self.ready()
        proof = {
            "mode": "visual",
            "run": self.owner.request["runId"],
            "shop": self.owner.shop,
            "start": self.owner.start,
            "end": self.owner.end,
        }
        saved = None
        try:
            saved = json.loads(self.owner.checkpoint.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if saved and all(saved.get(k) == v for k, v in proof.items()):
            before = set(saved["before"])
        else:
            frame = self.visual.capture()
            if frame.find("开始导出") or frame.find("数据导出二次验证"):
                raise QuickAccountantError("已有无法归属当前任务的导出弹窗，未重复提交导出")
            self.phase("filter_payment_dates")
            self.filtered()
            before = set(self.reports(self.visual.capture()))
            for label in ("合并至主订单", "不导出退款"):
                self.visual.click(label)
            self.visual.check_shop()
            temporary = self.owner.checkpoint.with_suffix(".tmp")
            temporary.write_text(json.dumps({**proof, "before": sorted(before)}), encoding="utf-8")
            temporary.replace(self.owner.checkpoint)
            self.phase("submit_export")
            self.visual.click("开始导出")

        self.phase("verify_and_wait_for_report")

        def ready_report():
            self.password(password)
            frame = self.visual.capture()
            self.visual.check_shop(frame)
            names = {k: v for k, v in self.reports(frame).items() if k not in before}
            if len(names) > 1:
                raise QuickAccountantError("发现多份新报表，未下载不确定文件")
            return next(iter(names.values()), None)

        name = self.owner._wait(ready_report, 90, "可视化采集等待本任务新报表超时，可补跑继续等待")
        self.phase("download_and_archive")
        self.visual.check_shop()

        # Reuse native save panels, new-file fingerprints, Excel validation and the
        # worker's existing archive pipeline. No user file selection is involved.
        def press_link():
            frame = self.visual.capture()
            self.visual.check_shop(frame)
            entry = self.report_entries(frame).get(text_key(name))
            if not entry:
                raise QuickAccountantError("下载前报表链接发生变化，未点击旧位置")
            self.visual.click_word(entry[1], frame)

        # OCR may insert spaces or wrap the filename. On disk, require the exact
        # shop/payment-period prefix and a NEW fingerprint after the clicked link.
        from app.shop_sync.quick_accountant_macos import fingerprint

        original_candidates = getattr(self.owner, "_download_candidates", None)
        self.owner._download_candidates = lambda _link: {
            path: fingerprint(path)
            for path in self.owner.downloads.glob("*.xlsx")
            if not path.is_symlink() and text_key(path.name).startswith(text_key(self.owner.prefix))
        }
        try:
            self.owner._save(SimpleNamespace(name=name, press=press_link))
        finally:
            if original_candidates is not None:
                self.owner._download_candidates = original_candidates
            else:
                del self.owner._download_candidates
        self.phase("complete")
        return {
            "status": "ok",
            "identity": self.owner.request["identity"],
            "filename": "report.xlsx",
        }
