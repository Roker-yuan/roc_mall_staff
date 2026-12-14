"""Local tenant bindings and signed, offline-readable entitlements."""

import time
from threading import RLock

from sqlmodel import Session, select

from app.config import get_settings
from app.db.models import CloudBinding
from app.licensing.client import CloudClient, CloudError, fingerprint
from app.licensing.license import InvalidLicense, verify_license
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
    if claims.plan_code != "FREE":
        row.trial_pending = False
    row.device_id = claims.device_id
    row.license_token = result["license"]


def activate(db: Session, tenant_id: str, credentials) -> None:
    with binding_lock:
        target = credentials.cloud_tenant_id
        existing = db.get(CloudBinding, tenant_id)
        if existing and existing.cloud_tenant_id != target:
            raise CloudError("请先解绑当前企业")
        other = db.exec(select(CloudBinding).where(CloudBinding.cloud_tenant_id == target)).first()
        if other and other.tenant_id != tenant_id:
            raise CloudError("该企业已绑定其他本地工作区")
        client = CloudClient(target)
        client.login(credentials.username, credentials.password.get_secret_value(),
                     credentials.captcha, credentials.uuid)
        row = existing or CloudBinding(tenant_id=tenant_id, cloud_tenant_id=target)
        row.device_name = credentials.device_name
        row.session_encrypted = client.encrypted_session()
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


def manage(db: Session, tenant_id: str, action: str, device_id: str = "", *,
           requested: dict[str, int] | None = None):
    with binding_lock:
        client, row = authenticated(db, tenant_id)
        if action == "devices":
            return client.request("GET", "/zheron/device")
        if action == "unbind":
            client.request("DELETE", "/zheron/device/" + device_id)
            if row.device_id == device_id:
                db.delete(row)
        else:
            if action == "trial":
                current = client.request("GET", "/zheron/subscription/current")
                if current["trialAvailable"]:
                    client.request("POST", "/zheron/subscription/trial")
                row.trial_pending = False
                if current["trialAvailable"]:
                    requested = {key: max(count, 1) for key, count in usage(db, tenant_id).items()}
            issue(db, client, row, requested=requested)
        db.commit()
