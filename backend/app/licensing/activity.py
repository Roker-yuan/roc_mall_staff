"""Local work summaries. No shop identities, prompts or report contents leave the database."""

from datetime import datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select

from app.db.models import ScheduledTaskRun, utc_now
from app.shop_sync.models import RunState, ShopReport, ShopRun


class WorkTotals(BaseModel):
    shops: int
    collections: int
    collection_failures: int
    reports: int
    report_rows: int
    tasks: int
    task_failures: int


class WorkSummary(BaseModel):
    days: int
    current: WorkTotals
    previous: WorkTotals


def _totals(db: Session, tenant_id: str, start: datetime, end: datetime) -> WorkTotals:
    # A run can produce several reports. Count runs separately to avoid fan-out.
    scope = (
        ShopRun.tenant_id == tenant_id,
        ShopRun.deleted_at.is_(None),
        ShopRun.created_at >= start,
        ShopRun.created_at < end,
    )
    collections = {
        state: (count, shops) for state, count, shops in db.exec(
            select(ShopRun.status, func.count(), func.count(func.distinct(ShopRun.connection_id)))
            .where(*scope, ShopRun.status.in_([RunState.SUCCEEDED, RunState.FAILED]))
            .group_by(ShopRun.status)
        )
    }
    reports, rows = db.exec(
        select(func.count(ShopReport.run_id), func.coalesce(func.sum(ShopReport.row_count), 0))
        .select_from(ShopRun)
        .join(ShopReport, ShopReport.run_id == ShopRun.id)
        .where(*scope, ShopRun.status == RunState.SUCCEEDED)
    ).one()
    tasks = dict(db.exec(
        select(ScheduledTaskRun.status, func.count())
        .where(
            ScheduledTaskRun.tenant_id == tenant_id,
            ScheduledTaskRun.finished_at >= start,
            ScheduledTaskRun.finished_at < end,
            ScheduledTaskRun.status.in_(["succeeded", "failed"]),
        )
        .group_by(ScheduledTaskRun.status)
    ).all())
    succeeded, shops = collections.get(RunState.SUCCEEDED, (0, 0))
    return WorkTotals(
        shops=shops, collections=succeeded, collection_failures=collections.get(RunState.FAILED, (0, 0))[0],
        reports=reports, report_rows=rows, tasks=tasks.get("succeeded", 0), task_failures=tasks.get("failed", 0),
    )


def work_summary(db: Session, tenant_id: str, days: int) -> WorkSummary:
    end = utc_now()
    duration = timedelta(days=days)
    return WorkSummary(
        days=days,
        current=_totals(db, tenant_id, end - duration, end),
        previous=_totals(db, tenant_id, end - 2 * duration, end - duration),
    )
