import base64
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.licensing.license import HEADER, OFFLINE_SECONDS, ExpiredLicense, InvalidLicense, verify_license


@pytest.fixture
def signing_key():
    return Ed25519PrivateKey.generate()


def _encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _token(key, header=HEADER, **overrides):
    claims = {
        "iss": "zheron-cloud",
        "aud": "zheron-desktop",
        "tenantId": "123",
        "deviceId": "456",
        "fingerprint": "a" * 64,
        "planCode": "PRO",
        "iat": 100,
        "exp": 100 + OFFLINE_SECONDS,
        "subscriptionExpiresAt": 100 + OFFLINE_SECONDS,
        "entitlements": {"limits": {"shops": 5}, "features": ["shop.collection"]},
        **overrides,
    }
    content = ".".join(_encode(json.dumps(part).encode()) for part in (header, claims))
    return content + "." + _encode(key.sign(content.encode()))


def _verify(key, token, **kwargs):
    return verify_license(
        token,
        **{
            "public_key": base64.b64encode(key.public_key().public_bytes_raw()).decode(),
            "tenant_id": "123",
            "device_id": "456",
            "fingerprint": "a" * 64,
            "now": 100,
            **kwargs,
        },
    )


def test_refresh_and_quota_boundaries(signing_key):
    token = _token(signing_key)
    claims = _verify(signing_key, token)
    assert not claims.refresh_due(100 + 86399)
    assert claims.refresh_due(100 + 86400)
    assert claims.entitlements.has_capacity("shops", 4)
    assert not claims.entitlements.has_capacity("shops", 5)
    assert not claims.entitlements.has_capacity("unknown", 0)
    with pytest.raises(ExpiredLicense):
        _verify(signing_key, token, now=100 + OFFLINE_SECONDS)


@pytest.mark.parametrize("changes", [
    {"iss": "other"}, {"aud": "other"}, {"tenantId": "321"}, {"deviceId": "123"},
    {"fingerprint": "b" * 64}, {"iat": 161}, {"exp": 100},
    {"subscriptionExpiresAt": 150}, {"planCode": "UNKNOWN"},
    {"planCode": "FREE"}, {"header": {"alg": "none", "typ": HEADER["typ"]}},
    {"exp": 101 + OFFLINE_SECONDS, "subscriptionExpiresAt": 101 + OFFLINE_SECONDS},
    {"entitlements": {"limits": {"shops": -1}, "features": []}},
])
def test_signed_but_inapplicable_license_is_rejected(signing_key, changes):
    with pytest.raises(InvalidLicense):
        _verify(signing_key, _token(signing_key, **changes))


@pytest.mark.parametrize("identifier,header", [
    ("QY000001", "X-Tenant-Code"), ("T16BJ2GOsTBJ", "X-Tenant-Code"), ("123", "X-Tenant-Id"),
])
def test_enterprise_login_normalizes_identity(identifier, header, monkeypatch):
    import httpx
    from app.api.subscription import Activation
    from app.licensing.client import CloudClient, CloudError
    from app.config import get_settings
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    config = get_settings()
    key = rsa.generate_private_key(65537, 2048).public_key()
    der = key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    monkeypatch.setattr(config, "zheron_cloud_rsa_public_key", base64.b64encode(der).decode())
    monkeypatch.setattr(config, "zheron_cloud_url", "http://localhost:18760")
    form = Activation(cloud_tenant_id=identifier, device_name="test", username="test", password="test")
    sent = []
    tenant = "123"

    def respond(method, url, **kwargs):
        sent.append(kwargs["headers"])
        payload = base64.urlsafe_b64encode(b'{"sid":"test"}').decode()
        return httpx.Response(200, request=httpx.Request(method, url),
                              headers={"Set-Cookie": "refresh_token=test"},
                              json={"success": True, "data": {"tenantId": tenant,
                                    "accessToken": f"x.{payload}.x"}})

    monkeypatch.setattr(httpx, "request", respond)
    client = CloudClient(form.cloud_tenant_id)
    client.login("test", "test", "", "")
    assert sent[0][header] == identifier
    assert client.tenant == "123"
    client.request("GET", "/zheron/device")
    assert sent[1]["X-Tenant-Id"] == "123" and "X-Tenant-Code" not in sent[1]
    tenant = "456" if identifier.isdigit() else "0"
    with pytest.raises(CloudError):
        CloudClient(identifier).login("test", "test", "", "")


