from datetime import date, datetime, timedelta
import hashlib
import json

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app.db.models import AgentProfile, AgentResourceBinding, AgentUsage, GeneralSkill, Skill, Tool, User, Tenant
from app.db.operations_analyst_seed import SOURCE, SOPS, ANALYZE_TOOL, CATALOG_TOOL, seed_operations_analyst
from app.general_skills.runner import GeneralSkillReader, GeneralSkillRunner
from app.shop_sync.analysis import analyze, catalog
from app.shop_sync.models import ShopConnection, ShopRun, ShopReport
from app.shop_sync.reports import artifact_path
from app.skills.skill_schema import SkillCard
from app.tools.tool_executor import ToolExecutor
from app.tools.tool_schema import ToolCall


@pytest.fixture
def data(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Tenant(id="tenant", name="Test"))
        db.add(User(id="owner", tenant_id="tenant", username="admin", role="admin", password_hash="-"))
        db.add(ShopConnection(profile_id="shop", tenant_id="tenant", platform="tmall", shop_name="Test", shop_key="test"))
        db.add(ShopConnection(profile_id="foreign", tenant_id="other", platform="tmall", shop_name="Other", shop_key="other"))
        db.commit()
        yield db, tmp_path
    engine.dispose()


def archive(db, root, payload, *, run_id="run", kind="orders", collected=1, shop="shop"):
    content = payload.encode("utf-8")
    run = ShopRun(id=run_id, tenant_id="tenant" if shop == "shop" else "other", platform="tmall", connection_id=shop,
                  created_by="owner", start_date=date(2026, 12, 4), end_date=date(2026, 12, 5),
                  report_kind=kind, status="succeeded", created_at=datetime(2026, 12, 6) + timedelta(seconds=collected))
    report = ShopReport(run_id=run.id, kind=kind, sha256=hashlib.sha256(content).hexdigest(), extension=".csv", row_count=0)
    path = artifact_path(root, run.id, report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    db.add(run)
    db.add(report)
    db.commit()
    return report


def result(db, root, **extra):
    return analyze(db, "tenant", root, {"shop_ids": ["shop"], "start_date": "2026-12-04", "end_date": "2026-12-05", **extra})


HEADER = "子订单编号,主订单编号,付款时间,订单状态,实付金额,商品ID,收货人电话\n"


def test_installs_employee_skills_sops_tools_idempotently_and_preserves_changes(data):
    db, _root = data
    seed_operations_analyst(db)
    db.commit()
    agent = db.exec(select(AgentProfile)).one()
    assert agent.name == "经营分析师"
    assert agent.metadata_json["builtin_role"] == SOURCE
    assert agent.metadata_json["published_to_gallery"] is False
    assert len(db.exec(select(AgentResourceBinding)).all()) == 14
    assert len(db.exec(select(GeneralSkill)).all()) == 3
    assert len(db.exec(select(Skill)).all()) == 4
    assert len(db.exec(select(AgentUsage)).all()) == 1
    for sop in SOPS:
        SkillCard.model_validate(sop)
    agent.persona_prompt = "用户自定义岗位要求"
    db.add(agent)
    db.commit()
    seed_operations_analyst(db)
    db.commit()
    assert db.exec(select(AgentProfile)).one().persona_prompt == "用户自定义岗位要求"
    assert len(db.exec(select(Tool)).all()) == 4
    assert len(db.exec(select(AgentResourceBinding)).all()) == 14


def test_uses_latest_order_status_decimal_amounts_and_never_returns_customers(data):
    db, root = data
    archive(db, root, HEADER + "s1,p1,2026-12-04,已付款,0.10,A,13800000000\ns2,p1,2026-12-04,已付款,0.20,B,13800000000\ns3,p2,2026-12-05,已付款,20,C,13800000000\n")
    archive(db, root, HEADER + "s1,p1,2026-12-04,已付款,0.10,A,13800000000\ns2,p1,2026-12-04,已付款,0.20,B,13800000000\ns3,p2,2026-12-05,已取消,20,C,13800000000\n", run_id="new", collected=2)
    value = result(db, root)
    metrics = value["period"]["shops"][0]["metrics_by_report"]["orders"]
    assert metrics["paid_amount"] == "0.30"
    assert metrics["order_count"] == 1
    assert metrics["average_order_value"] == "0.30"
    assert metrics["complete"] is False
    encoded = json.dumps(value)
    assert "13800000000" not in encoded
    assert '"p1"' not in encoded
    assert '"s1"' not in encoded
    assert value["previous_period"]["start_date"] == "2026-12-02"
    assert "orders" not in value["previous_period"]["shops"][0]["metrics_by_report"]


def test_unknown_headers_and_corrupted_files_are_missing_not_zero(data):
    db, root = data
    archive(db, root, "订单编号,实付金额\n1,200\n")
    value = result(db, root)["period"]["shops"][0]
    assert value["metrics_by_report"] == {}
    assert value["sources"][0]["status"] == "unreadable"
    assert value["warnings"]
    report = db.get(ShopReport, ("run", "orders"))
    artifact_path(root, "run", report).write_text(HEADER + "s1,p1,2026-12-04,已付款,10,A,-\n", encoding="utf-8")
    assert result(db, root)["period"]["shops"][0]["sources"][0]["status"] == "unreadable"


def test_partial_rows_cannot_claim_complete_coverage_or_count_suborders_as_orders(data):
    db, root = data
    archive(db, root, "子订单编号,付款时间,订单状态,实付金额\ns1,2026-12-04,已付款,10\ns2,,已付款,100\n")
    value = result(db, root)["period"]["shops"][0]
    metrics = value["metrics_by_report"]["orders"]
    assert metrics["complete"] is False
    assert metrics["paid_amount"] == "10.00"
    assert metrics["order_count"] is None
    assert metrics["average_order_value"] is None
    assert value["sources"][0]["rejected_rows"] == 1


def test_promotion_and_refund_metrics_keep_their_own_basis(data):
    db, root = data
    archive(db, root, "日期,商品ID,花费,成交金额\n2026-12-04,A,10,50\n2026-12-05,A,0,0\n", kind="pinduoduo_promotion", run_id="ads")
    archive(db, root, "退款编号,退款成功时间,退款状态,退款金额\nr1,2026-12-04,退款成功,3\n", kind="refunds", run_id="refund")
    metrics = result(db, root)["period"]["shops"][0]["metrics_by_report"]
    assert metrics["pinduoduo_promotion"]["roas"] == "5.0000"
    assert metrics["refunds"]["successful_refund_amount"] == "3.00"
    assert metrics["refunds"]["date_basis"] == "退款成功时间"
    assert "refund_rate" not in metrics["refunds"]


def test_rejects_cross_tenant_shop_extra_arguments_and_oversized_period(data):
    db, root = data
    assert [shop["shop_id"] for shop in catalog(db, "tenant")["shops"]] == ["shop"]
    with pytest.raises(ValueError):
        result(db, root, shop_ids=["foreign"])
    with pytest.raises(ValueError):
        result(db, root, path="C:/secrets")
    with pytest.raises(ValueError):
        result(db, root, end_date="2027-12-05")


def test_native_tool_requires_bound_admin_employee_and_uses_trusted_tenant(data):
    db, _root = data
    seed_operations_analyst(db)
    db.commit()
    executor = ToolExecutor(db)
    call = ToolCall(name=CATALOG_TOOL, arguments={})
    assert executor.execute("tenant", call).success is False
    assert executor.execute("other", call, agent_id="agent_tenant_operations_analyst").success is False
    allowed = executor.execute("tenant", call, agent_id="agent_tenant_operations_analyst")
    assert allowed.success is True
    assert [shop["shop_id"] for shop in allowed.data["shops"]] == ["shop"]
    tool = db.exec(select(Tool).where(Tool.name == CATALOG_TOOL)).one()
    binding = db.exec(select(AgentResourceBinding).where(AgentResourceBinding.resource_id == tool.id)).one()
    binding.status = "inactive"
    db.add(binding)
    db.commit()
    assert executor.execute("tenant", call, agent_id="agent_tenant_operations_analyst").success is False


def test_reference_method_skills_never_generate_or_run_code(data, monkeypatch):
    db, _root = data
    seed_operations_analyst(db)
    skill = db.exec(select(GeneralSkill)).first()
    expected = object()
    monkeypatch.setattr(GeneralSkillReader, "read", lambda *args, **kwargs: expected)
    monkeypatch.setattr(GeneralSkillRunner, "_generate_plan_with_reflection", lambda *args: pytest.fail("must not run code"))
    assert GeneralSkillRunner().run(skill, "解释指标", None) is expected


def test_multilevel_quick_accountant_headers_and_payment_coverage(data):
    db, root = data
    archive(db, root, "时间,时间,时间,时间,订单,订单\n订单编号,订单状态,实付金额,订单付款时间,商品ID\np1,已付款,10.20,2026-12-04,A\np2,等待买家付款,100,,B\n", kind="quick_accountant_orders")
    metric = result(db, root)["period"]["shops"][0]["metrics_by_report"]["quick_accountant_orders"]
    assert metric["paid_amount"] == "10.20"
    assert metric["order_count"] == 1
    assert metric["complete"] is True


def test_comparison_requires_complete_equal_basis_and_handles_zero_baseline():
    from app.shop_sync.analysis import _comparisons
    previous = {"shops": [{"shop_id": "shop", "metrics_by_report": {"quick_accountant_orders": {"complete": True, "paid_amount": "0.00", "order_count": 0}}}]}
    current = {"shops": [{"shop_id": "shop", "metrics_by_report": {"quick_accountant_orders": {"complete": True, "paid_amount": "20.00", "order_count": 2}}}]}
    value = _comparisons(current, previous)[0]
    assert value["changes"]["paid_amount"]["change_percent"] is None
    previous["shops"][0]["metrics_by_report"]["quick_accountant_orders"]["paid_amount"] = "10.00"
    assert _comparisons(current, previous)[0]["changes"]["paid_amount"]["change_percent"] == "100.00"
    current["shops"][0]["metrics_by_report"]["quick_accountant_orders"]["complete"] = False
    assert _comparisons(current, previous)[0]["status"] == "insufficient_coverage"


def test_analyst_knowledge_has_searchable_versioned_content_and_survives_reseed(data):
    from app.agents.branching import visible_knowledge_base_ids
    from app.db.models import KnowledgeDocument, KnowledgeChunk, KnowledgeConcept
    db, _root = data
    seed_operations_analyst(db)
    db.commit()
    rows = visible_knowledge_base_ids(db, "tenant", "agent_tenant_operations_analyst")
    assert len(rows) == 3
    from app.api.knowledge_bases import list_knowledge_bases
    listing = list_knowledge_bases("tenant", "agent_tenant_operations_analyst", db=db)
    assert len(listing) == 3
    assert all(item.document_count == 1 and item.chunk_count == 3 for item in listing)
    from app.knowledge.okf import search_concepts
    assert search_concepts("基期为零", db.exec(select(KnowledgeConcept)).all())
    assert len(db.exec(select(KnowledgeDocument).where(KnowledgeDocument.status == "ready")).all()) == 3
    chunks = db.exec(select(KnowledgeChunk)).all()
    assert len(chunks) == 9
    assert len(db.exec(select(KnowledgeConcept)).all()) == 9
    assert all(chunk.knowledge_base_version_id and chunk.source_ref for chunk in chunks)
    assert any("基期为零" in chunk.content for chunk in chunks)
    chunks[0].content = "用户补充的经营口径"
    db.add(chunks[0]); db.commit()
    seed_operations_analyst(db); db.commit()
    assert db.get(KnowledgeChunk, chunks[0].id).content == "用户补充的经营口径"
    assert len(db.exec(select(KnowledgeChunk)).all()) == 9


@pytest.mark.parametrize("platform,kind", [
    ("tmall", "quick_accountant_orders"), ("jd", "jd_orders"),
    ("douyin", "orders"), ("pinduoduo", "orders"),
])
def test_chat_collection_uses_live_queue(data, platform, kind):
    from app.core.agent_loop import AgentLoop
    from app.db.models import ChatSession
    from app.db.operations_analyst_seed import COLLECT_SKILL, COLLECT_TOOL
    from app.session.session_schema import ChatTurnRequest

    db, _ = data
    seed_operations_analyst(db)
    shop = db.get(ShopConnection, "shop")
    shop.platform = platform
    shop.login_state = "connected"
    session = ChatSession(id="chat", tenant_id="tenant", user_id="owner", agent_id="agent_tenant_operations_analyst",
                          active_skill_id=COLLECT_SKILL, active_step_id="scope")
    db.add_all([shop, session])
    db.commit()
    loop = AgentLoop(db)
    request = ChatTurnRequest(tenant_id="tenant", user_id="owner", message="采集一下今日订单")
    skill = db.exec(select(Skill).where(Skill.skill_id == COLLECT_SKILL)).one()
    tools = loop._list_enabled_tools("tenant", session.agent_id)
    assert [t.name for t in loop._step_agent_tools(skill, tools, active_step_id="scope")] == [COLLECT_TOOL]

    def invoke(**args):
        return loop._execute_tool_call(request, session, ToolCall(name=COLLECT_TOOL, arguments=args))

    directory = invoke(action="list").data
    assert len(directory["shops"]) == 1 and directory["shops"][0]["default_orders"] == kind
    session.active_step_id = "execute"
    args = dict(action="start", shop_id="shop", start_date=directory["today"], end_date=directory["today"], report_kind=kind)
    result = invoke(**args)
    assert result.success, result.error
    run = db.get(ShopRun, result.data["run_id"])
    assert run.status == "queued" and run.created_by == "owner" and run.platform == platform
    assert not invoke(**args).success
    assert invoke(action="progress", run_id=run.id).data["status"] == "queued"
    run.status = "failed"
    db.add(run)
    db.commit()
    assert invoke(action="progress", run_id=run.id).data["status"] == "failed"
    assert invoke(action="retry", run_id=run.id).data["status"] == "queued"
    assert len(db.exec(select(ShopRun)).all()) == 1


def test_chat_collection_access_and_batch(data):
    from app.db.operations_analyst_seed import COLLECT_SKILL, COLLECT_TOOL

    db, _ = data
    seed_operations_analyst(db)
    db.add(User(id="member", tenant_id="tenant", role="member", username="member", password_hash="-"))
    shop = db.get(ShopConnection, "shop")
    shop.login_state = "connected"
    db.add(shop)
    db.commit()
    executor = ToolExecutor(db)
    args = dict(action="start", shop_id="shop", start_date="2026-01-01", end_date="2026-01-03",
                report_kinds=["orders", "refunds"])

    def submit(actor="owner", skill=COLLECT_SKILL, **changes):
        return executor.execute("tenant", ToolCall(name=COLLECT_TOOL, arguments={**args, **changes}),
                                skill, "agent_tenant_operations_analyst", actor_id=actor)

    assert not submit(actor="member").success
    assert not submit(actor=None).success
    assert not submit(skill="operations_daily").success
    assert not submit(shop_id="foreign").success
    assert not submit(end_date="2099-01-01").success
    assert not submit(report_kinds=["orders", "jd_orders"]).success
    assert not submit(actor_id="owner").success
    assert not db.exec(select(ShopRun)).all()
    assert submit().data["report_kinds"] == ["orders", "refunds"]


def test_upgrades_default_analyst_without_replaying_prior_results(data):
    from app.db.operations_analyst_seed import COLLECT_SKILL, LEGACY_PERSONA, PERSONA

    db, _ = data
    seed_operations_analyst(db)
    agent = db.exec(select(AgentProfile)).one()
    agent.persona_prompt = LEGACY_PERSONA
    tool = db.exec(select(Tool).where(Tool.name == ANALYZE_TOOL)).one()
    tool.config_json = {"builtin_role": SOURCE}
    tool.allowed_skills_json = ["operations_daily", "operations_anomaly", "operations_review"]
    db.add_all([agent, tool])
    db.commit()
    seed_operations_analyst(db)
    db.commit()
    assert agent.persona_prompt == PERSONA
    assert tool.config_json["idempotency"] is False
    assert COLLECT_SKILL in tool.allowed_skills_json


def test_desktop_workflow_is_grant_bound_including_legacy_retry(data):
    from app.db.operations_analyst_seed import COLLECT_SKILL, COLLECT_TOOL, DESKTOP_TOOL
    db, _ = data
    seed_operations_analyst(db)
    db.commit()
    executor = ToolExecutor(db)
    def call(name, **args):
        return executor.execute("tenant", ToolCall(name=name, arguments=args), COLLECT_SKILL,
                                "agent_tenant_operations_analyst", actor_id="owner")
    args = dict(action="start", workflow="qianniu.quick_accountant", shop_id="shop",
                start_date="2026-01-01", end_date="2026-01-01")
    assert not call(DESKTOP_TOOL, **args, password="not-allowed").success
    shop = db.get(ShopConnection, "shop")
    shop.login_state = "connected"
    db.add(shop)
    db.commit()
    result = call(DESKTOP_TOOL, **args)
    assert result.success, result.error
    run = db.get(ShopRun, result.data["run_id"])
    assert run.report_kind == "quick_accountant_orders"
    run.status = "failed"
    tool = db.exec(select(Tool).where(Tool.name == DESKTOP_TOOL)).one()
    grant = db.exec(select(AgentResourceBinding).where(AgentResourceBinding.resource_id == tool.id)).one()
    grant.status = "inactive"
    db.add_all([run, grant])
    db.commit()
    seed_operations_analyst(db)
    db.commit()
    assert not call(COLLECT_TOOL, action="retry", run_id=run.id).success
    assert not call(DESKTOP_TOOL, **args).success
    assert run.status == "failed"


def test_existing_desktop_sop_upgrade_is_idempotent_and_preserves_customizations(data):
    from app.db.models import AgentSkillBranch
    from app.db.operations_analyst_seed import LEGACY_COLLECTION_SOP, COLLECT_SKILL, DESKTOP_TOOL
    db, _ = data
    seed_operations_analyst(db)
    db.commit()
    branch = db.exec(select(AgentSkillBranch).where(AgentSkillBranch.skill_id == COLLECT_SKILL)).one()
    branch.content_json = LEGACY_COLLECTION_SOP
    db.add(branch)
    db.commit()
    seed_operations_analyst(db)
    db.commit()
    assert f"call_tool:{DESKTOP_TOOL}" in branch.content_json["nodes"][1]["allowed_actions"]
    version = branch.head_version
    branch.content_json = {**LEGACY_COLLECTION_SOP, "name": "自定义"}
    db.add(branch)
    db.commit()
    seed_operations_analyst(db)
    db.commit()
    assert branch.head_version == version
    assert branch.content_json["name"] == "自定义"


def test_local_brief_is_tenant_scoped_and_ignores_deleted_runs(data, monkeypatch):
    from fastapi import HTTPException
    from app.api import shop_sync
    from app.shop_sync.analysis import AnalysisRequest

    db, root = data
    archive(db, root / "shop-sync", HEADER + "s1,p1,2026-12-04,已付款,18.00,A,13800000000\n")
    monkeypatch.setattr(shop_sync, "user_data_dir", lambda: root)
    checked = []
    monkeypatch.setattr(shop_sync.quota, "require_access", lambda _, *args: checked.append(args))
    owner = db.get(User, "owner")
    request = AnalysisRequest(shop_ids=["shop"], start_date=date(2026, 12, 4), end_date=date(2026, 12, 5))
    report = shop_sync.store_brief(request, owner, db)
    assert checked == [("tenant", "shops", "shop")]
    assert report["period"]["shops"][0]["metrics_by_report"]["orders"]["paid_amount"] == "18.00"
    assert "13800000000" not in json.dumps(report)
    run = db.get(ShopRun, "run")
    run.deleted_at = datetime.now()
    db.add(run)
    db.commit()
    assert not shop_sync.store_brief(request, owner, db)["period"]["shops"][0]["metrics_by_report"]
    with pytest.raises(HTTPException):
        shop_sync.store_brief(request.model_copy(update={"shop_ids": ["foreign"]}), owner, db)
