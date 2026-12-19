import re
from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from urllib.parse import quote
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, or_, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.db import get_session
from app.db.models import User, utc_now
from app.licensing import quota
from app.paths import user_data_dir
from app.security.permissions import require_tenant_admin
from app.shop_sync.analysis import AnalysisRequest, analyze
from app.shop_sync.catalog import PlatformDefinition, platform_catalog
from app.shop_sync.models import (
    BindingState,
    JD_SHANGZHI_REPORTS,
    LoginState,
    ReportKind,
    RunState,
    ShopBinding,
    ShopConnection,
    ShopPlatform,
    ShopReport,
    ShopRun,
    TRANSACTION_REPORTS,
    TmallShopSettings,
    ShopLoginSettings,
    ShopMcpConnector,
    shop_name_key,
    native_export_allowed,
)
from app.shop_sync.protected_settings import ShopSecretError, protect_export_password, protect_login_password
from app.shop_sync.reports import artifact_path
from app.shop_sync.storage import StorageError, save_download, storage_write

router = APIRouter(prefix="/api/enterprise/shop-sync", tags=["shop-sync"])
ACTIVE_RUN = (
    RunState.QUEUED, RunState.RUNNING, RunState.WAITING_LOGIN,
    RunState.WAITING_EXPORT_PASSWORD, RunState.WAITING_PLATFORM_DOWNLOAD,
)
AdminUser = Annotated[User, Depends(require_tenant_admin)]
ShopDatabase = Annotated[Session, Depends(get_session)]


class LoginRequest(BaseModel):
    shop_name: str = Field(min_length=1, max_length=160)
    connection_id: str | None = None


class OpenShopRequest(BaseModel):
    connection_id: str = Field(min_length=1)


class RunRequest(BaseModel):
    start_date: date
    end_date: date
    connection_id: str | None = None
    report_kind: ReportKind | None = None
    report_kinds: list[ReportKind] | None = Field(default=None, min_length=2, max_length=10)


class ConnectionRead(BaseModel):
    profile_id: str
    platform: ShopPlatform
    shop_name: str
    login_state: LoginState
    login_error: str | None
    open_requested: bool
    account_name: str | None


class BindingRead(BaseModel):
    id: str
    platform: ShopPlatform
    state: BindingState
    shop_name: str | None
    connection_id: str | None
    error: str | None


class TmallSettingsRead(BaseModel):
    quick_accountant_export_password_configured: bool


async def _export_password(request: Request) -> str | None:
    try:
        body = await request.json()
    except (ValueError, UnicodeError):
        body = None
    if not isinstance(body, dict) or "quick_accountant_export_password" not in body:
        raise HTTPException(422, "请填写快计师导出密码")
    value = body["quick_accountant_export_password"]
    if value is not None and (
        not isinstance(value, str) or not re.fullmatch(r"(?=.*[a-zA-Z])(?=.*[0-9])[a-zA-Z0-9]{6,16}", value)
    ):
        raise HTTPException(422, "快计师导出密码应为 6–16 位，且包含字母和数字")
    return value


class ReportRead(BaseModel):
    kind: ReportKind
    row_count: int
    extension: str


class RunRead(BaseModel):
    id: str
    shop_name: str | None = None
    platform: ShopPlatform
    connection_id: str
    start_date: date
    end_date: date
    report_kind: ReportKind | None = None
    report_kinds: list[ReportKind] | None = None
    failed_report_kinds: list[ReportKind] | None = None
    current_report_kind: ReportKind | None = None
    status: RunState
    created_at: datetime
    error: str | None
    reports: list[ReportRead]


class RunHistoryRead(BaseModel):
    items: list[RunRead]
    total: int
    active_run: RunRead | None = None
    latest_run: RunRead | None = None


