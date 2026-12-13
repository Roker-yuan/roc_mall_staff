"""Process-local desktop sessions. Only registered workflows can issue actions."""
from __future__ import annotations

import logging
import time
from threading import Condition, Lock, local

logger = logging.getLogger("staffdeck.shop_sync.computer_use")
_sessions = {}
_lock = Lock()
_current = local()


class Interrupted(Exception):
    """Never retry or switch drivers after a control interruption."""


def current():
    return getattr(_current, "session", None)


def lookup(tenant, run):
    with _lock:
        return _sessions.get((tenant, run))


def step(label):
    if session := current():
        session.checkpoint(label)


def guard():
    if session := current():
        session.check()


class DesktopSession:
    def __init__(self, tenant, run, app_names, *, timeout=300):
        self.key = tenant, run
        self.app_names = frozenset(app_names)
        self.timeout = timeout
        self.condition = Condition()
        self.state = "running"
        self.events = []
        self.preview = []
        self.ended = False
        self.model = None
        self.on_resume = None
        self.paused_seconds = 0.0

    def __enter__(self):
        with _lock:
            if current() or any(not s.ended for s in _sessions.values()):
                raise Interrupted("电脑正在执行其他任务，请稍后重试")
            _sessions.pop(self.key, None)
            while len(_sessions) >= 32:
                _sessions.pop(next(iter(_sessions)))
            _sessions[self.key] = self
            _current.session = self
        return self

    def __exit__(self, kind, exc, tb):
        with self.condition:
            self.state = "stopped" if self.state == "stop" else "failed" if kind else "finished"
            self.preview = []
            self.model = self.on_resume = None
            self.record("任务结束" if self.state == "finished" else "操作已停止")
            self.ended = True
            _current.session = None

    def record(self, label):
        with self.condition:
            if not self.events or self.events[-1] != label:
                self.events = [*self.events[-39:], label]
                logger.info("desktop run=%s step=%s", self.key[1], label)

    def snapshot(self):
        with self.condition:
            return dict(state=self.state, events=self.events, preview=self.preview)

    def control(self, action):
        with self.condition:
            if self.ended or self.state == "stop":
                raise ValueError("任务已结束或正在停止")
            if action == "resume" and self.state not in ("paused", "manual"):
                raise ValueError("请等待当前操作暂停")
            if action not in ("pause", "manual", "resume", "stop"):
                raise ValueError("无效操作")
            self.state = {"pause": "pausing", "manual": "taking_over",
                          "resume": "running", "stop": "stop"}[action]
            self.condition.notify_all()
            return self.snapshot()

    def check(self):
        with self.condition:
            if self.state == "stop":
                raise Interrupted("已停止电脑操控")

    def checkpoint(self, label=None):
        with self.condition:
            started = time.monotonic()
            deadline = started + self.timeout
            paused = self.state != "running"
            while self.state != "running":
                self.check()
                self.state = "manual" if self.state in ("taking_over", "manual") else "paused"
                self.condition.notify_all()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Interrupted("暂停超过 5 分钟，请重新采集")
                self.condition.wait(remaining)
            if paused:
                self.paused_seconds += time.monotonic() - started
        if paused and self.on_resume:
            self.on_resume()
        if label:
            self.record(label)

    def observe(self, frame, allowed):
        # Only fixed, workflow-owned labels may leave the vision adapter.
        with self.condition:
            self.preview = [
                dict(label=w.text, x=round(w.x, 3), y=round(w.y, 3))
                for w in frame.words if w.reliable and w.text in allowed
                and 0 <= w.x <= 1 and 0 <= w.y <= 1
            ][:32]

    def execute(self, name, observe, decide, perform, verify, *, attempts=3):
        """Re-observe before acting. Never replay an unverified side effect."""
        self.checkpoint(name)
        for _ in range(attempts):
            observation = observe()
            action = decide(observation)
            if action is not None and decide(observe()) == action:
                self.check()
                if self.state != "running":
                    self.checkpoint()
                    continue
                perform(action)
                return verify(observe())
        return False