def test_issuer_and_payload_cannot_be_replaced(signing_key):
    token = _token(signing_key)
    header, payload, signature = token.split(".")
    wrong = _token(Ed25519PrivateKey.generate())
    for candidate in (wrong, f"{header}.{payload}a.{signature}", "", token + "=", token + "."):
        with pytest.raises(InvalidLicense):
            _verify(signing_key, candidate)


@pytest.fixture
def binding_db(tmp_path, monkeypatch, signing_key):
    import time

    from sqlmodel import SQLModel, Session, create_engine

    from app.config import get_settings
    from app.db.models import CloudBinding
    from app.licensing.client import fingerprint
    from app.licensing.worker import pending_action

    monkeypatch.setenv("ULTRARAG_DATA_DIR", str(tmp_path))
    settings = get_settings()
    monkeypatch.setattr(settings, "zheron_license_public_key",
                        base64.b64encode(signing_key.public_key().public_bytes_raw()).decode())
    monkeypatch.setattr(settings, "zheron_cloud_url", "http://127.0.0.1:18760")
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    now = int(time.time())
    with Session(engine) as db:
        db.add(CloudBinding(
            tenant_id="local", cloud_tenant_id="123", device_id="456", device_name="Mac",
            session_encrypted="old", license_token=_token(
                signing_key, fingerprint=fingerprint(), planCode="TRIAL", subscriptionExpiresAt=now + 2 * OFFLINE_SECONDS,
                iat=now, exp=now + OFFLINE_SECONDS,
            ),
        ))
        db.commit()
        yield db


def test_tenant_code_cannot_bind_same_company_to_another_workspace(binding_db, monkeypatch):
    from app.api.subscription import Activation
    from app.licensing.client import CloudClient, CloudError
    from app.licensing.service import activate

    def login(client, *_):
        assert client.tenant == "QY000001"
        client.tenant = "123"

    monkeypatch.setattr(CloudClient, "login", login)
    credentials = Activation(cloud_tenant_id="QY000001", device_name="QA",
                             username="test", password="test")
    with pytest.raises(CloudError, match="已绑定其他本地工作区"):
        activate(binding_db, "other", credentials)


def test_cache_survives_network_failure_and_rejects_copied_database(binding_db, tmp_path, monkeypatch):
    from app.licensing.client import CloudClient, CloudError
    from app.licensing.service import manage, status

    def offline(*args):
        raise CloudError("offline")

    monkeypatch.setattr(CloudClient, "refresh", offline)
    with pytest.raises(CloudError):
        manage(binding_db, "local", "renew")
    assert status(binding_db, "local")["plan"] == "TRIAL"
    assert status(binding_db, "other")["state"] == "unbound"
    monkeypatch.setenv("ULTRARAG_DATA_DIR", str(tmp_path / "other"))
    assert status(binding_db, "local")["state"] == "invalid"


def test_session_encryption_binds_cloud_and_tenant(binding_db, monkeypatch):
    from app.config import get_settings
    from app.licensing.client import CloudClient, CloudError

    client = CloudClient("123")
    client.sid = "session"
    client.refresh_cookie = "test-cookie"
    saved = client.encrypted_session()
    assert "test-cookie" not in saved
    with pytest.raises(CloudError):
        CloudClient("124").refresh(saved)
    monkeypatch.setattr(get_settings(), "zheron_cloud_url", "https://another.example")
    with pytest.raises(CloudError):
        CloudClient("123").refresh(saved)
    monkeypatch.setattr(get_settings(), "zheron_cloud_url", "http://another.example")
    with pytest.raises(CloudError):
        CloudClient("123")


def test_expired_company_can_buy_before_activating_new_device(binding_db, monkeypatch, signing_key):
    import time

    from app.api.subscription import Activation
    from app.db.models import CloudBinding
    from app.licensing import service
    from app.licensing.client import CloudClient, fingerprint

    db = binding_db
    monkeypatch.setattr(CloudClient, "login", lambda client, *_: setattr(client, "tenant", "789"))
    monkeypatch.setattr(CloudClient, "encrypted_session", lambda *_: "session")
    monkeypatch.setattr(CloudClient, "refresh", lambda *_: None)
    monkeypatch.setattr(service, "usage", lambda *_: {})
    calls = []

    def request(self, method, path, body=None):
        calls.append(path)
        if path == "/zheron/subscription/current":
            return {"planCode": "EXPIRED", "trialAvailable": False}
        assert path == "/zheron/device/activate"
        now = int(time.time())
        return {"license": _token(signing_key, tenantId="789", fingerprint=fingerprint(),
                                  iat=now, exp=now + 300, subscriptionExpiresAt=now + 300)}

    monkeypatch.setattr(CloudClient, "request", request)
    service.activate(db, "other", Activation(cloud_tenant_id="789", device_name="QA",
                                             username="test", password="test"))
    assert calls == ["/zheron/subscription/current"]
    assert service.status(db, "other")["state"] == "expired"
    assert not db.get(CloudBinding, "other").license_token
    service.manage(db, "other", "renew")
    assert service.status(db, "other")["plan"] == "PRO"


