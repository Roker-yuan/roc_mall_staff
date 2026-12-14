from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from fastapi import HTTPException

from app.db import engine, init_db
from app.licensing import quota
from app.paths import app_root, resource_dir, user_data_dir
from app.shop_sync.catalog import platform_catalog
from app.shop_sync.models import (
    BindingState,
    REPORT_LABELS,
    LoginState,
    ReportKind,
    RunState,
    ShopBinding,
    ShopConnection,
    ShopPlatform,
    ShopReport,
    ShopRun,
    TmallShopSettings,
    shop_name_key,
    native_export_allowed,
)
from app.shop_sync.protected_settings import ShopSecretError, unprotect_export_password, unprotect_login_password
from app.shop_sync.models import ShopLoginSettings
from app import computer_use
from app.shop_sync.quick_accountant import QuickAccountantError, export_orders as export_quick_accountant_orders
from app.shop_sync.reports import ReportError, import_report
from app.shop_sync.storage import StorageError

logger = logging.getLogger("staffdeck.shop_sync.worker")
Browser = Callable[[dict], dict]
BROWSER_MESSAGE_PREFIX = "@staffdeck:"
_packaged_stop = Event()
_packaged_thread: Thread | None = None


class BrowserError(RuntimeError):
    pass


class LoginRequired(BrowserError):
    pass


class VerificationRequired(LoginRequired):
    pass


def _decode_browser_line(line: str) -> dict:
    try:
        result = json.loads(line)
        if not isinstance(result, dict):
            raise TypeError("Invalid browser response")
    except (TypeError, ValueError) as exc:
        raise BrowserError("内嵌浏览器未返回结果，请检查采集配置和 Electron 安装") from exc
    return result


def _browser_result(result: dict) -> dict:
    if result.get("status") == "login_required":
        raise LoginRequired(result.get("message", "店铺需要重新登录"))
    if result.get("status") == "verification_required":
        raise VerificationRequired(result.get("message", "店铺需要安全验证"))
    if result.get("status") != "ok":
        raise BrowserError(result.get("message", "内嵌浏览器操作失败"))
    return result


def _display_text(result: dict, key: str) -> str | None:
    value = result.get(key)
    if isinstance(value, str) and 0 < len(value.strip()) <= 160:
        return value.strip()
    return None


