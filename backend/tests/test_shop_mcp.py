from datetime import date
from contextlib import contextmanager
import json
from socket import socket
import subprocess
import sys
from threading import Thread
import time

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
import uvicorn

from app.api import shop_mcp, shop_sync
from app.shop_sync import mcp_stdio
from app.db import get_session
from app.db.models import User
from app.security.auth import create_access_token
from app.shop_sync.models import (
    LoginState, ReportKind, RunState, ShopConnection, ShopMcpConnector, ShopPlatform, ShopReport, ShopRun,
)
from app.shop_sync.migrations import migrate_mcp_permissions, migrate_report_batches, migrate_run_history
from app.shop_sync.worker import BrowserError, ShopWorker, VerificationRequired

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
        setup = client.get(MCP + "/setup", params=params, headers=admin_headers).json()
        assert setup["url"] == "http://127.0.0.1" + MCP
        assert setup["workbuddy"]["args"][1:3] == ["--url", setup["url"]]
        assert client.get(MCP + "/setup", params=params, headers=member_headers).status_code == 403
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
        shops = tool(client, headers, "zheron_list_shops")
        assert tool(client, headers, "staffdeck_list_shops") == shops
        assert shops["structuredContent"]["scope"] == "authorized_shops_only"
        assert [s["shop_id"] for s in shops["structuredContent"]["shops"]] == ["granted"]
        assert "private account" not in str(shops)
        app_connectors = client.get(CONNECTORS, params=params, headers=admin_headers).json()
        assert app_connectors[0]["last_used_at"]
        archives = tool(client, headers, "zheron_get_result", {"shop_id": "granted"})
        assert archives["structuredContent"]["runs"][0]["archive_count"] == 1
        assert "merchant session data" not in str(archives) and "private identifier" not in str(archives)
        for run_id in ("run-ungranted", "run-outside"):
            assert tool(client, headers, "zheron_get_progress", {"run_id": run_id})["isError"]
        history = tool(client, headers, "zheron_list_runs", {
            "report_kind": "orders", "status": "archived", "start_date": TODAY.isoformat(),
        })["structuredContent"]
        assert [r["shop_id"] for r in history["runs"]] == ["granted"]
        assert not tool(client, headers, "zheron_list_runs", {"platform": "jd"})["structuredContent"]["runs"]
        assert client.get(ROOT + "/runs/run-granted/reports/orders", headers=headers,
                          params={**params, "platform": "douyin"}).status_code == 401

        order = {"shop_id": "granted", "report_kind": "orders",
                 "start_date": TODAY.isoformat(), "end_date": TODAY.isoformat()}
        assert tool(client, headers, "zheron_start_collection", order)["isError"]
        writable = client.post(CONNECTORS, params=params, headers=admin_headers,
                               json={**payload, "allow_collect": True}).json()
        write_headers = bearer(writable["token"])
        assert tool(client, write_headers, "zheron_start_collection", {**order, "shop_id": "ungranted"})["isError"]
        update_url = CONNECTORS + "/" + writable["id"]
        mixed = {"label": "WorkBuddy", "shop_ids": ["granted", "ungranted"], "collect_shop_ids": ["granted"]}
        assert client.put(update_url, params=params, headers=member_headers, json=mixed).status_code == 403
        assert client.put(update_url, params=params, headers=admin_headers, json={
            **mixed, "shop_ids": ["granted", "outside"],
        }).status_code == 404
        edited = client.put(update_url, params=params, headers=admin_headers, json=mixed)
        assert edited.status_code == 200 and "token" not in edited.json()
        assert edited.json()["collect_shop_ids"] == ["granted"]
        named = tool(client, write_headers, "zheron_list_shops", {"name": "UNGRANTED"})["structuredContent"]
        assert [s["shop_id"] for s in named["shops"]] == ["ungranted"]
        assert not named["shops"][0]["allow_collect"]
        denied = tool(client, write_headers, "zheron_start_collection", {**order, "shop_id": "ungranted"})
        assert denied["isError"] and '"code": 403' in denied["content"][0]["text"]
        assert tool(client, write_headers, "zheron_retry_collection", {"run_id": "run-ungranted"})["isError"]
        task = tool(client, write_headers, "zheron_start_collection", order)["structuredContent"]
        assert task["status"] == RunState.QUEUED
        assert tool(client, write_headers, "zheron_start_collection", order)["isError"]

        def browser(request):
            from pathlib import Path
            (Path(request["destination"]) / "report.csv").write_bytes(b"Order,Total\n102,51\n")
            return {"identity": "granted", "filename": "report.csv"}

        worker = ShopWorker(tmp_path / "shop-sync", browser, {}, platform=ShopPlatform.DOUYIN)
        with Session(engine) as db:
            assert worker.once(db)
        result = tool(client, write_headers, "zheron_get_result", {"run_id": task["run_id"]})["structuredContent"]
        assert result["status"] == RunState.SUCCEEDED and result["archive_count"] == 1
        assert result["archive_records"][0]["imported_rows"] is None
        with Session(engine) as db:
            run = db.get(ShopRun, task["run_id"])
            run.status = RunState.WAITING_LOGIN
            db.add(run)
            db.commit()
        progress = tool(client, write_headers, "zheron_get_progress", {"run_id": task["run_id"]})["structuredContent"]
        assert progress["status"] == RunState.WAITING_LOGIN and "ZHERON" in progress["attention"]
        assert tool(client, headers, "zheron_retry_collection", {"run_id": task["run_id"]})["isError"]
        resumed = tool(client, write_headers, "zheron_retry_collection", {"run_id": task["run_id"]})["structuredContent"]
        assert resumed["run_id"] == task["run_id"] and resumed["status"] == RunState.QUEUED
        assert tool(client, write_headers, "zheron_retry_collection", {"run_id": task["run_id"]})["isError"]
        assert client.put(update_url, params=params, headers=admin_headers, json=payload).status_code == 200
        assert tool(client, write_headers, "zheron_get_progress", {"run_id": "run-ungranted"})["isError"]

        assert client.delete(CONNECTORS + "/" + writable["id"], headers=admin_headers, params=params).status_code == 204
        assert client.post(MCP, headers=write_headers, json=ping).status_code == 401
    engine.dispose()


