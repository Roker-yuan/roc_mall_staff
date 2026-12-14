"""Local, shop-scoped MCP endpoint for ZHERON's existing collection queue."""

import hashlib
import json
import logging
import os
import re
import secrets
import sys
import tempfile
from contextlib import suppress
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import func, or_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from app import paths
from app.api.shop_sync import ACTIVE_RUN, AdminUser, RunRequest, ShopDatabase, matching_run_report, queue_run, requeue_run
from app.db.models import User, utc_now
from app.desktop_release import desktop_build
from app.general_skills.runtime_env import _bundled_python
from app.licensing import quota
from app.shop_sync import mcp_stdio
from app.shop_sync.catalog import platform_catalog
from app.shop_sync.models import (
    REPORT_LABELS, TRANSACTION_REPORTS, ReportKind, RunState, ShopConnection,
    ShopMcpConnector, ShopPlatform, ShopReport, ShopRun, shop_name_key,
)

router = APIRouter(prefix="/api/enterprise/shop-sync/mcp", tags=["shop-sync-mcp"])
LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", re.I)
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
NO_CACHE = {"Cache-Control": "no-store"}
MAX_MESSAGE_BYTES = 32 * 1024
ShopID = Annotated[str, Field(min_length=1, max_length=120)]
TOKEN = re.compile(r"sdmcp_[A-Za-z0-9_-]{43}")
ClientApp = Literal["workbuddy", "qwen", "custom"]
ConnectorStatus = Literal["ready", "pending", "paused", "revoked"]
logger = logging.getLogger(__name__)


def publish_discovery(app: FastAPI) -> None:
    raw_port = os.environ.get("STAFFDECK_MCP_LISTEN_PORT", "")
    if not re.fullmatch(r"[0-9]{1,5}", raw_port) or not 1 <= int(raw_port) <= 65535:
        return
    temporary = None
    try:
        filename = paths.user_data_dir() / mcp_stdio.DISCOVERY_FILENAME
        descriptor = {"port": int(raw_port), "key": secrets.token_hex(32)}
        with tempfile.NamedTemporaryFile(dir=filename.parent, encoding="utf-8", mode="w", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(descriptor, stream)
        temporary.replace(filename)
        app.state.shop_mcp_discovery = (filename, descriptor)
    except OSError:
        logger.warning("Could not publish local ZHERON MCP discovery")
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)


def remove_discovery(app: FastAPI) -> None:
    published = getattr(app.state, "shop_mcp_discovery", None)
    app.state.shop_mcp_discovery = None
    if published:
        filename, descriptor = published
        try:
            if json.loads(filename.read_text(encoding="utf-8")) == descriptor:
                filename.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


class ConnectorCreate(BaseModel):
    label: str = Field(min_length=1, max_length=100, pattern=r"\S")
    client_app: ClientApp | None = None
    shop_ids: list[ShopID] = Field(min_length=1, max_length=100)
    allow_collect: bool = False
    collect_shop_ids: list[ShopID] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_collect_scope(self):
        if self.collect_shop_ids is not None and not set(self.collect_shop_ids).issubset(self.shop_ids):
            raise ValueError("采集权限只能授予已勾选的店铺")
        return self


class ConnectorRead(BaseModel):
    id: str
    label: str
    client_app: ClientApp | None
    shop_ids: list[str]
    allow_collect: bool
    collect_shop_ids: list[str]
    created_at: datetime
    last_used_at: datetime | None
    status: ConnectorStatus


class ConnectorPage(BaseModel):
    items: list[ConnectorRead]
    total: int


class ConnectorPause(BaseModel):
    paused: bool


class ConnectorDiagnosticRequest(BaseModel):
    token: str | None = None


class ConnectorCreated(ConnectorRead):
    token: str


def connector_status(connector: ShopMcpConnector) -> ConnectorStatus:
    if connector.revoked_at is not None:
        return "revoked"
    if connector.paused_at is not None:
        return "paused"
    return "ready" if connector.last_used_at else "pending"