class ElectronBrowser:
    """Keeps Chromium session-only cookies in the same live browser between reports."""

    def __init__(
        self, executable: str, project: Path, config: Path, *, export_timeout: int = 240,
        stop: Event | None = None, embedded: bool = False,
    ):
        self.command = [executable] if embedded else [executable, str(project), str(config)]
        self.config = config.resolve()
        self.embedded = embedded
        self.processes: dict[str, tuple[subprocess.Popen[str], Queue[str]]] = {}
        self.idle_deadlines: dict[str, float] = {}
        self.session_only: set[str] = set()
        self.export_timeout = export_timeout
        self.stop = stop

    def __enter__(self):
        return self

    def __exit__(self, *_exception):
        for profile in list(self.processes):
            self._close(profile)

    def release_profile(self, profile: Path) -> None:
        if str(profile) in self.session_only:
            self.idle_deadlines[str(profile)] = time.monotonic() + 15
        else:
            self.close_profile(profile)

    def reap_idle(self) -> None:
        for profile, deadline in list(self.idle_deadlines.items()):
            if time.monotonic() >= deadline:
                self._close(profile)

    def close_profile(self, profile: Path) -> None:
        if str(profile) in self.processes:
            self._close(str(profile))

    def _close(self, profile: str) -> None:
        self.idle_deadlines.pop(profile, None)
        self.session_only.discard(profile)
        process, _ = self.processes.pop(profile)
        if process.stdin:
            try:
                process.stdin.close()
            except OSError:
                pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    @staticmethod
    def _read(process: subprocess.Popen[str], queue: Queue[str]) -> None:
        assert process.stdout is not None
        try:
            with process.stdout as stream:
                for line in stream:
                    if line.startswith(BROWSER_MESSAGE_PREFIX):
                        queue.put(line.removeprefix(BROWSER_MESSAGE_PREFIX))
        finally:
            queue.put("")

    def _start(self, profile: str) -> tuple[subprocess.Popen[str], Queue[str]]:
        environment = os.environ.copy()
        environment.pop("ELECTRON_RUN_AS_NODE", None)
        if self.embedded:
            environment.pop("NODE_OPTIONS", None)
            environment.pop("NODE_PATH", None)
            environment.pop("DYLD_LIBRARY_PATH", None)
            environment.pop("DYLD_FRAMEWORK_PATH", None)
        environment["STAFFDECK_SHOP_PROFILE"] = profile
        environment["STAFFDECK_SHOP_CONFIG"] = str(self.config)
        process = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=profile if self.embedded else None,
            env=environment,
        )
        queue: Queue[str] = Queue()
        Thread(target=self._read, args=(process, queue), daemon=True).start()
        self.processes[profile] = process, queue
        return process, queue

    def __call__(self, request: dict) -> dict:
        request = request.copy()
        on_progress = request.pop("on_progress", None)
        profile = str(request["profile"])
        self.idle_deadlines.pop(profile, None)
        self.session_only.discard(profile)
        try:
            current = self.processes.get(profile)
            if current and current[0].poll() is not None:
                self._close(profile)
                current = None
            process, queue = current or self._start(profile)
            assert process.stdin is not None
            process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            process.stdin.flush()
            timeout = self.export_timeout if request["operation"] == "export" else 240
            if request.get("kind") == ReportKind.QUICK_ACCOUNTANT_ORDERS:
                timeout = max(timeout, 540)
            if request.get("platform") == ShopPlatform.PINDUODUO:
                timeout = max(timeout, 900)
            deadline = time.monotonic() + timeout
            while (remaining := deadline - time.monotonic()) > 0:
                if self.stop and self.stop.is_set():
                    raise BrowserError("采集器已关闭，请补跑任务")
                try:
                    line = queue.get(timeout=min(remaining, 1) if self.stop else remaining)
                except Empty:
                    continue
                if not line:
                    self._close(profile)
                    logger.error("Electron exited before %s returned (exit code %s)", request["operation"], process.returncode)
                    raise BrowserError("内嵌浏览器进程提前退出，请重新打开采集窗口")
                result = _decode_browser_line(line)
                if result.get("status") != "progress":
                    if result.get("sessionOnly"):
                        self.session_only.add(profile)
                    return _browser_result(result)
                if on_progress and isinstance(result.get("stage"), str):
                    on_progress(result["stage"])
            raise Empty
        except (OSError, Empty) as exc:
            if profile in self.processes:
                self._close(profile)
            raise BrowserError("内嵌浏览器无法启动或运行超时，请检查采集机") from exc