def _read_run(db: Session, row: ShopRun, reports=None, shop_name: str | None = None) -> RunRead:
    if reports is None:
        reports = db.exec(select(ShopReport).where(ShopReport.run_id == row.id)).all()
    return RunRead(
        id=row.id,
        shop_name=shop_name,
        platform=row.platform,
        connection_id=row.connection_id,
        start_date=row.start_date,
        end_date=row.end_date,
        report_kind=row.report_kind,
        report_kinds=row.report_kinds,
        failed_report_kinds=row.failed_report_kinds,
        current_report_kind=row.current_report_kind,
        status=row.status,
        created_at=row.created_at,
        error=row.error,
        reports=[ReportRead.model_validate(report, from_attributes=True) for report in reports],
    )


def _lock_connection(
    db: Session, tenant_id: str, *, platform: ShopPlatform = ShopPlatform.TMALL,
    connection_id: str | None = None, shop_key: str | None = None,
) -> ShopConnection | None:
    # Serialize changes to this store's queue, including simultaneous manual submissions.
    condition = [ShopConnection.tenant_id == tenant_id, ShopConnection.platform == platform]
    if connection_id:
        condition.append(ShopConnection.profile_id == connection_id)
    if shop_key:
        condition.append(ShopConnection.shop_key == shop_key)
    db.execute(update(ShopConnection).where(*condition).values(shop_name=ShopConnection.shop_name))
    matches = db.exec(select(ShopConnection).where(*condition).limit(2)).all()
    if len(matches) > 1:
        raise HTTPException(422, "请选择要采集的店铺")
    if not matches and connection_id:
        raise HTTPException(404, "店铺不存在")
    return matches[0] if matches else None


def _active_run(db: Session, connection_id: str) -> ShopRun | None:
    return db.exec(
        select(ShopRun).where(
            ShopRun.connection_id == connection_id, ShopRun.status.in_(ACTIVE_RUN)
        )
    ).first()


def _get_run(db: Session, tenant_id: str, run_id: str, platform: ShopPlatform) -> ShopRun:
    row = db.get(ShopRun, run_id)
    if not row or row.deleted_at is not None or row.tenant_id != tenant_id or row.platform != platform:
        raise HTTPException(404, "采集记录不存在")
    return row


def _require_binding(platform: ShopPlatform) -> None:
    definition = platform_catalog()[platform]
    if not definition.binding_enabled:
        raise HTTPException(409, f"当前版本暂未开放{definition.name}店铺绑定")


def _require_collection(platform: ShopPlatform, kind: ReportKind | None) -> None:
    definition = platform_catalog()[platform]
    if not definition.collection_enabled:
        raise HTTPException(409, f"当前版本暂未开放{definition.name}报表采集")
    if platform == ShopPlatform.JD and kind is None:
        raise HTTPException(422, "请选择一份京东报表")
    if kind is not None and kind not in definition.report_kinds:
        raise HTTPException(422, "当前版本暂不支持该报表")


def matching_run_report(kind: ReportKind):
    matches = [ShopRun.report_kind == kind, cast(ShopRun.report_kinds, String).contains(f'"{kind.value}"', autoescape=True)]
    if kind in TRANSACTION_REPORTS:
        matches.append((ShopRun.platform == ShopPlatform.TMALL) & ShopRun.report_kind.is_(None) & ShopRun.report_kinds.is_(None))
    return or_(*matches)


@router.get("/platforms", response_model=list[PlatformDefinition])
def platform_definitions(_user: AdminUser):
    return list(platform_catalog().values())


@router.get("/platforms/{platform}", response_model=PlatformDefinition)
def platform_definition(platform: ShopPlatform, _user: AdminUser):
    return platform_catalog()[platform]


@router.get("/connection", response_model=ConnectionRead | None)
def connection(user: AdminUser, db: ShopDatabase, connection_id: str | None = None, platform: ShopPlatform = ShopPlatform.TMALL):
    query = select(ShopConnection).where(ShopConnection.tenant_id == user.tenant_id, ShopConnection.platform == platform)
    if connection_id:
        query = query.where(ShopConnection.profile_id == connection_id)
    return db.exec(query.order_by(ShopConnection.shop_name, ShopConnection.profile_id)).first()


