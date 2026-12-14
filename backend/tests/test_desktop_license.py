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
                signing_key, fingerprint=fingerprint(), planCode="FREE", subscriptionExpiresAt=0,
                iat=now, exp=now + OFFLINE_SECONDS,
            ),
        ))
        db.commit()
        yield db


def test_cache_survives_network_failure_and_rejects_copied_database(binding_db, tmp_path, monkeypatch):
    from app.licensing.client import CloudClient, CloudError
    from app.licensing.service import manage, status

    def offline(*args):
        raise CloudError("offline")

    monkeypatch.setattr(CloudClient, "refresh", offline)
    with pytest.raises(CloudError):
        manage(binding_db, "local", "renew")
    assert status(binding_db, "local")["plan"] == "FREE"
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


def test_trial_checks_success_after_activation_in_current_workspace(binding_db):
    from datetime import timedelta

    from app.db.models import CloudBinding, ScheduledTaskRun
    from app.licensing.worker import pending_action

    db = binding_db
    row = db.get(CloudBinding, "local")
    assert pending_action(db, row) is None
    run = ScheduledTaskRun(tenant_id="other", scheduled_task_id="task", agent_id="agent", user_id="user",
                           scheduled_for=row.activated_at, started_at=row.activated_at, status="succeeded")
    db.add(run)
    db.commit()
    assert pending_action(db, row) is None
    run.tenant_id = "local"
    run.started_at = row.activated_at - timedelta(seconds=1)
    db.commit()
    assert pending_action(db, row) is None
    run.started_at = row.activated_at
    run.status = "failed"
    db.commit()
    assert pending_action(db, row) is None
    run.status = "succeeded"
    db.commit()
    assert pending_action(db, row) == "trial"
    row.trial_pending = False
    assert pending_action(db, row) is None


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