class ShopWorker:
    def __init__(
        self, root: Path, browser: Browser, columns: dict[str, dict[str, str]],
        quick_accountant: Callable[[dict, Callable[[bool], None], str | None], dict] = export_quick_accountant_orders,
        *, platform: ShopPlatform = ShopPlatform.TMALL,
    ) -> None:
        self.root = root
        self.platform = platform
        self.browser = browser
        self.columns = columns
        self.quick_accountant = quick_accountant

    def recover(self, db: Session) -> None:
        interrupted = db.exec(select(ShopBinding).where(
            ShopBinding.platform == self.platform, ShopBinding.active.is_(True),
            ShopBinding.state != BindingState.QUEUED,
        )).all()
        for binding in interrupted:
            binding.state = BindingState.FAILED
            binding.active = None
            binding.error = "上次扫码窗口已关闭，请重新扫码绑定"
            db.add(binding)
        for row in db.exec(
            select(ShopConnection).where(
                ShopConnection.platform == self.platform, ShopConnection.login_state == LoginState.OPEN,
            )
        ):
            row.login_state = LoginState.REQUIRED
            row.login_error = "上次登录窗口已关闭，请重新打开"
            db.add(row)
        for run in db.exec(select(ShopRun).where(
            ShopRun.platform == self.platform,
            ShopRun.status.in_((RunState.RUNNING, RunState.WAITING_EXPORT_PASSWORD, RunState.WAITING_PLATFORM_DOWNLOAD)),
        )):
            if self.platform == ShopPlatform.DOUYIN:
                run.status = RunState.FAILED
                run.error = f"上次{platform_catalog()[self.platform].name}采集窗口已关闭，请补跑后下载报表"
            else:
                run.status = RunState.QUEUED
            run.current_report_kind = None
            db.add(run)
        db.commit()
        for binding in interrupted:
            self._discard_unbound_profile(self.root / "profiles" / binding.id)

    def once(self, db: Session) -> bool:
        reset = db.exec(
            select(ShopLoginSettings).join(ShopConnection, ShopConnection.profile_id == ShopLoginSettings.profile_id)
            .where(ShopConnection.platform == self.platform, ShopConnection.login_state == LoginState.UNBOUND,
                   ShopLoginSettings.reset_session.is_(True))
        ).first()
        if reset:
            shop = db.get(ShopConnection, reset.profile_id)
            self.browser({**self._request(shop), "operation": "unbind"})
            reset.reset_session = False
            db.add(reset)
            db.commit()
            return True
        binding = db.exec(
            select(ShopBinding).where(ShopBinding.platform == self.platform, ShopBinding.state == BindingState.QUEUED)
            .order_by(ShopBinding.created_at, ShopBinding.id)
        ).first()
        if binding:
            self.bind(db, binding)
            return True
        connection = db.exec(
            select(ShopConnection)
            .where(ShopConnection.platform == self.platform, ShopConnection.login_state == LoginState.REQUESTED)
            .order_by(ShopConnection.tenant_id)
        ).first()
        if connection:
            self.login(db, connection)
            return True
        opening = db.exec(
            select(ShopConnection)
            .where(ShopConnection.platform == self.platform, ShopConnection.open_requested.is_(True))
            .order_by(ShopConnection.profile_id)
        ).first()
        if opening:
            self.open_shop(db, opening)
            return True
        run = db.exec(
            select(ShopRun)
            .where(ShopRun.platform == self.platform, ShopRun.status == RunState.QUEUED)
            .order_by(ShopRun.created_at, ShopRun.id)
        ).first()
        if run:
            self.run(db, run)
            return True
        return False

    def _discard_unbound_profile(self, profile: Path) -> None:
        close = getattr(self.browser, "close_profile", None)
        if close:
            close(profile)
        # A failed or duplicate attempt owns only the newly allocated profile.
        try:
            if not profile.is_dir():
                return
            resolved = profile.resolve()
            # Windows app containers can expose one directory under two physical path names.
            if resolved.name == profile.name and resolved.parent.samefile(self.root / "profiles"):
                shutil.rmtree(profile)
        except OSError:
            logger.warning("Could not clean up unbound shop profile %s", profile.name)

    @staticmethod
    def _duplicate_shop(
        db: Session, binding: ShopBinding, name: str, identity: str, platform_shop_id: str | None,
    ) -> ShopConnection | None:
        shops = select(ShopConnection).where(
            ShopConnection.tenant_id == binding.tenant_id, ShopConnection.platform == binding.platform,
        )
        if platform_shop_id:
            match = db.exec(shops.where(ShopConnection.platform_shop_id == platform_shop_id)).first()
            if match:
                return match
        return db.exec(shops.where(
            or_(ShopConnection.shop_key == shop_name_key(name), ShopConnection.identity == identity),
        )).first()

    def bind(self, db: Session, binding: ShopBinding) -> None:
        profile = self.root / "profiles" / binding.id
        binding.state = BindingState.OPENING
        db.add(binding)
        db.commit()

        def progress(stage: str) -> None:
            if stage in (BindingState.WAITING_SCAN, BindingState.IDENTIFYING) and stage != binding.state:
                binding.state = stage
                db.add(binding)
                db.commit()

        try:
            profile.mkdir(parents=True, exist_ok=True)
            result = self.browser({"operation": "bind", "profile": str(profile), "on_progress": progress})
            name = _display_text(result, "shopName")
            identity = _display_text(result, "identity")
            platform_shop_id = _display_text(result, "platformShopId")
            if not name or not identity:
                raise BrowserError("未能识别登录的店铺，请重试")
            binding.shop_name = name
            binding.state = BindingState.CHECKING
            db.add(binding)
            db.commit()
            existing = self._duplicate_shop(db, binding, name, identity, platform_shop_id)
            if not existing:
                try:
                    quota.require_slot(db, binding.tenant_id, "shops")
                except HTTPException as exc:
                    raise BrowserError(str(exc.detail)) from exc
                binding.state = BindingState.SUCCEEDED
                binding.active = None
                binding.connection_id = binding.id
                db.add(ShopConnection(
                    profile_id=binding.id, tenant_id=binding.tenant_id, platform=binding.platform, shop_name=name,
                    shop_key=shop_name_key(name), identity=identity,
                    account_name=_display_text(result, "accountName"), platform_shop_id=platform_shop_id,
                    login_state=LoginState.CONNECTED,
                ))
                db.add(binding)
                try:
                    db.commit()
                    return
                except IntegrityError:
                    db.rollback()
                    existing = self._duplicate_shop(db, binding, name, identity, platform_shop_id)
                    if not existing:
                        raise
            binding.state = BindingState.DUPLICATE
            binding.connection_id = existing.profile_id
            binding.error = "该店铺已绑定，可直接选择已有店铺使用"
        except BrowserError as exc:
            binding.state = BindingState.FAILED
            binding.error = str(exc)
        except Exception:
            db.rollback()
            logger.exception("Shop binding failed for profile %s", binding.id)
            binding.state = BindingState.FAILED
            binding.error = "绑定失败，请重新扫码"
        binding.active = None
        db.add(binding)
        db.commit()
        self._discard_unbound_profile(profile)

    def _request(self, row: ShopConnection) -> dict:
        profile = self.root / "profiles" / row.profile_id
        profile.mkdir(parents=True, exist_ok=True)
        return {"profile": str(profile), "shopName": row.shop_name, "identity": row.identity,
                "platformShopId": row.platform_shop_id}

    @staticmethod
    def _update_session(db: Session, row: ShopConnection, result: dict) -> None:
        platform_shop_id = _display_text(result, "platformShopId")
        if platform_shop_id and row.platform_shop_id and platform_shop_id != row.platform_shop_id:
            raise LoginRequired("店铺身份不匹配，请用原店铺账号登录")
        if platform_shop_id and not row.platform_shop_id:
            existing = db.exec(select(ShopConnection).where(
                ShopConnection.tenant_id == row.tenant_id,
                ShopConnection.platform == row.platform,
                ShopConnection.platform_shop_id == platform_shop_id,
            )).first()
            if existing and existing.profile_id != row.profile_id:
                raise LoginRequired("该店铺已有绑定，请选择已有店铺")
            row.platform_shop_id = platform_shop_id
        row.account_name = _display_text(result, "accountName")

    def login(self, db: Session, row: ShopConnection) -> None:
        row.login_state = LoginState.OPEN
        db.add(row)
        db.commit()
        try:
            settings = db.get(ShopLoginSettings, row.profile_id)
            credentials = {}
            if settings and settings.username and settings.password_encrypted:
                credentials = {"username": settings.username, "password": unprotect_login_password(settings.password_encrypted, row)}
            def progress(stage):
                if stage == "waiting_verification":
                    row.login_error = "请在店铺登录窗口完成验证码或安全验证"
                    db.add(row)
                    db.commit()
            result = self.browser({
                **self._request(row), "operation": "login", "credentials": credentials,
                "resetSession": bool(settings and settings.reset_session), "on_progress": progress,
            })
            if settings and settings.reset_session:
                settings.reset_session = False
                db.add(settings)
            identity = result.get("identity")
            if (
                not isinstance(identity, str)
                or not identity
                or (row.identity and row.identity != identity)
            ):
                raise LoginRequired("店铺身份不匹配，请用原店铺账号登录")
            self._update_session(db, row, result)
            row.identity = identity
            row.login_state = LoginState.CONNECTED
            row.login_error = None
            waiting = db.exec(
                select(ShopRun).where(
                    ShopRun.tenant_id == row.tenant_id,
                    ShopRun.platform == row.platform,
                    ShopRun.connection_id == row.profile_id,
                    ShopRun.status == RunState.WAITING_LOGIN,
                )
            ).first()
            if waiting:
                waiting.status = RunState.QUEUED
                waiting.error = None
                waiting.current_report_kind = None
                waiting.failed_report_kinds = None
                db.add(waiting)
        except BrowserError as exc:
            row.login_state = LoginState.REQUIRED
            row.login_error = str(exc)
        except Exception:
            db.rollback()
            logger.exception("Shop login failed for profile %s", row.profile_id)
            row.login_state = LoginState.REQUIRED
            row.login_error = "内嵌登录异常，请查看采集机日志后重新打开窗口"
        db.add(row)
        db.commit()

    def open_shop(self, db: Session, row: ShopConnection) -> None:
        try:
            if row.login_state != LoginState.CONNECTED or not row.identity:
                raise LoginRequired("请先登录已绑定店铺")
            result = self.browser({**self._request(row), "operation": "open"})
            if result.get("identity") != row.identity:
                raise LoginRequired("店铺身份不匹配，请用原店铺账号登录")
            self._update_session(db, row, result)
        except LoginRequired as exc:
            row.login_state = LoginState.REQUIRED
            row.login_error = str(exc)
        except BrowserError as exc:
            row.login_error = str(exc)
        except Exception:
            logger.exception("Opening shop failed for profile %s", row.profile_id)
            row.login_error = "无法打开店铺工作台，请查看采集机日志后重试"
        row.open_requested = False
        db.add(row)
        db.commit()

    def run(self, db: Session, run: ShopRun) -> None:
        run.status = RunState.RUNNING
        run.current_report_kind = None
        run.failed_report_kinds = None
        db.add(run)
        db.commit()
        row = db.get(ShopConnection, run.connection_id)
        login_error = None
        collected_profile: Path | None = None
        report_errors = []
        failed_kinds = []
        try:
            if row is None or row.tenant_id != run.tenant_id or row.platform != run.platform:
                raise BrowserError("采集任务找不到对应店铺")
            kinds = run.requested_reports()
            try:
                quota.require_collection(db, run.tenant_id, row.profile_id, kinds)
            except HTTPException as exc:
                raise BrowserError(str(exc.detail)) from exc
            if (row.login_state != LoginState.CONNECTED or not row.identity) and not native_export_allowed(row, kinds):
                raise LoginRequired("请重新登录已绑定店铺")
            supported = platform_catalog()[self.platform].report_kinds
            if any(kind not in supported for kind in kinds):
                raise BrowserError("当前版本暂不支持该报表")
            for kind in kinds:
                if db.get(ShopReport, (run.id, kind)):
                    continue
                if run.report_kinds:
                    run.current_report_kind = kind
                    run.status = RunState.RUNNING
                    db.add(run)
                    db.commit()
                try:
                    profile = self._collect(db, row, run, kind)
                    if profile is not None:
                        collected_profile = profile
                except VerificationRequired as exc:
                    login_error = str(exc)
                    if run.report_kinds:
                        break
                except LoginRequired:
                    raise
                except (BrowserError, ReportError, QuickAccountantError, ShopSecretError, StorageError) as exc:
                    db.rollback()
                    failed_kinds.append(kind)
                    if run.report_kinds:
                        run.failed_report_kinds = list(failed_kinds)
                        db.add(run)
                        db.commit()
                    label = REPORT_LABELS[kind]
                    report_errors.append(f"{label}采集失败。{exc}")
        except computer_use.Interrupted as exc:
            # A stop ends the entire batch. A committed download remains valid
            # even when the user stops during tab cleanup.
            db.rollback()
            failed_kinds = [k for k in kinds if not db.get(ShopReport, (run.id, k))]
            if failed_kinds:
                report_errors.append(str(exc))
            else:
                logger.info("采集已归档，清理页签时停止，任务 %s", run.id)
        except LoginRequired as exc:
            login_error = str(exc)
        except (BrowserError, ReportError) as exc:
            db.rollback()
            report_errors.append(str(exc))
        except Exception:
            db.rollback()
            if run.current_report_kind:
                failed_kinds.append(run.current_report_kind)
            logger.exception("Shop report processing failed for %s", run.id)
            report_errors.append("报表解析或入库失败，请查看采集机日志后补跑")
        if login_error:
            run.status = RunState.WAITING_LOGIN
            run.error = "。".join([login_error, *report_errors])
            if row:
                row.login_state = LoginState.REQUIRED
                row.login_error = login_error
                db.add(row)
        elif report_errors:
            run.status = RunState.FAILED
            run.error = "。".join(report_errors)
        else:
            run.status = RunState.SUCCEEDED
            run.error = None
        if not login_error:
            run.current_report_kind = None
        if run.report_kinds:
            run.failed_report_kinds = failed_kinds
        db.add(run)
        db.commit()

        # Keep one session for the whole batch, including verification and retries.
        if collected_profile is not None and run.status == RunState.SUCCEEDED:
            close = getattr(self.browser, "release_profile", None) or getattr(self.browser, "close_profile", None)
            if close:
                try:
                    close(collected_profile)
                except Exception:
                    logger.exception("Could not close collector after successful run %s", run.id)

    def _collect(self, db: Session, row: ShopConnection, run: ShopRun, kind: ReportKind) -> Path | None:
        staging = self.root / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        checkpoint = self.root / "reports" / run.id / f".{kind.value}-pending.json"
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=staging) as directory:
            command = {
                **self._request(row),
                "operation": "export",
                "kind": kind.value,
                "runId": run.id,
                "platform": self.platform.value,
                "startDate": run.start_date.isoformat(),
                "endDate": run.end_date.isoformat(),
                "destination": directory,
                "reportCheckpoint": str(checkpoint.resolve()),
            }
            archived = False

            def archive_download(result):
                nonlocal archived
                filename = result.get("filename", "")
                if result.get("identity") != row.identity:
                    raise LoginRequired("店铺身份不匹配，请用原店铺账号登录")
                if not isinstance(filename, str) or not re.fullmatch(
                    r"report\.(csv|xlsx|xls|zip)", filename
                ):
                    raise ReportError("内嵌浏览器未返回可导入的报表")
                file = Path(directory) / filename
                if not file.is_file():
                    raise ReportError("报表下载未完成")
                import_report(db, self.root, run, kind, file, self.columns.get(kind.value, {}))
                archived = True
                if kind == ReportKind.QUICK_ACCOUNTANT_ORDERS:
                    logger.info("快计师报表已归档，任务 %s", run.id)

            if self.platform == ShopPlatform.PINDUODUO:
                login_settings = db.get(ShopLoginSettings, row.profile_id)
                if login_settings and login_settings.username and login_settings.password_encrypted:
                    command["credentials"] = {
                        "username": login_settings.username,
                        "password": unprotect_login_password(login_settings.password_encrypted, row),
                    }
            if kind == ReportKind.QUICK_ACCOUNTANT_ORDERS:
                def waiting_for_password(waiting: bool) -> None:
                    run.status = RunState.WAITING_EXPORT_PASSWORD if waiting else RunState.RUNNING
                    db.add(run)
                    db.commit()

                settings = db.get(TmallShopSettings, row.profile_id)
                encrypted = settings.quick_accountant_export_password_encrypted if settings else ""
                password = unprotect_export_password(encrypted, row) if encrypted else None
                if sys.platform == "darwin":
                    command["archive_download"] = archive_download
                    from app.desktop_vision import navigator
                    from app.shop_sync.macos_accessibility import MacAX

                    with computer_use.DesktopSession(run.tenant_id, run.id, MacAX.BUNDLE_IDS) as desktop:
                        desktop.model = navigator(db, run.tenant_id)
                        desktop.checkpoint("查找店铺窗口")
                        result = self.quick_accountant(command, waiting_for_password, password)
                else:
                    result = self.quick_accountant(command, waiting_for_password, password)
            elif self.platform in (ShopPlatform.DOUYIN, ShopPlatform.JD, ShopPlatform.PINDUODUO):
                def waiting_for_download(stage: str) -> None:
                    if stage == RunState.WAITING_PLATFORM_DOWNLOAD:
                        run.status = RunState.WAITING_PLATFORM_DOWNLOAD
                    elif self.platform == ShopPlatform.PINDUODUO and stage == "waiting_verification":
                        run.error = "请在拼多多采集窗口完成身份验证，完成后将自动继续原任务"
                    elif self.platform == ShopPlatform.PINDUODUO and stage == "verification_completed":
                        run.error = None
                    else:
                        return
                    db.add(run)
                    db.commit()

                result = self.browser({**command, "on_progress": waiting_for_download})
            else:
                result = self.browser(command)
            if not archived:
                archive_download(result)
            try:
                checkpoint.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove shop report checkpoint for %s", run.id)
            if kind == ReportKind.QUICK_ACCOUNTANT_ORDERS or result.get("workbenchOpen"):
                return None
            return Path(command["profile"])


