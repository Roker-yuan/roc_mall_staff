from datetime import date, datetime, timedelta

from sqlmodel import Session, SQLModel, create_engine

from app.db.models import ScheduledTaskRun
from app.licensing import activity
from app.shop_sync.models import ShopReport, ShopRun


def test_work_summary_counts_completed_jobs_once_and_uses_disjoint_periods(monkeypatch):
    now = datetime(2026, 12, 15, 8)
    monkeypatch.setattr(activity, "utc_now", lambda: now)
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        def seed(run_id, age, state="succeeded", tenant="local", deleted=False):
            when = now - timedelta(days=age)
            db.add(ShopRun(id=run_id, tenant_id=tenant, connection_id="shop", created_by="admin",
                           start_date=date.today(), end_date=date.today(), created_at=when,
                           status=state, deleted_at=now if deleted else None))
            for kind in ("orders", "refunds"):
                db.add(ShopReport(run_id=run_id, kind=kind, extension="csv", sha256="abc", row_count=20))
            if not deleted:
                db.add(ScheduledTaskRun(tenant_id=tenant, scheduled_task_id=run_id, agent_id="employee",
                                        user_id="user", scheduled_for=when, status=state, finished_at=when))

        seed("first", 1)
        seed("second", 7)
        seed("third", 14)
        seed("failed", 2, state="failed")
        seed("running", 3, state="running")
        seed("foreign", 2, tenant="other")
        seed("removed", 2, deleted=True)
        seed("old", 15)
        db.commit()
        result = activity.work_summary(db, "local", 7)
        assert result.current.model_dump() == {
            "shops": 1, "collections": 2, "collection_failures": 1, "reports": 4,
            "report_rows": 80, "tasks": 2, "task_failures": 1,
        }
        assert result.previous.collections == 1
        assert result.previous.reports == 2
        assert result.previous.tasks == 1
        assert not any(activity.work_summary(db, "empty", 30).current.model_dump().values())