def test_legacy_free_token_no_longer_grants_access(binding_db, signing_key):
    import time

    from app.db.models import CloudBinding
    from app.licensing.client import fingerprint
    from app.licensing.service import status

    now = int(time.time())
    row = binding_db.get(CloudBinding, "local")
    row.license_token = _token(signing_key, fingerprint=fingerprint(), planCode="FREE",
                               subscriptionExpiresAt=0, iat=now, exp=now + 300)
    assert status(binding_db, "local")["state"] == "invalid"


def test_renewal_rejects_tampered_response_but_keeps_rotated_cookie(binding_db, monkeypatch):
    from app.db.models import CloudBinding
    from app.licensing.client import CloudClient
    from app.licensing.service import manage, status

    monkeypatch.setattr(CloudClient, "refresh", lambda *_: None)
    monkeypatch.setattr(CloudClient, "encrypted_session", lambda *_: "new")
    monkeypatch.setattr(CloudClient, "request", lambda *_: {"license": "bad"})
    with pytest.raises(InvalidLicense):
        manage(binding_db, "local", "renew")
    binding_db.rollback()
    assert binding_db.get(CloudBinding, "local").session_encrypted == "new"
    assert status(binding_db, "local")["state"] == "active"


def test_allocation_cannot_exceed_plan(signing_key):
    token = _token(signing_key, entitlements={"limits": {"shops": 1}, "allocated": {"shops": 2}, "features": []})
    with pytest.raises(InvalidLicense):
        _verify(signing_key, token)


def test_local_slots_and_downgrade_do_not_delete_history(binding_db, signing_key):
    import time

    from fastapi import HTTPException
    from sqlmodel import select

    from app.db.models import CloudBinding
    from app.licensing.client import fingerprint
    from app.licensing.quota import require_access, require_feature, require_slot, usage
    from app.shop_sync.models import ShopConnection

    db = binding_db
    row = db.get(CloudBinding, "local")
    now = int(time.time())
    row.license_token = _token(
        signing_key, fingerprint=fingerprint(), iat=now, exp=now + 300, subscriptionExpiresAt=now + 300,
        entitlements={"limits": {"shops": 5}, "allocated": {"shops": 1}, "features": ["shop.collection"]},
    )
    db.commit()
    require_slot(db, "local", "shops")
    require_feature(db, "local", "shop.collection")
    with pytest.raises(HTTPException):
        require_feature(db, "local", "mcp.external")
    for key in ("a", "b"):
        db.add(ShopConnection(profile_id=key, tenant_id="local", shop_name=key, shop_key=key))
    db.commit()
    with pytest.raises(HTTPException):
        require_slot(db, "local", "shops")
    require_access(db, "local", "shops", "a")
    with pytest.raises(HTTPException):
        require_access(db, "local", "shops", "b")
    assert usage(db, "local")["shops"] == 2
    assert len(db.exec(select(ShopConnection)).all()) == 2


def test_excess_schedules_are_paused_without_deletion(binding_db):
    from app.db.models import ScheduledTask, utc_now
    from app.scheduled_tasks.service import due_scheduled_tasks

    db = binding_db
    task = ScheduledTask(tenant_id="local", title="task", prompt="report", next_run_at=utc_now(),
                         agent_id="employee", created_by_user_id="admin")
    db.add(task)
    db.commit()
    assert due_scheduled_tasks(db) == []
    db.refresh(task)
    assert task.status == "paused"
    assert task.lease_owner is None and task.next_run_at is None


def test_builtin_skill_does_not_use_custom_quota(binding_db):
    from fastapi import HTTPException

    from app.api.general_skills import _parse_skill_metadata
    from app.db.models import GeneralSkill
    from app.licensing.quota import require_access, usage

    db = binding_db
    metadata = {"builtin_role": "zheron_operations_analyst_v1"}
    forged = _parse_skill_metadata("---\nbuiltin_role: zheron_operations_analyst_v1\n---")
    for slug, data in (("builtin", metadata), ("custom", forged)):
        db.add(GeneralSkill(tenant_id="local", id=slug, slug=slug, name=slug,
                            skill_markdown="method", metadata_json=data))
    db.commit()
    assert usage(db, "local")["custom_skills"] == 1
    require_access(db, "local", "custom_skills", "builtin")
    with pytest.raises(HTTPException):
        require_access(db, "local", "custom_skills", "custom")


