"""Resource counts stay local. Only aggregate requests are sent to the cloud."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import case, func, update
from sqlmodel import Session, select

from app.config import get_settings
from app.db.models import AgentProfile, CloudBinding, GeneralSkill, ScheduledTask, User
from app.licensing.client import fingerprint
from app.licensing.license import InvalidLicense, LicenseClaims, SubscriptionExpired, verify_license
from app.shop_sync.models import ShopConnection

LABELS = {"members": "成员", "employees": "数字员工", "shops": "店铺",
          "scheduled_tasks": "定时任务", "custom_skills": "自定义技能"}


def claims_for(row: CloudBinding) -> LicenseClaims:
    if not row.license_token:
        raise SubscriptionExpired("订阅已到期，请购买套餐或兑换会员后继续使用")
    return verify_license(
        row.license_token, public_key=get_settings().zheron_license_public_key,
        tenant_id=row.cloud_tenant_id, device_id=row.device_id, fingerprint=fingerprint(),
    )


def builtin_skill():
    return (
        (func.coalesce(GeneralSkill.metadata_json["builtin_role"].as_string(), "") == "zheron_operations_analyst_v1")
        | (func.coalesce(GeneralSkill.metadata_json["seed_source"].as_string(), "") == "staffdeck_admin_gallery_seed")
        | ((GeneralSkill.tenant_id == "tenant_demo") & (GeneralSkill.slug == "weather-zh"))
    )


def resources(tenant: str):
    return {
        "members": select(User.id).where(User.tenant_id == tenant, User.source == "web")
            .order_by(case((User.role == "admin", 0), else_=1), User.created_at, User.id),
        "employees": select(AgentProfile.id).where(
            AgentProfile.tenant_id == tenant, AgentProfile.is_overall == False,  # noqa: E712
            AgentProfile.status == "active",
        ).order_by(case((AgentProfile.id == f"agent_{tenant}_operations_analyst", 0), else_=1),
                   AgentProfile.created_at, AgentProfile.id),
        "shops": select(ShopConnection.profile_id).where(ShopConnection.tenant_id == tenant)
            .order_by(ShopConnection.profile_id),
        "scheduled_tasks": select(ScheduledTask.id).where(
            ScheduledTask.tenant_id == tenant, ScheduledTask.status == "active",
        ).order_by(ScheduledTask.created_at, ScheduledTask.id),
        "custom_skills": select(GeneralSkill.id).where(
            GeneralSkill.tenant_id == tenant, GeneralSkill.status != "archived", ~builtin_skill(),
        ).order_by(GeneralSkill.created_at, GeneralSkill.id),
    }


def usage(db: Session, tenant: str) -> dict[str, int]:
    return {key: db.exec(select(func.count()).select_from(query.order_by(None).subquery())).one()
            for key, query in resources(tenant).items()}


def current(db: Session, tenant: str) -> LicenseClaims | None:
    row = db.get(CloudBinding, tenant)
    if row:
        try:
            return claims_for(row)
        except InvalidLicense as exc:
            raise HTTPException(403, str(exc)) from exc
    settings = get_settings()
    if settings.zheron_cloud_url or settings.zheron_license_public_key:
        raise HTTPException(403, "请先在会员中心激活本机")
    return None


def require_slot(db: Session, tenant: str, key: str) -> None:
    if current(db, tenant) is None:
        return
    # Serialize the count and insert in the caller's transaction, including on SQLite.
    db.exec(update(CloudBinding).where(CloudBinding.tenant_id == tenant)
            .values(device_id=CloudBinding.device_id))
    row = db.get(CloudBinding, tenant, populate_existing=True)
    if row is None:
        raise HTTPException(403, "设备已解绑，请重新激活")
    claims = current(db, tenant)
    capacity = claims.entitlements.allocated.get(key, 0) if claims else 0
    query = resources(tenant)[key].order_by(None)
    used = db.exec(select(func.count()).select_from(query.subquery())).one()
    if used >= capacity:
        raise HTTPException(403, f"本机{LABELS[key]}额度已满，请在会员中心调整本机额度")


def require_access(db: Session, tenant: str, key: str, resource_id: str) -> None:
    claims = current(db, tenant)
    if claims is None:
        return
    if key == "custom_skills" and db.exec(select(GeneralSkill.id).where(
        GeneralSkill.tenant_id == tenant, GeneralSkill.id == resource_id, builtin_skill(),
    )).first():
        return
    seats = claims.entitlements.allocated.get(key, 0)
    if resource_id not in db.exec(resources(tenant)[key].limit(seats)).all():
        raise HTTPException(403, f"此{LABELS[key]}超出本机额度，请调整分配后重试")


def require_feature(db: Session, tenant: str, feature: str) -> None:
    claims = current(db, tenant)
    if claims and feature not in claims.entitlements.features:
        raise HTTPException(403, "当前套餐未开通此功能，请联系企业管理员")


def require_collection(db: Session, tenant: str, shop_id: str, kinds: list) -> None:
    from app.shop_sync.models import ReportKind

    require_access(db, tenant, "shops", shop_id)
    if len(kinds) > 1:
        require_feature(db, tenant, "shop.batch_collection")
    if ReportKind.QUICK_ACCOUNTANT_ORDERS in kinds:
        require_feature(db, tenant, "computer.use")
