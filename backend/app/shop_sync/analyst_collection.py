"""Chat adapter for the same collection queue used by the desktop UI."""
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlmodel import Session, select

from app.api.shop_mcp import GetProgress, StartCollection, run_result, run_summary
from app.api.shop_sync import RunRequest, queue_run, requeue_run
from app.shop_sync.catalog import platform_catalog
from app.shop_sync.models import REPORT_LABELS, ReportKind, ShopConnection, ShopPlatform, ShopRun


def collection(db: Session, tenant: str, actor: str, arguments: dict) -> dict:
    args = dict(arguments)
    action = args.pop("action", None)
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    shops = select(ShopConnection).where(ShopConnection.tenant_id == tenant)
    runs = select(ShopRun).where(ShopRun.tenant_id == tenant, ShopRun.deleted_at.is_(None))
    if action == "list" and not args:
        catalog = platform_catalog()
        result = []
        for shop in db.exec(shops).all():
            definition = catalog[shop.platform]
            recent = db.exec(runs.where(ShopRun.connection_id == shop.profile_id,
                ShopRun.platform == shop.platform).order_by(ShopRun.created_at.desc(), ShopRun.id.desc()).limit(5)).all()
            orders = {ShopPlatform.TMALL: ReportKind.QUICK_ACCOUNTANT_ORDERS,
                      ShopPlatform.JD: ReportKind.JD_ORDERS}.get(shop.platform, ReportKind.ORDERS)
            result.append({
                "shop_id": shop.profile_id, "shop_name": shop.shop_name, "platform": definition.name,
                "login_state": shop.login_state, "default_orders": orders,
                "reports": {kind: REPORT_LABELS[kind] for kind in definition.report_kinds}
                           if definition.collection_enabled else {},
                "recent": [run_summary(row) for row in recent],
            })
        return {"today": today.isoformat(), "timezone": "Asia/Shanghai", "shops": result}

    if action == "start":
        start = StartCollection.model_validate(args)
        shop = db.exec(shops.where(ShopConnection.profile_id == start.shop_id)).first()
        if not shop:
            raise HTTPException(404, "店铺不存在或无权访问")
        if start.end_date > today or not 0 <= (start.end_date - start.start_date).days < 93:
            raise HTTPException(422, "请选择截至北京时间今天或更早的连续 1 至 93 天")
        request = RunRequest(connection_id=shop.profile_id, start_date=start.start_date, end_date=start.end_date,
                             report_kind=start.report_kind, report_kinds=start.report_kinds)
        run = queue_run(db, request, tenant_id=tenant, actor_id=actor, platform=ShopPlatform(shop.platform))
    elif action in ("progress", "retry"):
        target = GetProgress.model_validate(args)
        run = db.exec(runs.where(ShopRun.id == target.run_id)).first()
        if not run:
            raise HTTPException(404, "采集记录不存在或无权访问")
        if action == "retry":
            run = requeue_run(db, run)
    else:
        raise HTTPException(422, "请指定 list、start、progress 或 retry，并仅传入该操作需要的参数")
    return run_result(db, run)
