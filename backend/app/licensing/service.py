"""Local tenant bindings and signed, offline-readable entitlements."""

import re
import time
from datetime import timedelta
from threading import RLock

from sqlmodel import Session, select

from app.config import get_settings
from app.db.models import CloudBinding, PendingSubscriptionOrder, utc_now
from app.licensing.client import CloudClient, CloudError, fingerprint
from app.licensing.license import InvalidLicense, SubscriptionExpired, verify_license
from app.licensing.quota import claims_for, usage

# A refresh cookie rotates on use. Serialize changes across API and worker threads.
binding_lock = RLock()


def status(db: Session, tenant_id: str) -> dict:
    row = db.get(CloudBinding, tenant_id)
    settings = get_settings()
    configured = bool(settings.zheron_cloud_url or settings.zheron_license_public_key)
    if not row:
        return {"state": "unbound" if configured else "disabled"}
    result = {"cloud_tenant_id": row.cloud_tenant_id, "device_id": row.device_id,
              "device_name": row.device_name}
    try:
        claims = claims_for(row)
    except SubscriptionExpired as exc:
        return {**result, "state": "expired", "message": str(exc)}
    except InvalidLicense as exc:
        return {**result, "state": "invalid", "message": str(exc)}
    return {
        **result, "state": "active", "plan": claims.plan_code,
        "offline_until": claims.exp, "expires_at": claims.subscription_expires_at,
        "refresh_due": claims.refresh_due(int(time.time())),
        "usage": usage(db, tenant_id),
        **claims.entitlements.model_dump(),
    }


def issue(db: Session, client: CloudClient, row: CloudBinding, *, activate: bool = False,
          requested: dict[str, int] | None = None) -> None:
    activate = activate or not row.device_id
    if requested is None:
        counts = usage(db, row.tenant_id)
        try:
            previous = claims_for(row).entitlements.allocated if row.license_token else {}
        except InvalidLicense:
            previous = {}
        requested = {
            key: previous[key] if key in previous and not activate else max(count, previous.get(key, 1))
            for key, count in counts.items()
        }
    path = "activate" if activate else f"{row.device_id}/renew"
    identity = fingerprint()
    result = client.request("POST", "/zheron/device/" + path, {
        "name": row.device_name, "fingerprint": identity, "usage": requested,
    })
    if not isinstance(result, dict) or not isinstance(result.get("license"), str):
        raise CloudError("云端未返回授权凭证")
    claims = verify_license(
        result["license"], public_key=get_settings().zheron_license_public_key,
        tenant_id=row.cloud_tenant_id, fingerprint=identity,
        device_id=None if activate else row.device_id,
    )
    row.trial_pending = False
    row.device_id = claims.device_id
    row.license_token = result["license"]


def activate(db: Session, tenant_id: str, credentials) -> None:
    with binding_lock:
        client = CloudClient(credentials.cloud_tenant_id)
        client.login(credentials.username, credentials.password.get_secret_value(),
                     credentials.captcha, credentials.uuid)
        # Codes and numeric IDs must share the same binding and session identity.
        target = client.tenant
        existing = db.get(CloudBinding, tenant_id)
        if existing and existing.cloud_tenant_id != target:
            raise CloudError("请先解绑当前企业")
        other = db.exec(select(CloudBinding).where(CloudBinding.cloud_tenant_id == target)).first()
        if other and other.tenant_id != tenant_id:
            raise CloudError("该企业已绑定其他本地工作区")
        row = existing or CloudBinding(tenant_id=tenant_id, cloud_tenant_id=target)
        row.device_name = credentials.device_name
        row.session_encrypted = client.encrypted_session()
        current = client.request("GET", "/zheron/subscription/current")
        if current.get("planCode") == "EXPIRED":
            # Keep billing available without issuing a device credential.
            row.device_id = row.device_id or ""
            row.license_token = ""
            row.trial_pending = False
        else:
            with db.no_autoflush:
                issue(db, client, row, activate=True)
        db.add(row)
        db.commit()


def authenticated(db: Session, tenant_id: str) -> tuple[CloudClient, CloudBinding]:
    """Rotate the admin session while holding binding_lock."""
    row = db.get(CloudBinding, tenant_id, populate_existing=True)
    if not row:
        raise CloudError("请先激活本机")
    client = CloudClient(row.cloud_tenant_id)
    client.refresh(row.session_encrypted)
    row.session_encrypted = client.encrypted_session()
    # Save the replacement cookie even when a subsequent request fails.
    db.commit()
    db.refresh(row)
    return client, row


def pending_orders(db: Session, row: CloudBinding) -> list[PendingSubscriptionOrder]:
    return list(db.exec(select(PendingSubscriptionOrder).where(
        PendingSubscriptionOrder.tenant_id == row.tenant_id,
        PendingSubscriptionOrder.cloud_tenant_id == row.cloud_tenant_id,
    )).all())


def track_checkout(db: Session, row: CloudBinding, result: dict) -> dict:
    """Persist before showing the QR code. The signed link itself stays in memory."""
    order = result.get("order") if isinstance(result, dict) else None
    if not isinstance(order, dict) or not re.fullmatch("[a-f0-9]{32}", str(order.get("orderNo", ""))):
        raise CloudError("云端返回的订单号无效")
    key = (row.tenant_id, row.cloud_tenant_id, order["orderNo"])
    if not db.get(PendingSubscriptionOrder, key):
        db.add(PendingSubscriptionOrder(tenant_id=key[0], cloud_tenant_id=key[1], order_no=key[2]))
        db.commit()
    return result


def sync_orders(db: Session, client: CloudClient, row: CloudBinding, orders: list[dict]) -> bool:
    """Consume paid order markers only in the same commit as the verified license."""
    if not isinstance(orders, list) or any(not isinstance(item, dict) for item in orders):
        raise CloudError("云端订单查询失败")
    states = {item.get("orderNo"): item.get("status") for item in orders}
    finished = []
    paid = False
    for watch in pending_orders(db, row):
        state = states.get(watch.order_no)
        if state == "PAID":
            paid = True
        elif state == "ACTIVATING":
            continue
        elif state != "EXPIRED" and watch.created_at > utc_now() - timedelta(hours=1):
            continue
        finished.append(watch)
    if paid:
        issue(db, client, row)
    for watch in finished:
        db.delete(watch)
    if finished:
        db.commit()
    return paid


def manage(db: Session, tenant_id: str, action: str, device_id: str = "", *,
           requested: dict[str, int] | None = None):
    with binding_lock:
        client, row = authenticated(db, tenant_id)
        if action == "orders":
            return sync_orders(db, client, row, client.request("GET", "/zheron/order"))
        if action == "devices":
            return client.request("GET", "/zheron/device")
        if action == "unbind":
            client.request("DELETE", "/zheron/device/" + device_id)
            if row.device_id == device_id:
                for watch in pending_orders(db, row):
                    db.delete(watch)
                db.delete(row)
        else:
            issue(db, client, row, requested=requested)
        db.commit()
