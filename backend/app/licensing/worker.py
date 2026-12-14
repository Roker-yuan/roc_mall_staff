"""Refresh offline credentials independently of shop and scheduled task workers."""

import logging
import threading
import time

from sqlmodel import Session, select

from app.config import get_settings
from app.db import engine
from app.db.models import CloudBinding, ScheduledTaskRun
from app.licensing.client import CloudError
from app.licensing.license import InvalidLicense
from app.licensing.quota import claims_for
from app.licensing.service import manage, pending_orders
from app.shop_sync.models import RunState, ShopRun

logger = logging.getLogger(__name__)
_stop = threading.Event()
_thread: threading.Thread | None = None


def pending_action(db: Session, row: CloudBinding) -> str | None:
    if row.trial_pending:
        for model, start in ((ScheduledTaskRun, ScheduledTaskRun.started_at), (ShopRun, ShopRun.created_at)):
            completed = db.exec(select(model.id).where(
                model.tenant_id == row.tenant_id, start >= row.activated_at,
                model.status == RunState.SUCCEEDED.value,
            ).limit(1)).first()
            if completed:
                return "trial"
    try:
        if not claims_for(row).refresh_due(int(time.time())):
            return "orders" if pending_orders(db, row) else None
    except InvalidLicense:
        pass
    return "renew"


def _run() -> None:
    retry_at: dict[str, float] = {}
    while not _stop.is_set():
        try:
            with Session(engine) as db:
                tenants = db.exec(select(CloudBinding.tenant_id)).all()
            for tenant in tenants:
                if _stop.is_set():
                    return
                if time.monotonic() < retry_at.get(tenant, 0):
                    continue
                with Session(engine) as db:
                    row = db.get(CloudBinding, tenant)
                    action = pending_action(db, row) if row else None
                    if action:
                        db.rollback()
                        try:
                            manage(db, tenant, action)
                        except (CloudError, InvalidLicense):
                            retry_at[tenant] = time.monotonic() + (60 if action == "orders" else 900)
                            logger.warning("授权更新失败，稍后自动重试")
        except Exception as exc:
            logger.warning("授权后台检查失败 (%s)", type(exc).__name__)
        _stop.wait(60)


def start() -> None:
    global _thread
    if not get_settings().zheron_cloud_url or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_run, name="zheron-license", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