def read_connector(connector: ShopMcpConnector) -> ConnectorRead:
    collect_ids = collection_scope(connector)
    return ConnectorRead(
        id=connector.id, label=connector.label, client_app=connector.client_app, shop_ids=connector.allowed_shops,
        allow_collect=bool(collect_ids), collect_shop_ids=collect_ids, status=connector_status(connector),
        created_at=connector.created_at.replace(tzinfo=timezone.utc),
        last_used_at=connector.last_used_at.replace(tzinfo=timezone.utc) if connector.last_used_at else None,
    )


def collection_scope(connector: ShopMcpConnector) -> list[str]:
    if connector.collect_shop_ids is None:
        return connector.allowed_shops if connector.allow_collect else []
    granted = set(connector.collect_shop_ids)
    return [shop_id for shop_id in connector.allowed_shops if shop_id in granted]


def local_only(request: Request) -> None:
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if (
        request.client is None or request.client.host not in {"127.0.0.1", "::1"}
        or not LOCAL_HOST.fullmatch(host)
        or (origin is not None and origin != f"{request.url.scheme}://{host}")
        or any(name in request.headers for name in ("forwarded", "x-forwarded-for", "x-forwarded-host"))
    ):
        raise HTTPException(403, "ZHERON MCP 仅支持本机连接")


@router.get("/discovery", dependencies=[Depends(local_only)], include_in_schema=False)
def prove_desktop(request: Request, challenge: Annotated[str, Query(pattern=r"^[a-f0-9]{32}$")]):
    published = getattr(request.app.state, "shop_mcp_discovery", None)
    if published is None:
        raise HTTPException(404, "当前实例没有启用 MCP 自动连接")
    _, descriptor = published
    return JSONResponse({"proof": mcp_stdio.discovery_proof(descriptor["key"], challenge)}, headers=NO_CACHE)


@router.get("/connectors", dependencies=[Depends(local_only)], response_model=list[ConnectorRead])
def list_connectors(user: AdminUser, db: ShopDatabase, response: Response):
    response.headers.update(NO_CACHE)
    rows = db.exec(
        select(ShopMcpConnector).where(
            ShopMcpConnector.tenant_id == user.tenant_id, ShopMcpConnector.revoked_at.is_(None)
        )
        .order_by(ShopMcpConnector.created_at.desc())
    ).all()
    return [read_connector(connector) for connector in rows]


@router.get("/connectors/page", dependencies=[Depends(local_only)], response_model=ConnectorPage)
def page_connectors(
    user: AdminUser, db: ShopDatabase, response: Response,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    search: Annotated[str, Query(max_length=120)] = "",
    platform: ShopPlatform | None = None,
    app: ClientApp | Literal["legacy"] | None = None,
    status: ConnectorStatus | None = None,
):
    response.headers.update(NO_CACHE)
    connector = ShopMcpConnector
    filters = [connector.tenant_id == user.tenant_id]
    if status == "revoked":
        filters.append(connector.revoked_at.is_not(None))
    else:
        filters.append(connector.revoked_at.is_(None))
        if status == "paused":
            filters.append(connector.paused_at.is_not(None))
        elif status in {"ready", "pending"}:
            filters.append(connector.paused_at.is_(None))
            filters.append(connector.last_used_at.is_not(None) if status == "ready" else connector.last_used_at.is_(None))
    if app:
        filters.append(connector.client_app.is_(None) if app == "legacy" else connector.client_app == app)

    granted = func.json_each(connector.allowed_shops).table_valued("value")
    shops = select(ShopConnection.profile_id).join(granted, ShopConnection.profile_id == granted.c.value).where(
        ShopConnection.tenant_id == user.tenant_id,
    ).correlate(connector)
    if platform:
        shops = shops.where(ShopConnection.platform == platform)
        filters.append(shops.exists())

    keyword = search.strip().lower()
    if keyword:
        filters.append(or_(
            func.lower(connector.label).contains(keyword, autoescape=True),
            shops.where(func.lower(ShopConnection.shop_name).contains(keyword, autoescape=True)).exists(),
        ))
    total = db.exec(select(func.count()).select_from(connector).where(*filters)).one()
    rows = db.exec(select(connector).where(*filters).order_by(
        connector.created_at.desc(), connector.id.desc()
    ).offset((page - 1) * limit).limit(limit)).all()
    return ConnectorPage(items=[read_connector(row) for row in rows], total=total)