def test_migrate_existing_connector_collection_grants():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE shop_sync_mcp_connectors ("
            "id VARCHAR PRIMARY KEY, tenant_id VARCHAR, label VARCHAR, created_by VARCHAR, "
            "allowed_shops JSON, allow_collect BOOLEAN, token_sha256 VARCHAR, created_at DATETIME)"
        )
        connection.exec_driver_sql(
            "INSERT INTO shop_sync_mcp_connectors VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("old", "team", "WorkBuddy", "admin", '["old-shop"]', True, "digest", "2026-12-04"),
        )
        migrate_mcp_permissions(connection)
        migrate_mcp_permissions(connection)
    with Session(engine) as db:
        connector = db.get(ShopMcpConnector, "old")
        assert connector.collect_shop_ids is None
        assert shop_mcp.read_connector(connector).collect_shop_ids == ["old-shop"]
        assert connector.client_app is None and connector.token_sha256 == "digest"
        assert shop_mcp.read_connector(connector).status == "pending"


def test_connector_management_paginates_and_preserves_authorization(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'connectors.sqlite').as_posix()}")
    SQLModel.metadata.create_all(engine)
    admin = User(id="admin", username="admin", tenant_id="team", role="admin", password_hash="-")
    other = User(id="other", username="other", tenant_id="elsewhere", role="admin", password_hash="-")
    with Session(engine, expire_on_commit=False) as db:
        db.add_all([admin, other, ShopConnection(
            profile_id="shop", tenant_id="team", platform=ShopPlatform.TMALL,
            shop_key="shop", shop_name="北区_店", identity="shop",
        )])
        db.add_all(ShopMcpConnector(
            id=f"legacy-{index}", tenant_id="team", label="历史授权", created_by=admin.id,
            allowed_shops=["shop"], token_sha256=f"legacy-digest-{index}",
        ) for index in range(124))
        db.add(ShopMcpConnector(
            id="private", tenant_id="elsewhere", label="其他租户", created_by=other.id,
            allowed_shops=["shop"], token_sha256="other-digest",
        ))
        db.commit()

    api = FastAPI()
    api.include_router(shop_mcp.router)

    def test_session():
        with Session(engine) as db:
            yield db

    api.dependency_overrides[get_session] = test_session
    with TestClient(api, base_url="http://127.0.0.1", client=("127.0.0.1", 49999)) as client:
        client.params = {"tenant_id": "team"}
        headers = bearer(create_access_token(admin))
        create = {"label": "财务归档", "client_app": "workbuddy", "shop_ids": ["shop"], "collect_shop_ids": ["shop"]}
        response = client.post(CONNECTORS, headers=headers, json=create)
        assert response.status_code == 201, response.text
        issued = response.json()
        connector_url = CONNECTORS + "/" + issued["id"]
        old_token = issued["token"]
        page_url = CONNECTORS + "/page"
        first = client.get(page_url, headers=headers).json()
        second = client.get(page_url, headers=headers, params={"page": 2}).json()
        assert first["total"] == second["total"] == 125
        assert len(first["items"]) == len(second["items"]) == 20
        assert not ({row["id"] for row in first["items"]} & {row["id"] for row in second["items"]})
        assert old_token not in str(first)
        filtered = client.get(page_url, headers=headers, params={
            "platform": "tmall", "search": "_店", "app": "workbuddy", "status": "pending",
        }).json()
        assert [row["id"] for row in filtered["items"]] == [issued["id"]]
        assert client.get(page_url, headers=headers, params={"platform": "jd", "search": "_店"}).json()["total"] == 0
        assert client.get(page_url, headers=headers, params={"search": "%"}).json()["total"] == 0
        assert client.get(page_url, headers=headers, params={"app": "legacy"}).json()["total"] == 124
        assert [row["profile_id"] for row in client.get(MCP + "/shops", headers=headers).json()] == ["shop"]

        assert client.post(connector_url + "/diagnose", headers=headers, json={"token": old_token}).json()["token_check"] == "valid"
        assert client.post(CONNECTORS + "/private/diagnose", headers=headers, json={}).status_code == 404
        tool(client, bearer(old_token), "zheron_list_shops")
        diagnosis = client.post(connector_url + "/diagnose", headers=headers, json={}).json()
        assert diagnosis["status"] == "ready" and diagnosis["last_used_at"]
        paused = client.put(connector_url + "/status", headers=headers, json={"paused": True}).json()
        assert paused["status"] == "paused" and paused["collect_shop_ids"] == ["shop"]
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        assert client.post(MCP, headers=bearer(old_token), json=ping).status_code == 403
        assert client.put(connector_url + "/status", headers=headers, json={"paused": False}).json()["status"] == "ready"
        assert client.post(MCP, headers=bearer(old_token), json=ping).status_code == 200

        rotated = client.post(connector_url + "/rotate", headers=headers).json()
        assert rotated["id"] == issued["id"] and rotated["shop_ids"] == ["shop"]
        assert rotated["last_used_at"] is None and rotated["status"] == "pending"
        assert client.post(MCP, headers=bearer(old_token), json=ping).status_code == 401
        assert client.post(MCP, headers=bearer(rotated["token"]), json=ping).status_code == 200
        assert client.delete(connector_url, headers=headers).status_code == 204
        assert client.post(MCP, headers=bearer(rotated["token"]), json=ping).status_code == 401
        assert client.get(page_url, headers=headers).json()["total"] == 124
        revoked = client.get(page_url, headers=headers, params={"status": "revoked"}).json()
        assert [row["id"] for row in revoked["items"]] == [issued["id"]]
        assert client.post(connector_url + "/rotate", headers=headers).status_code == 404
    engine.dispose()


