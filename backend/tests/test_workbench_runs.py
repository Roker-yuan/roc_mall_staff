from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlmodel import SQLModel, Session, create_engine

from app.api.scheduled_tasks import run_enterprise_scheduled_task_now, update_enterprise_scheduled_task
from app.db.models import ScheduledTask, ScheduledTaskRun, Tenant, User
from app.scheduled_tasks import service
from app.scheduled_tasks.schema import ScheduledTaskUpdateRequest


def test_pause_resume_and_retry_preserve_active_work(monkeypatch):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(id="owner", username="one", tenant_id="a", password_hash="", role="member")
        other = User(id="other", username="two", tenant_id="a", password_hash="", role="member")
        task = ScheduledTask(id="daily", tenant_id="a", created_by_user_id=owner.id,
                             agent_id="agent", title="日报", prompt="汇总", schedule_json={"time": "08:30"})
        run = ScheduledTaskRun(id="current", tenant_id="a", user_id=owner.id, agent_id="agent",
                               scheduled_task_id=task.id, scheduled_for=datetime(2026, 1, 1), status="running")
        db.add_all([Tenant(id="a", name="A"), owner, other, task, run])
        db.commit()
        pause = ScheduledTaskUpdateRequest(tenant_id="a", status="paused")
        with pytest.raises(HTTPException) as denied:
            update_enterprise_scheduled_task(task.id, pause, other, db)
        assert denied.value.status_code == 403
        paused = update_enterprise_scheduled_task(task.id, pause, owner, db)
        assert paused.status == "paused" and paused.next_run_at is None
        assert db.get(ScheduledTaskRun, "current").status == "running"

        checks = []
        monkeypatch.setattr(service.quota, "require_slot", lambda *args: checks.append(args[1:]))
        monkeypatch.setattr(service.quota, "require_access", lambda *args: checks.append(args[1:]))
        resume = ScheduledTaskUpdateRequest(tenant_id="a", status="active")
        active = update_enterprise_scheduled_task(task.id, resume, owner, db)
        assert active.status == "active" and active.next_run_at
        retry = run_enterprise_scheduled_task_now(task.id, "a", owner, db)
        assert retry.status == "skipped"
        assert checks == [("a", "scheduled_tasks"), ("a", "scheduled_tasks", "daily")]
        assert db.get(ScheduledTaskRun, "current").status == "running"