@router.get("/shops", dependencies=[Depends(local_only)])
def connector_shops(user: AdminUser, db: ShopDatabase, response: Response):
    response.headers.update(NO_CACHE)
    rows = db.exec(select(ShopConnection.profile_id, ShopConnection.shop_name, ShopConnection.platform).where(
        ShopConnection.tenant_id == user.tenant_id,
    ).order_by(ShopConnection.platform, ShopConnection.shop_name, ShopConnection.profile_id)).all()
    return [{"profile_id": profile_id, "shop_name": name, "platform": platform} for profile_id, name, platform in rows]


@router.get("/setup", dependencies=[Depends(local_only)])
def connector_setup(request: Request, user: AdminUser, response: Response):
    response.headers.update(NO_CACHE)
    frozen = paths.is_frozen()
    command = _bundled_python() if frozen else Path(sys.executable)
    script = paths.resource_dir() / "shop-sync-mcp" / "mcp_stdio.py" if frozen else Path(mcp_stdio.__file__)
    url = str(request.base_url).rstrip("/") + router.prefix
    build = desktop_build()
    published = getattr(request.app.state, "shop_mcp_discovery", None)
    address_args = ["--discovery-file", str(published[0])] if published else ["--url", url]
    return {
        "url": url, "version": build.version, "edition": build.edition,
        "auto_discovery": published is not None,
        "packaged": frozen,
        "workbuddy": {
            "type": "stdio", "command": str(command),
            "args": [str(script), *address_args, "--token-file", "替换为本机令牌文件的绝对路径"],
        } if command.is_file() and script.is_file() else None,
    }


def connector_permissions(body: ConnectorCreate, user: User, db: Session):
    quota.require_feature(db, user.tenant_id, "mcp.external")
    shop_ids = list(dict.fromkeys(body.shop_ids))
    available = db.exec(
        select(ShopConnection.profile_id).where(
            ShopConnection.tenant_id == user.tenant_id, ShopConnection.profile_id.in_(shop_ids)
        )
    ).all()
    if set(available) != set(shop_ids):
        raise HTTPException(404, "有店铺不存在或不属于当前租户")
    collect_ids = (shop_ids if body.allow_collect else []) if body.collect_shop_ids is None else list(dict.fromkeys(body.collect_shop_ids))
    return {
        "label": body.label.strip(), "allowed_shops": shop_ids, "collect_shop_ids": collect_ids,
        # Older builds only understand the global flag. Mixed grants must fail closed there.
        "allow_collect": set(collect_ids) == set(shop_ids),
    }


def get_connector(db: Session, user: User, connector_id: str, *, include_revoked: bool = False) -> ShopMcpConnector:
    connector = db.get(ShopMcpConnector, connector_id)
    if connector is None or connector.tenant_id != user.tenant_id:
        raise HTTPException(404, "连接器不存在")
    if connector.revoked_at and not include_revoked:
        raise HTTPException(404, "连接器已撤销")
    return connector


def owner_can_connect(db: Session, connector: ShopMcpConnector) -> bool:
    try:
        quota.require_feature(db, connector.tenant_id, "mcp.external")
    except HTTPException:
        return False
    owner = db.get(User, connector.created_by)
    return bool(owner and owner.role == "admin" and owner.tenant_id == connector.tenant_id)


@router.post("/connectors", dependencies=[Depends(local_only)], response_model=ConnectorCreated, status_code=201)
def create_connector(body: ConnectorCreate, user: AdminUser, db: ShopDatabase, response: Response):
    response.headers.update(NO_CACHE)
    permissions = connector_permissions(body, user, db)
    token = "sdmcp_" + secrets.token_urlsafe(32)
    connector = ShopMcpConnector(
        tenant_id=user.tenant_id, created_by=user.id, client_app=body.client_app,
        token_sha256=hashlib.sha256(token.encode()).hexdigest(),
        **permissions,
    )
    db.add(connector)
    db.commit()
    db.refresh(connector)
    return ConnectorCreated(**read_connector(connector).model_dump(), token=token)