def test_legacy_shop_run_migrates_without_changing_requested_report():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE shop_sync_runs ("
            "id VARCHAR PRIMARY KEY, tenant_id VARCHAR, platform VARCHAR, connection_id VARCHAR, created_by VARCHAR, "
            "start_date DATE, end_date DATE, report_kind VARCHAR, status VARCHAR, error VARCHAR, created_at DATETIME)"
        )
        connection.exec_driver_sql(
            "INSERT INTO shop_sync_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("legacy", "team", "douyin", "store", "admin", "2026-12-04", "2026-12-04",
             "refunds", "succeeded", None, "2026-12-04"),
        )
        migrate_report_batches(connection)
        migrate_run_history(connection)
        migrate_report_batches(connection)
        migrate_run_history(connection)
    with Session(engine) as db:
        run = db.get(ShopRun, "legacy")
        assert run.deleted_at is None
        assert run.requested_reports() == (ReportKind.REFUNDS,)
        assert run.report_kinds is None and run.status == RunState.SUCCEEDED


def test_multi_report_collection_resumes_without_reexporting_archives(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'batch.sqlite').as_posix()}")
    SQLModel.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        admin = User(id="batch-admin", username="admin", tenant_id="team", role="admin", password_hash="-")
        shop = ShopConnection(profile_id="store", tenant_id="team", platform=ShopPlatform.DOUYIN, shop_key="store",
                              shop_name="测试店", identity="store", login_state=LoginState.CONNECTED)
        db.add_all([admin, shop])
        db.commit()
        headers = bearer(create_access_token(admin))
    api = FastAPI()
    api.include_router(shop_sync.router)
    api.include_router(shop_mcp.router)

    def test_session():
        with Session(engine) as db:
            yield db

    api.dependency_overrides[get_session] = test_session
    requested = ["orders", "refunds", "douyin_product_list"]
    exports = []

    def browser(request):
        from pathlib import Path

        if request["operation"] == "login":
            return {"identity": "store"}
        kind = request["kind"]
        exports.append(kind)
        if kind == "refunds" and exports.count(kind) == 1:
            raise VerificationRequired("需要登录")
        if kind == "douyin_product_list" and exports.count(kind) == 1:
            raise BrowserError("暂不可导出")
        (Path(request["destination"]) / "report.csv").write_bytes(b"Order,Total\n102,51\n")
        return {"identity": "store", "filename": "report.csv"}

    worker = ShopWorker(tmp_path / "shop-sync", browser, {}, platform=ShopPlatform.DOUYIN)
    with TestClient(api, base_url="http://127.0.0.1", client=("127.0.0.1", 49999)) as client:
        params = {"tenant_id": "team"}
        connector = client.post(CONNECTORS, params=params, headers=headers, json={
            "label": "WorkBuddy", "shop_ids": ["store"], "allow_collect": True,
        }).json()
        mcp_headers = bearer(connector["token"])
        batch = {"shop_id": "store", "report_kinds": requested, "start_date": "2026-12-04", "end_date": "2026-12-04"}
        assert tool(client, mcp_headers, "zheron_start_collection",
                    {**batch, "report_kinds": ["orders", "orders"]})["isError"]
        assert tool(client, mcp_headers, "zheron_start_collection",
                    {**batch, "report_kinds": ["orders", "jd_orders"]})["isError"]
        assert tool(client, mcp_headers, "zheron_start_collection", {**batch, "end_date": "2026-12-05"})["isError"]
        started = tool(client, mcp_headers, "zheron_start_collection", batch)["structuredContent"]
        run_id = started["run_id"]
        assert started["report_kinds"] == requested
        assert tool(client, mcp_headers, "zheron_start_collection", batch)["isError"]
        queued = tool(client, mcp_headers, "zheron_list_runs", {"report_kind": requested[2]})["structuredContent"]
        assert [row["run_id"] for row in queued["runs"]] == [run_id]
        with Session(engine) as db:
            assert worker.once(db)
            assert not worker.once(db)
        assert exports == requested[:2]
        waiting = tool(client, mcp_headers, "zheron_get_progress", {"run_id": run_id})["structuredContent"]
        assert waiting["current_report_kind"] == "refunds"
        assert [item["status"] for item in waiting["report_results"]] == ["archived", "waiting_login", "pending"]
        with Session(engine) as db:
            worker.login(db, db.get(ShopConnection, "store"))
            worker.recover(db)
            assert worker.once(db)
        partial = tool(client, mcp_headers, "zheron_get_result", {"run_id": run_id})["structuredContent"]
        assert partial["archive_count"] == 2 and partial["status"] == RunState.FAILED
        assert [item["status"] for item in partial["report_results"]] == ["archived", "archived", "failed"]
        retry = tool(client, mcp_headers, "zheron_retry_collection", {"run_id": run_id})["structuredContent"]
        assert retry["run_id"] == run_id
        with Session(engine) as db:
            assert worker.once(db)
        final = tool(client, mcp_headers, "zheron_get_result", {"run_id": run_id})["structuredContent"]
        assert final["archive_count"] == 3 and final["status"] == RunState.SUCCEEDED
        assert exports == ["orders", "refunds", "refunds", "douyin_product_list", "douyin_product_list"]
        history = client.get(ROOT + "/runs/history", headers=headers, params={
            **params, "connection_id": "store", "platform": "douyin", "report_kind": "douyin_product_list",
        }).raise_for_status().json()
        assert [record["id"] for record in history["items"]] == [run_id]
    engine.dispose()