@contextmanager
def _exclusive_worker(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "worker.lock").open("a+b") as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SystemExit("已有一个店铺采集器正在运行") from exc
        yield


def _read_settings(config: Path) -> dict:
    settings = json.loads(config.read_text(encoding="utf-8-sig"))
    if not isinstance(settings, dict) or not isinstance(settings.get("columns", {}), dict):
        raise ValueError("Invalid shop sync settings")
    return settings


def _serve_platform(
    executable: str, project: Path, config: Path, settings: dict, stop: Event, platform: ShopPlatform,
    *, embedded: bool = False,
) -> None:
    root = user_data_dir() / "shop-sync"
    export_timeout = 540 if platform in {ShopPlatform.DOUYIN, ShopPlatform.PINDUODUO} else 240
    with ElectronBrowser(executable, project, config, export_timeout=export_timeout, stop=stop, embedded=embedded) as browser:
        if embedded and os.environ.get("STAFFDECK_VERIFY_SHOP_COLLECTOR") == "1":
            if platform == ShopPlatform.TMALL:
                from app.shop_sync.macos_accessibility import load_frameworks

                load_frameworks()
                logger.info("Packaged native Qianniu frameworks probe passed")
            with tempfile.TemporaryDirectory(prefix="采集 验证-", dir=root) as directory:
                profile = Path(directory).resolve()
                try:
                    result = browser({"operation": "probe", "profile": str(profile)})
                    if result.get("platform") != platform:
                        raise BrowserError("内嵌浏览器启动了错误的店铺平台")
                    logger.info("Packaged collector probe passed: %s", platform)
                finally:
                    browser.close_profile(profile)
        worker = ShopWorker(root, browser, settings.get("columns", {}), platform=platform)
        with Session(engine) as db:
            worker.recover(db)
        logger.info("店铺采集器已启动：%s", platform)
        while not stop.is_set():
            browser.reap_idle()
            with Session(engine) as db:
                worked = worker.once(db)
            if not worked:
                stop.wait(2)