@router.put("/connectors/{connector_id}", dependencies=[Depends(local_only)], response_model=ConnectorRead)
def update_connector(connector_id: str, body: ConnectorCreate, user: AdminUser, db: ShopDatabase, response: Response):
    response.headers.update(NO_CACHE)
    connector = get_connector(db, user, connector_id)
    connector.sqlmodel_update(connector_permissions(body, user, db))
    if "client_app" in body.model_fields_set:
        connector.client_app = body.client_app
    db.add(connector)
    db.commit()
    db.refresh(connector)
    return read_connector(connector)


@router.put("/connectors/{connector_id}/status", dependencies=[Depends(local_only)], response_model=ConnectorRead)
def pause_connector(connector_id: str, body: ConnectorPause, user: AdminUser, db: ShopDatabase, response: Response):
    response.headers.update(NO_CACHE)
    connector = get_connector(db, user, connector_id)
    connector.paused_at = (connector.paused_at or utc_now()) if body.paused else None
    db.add(connector)
    db.commit()
    db.refresh(connector)
    return read_connector(connector)


@router.post("/connectors/{connector_id}/rotate", dependencies=[Depends(local_only)], response_model=ConnectorCreated)
def rotate_connector(connector_id: str, user: AdminUser, db: ShopDatabase, response: Response):
    response.headers.update(NO_CACHE)
    connector = get_connector(db, user, connector_id)
    token = "sdmcp_" + secrets.token_urlsafe(32)
    changed = db.execute(update(ShopMcpConnector).where(
        ShopMcpConnector.id == connector.id, ShopMcpConnector.revoked_at.is_(None),
    ).values(token_sha256=hashlib.sha256(token.encode()).hexdigest(), last_used_at=None))
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(404, "连接器已撤销")
    db.commit()
    db.refresh(connector)
    return ConnectorCreated(**read_connector(connector).model_dump(), token=token)


@router.post("/connectors/{connector_id}/diagnose", dependencies=[Depends(local_only)])
def diagnose_connector(
    connector_id: str, body: ConnectorDiagnosticRequest, user: AdminUser, db: ShopDatabase, response: Response,
):
    response.headers.update(NO_CACHE)
    connector = get_connector(db, user, connector_id, include_revoked=True)
    snapshot = read_connector(connector)
    available = db.exec(select(ShopConnection.profile_id).where(
        ShopConnection.tenant_id == user.tenant_id, ShopConnection.profile_id.in_(connector.allowed_shops),
    )).all()
    token_check = "not_checked"
    if body.token is not None:
        if snapshot.status == "revoked":
            token_check = "revoked"
        elif TOKEN.fullmatch(body.token) and secrets.compare_digest(
            connector.token_sha256, hashlib.sha256(body.token.encode()).hexdigest()
        ):
            if snapshot.status == "paused":
                token_check = "paused"
            else:
                token_check = "valid" if owner_can_connect(db, connector) else "owner_unavailable"
        else:
            token_check = "mismatch"
    return {"status": snapshot.status, "last_used_at": snapshot.last_used_at, "token_check": token_check,
            "available_count": len(available), "missing_count": len(set(connector.allowed_shops) - set(available))}


@router.delete("/connectors/{connector_id}", dependencies=[Depends(local_only)], status_code=204)
def revoke_connector(connector_id: str, user: AdminUser, db: ShopDatabase):
    connector = get_connector(db, user, connector_id)
    connector.revoked_at = utc_now()
    # Older builds do not read revoked_at. Invalidate their token lookup as well.
    connector.token_sha256 = secrets.token_hex(32)
    db.add(connector)
    db.commit()
    return Response(status_code=204, headers=NO_CACHE)


