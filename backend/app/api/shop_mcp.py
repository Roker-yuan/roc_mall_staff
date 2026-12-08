"""Local, shop-scoped MCP endpoint for StaffDeck's existing collection queue."""

import hashlib
import json
import re
import secrets
from datetime import date, datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from app.api.shop_sync import AdminUser, RunRequest, ShopDatabase, queue_run
from app.db.models import User
from app.shop_sync.catalog import platform_catalog
from app.shop_sync.models import (
    REPORT_LABELS, TRANSACTION_REPORTS, ReportKind, RunState, ShopConnection,
    ShopMcpConnector, ShopPlatform, ShopReport, ShopRun,
)

router = APIRouter(prefix="/api/enterprise/shop-sync/mcp", tags=["shop-sync-mcp"])
LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", re.I)
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
NO_CACHE = {"Cache-Control": "no-store"}
MAX_MESSAGE_BYTES = 32 * 1024
ShopID = Annotated[str, Field(min_length=1, max_length=120)]
TOKEN = re.compile(r"sdmcp_[A-Za-z0-9_-]{43}")


class ConnectorCreate(BaseModel):
    label: str = Field(min_length=1, max_length=100, pattern=r"\S")
    shop_ids: list[ShopID] = Field(min_length=1, max_length=100)
    allow_collect: bool = False


class ConnectorRead(BaseModel):
    id: str
    label: str
    shop_ids: list[str]
    allow_collect: bool
    created_at: datetime


class ConnectorCreated(ConnectorRead):
    token: str


def read_connector(connector: ShopMcpConnector) -> ConnectorRead:
    return ConnectorRead(
        id=connector.id, label=connector.label, shop_ids=connector.allowed_shops,
        allow_collect=connector.allow_collect, created_at=connector.created_at,
    )


def local_only(request: Request) -> None:
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if (
        request.client is None or request.client.host not in {"127.0.0.1", "::1"}
        or not LOCAL_HOST.fullmatch(host)
        or (origin is not None and origin != f"{request.url.scheme}://{host}")
        or any(name in request.headers for name in ("forwarded", "x-forwarded-for", "x-forwarded-host"))
    ):
        raise HTTPException(403, "StaffDeck MCP 仅支持本机连接")


@router.get("/connectors", dependencies=[Depends(local_only)], response_model=list[ConnectorRead])
def list_connectors(user: AdminUser, db: ShopDatabase, response: Response):
    response.headers.update(NO_CACHE)
    rows = db.exec(
        select(ShopMcpConnector).where(ShopMcpConnector.tenant_id == user.tenant_id)
        .order_by(ShopMcpConnector.created_at.desc())
    ).all()
    return [read_connector(connector) for connector in rows]


@router.post("/connectors", dependencies=[Depends(local_only)], response_model=ConnectorCreated, status_code=201)
def create_connector(body: ConnectorCreate, user: AdminUser, db: ShopDatabase, response: Response):
    response.headers.update(NO_CACHE)
    shop_ids = list(dict.fromkeys(body.shop_ids))
    available = db.exec(
        select(ShopConnection.profile_id).where(
            ShopConnection.tenant_id == user.tenant_id, ShopConnection.profile_id.in_(shop_ids)
        )
    ).all()
    if set(available) != set(shop_ids):
        raise HTTPException(404, "有店铺不存在或不属于当前租户")
    token = "sdmcp_" + secrets.token_urlsafe(32)
    connector = ShopMcpConnector(
        tenant_id=user.tenant_id, label=body.label.strip(), allowed_shops=shop_ids, created_by=user.id,
        allow_collect=body.allow_collect, token_sha256=hashlib.sha256(token.encode()).hexdigest(),
    )
    db.add(connector)
    db.commit()
    db.refresh(connector)
    return ConnectorCreated(**read_connector(connector).model_dump(), token=token)


@router.delete("/connectors/{connector_id}", dependencies=[Depends(local_only)], status_code=204)
def revoke_connector(connector_id: str, user: AdminUser, db: ShopDatabase):
    connector = db.get(ShopMcpConnector, connector_id)
    if connector is None or connector.tenant_id != user.tenant_id:
        raise HTTPException(404, "连接器不存在")
    db.delete(connector)
    db.commit()
    return Response(status_code=204, headers=NO_CACHE)


def authenticate(request: Request, db: ShopDatabase) -> ShopMcpConnector:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and TOKEN.fullmatch(token):
        connector = db.exec(select(ShopMcpConnector).where(
            ShopMcpConnector.token_sha256 == hashlib.sha256(token.encode()).hexdigest()
        )).first()
        if connector is not None:
            owner = db.get(User, connector.created_by)
            if owner and owner.role == "admin" and owner.tenant_id == connector.tenant_id:
                return connector
    raise HTTPException(
        401, "StaffDeck MCP 令牌无效或已撤销",
        headers={**NO_CACHE, "WWW-Authenticate": "Bearer"},
    )


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListShops(ToolArgs):
    platform: ShopPlatform | None = None