@router.get("/connections", response_model=list[ConnectionRead])
def connections(user: AdminUser, db: ShopDatabase, platform: ShopPlatform = ShopPlatform.TMALL):
    return db.exec(
        select(ShopConnection)
        .where(ShopConnection.tenant_id == user.tenant_id, ShopConnection.platform == platform)
        .order_by(ShopConnection.shop_name, ShopConnection.profile_id)
    ).all()


@router.get("/bindings/current", response_model=BindingRead | None)
def current_binding(user: AdminUser, db: ShopDatabase, platform: ShopPlatform = ShopPlatform.TMALL):
    return db.exec(
        select(ShopBinding)
        .where(ShopBinding.tenant_id == user.tenant_id, ShopBinding.platform == platform)
        .order_by(ShopBinding.created_at.desc(), ShopBinding.id.desc())
    ).first()


@router.post("/bindings", response_model=BindingRead, status_code=202)
def start_binding(user: AdminUser, db: ShopDatabase, platform: ShopPlatform = ShopPlatform.TMALL):
    _require_binding(platform)
    active = select(ShopBinding).where(
        ShopBinding.tenant_id == user.tenant_id, ShopBinding.platform == platform, ShopBinding.active.is_(True),
    )
    binding = db.exec(active).first()
    if binding:
        return binding
    binding = ShopBinding(tenant_id=user.tenant_id, platform=platform)
    db.add(binding)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.exec(active).first()
        if existing:
            return existing
        raise HTTPException(409, "请重试扫码绑定")
    db.refresh(binding)
    return binding


@router.get("/connections/{connection_id}/tmall-settings", response_model=TmallSettingsRead)
def read_tmall_settings(connection_id: str, user: AdminUser, db: ShopDatabase):
    _require_collection(ShopPlatform.TMALL, ReportKind.QUICK_ACCOUNTANT_ORDERS)
    shop = db.get(ShopConnection, connection_id)
    if not shop or shop.tenant_id != user.tenant_id or shop.platform != ShopPlatform.TMALL:
        raise HTTPException(404, "店铺不存在")
    settings = db.get(TmallShopSettings, shop.profile_id)
    return TmallSettingsRead(quick_accountant_export_password_configured=bool(
        settings and settings.quick_accountant_export_password_encrypted,
    ))


@router.put("/connections/{connection_id}/tmall-settings", response_model=TmallSettingsRead)
def update_tmall_settings(
    connection_id: str, user: AdminUser, db: ShopDatabase,
    password: Annotated[str | None, Depends(_export_password)],
):
    _require_collection(ShopPlatform.TMALL, ReportKind.QUICK_ACCOUNTANT_ORDERS)
    shop = _lock_connection(db, user.tenant_id, connection_id=connection_id)
    active = _active_run(db, shop.profile_id)
    if active and active.report_kind == ReportKind.QUICK_ACCOUNTANT_ORDERS:
        raise HTTPException(409, "请等待当前快计师采集结束后再修改设置")
    settings = db.get(TmallShopSettings, shop.profile_id)
    if password is None:
        if settings:
            settings.quick_accountant_export_password_encrypted = ""
            db.add(settings)
    else:
        try:
            encrypted = protect_export_password(password, shop)
        except ShopSecretError as exc:
            raise HTTPException(503, str(exc)) from exc
        settings = settings or TmallShopSettings(profile_id=shop.profile_id)
        settings.quick_accountant_export_password_encrypted = encrypted
        db.add(settings)
    db.commit()
    return TmallSettingsRead(quick_accountant_export_password_configured=password is not None)