def authenticate(request: Request, db: ShopDatabase) -> ShopMcpConnector:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and TOKEN.fullmatch(token):
        connector = db.exec(select(ShopMcpConnector).where(
            ShopMcpConnector.token_sha256 == hashlib.sha256(token.encode()).hexdigest()
        )).first()
        if connector is not None and not connector.revoked_at and owner_can_connect(db, connector):
            if connector.paused_at:
                raise HTTPException(403, "ZHERON MCP 连接器已暂停", headers=NO_CACHE)
            return connector
    raise HTTPException(
        401, "ZHERON MCP 令牌无效或已撤销",
        headers={**NO_CACHE, "WWW-Authenticate": "Bearer"},
    )


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListShops(ToolArgs):
    platform: ShopPlatform | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120, description="店铺名称关键词")


class StartCollection(ToolArgs):
    shop_id: ShopID
    report_kind: ReportKind | None = None
    report_kinds: list[ReportKind] | None = Field(default=None, min_length=2, max_length=10)
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def choose_report_input(self):
        if (self.report_kind is None) == (self.report_kinds is None):
            raise ValueError("请选择 report_kind 或 report_kinds")
        return self


class GetProgress(ToolArgs):
    run_id: ShopID


class RetryCollection(ToolArgs):
    run_id: ShopID


class ListRuns(ToolArgs):
    shop_id: ShopID | None = None
    platform: ShopPlatform | None = None
    report_kind: ReportKind | None = None
    status: Literal["all", "active", "attention", "archived", "failed"] = "all"
    start_date: date | None = Field(default=None, description="报表日期范围的下限，包含当天")
    end_date: date | None = Field(default=None, description="报表日期范围的上限，包含当天")
    limit: int = Field(default=10, ge=1, le=20)
    offset: int = Field(default=0, ge=0, le=10000)

    @model_validator(mode="after")
    def date_order(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("结束日期必须等于或晚于开始日期")
        return self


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
               ShopRun.platform == ShopConnection.platform, ShopRun.deleted_at.is_(None), ShopRun.id == run_id)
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
    RunState.WAITING_LOGIN: "请先在 ZHERON 登录店铺。登录后可补跑原任务。",
    RunState.WAITING_EXPORT_PASSWORD: "请在 ZHERON 的采集窗口完成导出验证。",
    RunState.WAITING_PLATFORM_DOWNLOAD: "如采集窗口提示验证或手动导出，请在 ZHERON 完成。",
    RunState.FAILED: "请在 ZHERON 的采集记录查看具体原因及补跑选项。",
}

RUN_FILTERS = {
    "active": ACTIVE_RUN,
    "attention": tuple(ATTENTION),
    "archived": (RunState.SUCCEEDED,),
    "failed": (RunState.FAILED,),
}
SCOPE_HINT = "仅显示此连接器已获授权的店铺。若新店已绑定，请在 ZHERON 的「店铺采集 → MCP 接入」编辑连接器授权。"


