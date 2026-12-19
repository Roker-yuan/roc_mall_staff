from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, SecretStr
from sqlmodel import Session

from app.db import get_session
from app.licensing import service
from app.licensing.activity import WorkSummary, work_summary
from app.licensing.client import CloudClient, CloudError
from app.licensing.license import InvalidLicense
from app.security.permissions import require_tenant_admin

router = APIRouter(
    prefix="/api/enterprise/subscription",
    tags=["enterprise:subscription"],
    dependencies=[Depends(require_tenant_admin)],
)
Database = Annotated[Session, Depends(get_session)]


class Activation(BaseModel):
    cloud_tenant_id: str = Field(pattern=r"^(?:[1-9][0-9]{0,18}|[A-Za-z][A-Za-z0-9]{0,29})$")
    device_name: str = Field(min_length=1, max_length=80, pattern=r"\S")
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr
    captcha: str = ""
    uuid: str = ""


@contextmanager
def cloud_errors():
    try:
        yield
    except (CloudError, InvalidLicense) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("")
def subscription(tenant_id: str, db: Database):
    return service.status(db, tenant_id)


@router.get("/activity", response_model=WorkSummary)
def activity(tenant_id: str, db: Database, days: Literal["7", "30"] = "30"):
    return work_summary(db, tenant_id, int(days))


@router.get("/captcha")
def captcha():
    with cloud_errors():
        return CloudClient("0").request("GET", "/captcha/image")


class Registration(BaseModel):
    invitation: SecretStr
    name: str = Field(min_length=1, max_length=30, pattern=r"\S")
    username: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{3,63}$")
    password: SecretStr


@router.post("/register")
def register(tenant_id: str, body: Registration, db: Database):
    with cloud_errors(), service.binding_lock:
        if service.status(db, tenant_id)["state"] != "unbound":
            raise HTTPException(409, "请在未绑定的工作区注册")
        code = body.invitation.get_secret_value().strip().upper()
        if len(code) != 32 or any(c not in "0123456789ABCDEF" for c in code):
            raise HTTPException(400, "请检查邀请码格式")
        client = CloudClient("0")
        result = client.request("POST", "/commerce/invitations/register", {
            "invitation": code, "name": body.name.strip(), "username": body.username,
            "password": client.encrypted_password(body.password.get_secret_value()),
        })
        if not isinstance(result, dict) or not result.get("code"):
            raise CloudError("请联系邀请方核对注册结果")
        return {"code": result["code"]}


@router.post("/activate")
def activate(tenant_id: str, body: Activation, db: Database):
    with cloud_errors():
        service.activate(db, tenant_id, body)
        return service.status(db, tenant_id)


@router.post("/renew")
def renew(tenant_id: str, db: Database):
    with cloud_errors():
        service.manage(db, tenant_id, "renew")
        return service.status(db, tenant_id)


class Voucher(BaseModel):
    code: SecretStr


@router.post("/redeem")
def redeem(tenant_id: str, body: Voucher, db: Database):
    code = body.code.get_secret_value().strip().replace("-", "").upper()
    if len(code) != 32 or any(ch not in "0123456789ABCDEF" for ch in code):
        raise HTTPException(400, "请检查兑换码格式")
    with cloud_errors(), service.binding_lock:
        client, row = service.authenticated(db, tenant_id)
        client.request("POST", "/commerce/redeem", {"product": "ZHERON", "code": code})
        try:
            service.issue(db, client, row)
            db.commit()
        except (CloudError, InvalidLicense):
            db.rollback()
            return {"updated": False}
        return {"updated": True, "subscription": service.status(db, tenant_id)}


Quantity = Annotated[int, Field(strict=True, ge=0, le=100000)]


class Allocation(BaseModel):
    shops: Quantity
    members: Quantity
    employees: Quantity
    scheduled_tasks: Quantity
    custom_skills: Quantity


@router.put("/allocation")
def allocate(tenant_id: str, body: Allocation, db: Database):
    with cloud_errors():
        service.manage(db, tenant_id, "renew", requested=body.model_dump())
        return service.status(db, tenant_id)


@router.get("/devices")
def devices(tenant_id: str, db: Database):
    with cloud_errors():
        return service.manage(db, tenant_id, "devices")


@router.delete("/devices/{device_id}")
def unbind(tenant_id: str, device_id: Annotated[str, Path(pattern=r"^[1-9][0-9]{0,18}$")], db: Database):
    with cloud_errors():
        service.manage(db, tenant_id, "unbind", device_id)
        return service.status(db, tenant_id)


OrderNo = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


class OrderRequest(BaseModel):
    plan_code: Literal["PRO", "TEAM", "ENTERPRISE"] = Field(alias="planCode")
    channel: Literal["alipay", "wxpay"]
    days: int = Field(ge=1, le=3660, strict=True)
    amount_fen: int = Field(alias="amountFen", ge=1, le=2147483647, strict=True)
    request_id: str = Field(alias="requestId", pattern=r"^[a-f0-9]{32}$")


class InvoiceRequest(BaseModel):
    invoice_title: str = Field(alias="invoiceTitle", min_length=1, max_length=120)
    tax_no: str = Field(alias="taxNo", pattern=r"^[A-Z0-9]{8,32}$")


@router.get("/billing")
def billing(tenant_id: str, db: Database):
    with cloud_errors(), service.binding_lock:
        client, row = service.authenticated(db, tenant_id)
        orders = client.request("GET", "/zheron/order")
        try:
            updated = service.sync_orders(db, client, row, orders)
            sync_error = None
        except (CloudError, InvalidLicense) as exc:
            # Keep paid orders visible even when device renewal needs intervention.
            db.rollback()
            updated = False
            sync_error = str(exc)
        return {
            "offers": client.request("GET", "/zheron/order/offers"),
            "orders": orders,
            "updated": updated,
            "syncError": sync_error,
        }


@router.post("/orders")
def create_order(tenant_id: str, body: OrderRequest, db: Database):
    with cloud_errors(), service.binding_lock:
        client, row = service.authenticated(db, tenant_id)
        result = client.request("POST", "/zheron/order", body.model_dump(by_alias=True))
        return service.track_checkout(db, row, result)


@router.post("/orders/{order_no}/checkout")
def checkout(tenant_id: str, order_no: OrderNo, db: Database):
    with cloud_errors(), service.binding_lock:
        client, row = service.authenticated(db, tenant_id)
        result = client.request("POST", f"/zheron/order/{order_no}/checkout")
        return service.track_checkout(db, row, result)


@router.post("/orders/{order_no}/invoice")
def apply_invoice(tenant_id: str, order_no: OrderNo, body: InvoiceRequest, db: Database):
    with cloud_errors(), service.binding_lock:
        client, _ = service.authenticated(db, tenant_id)
        client.request("POST", f"/zheron/order/{order_no}/invoice", body.model_dump(by_alias=True))
        return {"requested": True}