@router.post("/connection/login", response_model=ConnectionRead, status_code=202)
def request_login(
    request: LoginRequest,
    user: AdminUser,
    db: ShopDatabase,
    platform: ShopPlatform = ShopPlatform.TMALL,
):
    _require_binding(platform)
    requires_binding = platform in {ShopPlatform.JD, ShopPlatform.PINDUODUO}
    if requires_binding and not request.connection_id:
        raise HTTPException(422, f"新增{platform_catalog()[platform].name}店铺请使用店铺绑定")
    shop_name = request.shop_name.strip()
    if not shop_name:
        raise HTTPException(422, "请选择要登录的店铺")
    key = shop_name_key(shop_name)
    row = _lock_connection(
        db,
        user.tenant_id,
        platform=platform,
        connection_id=request.connection_id,
        shop_key=None if request.connection_id else key,
    )
    if row is None:
        if requires_binding:
            raise HTTPException(404, "店铺不存在")
        quota.require_slot(db, user.tenant_id, "shops")
        row = ShopConnection(tenant_id=user.tenant_id, platform=platform, shop_name=shop_name, shop_key=key)
    elif row.shop_key != key:
        raise HTTPException(409, "请使用此店铺对应的账号登录")
    elif row.login_state in {LoginState.REQUESTED, LoginState.OPEN}:
        return row
    if row.open_requested:
        raise HTTPException(409, "请等待店铺工作台打开")
    active = _active_run(db, row.profile_id)
    if active and active.status != RunState.WAITING_LOGIN:
        raise HTTPException(409, "请等待当前采集结束")
    row.login_state = LoginState.REQUESTED
    row.login_error = None
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        raise HTTPException(409, "店铺已提交绑定，请刷新") from exc
    db.refresh(row)
    return row


@router.post("/connection/open", response_model=ConnectionRead, status_code=202)
def open_shop(request: OpenShopRequest, user: AdminUser, db: ShopDatabase, platform: ShopPlatform = ShopPlatform.TMALL):
    _require_binding(platform)
    row = _lock_connection(db, user.tenant_id, platform=platform, connection_id=request.connection_id)
    if not row or row.login_state != LoginState.CONNECTED or not row.identity:
        raise HTTPException(409, "请先登录已绑定店铺")
    if row.open_requested:
        return row
    if _active_run(db, row.profile_id):
        raise HTTPException(409, "请等待当前采集结束")
    row.open_requested = True
    row.login_error = None
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.post("/brief")
def store_brief(request: AnalysisRequest, user: AdminUser, db: ShopDatabase):
    for shop_id in request.shop_ids:
        quota.require_access(db, user.tenant_id, "shops", shop_id)
    try:
        return analyze(db, user.tenant_id, user_data_dir() / "shop-sync", request.model_dump())
    except ValueError as exc:
        raise HTTPException(422, "请核对店铺权限和报表日期") from exc


@router.get("/runs", response_model=list[RunRead])
def runs(user: AdminUser, db: ShopDatabase, connection_id: str | None = None, platform: ShopPlatform = ShopPlatform.TMALL):
    query = select(ShopRun).where(ShopRun.deleted_at.is_(None), ShopRun.tenant_id == user.tenant_id, ShopRun.platform == platform)
    if connection_id:
        query = query.where(ShopRun.connection_id == connection_id)
    rows = db.exec(query.order_by(ShopRun.created_at.desc(), ShopRun.id.desc()).limit(30)).all()
    if not rows:
        return []
    shops = dict(db.exec(select(ShopConnection.profile_id, ShopConnection.shop_name).where(
        ShopConnection.tenant_id == user.tenant_id, ShopConnection.platform == platform,
        ShopConnection.profile_id.in_([row.connection_id for row in rows]),
    )).all())
    grouped: dict[str, list[ShopReport]] = {}
    for report in db.exec(select(ShopReport).where(ShopReport.run_id.in_([row.id for row in rows]))):
        grouped.setdefault(report.run_id, []).append(report)
    return [_read_run(db, row, grouped.get(row.id, []), shops.get(row.connection_id)) for row in rows]


