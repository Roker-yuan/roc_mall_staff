import sys
from dataclasses import dataclass, replace

from app.paths import is_frozen

from app.shop_sync.models import DOUYIN_OPERATION_REPORTS, REPORT_LABELS, TRANSACTION_REPORTS, ReportKind, ShopPlatform


@dataclass(frozen=True)
class ReportGroup:
    id: str
    name: str
    description: str


@dataclass(frozen=True)
class PlatformDefinition:
    id: ShopPlatform
    name: str
    binding_enabled: bool = False
    collection_enabled: bool = False
    report_groups: tuple[ReportGroup, ...] = ()
    report_kinds: tuple[ReportKind, ...] = ()


MERCHANT_REPORT_GROUPS = (
    ReportGroup("orders", "订单明细", "订单编号、商品、付款时间、实付金额和订单状态"),
    ReportGroup("refunds", "退款与售后", "关联订单、退款金额、申请时间和售后状态"),
    ReportGroup("sales", "商品销售", "按商品查看销量、成交金额和退款金额"),
    ReportGroup("promotion", "推广数据", "推广消耗、曝光、点击和归因成交"),
    ReportGroup("costs", "费用与结算", "平台费用、佣金和结算明细"),
)

PLATFORMS = {
    ShopPlatform.TMALL: PlatformDefinition(ShopPlatform.TMALL, "天猫", binding_enabled=True, collection_enabled=True,
                                          report_kinds=tuple(kind for kind in REPORT_LABELS if kind not in DOUYIN_OPERATION_REPORTS)),
    ShopPlatform.DOUYIN: PlatformDefinition(ShopPlatform.DOUYIN, "抖音", binding_enabled=True, collection_enabled=True,
                                           report_groups=MERCHANT_REPORT_GROUPS, report_kinds=TRANSACTION_REPORTS + DOUYIN_OPERATION_REPORTS),
    ShopPlatform.JD: PlatformDefinition(ShopPlatform.JD, "京东", binding_enabled=True, report_groups=MERCHANT_REPORT_GROUPS),
    ShopPlatform.PINDUODUO: PlatformDefinition(ShopPlatform.PINDUODUO, "拼多多", report_groups=MERCHANT_REPORT_GROUPS),
}


def platform_catalog() -> dict[ShopPlatform, PlatformDefinition]:
    if sys.platform != "darwin" or not is_frozen():
        return PLATFORMS
    return {
        **PLATFORMS,
        ShopPlatform.TMALL: replace(
            PLATFORMS[ShopPlatform.TMALL],
            report_kinds=tuple(
                kind for kind in PLATFORMS[ShopPlatform.TMALL].report_kinds
                if kind != ReportKind.QUICK_ACCOUNTANT_ORDERS
            ),
        ),
        ShopPlatform.DOUYIN: replace(PLATFORMS[ShopPlatform.DOUYIN], report_kinds=(ReportKind.ORDERS,)),
        ShopPlatform.JD: replace(PLATFORMS[ShopPlatform.JD], binding_enabled=False),
    }
