from datetime import date, datetime
from enum import StrEnum
from unicodedata import normalize

from sqlalchemy import JSON, Column, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.db.models import new_id, utc_now


class ShopPlatform(StrEnum):
    TMALL = "tmall"
    DOUYIN = "douyin"
    JD = "jd"
    PINDUODUO = "pinduoduo"


class LoginState(StrEnum):
    UNBOUND = "unbound"
    REQUESTED = "requested"
    OPEN = "open"
    CONNECTED = "connected"
    REQUIRED = "required"


class BindingState(StrEnum):
    QUEUED = "queued"
    OPENING = "opening"
    WAITING_SCAN = "waiting_scan"
    IDENTIFYING = "identifying"
    CHECKING = "checking"
    SUCCEEDED = "succeeded"
    DUPLICATE = "duplicate"
    FAILED = "failed"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_EXPORT_PASSWORD = "waiting_export_password"
    WAITING_PLATFORM_DOWNLOAD = "waiting_platform_download"
    WAITING_LOGIN = "waiting_login"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ReportKind(StrEnum):
    ORDERS = "orders"
    REFUNDS = "refunds"
    PRODUCTS = "product_ranking"
    CONTENT = "marketing_content"
    SITEWIDE_COST_RATIO = "marketing_sitewide_cost_ratio"
    QUICK_ACCOUNTANT_ORDERS = "quick_accountant_orders"
    DOUYIN_PRODUCT_LIST = "douyin_product_list"
    DOUYIN_ALLIANCE_ORDERS = "douyin_alliance_orders"
    DOUYIN_LEADER_DATA = "douyin_leader_data"
    JD_ORDERS = "jd_orders"
    JD_SHANGZHI_PRODUCTS = "jd_shangzhi_products"
    JD_SHANGZHI_PRODUCTS_SPU = "jd_shangzhi_products_spu"
    PINDUODUO_PRODUCTS = "pinduoduo_products"
    PINDUODUO_PROMOTION = "pinduoduo_promotion"
    PINDUODUO_FUNDS = "pinduoduo_funds"


TRANSACTION_REPORTS = (ReportKind.ORDERS, ReportKind.REFUNDS)
DOUYIN_OPERATION_REPORTS = (ReportKind.DOUYIN_PRODUCT_LIST, ReportKind.DOUYIN_ALLIANCE_ORDERS, ReportKind.DOUYIN_LEADER_DATA)
JD_SHANGZHI_REPORTS = (ReportKind.JD_SHANGZHI_PRODUCTS, ReportKind.JD_SHANGZHI_PRODUCTS_SPU)
JD_REPORTS = (*JD_SHANGZHI_REPORTS, ReportKind.JD_ORDERS)
PINDUODUO_OPERATION_REPORTS = (ReportKind.PINDUODUO_PRODUCTS, ReportKind.PINDUODUO_PROMOTION, ReportKind.PINDUODUO_FUNDS)
REPORT_LABELS = {
    ReportKind.ORDERS: "订单",
    ReportKind.REFUNDS: "退款",
    ReportKind.PRODUCTS: "生意参谋商品排行",
    ReportKind.CONTENT: "内容报表",
    ReportKind.SITEWIDE_COST_RATIO: "货品全站推广（全站费比模式）",
    ReportKind.QUICK_ACCOUNTANT_ORDERS: "快计师订单报表",
    ReportKind.DOUYIN_PRODUCT_LIST: "罗盘全域数据 · 商品列表",
    ReportKind.DOUYIN_ALLIANCE_ORDERS: "精选联盟订单",
    ReportKind.DOUYIN_LEADER_DATA: "团长数据（团长服务费）",
    ReportKind.JD_ORDERS: "京麦订单明细",
    ReportKind.JD_SHANGZHI_PRODUCTS: "商智商品成交明细（SKU）",
    ReportKind.JD_SHANGZHI_PRODUCTS_SPU: "商智商品成交明细（SPU）",
    ReportKind.PINDUODUO_PRODUCTS: "拼多多商品报表",
    ReportKind.PINDUODUO_PROMOTION: "拼多多推广报表",
    ReportKind.PINDUODUO_FUNDS: "拼多多货款明细",
}


def shop_name_key(shop_name: str) -> str:
    return " ".join(normalize("NFKC", shop_name).lower().split())


class ShopConnection(SQLModel, table=True):
    __tablename__ = "shop_sync_connections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "platform", "shop_key", name="uq_shop_connection_name"),
        Index("uq_shop_connection_platform_id", "tenant_id", "platform", "platform_shop_id", unique=True),
    )

    profile_id: str = Field(default_factory=lambda: new_id("shop"), primary_key=True)
    tenant_id: str = Field(index=True)
    platform: str = Field(default=ShopPlatform.TMALL, sa_column_kwargs={"server_default": ShopPlatform.TMALL.value})
    shop_name: str
    shop_key: str
    identity: str | None = None
    account_name: str | None = None
    platform_shop_id: str | None = None
    login_state: str = LoginState.UNBOUND
    login_error: str | None = None
    open_requested: bool = False