def run_summary(run: ShopRun) -> dict:
    return {
        "run_id": run.id, "shop_id": run.connection_id, "platform": run.platform,
        "report_kind": run.report_kind, "report_kinds": list(run.requested_reports()),
        "report_name": f"多报表采集（{len(run.report_kinds)} 份）" if run.report_kinds else REPORT_LABELS.get(run.report_kind, "订单和退款"),
        "current_report_kind": run.current_report_kind,
        "status": run.status, "status_label": STATUS[run.status],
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
    archive_kinds = {row.kind for row in rows}
    failures = set(run.failed_report_kinds or [])
    per_report = [
        {"report_kind": kind, "label": REPORT_LABELS[kind], "status":
         "archived" if kind in archive_kinds else
         "failed" if kind in failures else
         run.status if kind == run.current_report_kind else
         "not_collected" if run.status == RunState.FAILED else "pending"}
        for kind in run.requested_reports()
    ]
    return {**run_summary(run), "archive_count": len(records), "archive_records": records, "report_results": per_report,
            "archive_location": "ZHERON → 店铺采集 → 采集记录 → 操作"}


def list_shops(db: Session, connector: ShopMcpConnector, args: ListShops) -> dict:
    query = select(ShopConnection).where(*shop_scope(connector))
    if args.platform:
        query = query.where(ShopConnection.platform == args.platform)
    catalog = platform_catalog()
    rows = db.exec(query.order_by(ShopConnection.platform, ShopConnection.shop_name)).all()
    keyword = shop_name_key(args.name or "")
    collect_ids = set(collection_scope(connector))
    shops = [
        {"shop_id": row.profile_id, "platform": row.platform, "shop_name": row.shop_name,
         "login_state": row.login_state, "allow_collect": row.profile_id in collect_ids,
         "reports": [{"kind": kind, "name": REPORT_LABELS[kind]} for kind in catalog[row.platform].report_kinds]}
        for row in rows if not keyword or keyword in shop_name_key(row.shop_name)
    ]
    return {
        "scope": "authorized_shops_only", "scope_hint": SCOPE_HINT, "match_count": len(shops),
        "allow_collect": bool(collect_ids), "shops": shops,
    }


def start_collection(db: Session, connector: ShopMcpConnector, args: StartCollection) -> dict:
    shop = get_shop(db, connector, args.shop_id)
    require_collection_grant(connector, shop.profile_id)
    request = RunRequest(connection_id=shop.profile_id, report_kind=args.report_kind,
                         report_kinds=args.report_kinds,
                         start_date=args.start_date, end_date=args.end_date)
    row = queue_run(db, request, tenant_id=connector.tenant_id, actor_id=connector.created_by, platform=shop.platform)
    return run_summary(row)


def get_progress(db: Session, connector: ShopMcpConnector, args: GetProgress) -> dict:
    run = get_run(db, connector, args.run_id)
    return run_result(db, run) if run.report_kinds else run_summary(run)


def require_collection_grant(connector: ShopMcpConnector, shop_id: str) -> None:
    if shop_id not in collection_scope(connector):
        raise HTTPException(403, "此连接器对该店铺只有查询权限。请在 ZHERON 中编辑连接器授权。")


def retry_collection(db: Session, connector: ShopMcpConnector, args: RetryCollection) -> dict:
    run = get_run(db, connector, args.run_id)
    require_collection_grant(connector, run.connection_id)
    return run_summary(requeue_run(db, run))


def list_runs(db: Session, connector: ShopMcpConnector, args: ListRuns) -> dict:
    query = select(ShopRun, ShopConnection.shop_name).join(
        ShopConnection, ShopConnection.profile_id == ShopRun.connection_id,
    ).where(
        ShopRun.deleted_at.is_(None), *shop_scope(connector), ShopRun.tenant_id == connector.tenant_id, ShopRun.platform == ShopConnection.platform,
    )
    if args.shop_id:
        shop = get_shop(db, connector, args.shop_id)
        query = query.where(ShopRun.connection_id == shop.profile_id)
    if args.platform:
        query = query.where(ShopRun.platform == args.platform)
    if args.report_kind:
        matching_report = select(ShopReport.run_id).where(ShopReport.kind == args.report_kind)
        query = query.where(or_(matching_run_report(args.report_kind), ShopRun.id.in_(matching_report)))
    if args.status in RUN_FILTERS:
        query = query.where(ShopRun.status.in_(RUN_FILTERS[args.status]))
    if args.start_date:
        query = query.where(ShopRun.end_date >= args.start_date)
    if args.end_date:
        query = query.where(ShopRun.start_date <= args.end_date)
    window = query.order_by(ShopRun.created_at.desc(), ShopRun.id.desc()).offset(args.offset).limit(args.limit + 1)
    rows = db.exec(window).all()
    next_offset = args.offset + args.limit
    return {
        "scope": "authorized_shops_only", "scope_hint": SCOPE_HINT,
        "runs": [{**run_summary(run), "shop_name": name} for run, name in rows[:args.limit]],
        "next_offset": next_offset if len(rows) > args.limit and next_offset <= 10000 else None,
    }


def get_result(db: Session, connector: ShopMcpConnector, args: GetResult) -> dict:
    if args.run_id is not None:
        return run_result(db, get_run(db, connector, args.run_id))
    shop = get_shop(db, connector, args.shop_id)
    rows = db.exec(select(ShopRun).where(
        ShopRun.tenant_id == connector.tenant_id, ShopRun.platform == shop.platform,
        ShopRun.deleted_at.is_(None), ShopRun.connection_id == shop.profile_id, ShopRun.id.in_(select(ShopReport.run_id)),
    ).order_by(ShopRun.created_at.desc(), ShopRun.id.desc()).limit(args.limit)).all()
    return {"shop_id": shop.profile_id, "runs": [run_result(db, row) for row in rows]}


TOOLS = {
    "zheron_list_shops": (ListShops, list_shops,
        "仅查询此连接器已获授权的店铺。可按平台或名称关键词筛选，返回各店铺的查询和采集权限。"
        "结果不能用于判断 ZHERON 共绑定了多少家店铺。"),
    "zheron_start_collection": (StartCollection, start_collection,
        "按北京时间提交采集，立即返回任务编号。单份用 report_kind，同一店铺多份用 report_kinds，"
        "按列表顺序采集并共用一个任务编号。用进度或结果工具查询每份报表的状态。"),
    "zheron_get_progress": (GetProgress, get_progress, "查询采集任务状态及需要在 ZHERON 完成的操作。"),
    "zheron_list_runs": (ListRuns, list_runs,
        "查询已授权店铺的采集记录。无需任务编号，可按店铺、平台、报表、状态和报表日期筛选。"
        "用返回的 run_id 查询进度或归档详情。"),
    "zheron_retry_collection": (RetryCollection, retry_collection,
        "经用户请求补跑失败的原任务。若任务在等待登录，须先在 ZHERON 完成登录，再补跑。需要该店铺的采集权限。"),
    "zheron_get_result": (GetResult, get_result,
        "查询指定任务的汇总与归档清单，或按 shop_id 查询最近归档记录。原始文件在 ZHERON 下载。"),
}
WRITE_TOOLS = {start_collection, retry_collection}


def rpc_error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def tool_result(data: dict, error: bool = False) -> dict:
    result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}], "isError": error}
    if not error:
        result["structuredContent"] = data
    return result


