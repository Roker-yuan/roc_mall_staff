from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine

from app.api import shop_mcp, shop_sync
from app.db import get_session
from app.db.models import User
from app.security.auth import create_access_token
from app.shop_sync.models import (
    LoginState, ReportKind, RunState, ShopConnection, ShopMcpConnector, ShopPlatform, ShopReport, ShopRun,
)
from app.shop_sync.worker import ShopWorker

ROOT = "/api/enterprise/shop-sync"
MCP = ROOT + "/mcp"
CONNECTORS = MCP + "/connectors"
TODAY = date(2026, 12, 4)


def bearer(token):
    return {"Authorization": "Bearer " + token}


def tool(client, headers, name, arguments=None):
    response = client.post(MCP, headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    })
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_local_mcp_grants_and_reuses_staffdeck_archive(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'test.sqlite').as_posix()}")
    SQLModel.metadata.create_all(engine)
    admin = User(id="admin", username="admin", tenant_id="team", role="admin", password_hash="-")
    member = User(id="member", username="member", tenant_id="team", role="member", password_hash="-")
    def shop(profile, tenant):
        return ShopConnection(profile_id=profile, tenant_id=tenant, platform=ShopPlatform.DOUYIN,
                              shop_key=profile, shop_name=profile, identity=profile,
                              account_name="private account", login_state=LoginState.CONNECTED)
    with Session(engine, expire_on_commit=False) as db:
        db.add_all([admin, member, shop("granted", "team"), shop("ungranted", "team"), shop("outside", "other")])
        for name, tenant in [("granted", "team"), ("ungranted", "team"), ("outside", "other")]:
            db.add(ShopRun(id=f"run-{name}", connection_id=name, tenant_id=tenant,
                           platform=ShopPlatform.DOUYIN, status=RunState.SUCCEEDED,
                           created_by=admin.id, start_date=TODAY, end_date=TODAY,
                           report_kind=ReportKind.ORDERS, error="merchant session data"))
            db.add(ShopReport(run_id=f"run-{name}", kind=ReportKind.ORDERS,
                              sha256="private identifier", row_count=0, extension=".csv"))
        db.commit()
    api = FastAPI()
    api.include_router(shop_sync.router)
    api.include_router(shop_mcp.router)

    def test_session():
        with Session(engine) as db:
            yield db

    api.dependency_overrides[get_session] = test_session
    monkeypatch.setattr(shop_sync, "user_data_dir", lambda: tmp_path)

    with TestClient(api, base_url="http://127.0.0.1", client=("127.0.0.1", 49999)) as client:
        admin_headers = bearer(create_access_token(admin))
        member_headers = bearer(create_access_token(member))
        payload = {"label": "WorkBuddy", "shop_ids": ["granted"], "allow_collect": False}
        params = {"tenant_id": "team"}
        assert client.post(CONNECTORS, params=params, headers=member_headers, json=payload).status_code == 403
        assert client.post(CONNECTORS, params=params, headers=admin_headers,
                           json={**payload, "shop_ids": ["outside"]}).status_code == 404
        created = client.post(CONNECTORS, params=params, headers=admin_headers, json=payload)
        assert created.status_code == 201, created.text
        connector = created.json()
        headers = bearer(connector["token"])
        with Session(engine) as db:
            assert db.get(ShopMcpConnector, connector["id"]).token_sha256 != connector["token"]
        assert connector["token"] not in client.get(CONNECTORS, params=params, headers=admin_headers).text

        ping = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}}
        assert client.post(MCP, json=ping).status_code == 401
        assert client.post(MCP, headers=admin_headers, json=ping).status_code == 401
        assert client.post(MCP, headers={**headers, "Origin": "http://untrusted.example"}, json=ping).status_code == 403
        assert client.post(MCP, headers={**headers, "Host": "untrusted.example"}, json=ping).status_code == 403
        init = client.post(MCP, headers=headers, json=ping)
        assert init.json()["result"]["protocolVersion"] == "2025-11-25"
        assert init.headers["cache-control"] == "no-store"
        assert client.post(MCP, headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
        methods = client.post(MCP, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert {t["name"] for t in methods.json()["result"]["tools"]} == set(shop_mcp.TOOLS)
        shops = tool(client, headers, "staffdeck_list_shops")
        assert [s["shop_id"] for s in shops["structuredContent"]["shops"]] == ["granted"]
        assert "private account" not in str(shops)
        archives = tool(client, headers, "staffdeck_get_result", {"shop_id": "granted"})
        assert archives["structuredContent"]["runs"][0]["archive_count"] == 1
        assert "merchant session data" not in str(archives) and "private identifier" not in str(archives)
        for run_id in ("run-ungranted", "run-outside"):
            assert tool(client, headers, "staffdeck_get_progress", {"run_id": run_id})["isError"]
        assert client.get(ROOT + "/runs/run-granted/reports/orders", headers=headers,
                          params={**params, "platform": "douyin"}).status_code == 401

        order = {"shop_id": "granted", "report_kind": "orders",
                 "start_date": TODAY.isoformat(), "end_date": TODAY.isoformat()}
        assert tool(client, headers, "staffdeck_start_collection", order)["isError"]
        writable = client.post(CONNECTORS, params=params, headers=admin_headers,
                               json={**payload, "allow_collect": True}).json()
        write_headers = bearer(writable["token"])
        assert tool(client, write_headers, "staffdeck_start_collection", {**order, "shop_id": "ungranted"})["isError"]
        task = tool(client, write_headers, "staffdeck_start_collection", order)["structuredContent"]
        assert task["status"] == RunState.QUEUED
        assert tool(client, write_headers, "staffdeck_start_collection", order)["isError"]

        def browser(request):
            from pathlib import Path
            (Path(request["destination"]) / "report.csv").write_bytes(b"Order,Total\n102,51\n")
            return {"identity": "granted", "filename": "report.csv"}

        worker = ShopWorker(tmp_path / "shop-sync", browser, {}, platform=ShopPlatform.DOUYIN)
        with Session(engine) as db:
            assert worker.once(db)
        result = tool(client, write_headers, "staffdeck_get_result", {"run_id": task["run_id"]})["structuredContent"]
        assert result["status"] == RunState.SUCCEEDED and result["archive_count"] == 1
        assert result["archive_records"][0]["imported_rows"] is None
        with Session(engine) as db:
            run = db.get(ShopRun, task["run_id"])
            run.status = RunState.WAITING_LOGIN
            db.add(run)
            db.commit()
        progress = tool(client, write_headers, "staffdeck_get_progress", {"run_id": task["run_id"]})["structuredContent"]
        assert progress["status"] == RunState.WAITING_LOGIN and "StaffDeck" in progress["attention"]

        assert client.delete(CONNECTORS + "/" + writable["id"], headers=admin_headers, params=params).status_code == 204
        assert client.post(MCP, headers=write_headers, json=ping).status_code == 401
    engine.dispose()