def _run_worker(
    executable: str, project: Path, config: Path, settings: dict, stop: Event,
    *, additional_platforms: tuple[ShopPlatform, ...] = (ShopPlatform.DOUYIN, ShopPlatform.JD, ShopPlatform.PINDUODUO),
    embedded: bool = False,
) -> None:
    platform_configs = {
        platform: project / f"{platform.value}.example.json"
        for platform in additional_platforms
    }
    with _exclusive_worker(user_data_dir() / "shop-sync"):
        workers = [Thread(
            target=_serve_platform, args=(executable, project, path, _read_settings(path), stop, platform),
            kwargs={"embedded": embedded},
            name=f"shop-sync-{platform.value}", daemon=True,
        ) for platform, path in platform_configs.items()]
        for worker in workers:
            worker.start()
        try:
            _serve_platform(executable, project, config, settings, stop, ShopPlatform.TMALL, embedded=embedded)
        finally:
            stop.set()
            for worker in workers:
                worker.join(timeout=5)


def _run_packaged_worker() -> None:
    project = resource_dir() / "shop-sync-electron"
    executable = Path(sys.executable).resolve()
    macos = sys.platform == "darwin"
    if macos:
        collector = executable.parents[1] / "Helpers" / "Electron.app" / "Contents"
        electron = collector / "MacOS" / "Electron"
        project = collector / "Resources" / "app"
    else:
        electron = executable.parent / "shop-electron" / "electron.exe"
    config = project / "tmall.example.json"
    try:
        if not electron.is_file() or not (project / "entry.cjs").is_file():
            raise FileNotFoundError("应用安装目录缺少店铺采集组件")
        settings = _read_settings(config)
        additional = tuple(
            definition.id for definition in platform_catalog().values()
            if definition.binding_enabled and definition.id != ShopPlatform.TMALL
        )
        _run_worker(
            str(electron), project, config, settings, _packaged_stop,
            additional_platforms=additional, embedded=macos,
        )
    except SystemExit as exc:
        logger.info("%s", exc)
    except Exception:
        logger.exception("内置店铺采集器运行失败")