@router.get("/runs/history", response_model=RunHistoryRead)
def run_history(
    user: AdminUser,
    db: ShopDatabase,
    connection_id: str,
    platform: ShopPlatform = ShopPlatform.TMALL,
    status: Literal["all", "attention", "completed"] = "all",
    report_kind: Literal["transactions"] | ReportKind | None = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 8,
):
    scope = (
        ShopRun.deleted_at.is_(None),
        ShopRun.tenant_id == user.tenant_id,
        ShopRun.platform == platform,
        ShopRun.connection_id == connection_id,
    )
    order = (ShopRun.created_at.desc(), ShopRun.id.desc())
    history = select(ShopRun).where(*scope)
    active = db.exec(history.where(ShopRun.status.in_(ACTIVE_RUN)).order_by(*order).limit(1)).first()
    latest = db.exec(history.order_by(*order).limit(1)).first()
    filters = []
    if status == "attention":
        filters.append(ShopRun.status.in_((
            RunState.FAILED, RunState.WAITING_LOGIN, RunState.WAITING_EXPORT_PASSWORD, RunState.WAITING_PLATFORM_DOWNLOAD,
        )))
    elif status == "completed":
        filters.append(ShopRun.status == RunState.SUCCEEDED)
    if report_kind == "transactions":
        filters.append(or_(*(matching_run_report(kind) for kind in TRANSACTION_REPORTS)))
    elif report_kind:
        filters.append(matching_run_report(report_kind))

    total = db.exec(select(func.count()).select_from(ShopRun).where(*scope, *filters)).one()
    rows = db.exec(history.where(*filters).order_by(*order).offset((page - 1) * page_size).limit(page_size)).all()
    return RunHistoryRead(
        items=[_read_run(db, row) for row in rows], total=total,
        active_run=_read_run(db, active) if active else None,
        latest_run=_read_run(db, latest) if latest else None,
    )


@router.post("/runs", response_model=RunRead, status_code=202)
def start_run(
    request: RunRequest,
    user: AdminUser,
    db: ShopDatabase,
    platform: ShopPlatform = ShopPlatform.TMALL,
):
    run = queue_run(db, request, tenant_id=user.tenant_id, actor_id=user.id, platform=platform)
    return _read_run(db, run)


def queue_run(
    db: Session, request: RunRequest, *, tenant_id: str, actor_id: str, platform: ShopPlatform,
) -> ShopRun:
    if request.report_kinds is not None:
        if request.report_kind is not None or len(set(request.report_kinds)) != len(request.report_kinds):
            raise HTTPException(422, "请选择互不重复的报表，并使用单份或多份报表参数")
        kinds = request.report_kinds
    else:
        if platform in {ShopPlatform.DOUYIN, ShopPlatform.PINDUODUO} and request.report_kind is None:
            raise HTTPException(422, "请选择一份报表")
        kinds = [request.report_kind]
    for kind in kinds:
        _require_collection(platform, kind)
    if request.end_date < request.start_date:
        raise HTTPException(422, "结束日期不能早于开始日期")
    if ReportKind.DOUYIN_PRODUCT_LIST in kinds and request.start_date != request.end_date:
        raise HTTPException(422, "罗盘商品列表请选择单个自然日")
    if any(kind in JD_SHANGZHI_REPORTS for kind in kinds):
        yesterday = datetime.now(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=1)
        if request.end_date != yesterday or (request.end_date - request.start_date).days not in (0, 6, 29):
            raise HTTPException(422, "商智商品成交明细请选择截至昨天的 1 天、7 天或 30 天")
    row = _lock_connection(db, tenant_id, platform=platform, connection_id=request.connection_id)
    if not row or (row.login_state != LoginState.CONNECTED and not native_export_allowed(row, kinds)):
        raise HTTPException(409, "请先绑定店铺并完成登录")
    if row.open_requested:
        raise HTTPException(409, "请等待店铺工作台打开")
    if _active_run(db, row.profile_id):
        raise HTTPException(409, "该店铺已有一笔采集待处理")
    run = ShopRun(
        tenant_id=tenant_id,
        platform=platform,
        connection_id=row.profile_id,
        start_date=request.start_date,
        end_date=request.end_date,
        report_kind=request.report_kind,
        report_kinds=request.report_kinds,
        created_by=actor_id,
    )
    quota.require_collection(db, tenant_id, row.profile_id, run.requested_reports())
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


