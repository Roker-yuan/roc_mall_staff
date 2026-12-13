"""Employee-facing computer use. Only registered workflows, never raw input or paths."""
from fastapi import HTTPException
from sqlmodel import select

from app.db.models import AgentResourceBinding, Tool
from app.shop_sync.models import ReportKind, ShopRun

NAME = "zheron.computer_use"
WORKFLOWS = {"qianniu.quick_accountant": ReportKind.QUICK_ACCOUNTANT_ORDERS}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "workflow": {"type": "string", "enum": list(WORKFLOWS)},
        "action": {"type": "string", "enum": ["start", "progress", "retry"]},
        "shop_id": {"type": "string"}, "run_id": {"type": "string"},
        "start_date": {"type": "string", "format": "date"},
        "end_date": {"type": "string", "format": "date"},
    }, "required": ["workflow", "action"],
}


def require_grant(db, tenant, agent_id, skill, name):
    tool = db.exec(select(Tool).join(AgentResourceBinding, AgentResourceBinding.resource_id == Tool.id).where(
        Tool.tenant_id == tenant, Tool.name == name, Tool.enabled.is_(True), Tool.tool_type == "builtin",
        AgentResourceBinding.tenant_id == tenant, AgentResourceBinding.agent_id == agent_id,
        AgentResourceBinding.resource_type == "tool", AgentResourceBinding.status == "active",
    )).first()
    if not tool or skill not in tool.allowed_skills_json:
        raise HTTPException(403, "当前员工或技能未获电脑操控授权")


def invoke(db, tenant, actor, agent_id, skill, name, arguments):
    from app.computer_use import lookup
    from app.db.operations_analyst_seed import COLLECT_TOOL
    from app.shop_sync.analyst_collection import collection

    args = dict(arguments)
    action = args.get("action")
    if name == NAME:
        kind = WORKFLOWS.get(str(args.pop("workflow", "")))
        if not kind or action not in ("start", "progress", "retry"):
            raise ValueError("Unknown desktop workflow")
        if action == "start":
            if set(args) != {"action", "shop_id", "start_date", "end_date"}:
                raise ValueError("Invalid desktop task")
            args["report_kind"] = kind
        else:
            run = db.get(ShopRun, args.get("run_id")) if isinstance(args.get("run_id"), str) else None
            if not run or run.tenant_id != tenant or run.report_kind != kind or run.deleted_at:
                raise HTTPException(404, "未找到此电脑操控任务")
        require_grant(db, tenant, agent_id, skill, COLLECT_TOOL)
    # The legacy collection SOP reaches the same queue. Enforce permissions
    # here too, including retries and mixed report batches.
    if action == "start":
        kinds = args.get("report_kinds") or []
        if not isinstance(kinds, list):
            raise ValueError("Invalid report kinds")
        desktop = any(k in WORKFLOWS.values() for k in [args.get("report_kind"), *kinds])
    elif action == "retry" and isinstance(args.get("run_id"), str):
        run = db.get(ShopRun, args["run_id"])
        desktop = run and run.tenant_id == tenant and any(k in WORKFLOWS.values() for k in run.requested_reports())
    else:
        desktop = False
    if desktop or name == NAME:
        require_grant(db, tenant, agent_id, skill, NAME)
    result = collection(db, tenant, actor, args)
    if action == "progress" and (session := lookup(tenant, args["run_id"])):
        info = session.snapshot()
        result["desktop"] = {"state": info["state"], "steps": info["events"]}
    return result