class StartCollection(ToolArgs):
    shop_id: ShopID
    report_kind: ReportKind
    start_date: date
    end_date: date


class GetProgress(ToolArgs):
    run_id: ShopID


class GetResult(ToolArgs):
    run_id: ShopID | None = None
    shop_id: ShopID | None = None
    limit: int = Field(default=5, ge=1, le=20)

    @model_validator(mode="after")
    def one_selector(self):
        if (self.run_id is None) == (self.shop_id is None):
            raise ValueError("Provide exactly one of run_id or shop_id")
        return self


def shop_scope(connector: ShopMcpConnector):
    return (
        ShopConnection.tenant_id == connector.tenant_id,
        ShopConnection.profile_id.in_(connector.allowed_shops),
    )


def get_shop(db: Session, connector: ShopMcpConnector, shop_id: str) -> ShopConnection:
    shop = db.exec(select(ShopConnection).where(*shop_scope(connector), ShopConnection.profile_id == shop_id)).first()
    if shop is None:
        raise HTTPException(404, "在此连接器可访问的范围内未找到店铺")
    return shop


def get_run(db: Session, connector: ShopMcpConnector, run_id: str) -> ShopRun:
    run = db.exec(
        select(ShopRun).join(ShopConnection, ShopConnection.profile_id == ShopRun.connection_id)
        .where(*shop_scope(connector), ShopRun.tenant_id == connector.tenant_id,
               ShopRun.platform == ShopConnection.platform, ShopRun.id == run_id)
    ).first()
    if run is None:
        raise HTTPException(404, "在此连接器可访问的范围内未找到任务")
    return run


STATUS = {
    RunState.QUEUED: "排队中",
    RunState.RUNNING: "采集中",
    RunState.WAITING_PLATFORM_DOWNLOAD: "等待平台导出或验证",
    RunState.WAITING_LOGIN: "等待重新登录或验证",
    RunState.WAITING_EXPORT_PASSWORD: "等待导出密码",
    RunState.SUCCEEDED: "已归档",
    RunState.FAILED: "采集失败",
}
ATTENTION = {
    RunState.WAITING_LOGIN: "请在 StaffDeck 的店铺采集页面完成登录或平台验证，并补跑原任务。",
    RunState.WAITING_EXPORT_PASSWORD: "请在 StaffDeck 的采集窗口完成导出验证。",
    RunState.WAITING_PLATFORM_DOWNLOAD: "如采集窗口提示验证或手动导出，请在 StaffDeck 完成。",
    RunState.FAILED: "请在 StaffDeck 的采集记录查看具体原因及补跑选项。",
}


def run_summary(run: ShopRun) -> dict:
    return {
        "run_id": run.id, "shop_id": run.connection_id, "platform": run.platform,
        "report_kind": run.report_kind, "status": run.status, "status_label": STATUS[run.status],
        "start_date": run.start_date.isoformat(), "end_date": run.end_date.isoformat(),
        "created_at": run.created_at.replace(tzinfo=run.created_at.tzinfo or timezone.utc).isoformat(),
        "attention": ATTENTION.get(run.status),
    }


def run_result(db: Session, run: ShopRun) -> dict:
    rows = db.exec(select(ShopReport).where(ShopReport.run_id == run.id).order_by(ShopReport.kind)).all()
    records = [{
        "report_kind": row.kind, "label": REPORT_LABELS[row.kind], "extension": row.extension,
        "imported_rows": row.row_count if run.platform == ShopPlatform.TMALL and row.kind in TRANSACTION_REPORTS else None,
    } for row in rows]
    return {**run_summary(run), "archive_count": len(records), "archive_records": records,
            "archive_location": "StaffDeck → 店铺采集 → 采集记录 → 操作"}


def list_shops(db: Session, connector: ShopMcpConnector, args: ListShops) -> dict:
    query = select(ShopConnection).where(*shop_scope(connector))
    if args.platform:
        query = query.where(ShopConnection.platform == args.platform)
    catalog = platform_catalog()
    rows = db.exec(query.order_by(ShopConnection.platform, ShopConnection.shop_name)).all()
    return {"allow_collect": connector.allow_collect, "shops": [
        {"shop_id": row.profile_id, "platform": row.platform, "shop_name": row.shop_name,
         "login_state": row.login_state,
         "reports": [{"kind": kind, "name": REPORT_LABELS[kind]} for kind in catalog[row.platform].report_kinds]}
        for row in rows
    ]}