@router.delete("/runs/{run_id}", status_code=204)
def delete_run(run_id: str, user: AdminUser, db: ShopDatabase, platform: ShopPlatform = ShopPlatform.TMALL):
    # Keep the archive and its metadata available for report analysis.
    run = _get_run(db, user.tenant_id, run_id, platform)
    if run.status not in (RunState.SUCCEEDED, RunState.FAILED):
        raise HTTPException(409, "请等待采集结束后再删除记录")
    changed = db.execute(update(ShopRun).where(
        ShopRun.id == run_id, ShopRun.deleted_at.is_(None), ShopRun.status == run.status,
    ).values(deleted_at=utc_now()))
    if changed.rowcount != 1:
        raise HTTPException(409, "任务状态已变化，请刷新后再操作")
    db.commit()


@router.post("/runs/{run_id}/retry", response_model=RunRead, status_code=202)
def retry_run(
    run_id: str,
    user: AdminUser,
    db: ShopDatabase,
    platform: ShopPlatform = ShopPlatform.TMALL,
):
    run = _get_run(db, user.tenant_id, run_id, platform)
    return _read_run(db, requeue_run(db, run))


def requeue_run(db: Session, run: ShopRun) -> ShopRun:
    quota.require_collection(db, run.tenant_id, run.connection_id, run.requested_reports())
    for kind in run.requested_reports():
        _require_collection(run.platform, kind)
    row = _lock_connection(db, run.tenant_id, platform=run.platform, connection_id=run.connection_id)
    db.refresh(run)
    if not row or (row.login_state != LoginState.CONNECTED and not native_export_allowed(row, run.requested_reports())):
        raise HTTPException(409, "请先重新登录店铺")
    if row.open_requested:
        raise HTTPException(409, "请等待店铺工作台打开")
    if run.status not in {RunState.FAILED, RunState.WAITING_LOGIN}:
        raise HTTPException(409, "只有失败或等待登录的任务可以补跑")
    active = _active_run(db, row.profile_id)
    if active and active.id != run.id:
        raise HTTPException(409, "该店铺已有一笔采集待处理")
    changed = db.execute(update(ShopRun).where(
        ShopRun.id == run.id, ShopRun.deleted_at.is_(None), ShopRun.status == run.status,
    ).values(status=RunState.QUEUED, error=None, current_report_kind=None, failed_report_kinds=None))
    if changed.rowcount != 1:
        raise HTTPException(409, "任务状态已变化，请刷新后再操作")
    db.commit()
    db.refresh(run)
    return run


@router.get("/runs/{run_id}/reports/{kind}")
def report_file(
    run_id: str,
    kind: ReportKind,
    user: AdminUser,
    db: ShopDatabase,
    platform: ShopPlatform = ShopPlatform.TMALL,
):
    _get_run(db, user.tenant_id, run_id, platform)
    report = db.get(ShopReport, (run_id, kind))
    if not report:
        raise HTTPException(404, "报表尚未生成")
    file = None
    for _ in range(2):
        try:
            file = artifact_path(user_data_dir() / "shop-sync", run_id, report).open("rb")
            break
        except FileNotFoundError:
            continue  # A migration may have switched locations between lookup and open.
        except (OSError, StorageError) as exc:
            raise HTTPException(503, "无法读取报表存储位置，请检查磁盘连接") from exc
    if file is None:
        raise HTTPException(404, "报表文件不存在")
    def content():
        try:
            while block := file.read(1024 * 1024):
                yield block
        finally:
            file.close()
    filename = f"{platform}-{kind}-{run_id}{report.extension}"
    return StreamingResponse(
        content(),
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "Content-Disposition": f"attachment; filename*=utf-8''{quote(filename)}"},
        background=BackgroundTask(file.close),
    )