def record_tool_use(db: Session, connector_id: str, token_sha256: str) -> None:
    now = utc_now()
    try:
        db.execute(update(ShopMcpConnector).where(
            ShopMcpConnector.id == connector_id,
            ShopMcpConnector.token_sha256 == token_sha256,
            ShopMcpConnector.paused_at.is_(None),
            ShopMcpConnector.revoked_at.is_(None),
            or_(ShopMcpConnector.last_used_at.is_(None), ShopMcpConnector.last_used_at < now - timedelta(minutes=1)),
        ).values(last_used_at=now))
        db.commit()
    except SQLAlchemyError:
        db.rollback()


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
                  "serverInfo": {"name": "zheron-shop-sync", "version": "1.3.0"},
                  "instructions": SCOPE_HINT + "日期按北京时间解释。登录验证、导出密码及原始报表均在 ZHERON 桌面端处理。"}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [
            {"name": name, "description": description, "inputSchema": schema.model_json_schema(),
             "annotations": {"readOnlyHint": handler not in WRITE_TOOLS,
                             "destructiveHint": False, "idempotentHint": handler not in WRITE_TOOLS,
                             "openWorldHint": handler in WRITE_TOOLS}}
            for name, (schema, handler, description) in TOOLS.items()
        ]}
    elif method == "tools/call":
        name = params.get("name")
        # Older clients may cache tool names. Keep calls working, but advertise
        # only the new brand in tools/list and newly copied configurations.
        if isinstance(name, str) and name.startswith("staffdeck_"):
            name = "zheron_" + name.removeprefix("staffdeck_")
        tool = TOOLS.get(name) if isinstance(name, str) else None
        if tool is None:
            return rpc_error(request_id, -32602, "Unknown tool")
        schema, handler, _ = tool
        token_sha256 = connector.token_sha256
        should_record_use = connector.last_used_at is None or connector.last_used_at < utc_now() - timedelta(minutes=1)
        try:
            result = tool_result(handler(db, connector, schema.model_validate(params.get("arguments", {}))))
            if should_record_use:
                record_tool_use(db, connector.id, token_sha256)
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