def test_stdio_follows_restarted_desktop_and_rejects_unverified_port(tmp_path, monkeypatch):
    monkeypatch.setattr(shop_mcp.paths, "user_data_dir", lambda: tmp_path)
    descriptor = tmp_path / mcp_stdio.DISCOVERY_FILENAME
    token_file = tmp_path / "test.token"
    token_file.write_text("sdmcp_" + ("A" * 43), encoding="utf-8")
    calls = []

    @contextmanager
    def local_server(name):
        api = FastAPI()

        @api.post(MCP)
        async def record(request: Request):
            calls.append(name)
            message = await request.json()
            assert request.headers.get("Authorization") == "Bearer " + token_file.read_text(encoding="utf-8")
            return {"jsonrpc": "2.0", "id": message["id"], "result": {"server": name}}

        api.include_router(shop_mcp.router)
        listener = socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        monkeypatch.setenv("STAFFDECK_MCP_LISTEN_PORT", str(port))
        shop_mcp.publish_discovery(api)
        server = uvicorn.Server(uvicorn.Config(api, access_log=False, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            yield port
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            listener.close()
            shop_mcp.remove_discovery(api)

    bridge_args = [sys.executable, mcp_stdio.__file__, "--discovery-file", str(descriptor), "--token-file", str(token_file)]
    with local_server("before") as previous_port, subprocess.Popen(
        bridge_args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
    ) as bridge:
        def request():
            bridge.stdin.write('{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
            bridge.stdin.flush()
            return json.loads(bridge.stdout.readline())

        try:
            assert request()["result"]["server"] == "before"
            with local_server("after") as next_port:
                assert previous_port != next_port
                assert request()["result"]["server"] == "after"
                replacement = json.loads(descriptor.read_text(encoding="utf-8"))
                descriptor.write_text(json.dumps({**replacement, "port": previous_port}), encoding="utf-8")
                assert request()["error"]["code"] == -32000
                assert calls == ["before", "after"]
                descriptor.write_text(json.dumps(replacement), encoding="utf-8")
        finally:
            bridge.stdin.close()
        assert bridge.wait(timeout=5) == 0
    assert not descriptor.exists()
