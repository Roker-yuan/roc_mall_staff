from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, SecretStr
from sqlmodel import Session

from app.db import get_session
from app.licensing import service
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
    cloud_tenant_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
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


@router.get("/captcha")
def captcha():
    with cloud_errors():
        return CloudClient("0").request("GET", "/captcha/image")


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