@router.post("/runs/{run_id}/reports/{kind}/save")
@storage_write
def save_report_to_device(
    run_id: str, kind: ReportKind, request: Request, user: AdminUser, db: ShopDatabase,
    platform: ShopPlatform = ShopPlatform.TMALL,
):
    from app.api.desktop_updates import _local_request

    if not _local_request(request):
        raise HTTPException(403, "请在本机 ZHERON 保存报表")
    run = _get_run(db, user.tenant_id, run_id, platform)
    report = db.get(ShopReport, (run_id, kind))
    if not report:
        raise HTTPException(404, "报表尚未生成")
    root = user_data_dir() / "shop-sync"
    try:
        source = artifact_path(root, run_id, report)
        if not source.is_file():
            raise HTTPException(404, "报表文件不存在")
        filename = f"{platform}-{kind}-{run.start_date}-{run.end_date}{report.extension}"
        destination = save_download(root, source, filename)
        return {"path": str(destination), "filename": destination.name}
    except StorageError as exc:
        raise HTTPException(422, str(exc)) from exc

@router.post("/runs/{run_id}/manual-quick-accountant")
async def manual_quick_accountant(
    run_id: str, request: Request, user: AdminUser, db: ShopDatabase,
    filename: str = Query(max_length=255), confirmed: bool = False,
):
    """Explicit, user-confirmed fallback; never presented as an automatic export."""
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from zipfile import ZipFile, BadZipFile
    from app.shop_sync.reports import import_report, MAX_REPORT_BYTES, ReportError
    from app.shop_sync.storage import _lock

    run = _get_run(db, user.tenant_id, run_id, ShopPlatform.TMALL)
    if not confirmed or run.requested_reports() != (ReportKind.QUICK_ACCOUNTANT_ORDERS,):
        raise HTTPException(422, "请确认文件属于本任务店铺及付款日期，仅支持快计师订单 Excel")
    if run.status != RunState.FAILED:
        raise HTTPException(409, "仅支持为失败任务导入报表，请等待任务结束")
    if db.get(ShopReport, (run_id, ReportKind.QUICK_ACCOUNTANT_ORDERS)):
        raise HTTPException(409, "本任务已有归档报表，请从操作列下载，不能覆盖")
    if Path(filename).suffix.lower() != ".xlsx":
        raise HTTPException(422, "请选择快计师导出的原始 XLSX 文件")
    with TemporaryDirectory(prefix="staffdeck-manual-") as temporary:
        staged = Path(temporary) / "report.xlsx"
        size = 0
        with staged.open("wb") as out:
            async for block in request.stream():
                size += len(block)
                if size > MAX_REPORT_BYTES:
                    raise HTTPException(413, "报表超过 25 MB，请缩小日期范围")
                out.write(block)
        try:
            with ZipFile(staged) as workbook:
                if ("xl/workbook.xml" not in workbook.namelist()
                    or len(workbook.infolist()) > 10000
                    or sum(item.file_size for item in workbook.infolist()) > 100 * 1024 * 1024
                    or workbook.testzip() is not None):
                    raise ValueError()
        except (BadZipFile, ValueError, RuntimeError, NotImplementedError):
            raise HTTPException(422, "文件不是完整的 Excel 报表，请重新从快计师导出") from None
        with _lock:
            changed = db.execute(update(ShopRun).where(
                ShopRun.id == run_id, ShopRun.deleted_at.is_(None), ShopRun.status == RunState.FAILED,
            ).values(status=RunState.SUCCEEDED))
            if changed.rowcount != 1:
                db.rollback()
                raise HTTPException(409, "任务状态已变化，请刷新后再操作")
            db.refresh(run)
            run.error = "手动导入归档：店铺及付款日期由用户确认，未执行自动导出"
            run.failed_report_kinds = None
            run.current_report_kind = None
            db.add(run)
            try:
                import_report(db, user_data_dir() / "shop-sync", run,
                              ReportKind.QUICK_ACCOUNTANT_ORDERS, staged, {})
            except (ReportError, StorageError, OSError):
                db.rollback()
                raise HTTPException(422, "归档失败，请检查报表和存储目录后重试") from None
    return {"status": "succeeded", "source": "manual"}


class LoginSettingsRead(BaseModel):
    username: str
    password_configured: bool


class LoginSettingsWrite(BaseModel):
    username: str = Field(max_length=256)
    password: str | None = Field(default=None, min_length=1, max_length=1024, repr=False)
    clear_password: bool = False


