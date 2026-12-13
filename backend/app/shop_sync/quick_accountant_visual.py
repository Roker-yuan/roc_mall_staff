"""Visual fallback owns the complete export, password verification and download task."""

from __future__ import annotations

import logging
import re
import time
from types import SimpleNamespace

from app.shop_sync.macos_visual import MIN_CONFIDENCE, VisualWindow, date_key, ledger_stamp, text_key
from app import computer_use
from app.shop_sync.quick_accountant import QuickAccountantError

logger = logging.getLogger("staffdeck.shop_sync.quick_accountant_visual")


class VisualQuickAccountant:
    def __init__(self, owner, visual=None):
        self.owner = owner
        self.visual = visual or VisualWindow(owner)

    def phase(self, name):
        computer_use.step({
            "open_application": "识别千牛应用菜单", "open_installed_app": "我的应用 → 快计师",
            "filter_payment_dates": "筛选付款日期", "submit_export": "提交导出",
            "verify_and_wait_for_report": "等待新报表", "verify_export_password": "本机验证导出密码",
            "export_password_verified": "密码验证通过", "download_and_archive": "下载本次报表",
            "complete": "下载完成",
        }[name])
        logger.info("Mac 可视化采集 task=%s phase=%s", self.owner.request["runId"], name)

    @staticmethod
    def installed_card(frame):
        headings = [
            word for word in frame.words if word.reliable and text_key(word.text) == "我的应用"
            and word.x * frame.bounds[2] < 200 and word.y > 0.4
        ]
        if len(headings) != 1:
            return None
        heading = headings[0]
        cards = [
            word for word in frame.words if word.reliable
            and text_key(word.text).rstrip(".…") in ("快计师", "快计师财务")
            and -15 <= (word.x - heading.x) * frame.bounds[2] <= 520
            and 0 < (word.y - heading.y) * frame.bounds[3] < 360
        ]
        if len(cards) == 2 and abs(cards[0].x - cards[1].x) < 0.02 and abs(cards[0].y - cards[1].y) < 0.05:
            return max(cards, key=lambda word: word.y)
        return cards[0] if len(cards) == 1 else None

    def ready(self, *, already_opened=False):
        def signed_in():
            frame = self.visual.capture()
            if not frame.find("交易管理"):
                return False
            self.visual.check_shop(frame)
            return True

        if already_opened:
            self.owner._wait(signed_in, 20, "从我的应用打开快计师后未进入对应店铺工作台")
            return
        frame = self.visual.capture_apps()
        card = self.installed_card(frame)
        if not card:
            # The service-center tab can intercept hover. Activate the native workbench.
            workbench = self.owner.window.find(label="工作台", roles=("AXRadioButton",))
            if workbench and workbench.value not in ("1", "True"):
                workbench.press()
            center = self.owner.window.find(label="应用中心", roles=("AXButton",))
            if not center:
                raise QuickAccountantError("千牛未提供左下角应用中心")
            self.owner._make_control_visible(center)
            self.owner.driver.click_navigation(center, self.owner.window, hover=True)

            def panel_card():
                opened = self.visual.capture_apps()
                match = self.installed_card(opened)
                return (match, opened) if match else None

            opened = self.owner._wait(panel_card, 3)
            if not opened:
                self.owner.driver.click_navigation(center, self.owner.window)
                opened = self.owner._wait(
                    panel_card, 6, "千牛左下角「我的应用」未显示可操作的快计师入口",
                )
            card, frame = opened
        self.phase("open_installed_app")
        self.visual.click_word(
            card, frame, capture=self.visual.capture_apps, resolve=self.installed_card,
        )
        self.owner._wait(signed_in, 20, "从我的应用打开快计师后未进入对应店铺工作台")

    def navigate_orders(self, order_form, session):
        # Only reversible navigation. Export, password and download never go
        # through a model. Re-evaluate the page after every single click.
        aliases = ("订单列表", "订单查询", "交易订单", "订单明细")
        visited = set()
        for _ in range(4):
            frame = self.visual.capture()
            self.visual.check_shop(frame)
            if order_form(frame):
                return
            target = next((label for label in ("订单管理", "交易管理")
                           if label not in visited and frame.find(label)), None)
            if not target:
                choices = tuple(label for label in aliases if label not in visited and frame.find(label))
                if not choices or not session.model:
                    break
                session.checkpoint("视觉模型识别订单入口")
                try:
                    target = session.model(session.snapshot()["preview"], choices)
                except Exception:
                    raise QuickAccountantError("视觉模型不可用，未点击未确认的订单入口") from None
                if target not in choices:
                    break

            def decide(observed):
                self.visual.check_shop(observed)
                if order_form(observed):
                    return None
                word = observed.find(target)
                return (target, word.x, word.y, observed.bounds) if word else None

            def advanced(observed):
                return order_form(observed) or any(
                    name not in visited and observed.find(name) for name in ("订单管理", *aliases)
                )

            visited.add(target)
            def verify(observed):
                return advanced(observed) or self.owner._wait(lambda: advanced(self.visual.capture()), 12)

            if not session.execute("打开" + target, self.visual.capture, decide,
                                   lambda action: self.visual.click(action[0]), verify):
                break
        raise QuickAccountantError("未确认订单管理页面，请检查快计师菜单后补跑")

    def filtered(self):
        self.visual.check_shop()

        def order_form(frame):
            start, end = self.date_fields(frame)
            return start and end

        if session := computer_use.current():
            self.navigate_orders(order_form, session)
        elif not order_form(self.visual.capture()):
            self.visual.click("交易管理")

            def order_destination():
                observed = self.visual.capture()
                if order_form(observed):
                    return observed, None
                if item := observed.find("订单管理"):
                    return observed, item
                return None

            loaded, item = self.owner._wait(
                order_destination, 18, "快计师交易管理未显示订单入口或付款日期表单",
            )
            if item and not order_form(loaded):
                self.visual.click_word(item, loaded)
                self.owner._wait(
                    lambda: order_form(self.visual.capture()), 15,
                    "可视化采集未识别到订单管理的付款日期输入框",
                )
        frame = self.visual.capture()
        self.visual.check_shop(frame)
        for label in ("主订单", "付款时间"):
            selected = self.main_order_selected(frame) if label == "主订单" else frame.find(label)
            if not selected:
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
        for index, value in enumerate((self.owner.start, self.owner.end)):
            field = self.payment_field(index)

            def matches(observed):
                target = field(observed)
                return target and observed.value_at(target, value)

            if not matches(frame):
                for _ in range(2):
                    target = field(frame)
                    if not target:
                        raise QuickAccountantError("可视化采集未识别到付款日期输入框，未提交导出")
                    self.visual.fill(target, value, frame, resolve=field)
                    def confirmed():
                        observed = self.visual.capture()
                        return observed if matches(observed) else None

                    checked = self.owner._wait(confirmed, 4)
                    frame = checked or self.visual.capture()
                    if checked:
                        break
                else:
                    raise QuickAccountantError("可视化采集未确认付款日期输入，未提交导出")

        def verified_filter():
            observed = self.visual.capture()
            self.visual.check_shop(observed)
            start, end = self.date_fields(observed)
            return (
                start and end and observed.value_at(start, self.owner.start)
                and observed.value_at(end, self.owner.end) and self.main_order_selected(observed)
                and observed.find("付款时间")
            )

        self.owner._wait(verified_filter, 4, "可视化采集未确认完整付款日期，未提交导出")
        self.visual.click("筛选")
        time.sleep(1)
        self.owner._wait(verified_filter, 5, "筛选后付款日期发生变化，未提交导出")
        self.visual.click("导出")
        self.owner._wait(
            lambda: self.visual.capture().find("开始导出"),
            12,
            "可视化采集未确认订单导出窗口，未生成报表",
        )

    def payment_field(self, index):
        def resolve(frame):
            self.visual.check_shop(frame)
            fields = self.date_fields(frame)
            return fields[index] if all(fields) else None
        return resolve

    @staticmethod
    def main_order_selected(frame):
        anchor = frame.find("付款时间")
        if not anchor:
            return False
        row = [
            word for word in frame.words
            if 0 < anchor.x - word.x < 0.25 and abs(anchor.y - word.y) < 0.012
        ]
        selected = [word for word in row if word.reliable and text_key(word.text) == "主订单"]
        if selected:
            return len(selected) == 1
        # Vision can score the exact label lower when it groups it with the dropdown
        # arrow and help icon. Only use the grouped line to read the selected value.
        return sum(
            word.is_line
            and word.confidence >= 0.3
            and re.fullmatch(r"主订单\s*[vV~～⌄∨]\s*[②?？]?", word.text) is not None
            for word in row
        ) == 1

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
        fields = []
        for word in values:
            if not fields or abs(word.x - fields[-1].x) >= 0.015:
                fields.append(word)
            elif not word.is_line:
                fields[-1] = word
        values = fields
        if not start and values and (end or len(values) == 2):
            start = values[0]
        if not end and values and (start or len(values) == 2):
            end = values[-1]
        if start and end and start.x >= end.x:
            return None, None
        return start, end

    def report_entries(self, frame, *, include_pending=False):
        result = {}
        period = text_key(
            f"主订单_付款{self.owner.request['startDate']}至{self.owner.request['endDate']}_"
        )
        lines = [word for word in frame.words if word.is_line and word.confidence >= MIN_CONFIDENCE]
        submitted = frame.find("提交时间")
        completed = frame.find("完成时间")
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
            if not (key.startswith(text_key(self.owner.prefix)) and key.endswith(".xlsx")):
                key = None
            if submitted and completed and word.x < submitted.x < completed.x and word.y > submitted.y:
                receipt = ledger_stamp(lines, word, submitted, frame.bounds[3])
                finished = ledger_stamp(lines, word, completed, frame.bounds[3])
                if receipt and (finished or include_pending):
                    # The native save dialog confirms the complete original filename.
                    key = "submission:" + date_key(receipt)
            if key:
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
        def secure_input(opened):
            if not opened.find("数据导出二次验证"):
                return None
            self.visual.check_shop(opened)
            for label in ("__secure_export_input__", "请输入导出密码", "请输入密码"):
                if field := opened.find(label):
                    return field
            return None

        def secure_field():
            opened = self.visual.capture()
            field = secure_input(opened)
            return (field, opened) if field else None

        placeholder, frame = self.owner._wait(
            secure_field, 8, "无法可靠识别导出密码输入框，未输入密码",
        )
        def confirm(observed):
            if not observed.find("数据导出二次验证"):
                return None
            self.visual.check_shop(observed)
            button = observed.find("确定")
            cancel = observed.find("取消")
            if button and cancel and 0 < button.x - cancel.x < 0.10 and abs(cancel.y - button.y) < 0.03:
                return button
            return None

        self.phase("verify_export_password")
        self.visual.fill(placeholder, password, frame, secret=True, resolve=secure_input)
        self.visual.click("确定", resolve=confirm)
        self.owner._wait(
            lambda: not self.visual.capture().find("数据导出二次验证"),
            10,
            "快计师导出密码验证未通过，请更新店铺中保存的导出密码",
        )
        self.phase("export_password_verified")

    def export(self, password, *, already_opened=False):
        self.phase("open_application")
        self.ready(already_opened=already_opened)
        if not password:
            raise QuickAccountantError("请先在该店铺设置保存快计师导出密码")
        self.phase("filter_payment_dates")
        session = computer_use.current()
        paused = session.paused_seconds if session else 0
        self.filtered()
        before = set(self.report_entries(self.visual.capture(), include_pending=True))
        for label in ("合并至主订单", "不导出退款"):
            self.visual.click(label)
        self.visual.check_shop()
        self.phase("submit_export")

        def submit(frame):
            self.visual.check_shop(frame)
            if session and session.paused_seconds != paused:
                # A handoff can change filters behind the modal. If the dates
                # are obscured, do not assume the previous selection survived.
                start, end = self.date_fields(frame)
                if not (start and end and frame.value_at(start, self.owner.start)
                        and frame.value_at(end, self.owner.end) and self.main_order_selected(frame)
                        and frame.find("付款时间")):
                    raise computer_use.Interrupted("接管后无法核对付款日期，未提交导出")
            return frame.find("开始导出")

        self.visual.click("开始导出", resolve=submit)

        self.phase("verify_and_wait_for_report")

        def ready_report():
            self.password(password)
            frame = self.visual.capture()
            self.visual.check_shop(frame)
            names = {k: v for k, v in self.reports(frame).items() if k not in before}
            if len(names) > 1:
                raise QuickAccountantError("发现多份新报表，未下载不确定文件")
            return next(iter(names.items()), None)

        key, name = self.owner._wait(ready_report, 90, "可视化采集等待本任务新报表超时，可补跑继续等待")
        self.phase("download_and_archive")
        self.visual.check_shop()

        # Reuse native save panels, new-file fingerprints, Excel validation and the
        # worker's existing archive pipeline. No user file selection is involved.
        def press_link():
            frame = self.visual.capture()
            self.visual.check_shop(frame)
            def report_link(observed):
                self.visual.check_shop(observed)
                entry = self.report_entries(observed).get(key)
                return entry[1] if entry else None

            link = report_link(frame)
            if not link:
                raise QuickAccountantError("下载前无法核对本次生成的报表")
            self.visual.click_word(link, frame, resolve=report_link)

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
            self.owner._save(SimpleNamespace(name=name, press=press_link, expected_prefix=self.owner.prefix))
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
