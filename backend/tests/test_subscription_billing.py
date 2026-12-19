from unittest.mock import Mock

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.subscription import router
from app.db import get_session
from app.db.models import CloudBinding, User
from app.licensing import service
from app.security.auth import get_current_user


PREFIX = "/api/enterprise/subscription"


def test_invitation_registration_ignores_client_permissions(billing, monkeypatch):
    client, _, cloud = billing
    monkeypatch.setattr(service, "status", lambda *_: {"state": "unbound"})
    monkeypatch.setattr("app.api.subscription.CloudClient", lambda tenant: cloud)
    cloud.encrypted_password.return_value = "cipher"
    cloud.request.return_value = {"code": "QYABC"}
    body = {"invitation": "b" * 32, "name": "Demo", "username": "owner", "password": "mock",
            "packageId": "other", "role": "other"}
    url = PREFIX + "/register?tenant_id=local"
    assert client.post(url, json=body).json() == {"code": "QYABC"}
    cloud.request.assert_called_once_with("POST", "/commerce/invitations/register", {
        "invitation": "B" * 32, "name": "Demo", "username": "owner", "password": "cipher"})
    monkeypatch.setattr(service, "status", lambda *_: {"state": "active"})
    assert client.post(url, json=body).status_code == 409


def test_redeem_is_bound_to_admin_and_server_product(billing, monkeypatch):
    client, admin, cloud = billing
    url = PREFIX + "/redeem?tenant_id=local"
    body = {"code": "a" * 32, "product": "OTHER", "days": 999}
    assert client.post(url, json={"code": "bad"}).status_code == 400
    assert client.post(PREFIX + "/redeem?tenant_id=other", json=body).status_code == 403
    cloud.request.assert_not_called()
    monkeypatch.setattr(service, "issue", Mock(side_effect=service.CloudError("offline")))
    assert client.post(url, json=body).json() == {"updated": False}
    cloud.request.assert_called_once_with("POST", "/commerce/redeem", {"product": "ZHERON", "code": "A" * 32})
    admin.role = "member"
    assert client.post(url, json=body).status_code == 403


ORDER = {
    "planCode": "TEAM",
    "days": 30,
    "amountFen": 1234,
    "requestId": "a" * 32,
    "channel": "wxpay",
}


@pytest.fixture
def billing(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    admin = User(id="admin", tenant_id="local", role="admin", username="admin", password_hash="unused")
    app.dependency_overrides[get_current_user] = lambda: admin
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_session] = session
    cloud = Mock()
    binding = CloudBinding(tenant_id="local", cloud_tenant_id="123", device_id="456", device_name="Mac",
                           license_token="unused", session_encrypted="unused")
    monkeypatch.setattr(service, "authenticated", lambda *_: (cloud, binding))
    with TestClient(app) as client:
        yield client, admin, cloud


@pytest.mark.parametrize("channel", ["wxpay", "alipay"])
def test_create_order_uses_local_binding_and_only_forwards_quoted_fields(billing, channel):
    client, _, cloud = billing
    body = {**ORDER, "channel": channel}
    cloud.request.return_value = {"url": "https://example.invalid/", "order": {"status": "PENDING", "orderNo": "b" * 32}}
    response = client.post(PREFIX + "/orders?tenant_id=local", json={
        **body, "tenantId": "other", "status": "PAID", "notifyUrl": "https://other.invalid/",
    })
    assert response.status_code == 200
    assert response.json()["order"]["status"] == "PENDING"
    cloud.request.assert_called_once_with("POST", "/zheron/order", body)


@pytest.mark.parametrize("field,value", [("amountFen", -1), ("amountFen", 1.5), ("amountFen", True),
                                         ("channel", "other"), ("days", 0), ("requestId", "bad")])
def test_invalid_checkout_never_reaches_cloud(billing, field, value):
    client, _, cloud = billing
    response = client.post(PREFIX + "/orders?tenant_id=local", json={**ORDER, field: value})
    assert response.status_code == 422
    cloud.request.assert_not_called()


def test_member_and_cross_workspace_billing_denied(billing):
    client, admin, cloud = billing
    assert client.get(PREFIX + "/billing?tenant_id=other").status_code == 403
    assert client.get(PREFIX + "/activity?tenant_id=other").status_code == 403
    assert client.get(PREFIX + "/activity?tenant_id=local&days=90").status_code == 422
    assert client.get(PREFIX + "/activity?tenant_id=local&days=7").json()["current"]["shops"] == 0
    admin.role = "member"
    assert client.get(PREFIX + "/activity?tenant_id=local").status_code == 403
    assert client.get(PREFIX + "/billing?tenant_id=local").status_code == 403
    assert client.post(PREFIX + "/orders?tenant_id=local", json=ORDER).status_code == 403
    cloud.request.assert_not_called()


def test_invoice_goes_to_authenticated_company_only(billing):
    client, _, cloud = billing
    no = "b" * 32
    body = {"invoiceTitle": "测试企业", "taxNo": "TEST12345678"}
    response = client.post(f"{PREFIX}/orders/{no}/invoice?tenant_id=local", json=body)
    assert response.json() == {"requested": True}
    cloud.request.assert_called_once_with("POST", f"/zheron/order/{no}/invoice", body)