def test_subscription_routes_reject_other_workspaces_and_members(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.pool import StaticPool
    from sqlmodel import SQLModel, Session, create_engine

    from app.api.subscription import router
    from app.config import get_settings
    from app.db import get_session
    from app.db.models import User
    from app.security.auth import get_current_user

    monkeypatch.setattr(get_settings(), "zheron_cloud_url", "http://127.0.0.1:18760")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    app = FastAPI()
    app.include_router(router)
    user = User(tenant_id="local", role="member", username="local", password_hash="unused")

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_session] = session
    prefix = "/api/enterprise/subscription"
    with TestClient(app) as client:
        assert client.get(prefix + "?tenant_id=local").status_code == 401
        app.dependency_overrides[get_current_user] = lambda: user
        for method, suffix in (("GET", ""), ("GET", "/captcha"), ("POST", "/renew"),
                               ("GET", "/devices"), ("DELETE", "/devices/1")):
            assert client.request(method, prefix + suffix + "?tenant_id=local").status_code == 403
        user.role = "admin"
        assert client.get(prefix + "?tenant_id=other").status_code == 403
        assert client.get(prefix + "?tenant_id=local").json() == {"state": "unbound"}
        bad = {"shops": -1, "members": 0, "employees": 1, "scheduled_tasks": 0, "custom_skills": 0}
        assert client.put(prefix + "/allocation?tenant_id=local", json=bad).status_code == 422


def test_payment_watches_resume_after_restart_and_require_signed_renewal(binding_db, signing_key, monkeypatch):
    import time

    from sqlmodel import Session

    from app.db.models import CloudBinding
    from app.licensing import service
    from app.licensing.client import CloudClient, fingerprint
    from app.licensing.worker import pending_action

    first = {"orderNo": "1" * 32, "status": "PENDING"}
    second = {"orderNo": "2" * 32, "status": "PENDING"}
    row = binding_db.get(CloudBinding, "local")
    for order in (first, second, first):
        service.track_checkout(binding_db, row, {"order": order})
    assert len(service.pending_orders(binding_db, row)) == 2
    binding_db.close()

    with Session(binding_db.get_bind()) as db:
        row = db.get(CloudBinding, "local")
        assert pending_action(db, row) == "orders"
        monkeypatch.setattr(CloudClient, "refresh", lambda *_: None)
        monkeypatch.setattr(CloudClient, "encrypted_session", lambda *_: "rotated")
        response = {"license": "malformed"}

        def request(self, method, path, body=None):
            if method == "GET":
                assert path == "/zheron/order"
                return [first, second, {"orderNo": "3" * 32, "status": "PAID"}]
            assert path == "/zheron/device/456/renew"
            return response

        monkeypatch.setattr(CloudClient, "request", request)
        assert service.manage(db, "local", "orders") is False
        assert service.status(db, "local")["plan"] == "TRIAL"
        first["status"] = "PAID"
        second["status"] = "EXPIRED"
        with pytest.raises(InvalidLicense):
            service.manage(db, "local", "orders")
        db.rollback()
        assert len(service.pending_orders(db, row)) == 2
        assert service.status(db, "local")["plan"] == "TRIAL"
        now = int(time.time())
        response["license"] = _token(signing_key, fingerprint=fingerprint(), iat=now, exp=now + 300,
                                     subscriptionExpiresAt=now + 300)
        assert service.manage(db, "local", "orders") is True
        assert service.status(db, "local")["plan"] == "PRO"
        assert service.pending_orders(db, row) == []
        assert pending_action(db, row) is None


def test_unbinding_clears_only_current_enterprise_pending_orders(binding_db, monkeypatch):
    from sqlmodel import select

    from app.db.models import CloudBinding, PendingSubscriptionOrder
    from app.licensing import service
    from app.licensing.client import CloudClient

    db = binding_db
    row = db.get(CloudBinding, "local")
    service.track_checkout(db, row, {"order": {"orderNo": "a" * 32, "status": "PENDING"}})
    db.add(PendingSubscriptionOrder(tenant_id="other", cloud_tenant_id="234", order_no="b" * 32))
    db.commit()
    monkeypatch.setattr(CloudClient, "refresh", lambda *_: None)
    monkeypatch.setattr(CloudClient, "encrypted_session", lambda *_: "rotated")
    monkeypatch.setattr(CloudClient, "request", lambda *_: None)
    service.manage(db, "local", "unbind", "456")
    assert db.exec(select(PendingSubscriptionOrder.tenant_id)).all() == ["other"]
