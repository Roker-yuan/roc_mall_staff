"""Fetch a tenant-scoped relay key only for a verified cloud binding."""
import hashlib
import re

from fastapi import HTTPException
from sqlmodel import Session

from app.db.models import ModelConfig
from app.licensing import service
from app.licensing.client import CloudError, fingerprint
from app.security.encryption import encrypt_secret

PROVIDER = "zheron_relay"


def fetch_relay(db: Session, tenant_id: str) -> dict:
    try:
        with service.binding_lock:
            client, binding = service.authenticated(db, tenant_id)
            data = client.request("POST", f"/zheron/device/{binding.device_id}/relay", {
                "fingerprint": fingerprint(), "name": binding.device_name,
            })
            if not isinstance(data, dict) or not all(
                isinstance(data.get(k), str) and data[k] for k in ("endpoint", "model", "token", "provider")
            ):
                raise CloudError()
            if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(:[0-9]{1,5})?(/[a-zA-Z0-9_-]+)*/v1", data["endpoint"]):
                raise CloudError()
            if data["token"].startswith("sk-admin-"):
                raise CloudError()
            scope = [tenant_id, binding.cloud_tenant_id, data["provider"], data["endpoint"], data["model"]]
            return {**data, "id": "relay_" + hashlib.sha256(repr(scope).encode()).hexdigest()[:32]}
    except CloudError as exc:
        raise HTTPException(409, "请核对本机激活状态、云端连接和套餐模型授权") from exc


def runtime_key(db: Session, row: ModelConfig) -> str:
    if row.provider != PROVIDER:
        return row.api_key_encrypted
    # Session refresh rotates cookies. Never commit the caller's business transaction.
    with Session(db.get_bind()) as session:
        grant = fetch_relay(session, row.tenant_id)
    if (row.id, row.model, row.base_url) != (grant["id"], grant["model"], grant["endpoint"]):
        raise HTTPException(409, "套餐模型已变更，请重新同步并测试")
    return encrypt_secret(grant["token"])