def start_collection(db: Session, connector: ShopMcpConnector, args: StartCollection) -> dict:
    if not connector.allow_collect:
        raise HTTPException(403, "这个连接器只允许查询，无法发起采集")
    shop = get_shop(db, connector, args.shop_id)
    request = RunRequest(connection_id=shop.profile_id, report_kind=args.report_kind,
                         start_date=args.start_date, end_date=args.end_date)
    row = queue_run(db, request, tenant_id=connector.tenant_id, actor_id=connector.created_by, platform=shop.platform)
    return run_summary(row)


def get_progress(db: Session, connector: ShopMcpConnector, args: GetProgress) -> dict:
    return run_summary(get_run(db, connector, args.run_id))


def get_result(db: Session, connector: ShopMcpConnector, args: GetResult) -> dict:
    if args.run_id is not None:
        return run_result(db, get_run(db, connector, args.run_id))
    shop = get_shop(db, connector, args.shop_id)
    rows = db.exec(select(ShopRun).where(
        ShopRun.tenant_id == connector.tenant_id, ShopRun.platform == shop.platform,
        ShopRun.connection_id == shop.profile_id, ShopRun.id.in_(select(ShopReport.run_id)),
    ).order_by(ShopRun.created_at.desc(), ShopRun.id.desc()).limit(args.limit)).all()
    return {"shop_id": shop.profile_id, "runs": [run_result(db, row) for row in rows]}


TOOLS = {
    "staffdeck_list_shops": (ListShops, list_shops, "查询连接器获准访问的店铺、登录状态和可采集报表。"),
    "staffdeck_start_collection": (StartCollection, start_collection,
        "按北京时间和所选报表提交采集，立即返回任务编号。先查询店铺及报表类型。同一店铺的各张报表请依次提交。"),
    "staffdeck_get_progress": (GetProgress, get_progress, "查询采集任务状态及需要在 StaffDeck 完成的操作。"),
    "staffdeck_get_result": (GetResult, get_result,
        "查询指定任务的汇总与归档清单，或按 shop_id 查询最近归档记录。原始文件在 StaffDeck 下载。"),
}


def rpc_error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def tool_result(data: dict, error: bool = False) -> dict:
    result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}], "isError": error}
    if not error:
        result["structuredContent"] = data
    return result


def dispatch(db: Session, connector: ShopMcpConnector, message) -> dict | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return rpc_error(None, -32600, "Invalid request")
    request_id = message.get("id")
    if "id" in message and type(request_id) not in (int, str):
        return rpc_error(None, -32600, "Invalid request ID")
    method = message.get("method")
    if not isinstance(method, str):
        if "id" in message and ("result" in message or "error" in message):
            return None
        return rpc_error(request_id, -32600, "Invalid request")
    if "id" not in message:
        return None
    params = message.get("params", {})
    if not isinstance(params, dict):
        return rpc_error(request_id, -32602, "Invalid params")

    if method == "initialize":
        requested = params.get("protocolVersion")
        protocol = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        result = {"protocolVersion": protocol, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "staffdeck-shop-sync", "version": "1.0.0"},
                  "instructions": "日期按北京时间解释。登录验证、导出密码及原始报表均在 StaffDeck 桌面端处理。"}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [
            {"name": name, "description": description, "inputSchema": schema.model_json_schema(),
             "annotations": {"readOnlyHint": handler is not start_collection,
                             "destructiveHint": False, "idempotentHint": handler is not start_collection,
                             "openWorldHint": handler is start_collection}}
            for name, (schema, handler, description) in TOOLS.items()
        ]}
    elif method == "tools/call":
        name = params.get("name")
        tool = TOOLS.get(name) if isinstance(name, str) else None
        if tool is None:
            return rpc_error(request_id, -32602, "Unknown tool")
        schema, handler, _ = tool
        try:
            result = tool_result(handler(db, connector, schema.model_validate(params.get("arguments", {}))))
        except ValidationError:
            result = tool_result({"code": 422, "message": "请按工具定义填写店铺、任务编号、报表类型和日期。"}, error=True)
        except HTTPException as exc:
            result = tool_result({"code": exc.status_code, "message": exc.detail}, error=True)
    else:
        return rpc_error(request_id, -32601, "Method not found")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


@router.post("", dependencies=[Depends(local_only)], include_in_schema=False)
async def mcp(request: Request, connector: Annotated[ShopMcpConnector, Depends(authenticate)], db: ShopDatabase):
    version = request.headers.get("mcp-protocol-version")
    if version and version not in SUPPORTED_PROTOCOLS:
        raise HTTPException(400, "Unsupported MCP protocol version")
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Expected application/json")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_MESSAGE_BYTES:
            raise HTTPException(413, "MCP message is too large")
        body.extend(chunk)
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        return JSONResponse(rpc_error(None, -32700, "Parse error"), status_code=400, headers=NO_CACHE)
    result = await run_in_threadpool(dispatch, db, connector, message)
    return JSONResponse(result, headers=NO_CACHE) if result is not None else Response(status_code=202, headers=NO_CACHE)