def _settings_shop(db, user, connection_id):
    shop = db.get(ShopConnection, connection_id)
    if not shop or shop.tenant_id != user.tenant_id:
        raise HTTPException(404, "店铺不存在")
    db.execute(update(ShopConnection).where(ShopConnection.profile_id == connection_id).values(shop_name=ShopConnection.shop_name))
    return shop


@router.get("/connections/{connection_id}/login-settings", response_model=LoginSettingsRead)
def read_login_settings(connection_id: str, user: AdminUser, db: ShopDatabase):
    _settings_shop(db, user, connection_id)
    row = db.get(ShopLoginSettings, connection_id)
    return LoginSettingsRead(username=row.username if row else "", password_configured=bool(row and row.password_encrypted))


@router.put("/connections/{connection_id}/login-settings", response_model=LoginSettingsRead)
def save_login_settings(connection_id: str, request: LoginSettingsWrite, user: AdminUser, db: ShopDatabase):
    shop = _settings_shop(db, user, connection_id)
    if _active_run(db, connection_id) or shop.login_state in (LoginState.REQUESTED, LoginState.OPEN):
        raise HTTPException(409, "请等待当前登录或采集任务结束")
    row = db.get(ShopLoginSettings, connection_id) or ShopLoginSettings(profile_id=connection_id)
    username = request.username.strip()
    if request.password and not username:
        raise HTTPException(422, "请填写登录账号")
    if username != row.username and row.password_encrypted and not (request.password or request.clear_password):
        raise HTTPException(422, "更换账号时请同时填写新密码或清除已存密码")
    row.username = username
    if request.clear_password:
        row.password_encrypted = ""
    elif request.password:
        try:
            row.password_encrypted = protect_login_password(request.password, shop)
        except ShopSecretError as exc:
            raise HTTPException(503, str(exc)) from exc
    db.add(row)
    db.commit()
    return LoginSettingsRead(username=row.username, password_configured=bool(row.password_encrypted))


@router.post("/connections/{connection_id}/unbind", status_code=204)
def unbind_shop(connection_id: str, user: AdminUser, db: ShopDatabase):
    shop = _settings_shop(db, user, connection_id)
    if _active_run(db, connection_id) or shop.login_state in (LoginState.REQUESTED, LoginState.OPEN) or shop.open_requested:
        raise HTTPException(409, "请等待当前登录或采集任务结束后解绑")
    for model in (ShopLoginSettings, TmallShopSettings):
        row = db.get(model, connection_id)
        if row:
            db.delete(row)
    for connector in db.exec(select(ShopMcpConnector).where(ShopMcpConnector.tenant_id == user.tenant_id)).all():
        connector.allowed_shops = [key for key in connector.allowed_shops if key != connection_id]
        if connector.collect_shop_ids is not None:
            connector.collect_shop_ids = [key for key in connector.collect_shop_ids if key != connection_id]
        db.add(connector)
    db.add(ShopLoginSettings(profile_id=connection_id, reset_session=True))
    shop.login_state = LoginState.UNBOUND
    shop.login_error = None
    shop.account_name = None
    db.add(shop)
    db.commit()


@router.get("/runs/{run_id}/desktop")
def desktop_status(run_id: str, user: AdminUser, db: ShopDatabase):
    from app.computer_use import lookup

    _get_run(db, user.tenant_id, run_id, ShopPlatform.TMALL)
    session = lookup(user.tenant_id, run_id)
    return session.snapshot() if session else None


@router.post("/runs/{run_id}/desktop/{action}")
def desktop_control(run_id: str, action: Literal["pause", "manual", "resume", "stop"],
                    user: AdminUser, db: ShopDatabase):
    from app.computer_use import lookup

    run = _get_run(db, user.tenant_id, run_id, ShopPlatform.TMALL)
    session = lookup(user.tenant_id, run_id)
    if not session or run.status not in ACTIVE_RUN:
        raise HTTPException(409, "当前没有可控制的任务")
    try:
        return session.control(action)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