def start_packaged_worker() -> None:
    global _packaged_thread
    if _packaged_thread is None or not _packaged_thread.is_alive():
        _packaged_stop.clear()
        _packaged_thread = Thread(target=_run_packaged_worker, name="shop-sync", daemon=True)
        _packaged_thread.start()


def stop_packaged_worker() -> None:
    if _packaged_thread and _packaged_thread.is_alive():
        _packaged_stop.set()
        _packaged_thread.join(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description="ZHERON 店铺采集器")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--electron", help="Electron 可执行文件的完整路径")
    args = parser.parse_args()
    project = app_root().parent / "shop-sync-electron"
    executable = args.electron or shutil.which("electron")
    if not executable:
        package = project / "node_modules" / "electron"
        path_file = package / "path.txt"
        if path_file.is_file():
            executable = str(package / "dist" / path_file.read_text(encoding="utf-8").strip())
    if not executable or not Path(executable).is_file():
        parser.error("未找到 Electron，请安装 shop-sync-electron 依赖或传入 --electron")
    config = args.config.resolve()
    try:
        settings = _read_settings(config)
    except (OSError, ValueError):
        parser.error("无法读取店铺采集 JSON 配置")
    logging.basicConfig(level=logging.INFO)
    init_db()
    _run_worker(executable, project, config, settings, Event())


if __name__ == "__main__":
    main()