class ShopBinding(SQLModel, table=True):
    __tablename__ = "shop_sync_bindings"
    __table_args__ = (UniqueConstraint("tenant_id", "platform", "active", name="uq_active_shop_binding"),)

    # The scan opens this profile. A successful binding keeps it as the shop's profile.
    id: str = Field(default_factory=lambda: new_id("shop"), primary_key=True)
    tenant_id: str = Field(index=True)
    platform: str = Field(default=ShopPlatform.TMALL, sa_column_kwargs={"server_default": ShopPlatform.TMALL.value})
    state: str = Field(default=BindingState.QUEUED, index=True)
    active: bool | None = True
    shop_name: str | None = None
    connection_id: str | None = None
    error: str | None = None
    created_at: datetime = Field(default_factory=utc_now, index=True)


class ShopMcpConnector(SQLModel, table=True):
    __tablename__ = "shop_sync_mcp_connectors"
    __table_args__ = (Index("ix_shop_mcp_tenant_created", "tenant_id", "created_at", "id"),)

    id: str = Field(default_factory=lambda: new_id("shopmcp"), primary_key=True)
    tenant_id: str = Field(index=True)
    label: str
    client_app: str | None = None
    created_by: str
    allowed_shops: list[str] = Field(sa_column=Column(JSON, nullable=False))
    allow_collect: bool = False
    collect_shop_ids: list[str] | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    token_sha256: str = Field(index=True, unique=True, repr=False)
    created_at: datetime = Field(default_factory=utc_now)
    last_used_at: datetime | None = None
    paused_at: datetime | None = None
    revoked_at: datetime | None = None


class TmallShopSettings(SQLModel, table=True):
    __tablename__ = "shop_sync_tmall_settings"

    profile_id: str = Field(foreign_key="shop_sync_connections.profile_id", primary_key=True)
    quick_accountant_export_password_encrypted: str = Field(default="", repr=False)


class ShopRun(SQLModel, table=True):
    __tablename__ = "shop_sync_runs"
    __table_args__ = (Index("ix_shop_sync_runs_tenant_platform", "tenant_id", "platform"),)

    id: str = Field(default_factory=lambda: new_id("shoprun"), primary_key=True)
    tenant_id: str = Field(index=True)
    platform: str = Field(default=ShopPlatform.TMALL, sa_column_kwargs={"server_default": ShopPlatform.TMALL.value})
    connection_id: str = Field(index=True)
    created_by: str
    start_date: date
    end_date: date
    report_kind: str | None = None
    report_kinds: list[str] | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    failed_report_kinds: list[str] | None = Field(default=None, sa_column=Column(JSON(none_as_null=True)))
    current_report_kind: str | None = None
    status: str = Field(default=RunState.QUEUED, index=True)
    error: str | None = None
    created_at: datetime = Field(default_factory=utc_now, index=True)

    deleted_at: datetime | None = None

    def requested_reports(self) -> tuple[ReportKind, ...]:
        if self.report_kinds:
            return tuple(ReportKind(kind) for kind in self.report_kinds)
        return (ReportKind(self.report_kind),) if self.report_kind else TRANSACTION_REPORTS


class ShopReport(SQLModel, table=True):
    __tablename__ = "shop_sync_reports"

    run_id: str = Field(primary_key=True)
    kind: str = Field(primary_key=True)
    extension: str
    sha256: str
    row_count: int


class ShopRecord(SQLModel, table=True):
    __tablename__ = "shop_sync_records"
    __table_args__ = (
        UniqueConstraint("connection_id", "kind", "platform_id", name="uq_shop_record"),
    )

    id: str = Field(default_factory=lambda: new_id("shoprow"), primary_key=True)
    tenant_id: str = Field(index=True)
    connection_id: str = Field(index=True)
    kind: str
    platform_id: str
    data: dict = Field(sa_column=Column(JSON, nullable=False))
    updated_at: datetime = Field(default_factory=utc_now)

class ShopLoginSettings(SQLModel, table=True):
    __tablename__ = "shop_sync_login_settings"
    profile_id: str = Field(foreign_key="shop_sync_connections.profile_id", primary_key=True)
    reset_session: bool = False
    username: str = ""
    password_encrypted: str = Field(default="", repr=False)


def native_export_allowed(shop: ShopConnection | None, report_kinds) -> bool:
    """A bound native-client export need not refresh the embedded browser login."""
    return bool(
        shop and shop.identity and shop.platform == ShopPlatform.TMALL
        and shop.login_state in (LoginState.CONNECTED, LoginState.REQUIRED)
        and report_kinds
        and all(kind == ReportKind.QUICK_ACCOUNTANT_ORDERS for kind in report_kinds)
    )
