import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select

from app.api import shop_sync
from app.db import get_session
from app.db.models import User
from app.security.auth import get_current_user
from app.shop_sync.migrations import migrate_open_request, migrate_shop_platforms, migrate_shop_session, migrate_store_scoping
from app.shop_sync.models import (
    BindingState, TRANSACTION_REPORTS, LoginState, ReportKind, RunState, ShopBinding, ShopConnection,
    ShopPlatform, ShopRecord, ShopRun, TmallShopSettings, shop_name_key,
)
from app.shop_sync.protected_settings import ShopSecretError, protect_export_password, unprotect_export_password
from app.shop_sync.quick_accountant import QuickAccountantError, QuickAccountantWindow
from app.shop_sync.reports import ReportError, parse_report
from app.shop_sync.worker import (
    BrowserError,
    ElectronBrowser,
    LoginRequired,
    ShopWorker,
    VerificationRequired,
)

ORDERS = "子订单编号,订单状态,实付金额\n1234567890123456789,已付款,100.00\n"
REFUNDS = "退款编号,子订单编号,退款状态,退款金额\n9001,1234567890123456789,退款成功,2.50\n"
DATE_WINDOW = {"start_date": "2026-12-04", "end_date": "2026-12-04"}


@pytest.fixture
def service(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'staffdeck.sqlite').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)
    user = User(
        id="operator", tenant_id="tenant", username="operator", role="admin", password_hash="-"
    )
    api = FastAPI()
    api.include_router(shop_sync.router)

    def get_test_db():
        with Session(engine) as db:
            yield db

    api.dependency_overrides[get_session] = get_test_db
    api.dependency_overrides[get_current_user] = lambda: user
    monkeypatch.setattr(shop_sync, "user_data_dir", lambda: tmp_path)
    with TestClient(api) as client:
        yield client, engine, tmp_path / "shop-sync"
    engine.dispose()


def request(client, method, resource, **kwargs):
    return client.request(
        method, f"/api/enterprise/shop-sync/{resource}",
        params={"tenant_id": "tenant", **kwargs.pop("params", {})}, **kwargs,
    )


def cycle(worker, engine):
    with Session(engine) as db:
        assert worker.once(db)


def test_run_history_filters_all_pages_without_hiding_the_active_task(service):
    client, engine, _ = service
    first = datetime(2026, 12, 4)
    report_date = first.date()
    with Session(engine) as db:
        entry = dict(tenant_id="tenant", connection_id="store", created_by="operator",
                     start_date=report_date, end_date=report_date, status=RunState.SUCCEEDED)
        db.add_all([
            ShopRun(**entry, id=f"run-{index:02}", created_at=first + timedelta(minutes=index))
            for index in range(38)
        ])
        db.add_all([
            ShopRun(**{**entry, "status": RunState.FAILED}, id="old-content", created_at=first - timedelta(days=1),
                    report_kind=ReportKind.CONTENT),
            ShopRun(**{**entry, "status": RunState.WAITING_EXPORT_PASSWORD}, id="waiting", created_at=first,
                    report_kind=ReportKind.QUICK_ACCOUNTANT_ORDERS),
            ShopRun(**{**entry, "tenant_id": "other"}, id="outside-tenant", created_at=first),
            ShopRun(**{**entry, "connection_id": "other"}, id="outside-store", created_at=first),
            ShopRun(**entry, id="outside-platform", platform=ShopPlatform.JD, created_at=first),
        ])
        db.commit()

    def history(**params):
        response = request(client, "GET", "runs/history", params={"connection_id": "store", **params})
        assert response.status_code == 200
        return response.json()

    first_page = history()
    assert first_page["total"] == 40
    assert [row["id"] for row in first_page["items"]] == [f"run-{value}" for value in range(37, 29, -1)]
    last_page = history(page=5)
    assert last_page["items"][-1]["id"] == "old-content"
    filtered = history(status="attention", report_kind=ReportKind.CONTENT)
    assert filtered["total"] == 1 and [row["id"] for row in filtered["items"]] == ["old-content"]
    assert filtered["active_run"]["id"] == "waiting" and filtered["latest_run"]["id"] == "run-37"
    transactions = history(status="completed", report_kind="transactions")
    assert transactions["total"] == 38


@pytest.mark.parametrize("platform", [ShopPlatform.JD, ShopPlatform.PINDUODUO])
def test_platform_catalog_and_isolated_collection_queues(service, platform):
    client, engine, root = service
    with Session(engine) as db:
        name = "同名店铺"
        tmall = ShopConnection(tenant_id="tenant", shop_name=name, shop_key=shop_name_key(name), platform_shop_id="42")
        other = ShopConnection(
            tenant_id="tenant", platform=platform, shop_name=name, shop_key=shop_name_key(name), platform_shop_id="42",
            login_state=LoginState.REQUESTED,
        )
        db.add_all([tmall, other])
        db.flush()
        tmall_id, other_id = tmall.profile_id, other.profile_id
        run = ShopRun(
            tenant_id="tenant", platform=platform, connection_id=other_id, created_by="operator",
            start_date=date(2026, 12, 4), end_date=date(2026, 12, 4),
        )
        binding = ShopBinding(tenant_id="tenant", platform=platform)
        db.add_all([run, binding])
        db.commit()
        run_id, binding_id = run.id, binding.id

    params = {"platform": platform}
    catalog = request(client, "GET", f"platforms/{platform}").json()
    assert catalog["id"] == platform and catalog["collection_enabled"] and catalog["binding_enabled"]
    assert [item["id"] for item in catalog["report_groups"]] == ["orders", "refunds", "sales", "promotion", "costs"]
    assert [shop["profile_id"] for shop in request(client, "GET", "connections").json()] == [tmall_id]
    assert [shop["profile_id"] for shop in request(client, "GET", "connections", params=params).json()] == [other_id]
    assert request(client, "GET", "runs").json() == []
    assert [row["id"] for row in request(client, "GET", "runs", params=params).json()] == [run_id]
    assert request(client, "GET", "bindings/current").json() is None
    assert request(client, "GET", "bindings/current", params=params).json()["id"] == binding_id
    assert request(client, "GET", f"connections/{other_id}/tmall-settings").status_code == 404

    routes = [("connection/open", {"connection_id": other_id})]
    assert request(client, "POST", "runs", params=params, json={**DATE_WINDOW, "connection_id": other_id}).status_code == 422
    assert request(client, "POST", "bindings", params=params).json()["id"] == binding_id
    assert request(client, "POST", "connection/login", params=params, json={"shop_name": name}).status_code == 422
    assert request(client, "POST", "connection/login", params=params,
                   json={"connection_id": other_id, "shop_name": name}).status_code == 202
    for resource, body in routes:
        assert request(client, "POST", resource, params=params, json=body).status_code == 409
    assert request(client, "POST", "connection/open", json={"connection_id": other_id}).status_code == 404
    assert request(client, "GET", f"runs/{run_id}/reports/orders").status_code == 404

    worker = ShopWorker(root, lambda _: pytest.fail("Tmall collector got another platform's task"), {})
    with Session(engine) as db:
        assert not worker.once(db)
    assert request(client, "POST", "bindings").status_code == 202


def test_migrate_tmall_platform_preserves_settings_and_removes_old_cross_platform_constraints():
    engine = create_engine("sqlite://")
    with engine.begin() as db:
        db.exec_driver_sql(
            "CREATE TABLE shop_sync_connections (profile_id VARCHAR PRIMARY KEY, tenant_id VARCHAR, "
            "shop_name VARCHAR, shop_key VARCHAR, identity VARCHAR, account_name VARCHAR, platform_shop_id VARCHAR, "
            "login_state VARCHAR, login_error VARCHAR, open_requested BOOLEAN, UNIQUE(tenant_id, shop_key))"
        )
        db.exec_driver_sql("CREATE UNIQUE INDEX uq_shop_connection_platform_id ON shop_sync_connections(tenant_id, platform_shop_id)")
        db.exec_driver_sql(
            "CREATE TABLE shop_sync_bindings (id VARCHAR PRIMARY KEY, tenant_id VARCHAR, state VARCHAR, active BOOLEAN, "
            "shop_name VARCHAR, connection_id VARCHAR, error VARCHAR, created_at DATETIME, UNIQUE(tenant_id, active))"
        )
        db.exec_driver_sql("CREATE TABLE shop_sync_runs (id VARCHAR PRIMARY KEY, tenant_id VARCHAR, connection_id VARCHAR)")
        TmallShopSettings.__table__.create(db)
        db.exec_driver_sql(
            "INSERT INTO shop_sync_connections VALUES ('tmall-shop', 'tenant', '同名', 'same', 'verified', '测试账号', '42', 'connected', NULL, 0)"
        )
        db.exec_driver_sql("INSERT INTO shop_sync_bindings VALUES ('binding', 'tenant', 'queued', 1, NULL, NULL, NULL, '2026-12-04')")
        db.exec_driver_sql("INSERT INTO shop_sync_runs VALUES ('run', 'tenant', 'tmall-shop')")
        db.execute(TmallShopSettings.__table__.insert().values(profile_id="tmall-shop", quick_accountant_export_password_encrypted="stub"))
        migrate_shop_platforms(db)
        migrate_shop_platforms(db)
        assert db.exec_driver_sql("SELECT profile_id, account_name, platform FROM shop_sync_connections").one() == (
            "tmall-shop", "测试账号", "tmall",
        )
        assert db.exec_driver_sql("SELECT id, platform, active FROM shop_sync_bindings").one() == ("binding", "tmall", 1)
        assert db.exec_driver_sql("SELECT id, connection_id, platform FROM shop_sync_runs").one() == ("run", "tmall-shop", "tmall")
        assert db.exec_driver_sql("SELECT quick_accountant_export_password_encrypted FROM shop_sync_tmall_settings").scalar() == "stub"
        assert db.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    with Session(engine) as db:
        db.add_all([
            ShopConnection(tenant_id="tenant", platform=ShopPlatform.JD, shop_name="同名", shop_key="same", platform_shop_id="42"),
            ShopBinding(tenant_id="tenant", platform=ShopPlatform.JD),
        ])
        db.commit()


def test_qr_binding_keeps_new_profile_and_rejects_a_second_scan_of_same_shop(service):
    client, engine, root = service
    shop = {"shopName": "测试店", "identity": "测试店", "platformShopId": "42", "accountName": "客服小张"}
    profiles = []

    def browser(command):
        assert command["operation"] == "bind"
        assert "shopName" not in command
        profiles.append(Path(command["profile"]))
        for stage in (BindingState.WAITING_SCAN, BindingState.IDENTIFYING):
            command["on_progress"](stage)
            assert request(client, "GET", "bindings/current").json()["state"] == stage
        return shop.copy() if len(profiles) == 1 else {
            **shop, "shopName": "改名后的测试店", "identity": "改名后的测试店", "accountName": "其他子账号",
        }

    worker = ShopWorker(root, browser, {})
    first = request(client, "POST", "bindings").json()
    assert first["state"] == BindingState.QUEUED
    assert request(client, "POST", "bindings").json()["id"] == first["id"]
    assert request(client, "GET", "connections").json() == []
    cycle(worker, engine)
    assert request(client, "GET", "bindings/current").json()["state"] == BindingState.SUCCEEDED
    original = request(client, "GET", "connections").json()[0]
    assert original["profile_id"] == first["id"] == profiles[0].name
    assert original["account_name"] == "客服小张"

    second = request(client, "POST", "bindings").json()
    assert second["id"] != first["id"]
    cycle(worker, engine)
    duplicate = request(client, "GET", "bindings/current").json()
    assert duplicate["state"] == BindingState.DUPLICATE
    assert duplicate["connection_id"] == original["profile_id"]
    assert request(client, "GET", "connections").json() == [original]
    assert profiles[0].is_dir() and not profiles[1].exists()


def test_failed_qr_window_does_not_register_a_shop_and_can_retry(service):
    client, engine, root = service

    def closed(_command):
        raise LoginRequired("采集窗口已关闭，请重新打开")

    first = request(client, "POST", "bindings").json()
    cycle(ShopWorker(root, closed, {}), engine)
    assert request(client, "GET", "bindings/current").json()["state"] == BindingState.FAILED
    assert request(client, "GET", "connections").json() == []
    assert request(client, "POST", "bindings").json()["id"] != first["id"]


def test_open_shop_reuses_bound_profile_and_reports_expiry(service):
    client, engine, root = service
    calls = []
    expired = False

    def browser(command):
        calls.append(command)
        if expired:
            raise LoginRequired("店铺登录已失效")
        return {"identity": command["shopName"]}

    worker = ShopWorker(root, browser, {})
    for shop_name in ("海边旗舰店", "山边旗舰店"):
        connection = request(client, "POST", "connection/login", json={"shop_name": shop_name}).json()
        cycle(worker, engine)
    selected = {"connection_id": connection["profile_id"]}
    status_url = f"/api/enterprise/shop-sync/connection?tenant_id=tenant&connection_id={connection['profile_id']}"
    resource = "connection/open"
    assert request(client, "POST", resource, json={"connection_id": "missing"}).status_code == 404
    assert request(client, "POST", resource, json=selected).json()["open_requested"] is True
    assert request(client, "POST", resource, json=selected).status_code == 202
    assert request(client, "POST", "runs", json={**selected, **DATE_WINDOW}).status_code == 409
    cycle(worker, engine)
    assert [call["operation"] for call in calls] == ["login", "login", "open"]
    assert calls[-1]["profile"] == calls[1]["profile"]
    assert calls[-1]["identity"] == "山边旗舰店"
    assert request(client, "GET", "runs").json() == []
    connection = client.get(status_url).json()
    assert connection["login_state"] == LoginState.CONNECTED
    assert connection["open_requested"] is False

    expired = True
    assert request(client, "POST", resource, json=selected).status_code == 202
    cycle(worker, engine)
    connection = client.get(status_url).json()
    assert connection["login_state"] == LoginState.REQUIRED
    assert connection["open_requested"] is False
    assert connection["login_error"] == "店铺登录已失效"


def test_binding_auth_expiry_retry_and_deduplication(service):
    client, engine, root = service
    calls = []

    def browser(command):
        calls.append(command)
        result = {"identity": "trusted-shop"}
        if command["operation"] == "login":
            return result
        if command["kind"] == ReportKind.REFUNDS and len(calls) == 3:
            raise LoginRequired("店铺登录已失效")
        target = Path(command["destination"]) / "report.csv"
        data = ORDERS if command["kind"] == ReportKind.ORDERS else REFUNDS
        target.write_bytes(data.encode("utf-8"))
        return {**result, "filename": target.name}

    worker = ShopWorker(root, browser, {})
    assert request(client, "POST", "runs", json=DATE_WINDOW).status_code == 409
    assert (
        request(client, "POST", "connection/login", json={"shop_name": "测试店"}).status_code == 202
    )
    cycle(worker, engine)
    assert request(client, "GET", "connection").json()["login_state"] == LoginState.CONNECTED
    run = request(client, "POST", "runs", json=DATE_WINDOW).json()
    assert request(client, "POST", "runs", json=DATE_WINDOW).status_code == 409
    cycle(worker, engine)
    paused = request(client, "GET", "runs").json()[0]
    assert paused["status"] == RunState.WAITING_LOGIN
    assert paused["reports"] == [{"kind": "orders", "row_count": 1, "extension": ".csv"}]
    assert request(client, "GET", f"runs/{run['id']}/reports/orders").content.decode() == ORDERS

    profile_id = request(client, "GET", "connection").json()["profile_id"]
    assert (
        request(
            client,
            "POST",
            "connection/login",
            json={"shop_name": "其他店", "connection_id": profile_id},
        ).status_code
        == 409
    )
    assert (
        request(client, "POST", "connection/login", json={"shop_name": "测试店"}).status_code == 202
    )
    cycle(worker, engine)
    cycle(worker, engine)
    completed = request(client, "GET", "runs").json()[0]
    assert completed["id"] == run["id"]
    assert completed["status"] == RunState.SUCCEEDED
    assert calls[4]["kind"] == "refunds"
    assert calls[4]["startDate"] == DATE_WINDOW["start_date"]
    assert request(client, "GET", f"runs/{run['id']}/reports/refunds").content.decode() == REFUNDS

    assert request(client, "POST", "runs", json=DATE_WINDOW).status_code == 202
    cycle(worker, engine)
    with Session(engine) as db:
        records = db.exec(select(ShopRecord)).all()
        assert len(records) == 2
        assert {record.platform_id for record in records} == {"1234567890123456789", "9001"}
    assert client.get("/api/enterprise/shop-sync/runs?tenant_id=other").status_code == 403


@pytest.mark.parametrize("configured", [False, True])
def test_quick_accountant_archives_original_workbook(service, monkeypatch, configured):
    client, engine, root = service

    def browser(command):
        assert command["operation"] == "login"
        return {"identity": "bound-store"}

    def quick_accountant(command, waiting, password):
        assert command["shopName"] == "测试店"
        assert command["identity"] == "bound-store"
        assert (command["startDate"], command["endDate"]) == ("2026-12-04", "2026-12-06")
        assert not any("password" in key.lower() for key in command)
        if configured:
            assert password == "Fixture123"
            assert request(client, "GET", "runs").json()[0]["status"] == RunState.RUNNING
        else:
            assert password is None
            waiting(True)
            assert request(client, "GET", "runs").json()[0]["status"] == RunState.WAITING_EXPORT_PASSWORD
            assert request(client, "POST", "runs", json=DATE_WINDOW).status_code == 409
            waiting(False)
        path = Path(command["destination"]) / "report.xlsx"
        with ZipFile(path, "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook />")
        return {"identity": command["identity"], "filename": path.name}

    worker = ShopWorker(root, browser, {}, quick_accountant=quick_accountant)
    shop = request(client, "POST", "connection/login", json={"shop_name": "测试店"}).json()
    cycle(worker, engine)
    if configured:
        monkeypatch.setattr("app.shop_sync.worker.unprotect_export_password", lambda ciphertext, connection: {
            ("protected", shop["profile_id"]): "Fixture123",
        }[ciphertext, connection.profile_id])
        with Session(engine) as db:
            db.add(TmallShopSettings(profile_id=shop["profile_id"], quick_accountant_export_password_encrypted="protected"))
            db.commit()
    kind = ReportKind.QUICK_ACCOUNTANT_ORDERS.value
    created = request(client, "POST", "runs", json={
        **DATE_WINDOW, "end_date": "2026-12-06", "connection_id": shop["profile_id"], "report_kind": kind,
    })
    assert created.status_code == 202
    cycle(worker, engine)
    run = request(client, "GET", "runs").json()[0]
    assert run["status"] == RunState.SUCCEEDED
    assert run["reports"] == [{"kind": kind, "row_count": 0, "extension": ".xlsx"}]
    downloaded = request(client, "GET", f"runs/{run['id']}/reports/{kind}")
    assert downloaded.status_code == 200
    assert downloaded.content == next((root / "reports" / run["id"]).glob("*.xlsx")).read_bytes()


def test_tmall_settings_are_store_scoped_and_write_only(service, monkeypatch):
    client, engine, _ = service
    field = "quick_accountant_export_password"
    flag = f"{field}_configured"
    monkeypatch.setattr(shop_sync, "protect_export_password", lambda _, shop: f"encrypted-{shop.profile_id}")
    first, second = [request(client, "POST", "connection/login", json={"shop_name": name}).json()["profile_id"]
                     for name in ("测试店一", "测试店二")]
    first_path = f"connections/{first}/tmall-settings"
    second_path = f"connections/{second}/tmall-settings"
    invalid = request(client, "PUT", first_path, json={field: "NotAValidPassword!"})
    assert invalid.status_code == 422
    assert "NotAValidPassword!" not in invalid.text
    assert request(client, "PUT", first_path, json={field: "Fixture123"}).json() == {flag: True}
    assert request(client, "GET", first_path).json() == {flag: True}
    assert request(client, "GET", second_path).json() == {flag: False}
    assert request(client, "GET", "connections/missing/tmall-settings").status_code == 404
    with Session(engine) as db:
        assert db.get(TmallShopSettings, first).quick_accountant_export_password_encrypted == f"encrypted-{first}"
    assert request(client, "PUT", first_path, json={field: None}).json() == {flag: False}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")
def test_tmall_password_encryption_is_bound_to_the_store():
    shop = ShopConnection(tenant_id="tenant", shop_name="One", shop_key="one")
    another_shop = ShopConnection(tenant_id="tenant", shop_name="Two", shop_key="two")
    encrypted = protect_export_password("Fixture123", shop)
    assert "Fixture123" not in encrypted
    assert unprotect_export_password(encrypted, shop) == "Fixture123"
    with pytest.raises(ShopSecretError):
        unprotect_export_password(encrypted, another_shop)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Keychain")
def test_macos_export_password_is_keychain_encrypted_and_store_scoped():
    import Security

    shop = ShopConnection(tenant_id="test-tenant", shop_name="One", shop_key="one")
    another_shop = ShopConnection(tenant_id="test-tenant", shop_name="Two", shop_key="two")
    try:
        encrypted = protect_export_password("Fixture123", shop)
        assert encrypted.startswith("keychain-v1:") and "Fixture123" not in encrypted
        assert unprotect_export_password(encrypted, shop) == "Fixture123"
        with pytest.raises(ShopSecretError):
            unprotect_export_password(encrypted, another_shop)
    finally:
        Security.SecItemDelete({
            Security.kSecClass: Security.kSecClassGenericPassword,
            Security.kSecAttrService: "ai.staffdeck.shop-sync.quick-accountant",
            Security.kSecAttrAccount: f"{shop.tenant_id}/{shop.profile_id}",
        })


def test_automatic_export_password_only_submits_once_and_never_enters_an_unfocused_field(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    window = QuickAccountantWindow.__new__(QuickAccountantWindow)
    window.window = SimpleNamespace(NativeWindowHandle=42)
    window.ui = SimpleNamespace(GetForegroundWindow=lambda: 42, SendKeys=Mock())
    for name in ("_activate", "_check_shop", "_click"):
        monkeypatch.setattr(window, name, Mock())
    field, confirm = SimpleNamespace(HasKeyboardFocus=False), object()
    with pytest.raises(QuickAccountantError, match="无法聚焦"):
        window._verify_password(object(), (field, confirm), "Fixture123")
    window.ui.SendKeys.assert_not_called()
    field.HasKeyboardFocus = True
    monkeypatch.setattr(window, "_password_prompt", lambda _: None)
    window._verify_password(object(), (field, confirm), "Fixture123")
    window.ui.SendKeys.assert_called_once_with("{Ctrl}aFixture123", interval=0)
    assert sum(call.args == (confirm,) for call in window._click.call_args_list) == 1


def test_quick_accountant_opens_from_app_center_only_when_needed(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    window = QuickAccountantWindow.__new__(QuickAccountantWindow)
    center, app, document = object(), object(), object()
    search = SimpleNamespace(HasKeyboardFocus=True, SetFocus=Mock())
    window.request = {"runId": "test-run"}
    window.window = SimpleNamespace(NativeWindowHandle=42)
    window.ui = SimpleNamespace(SendKeys=Mock(), GetForegroundWindow=lambda: 42)
    monkeypatch.setattr(window, "_document", Mock(side_effect=[document, None, document]))
    monkeypatch.setattr(window, "_app_center", Mock(return_value=None))
    monkeypatch.setattr(window, "_open_app_center", Mock(return_value=center))
    monkeypatch.setattr(window, "_activate", Mock())
    monkeypatch.setattr(window, "_find", Mock(side_effect=[search, app]))
    monkeypatch.setattr(window, "_value", Mock(return_value="快计师"))
    monkeypatch.setattr(window, "_click", Mock())

    assert window._open_quick_accountant() is document
    window._open_app_center.assert_not_called()
    window._click.assert_not_called()
    assert window._open_quick_accountant() is document
    window._open_app_center.assert_called_once_with()
    window.ui.SendKeys.assert_called_once_with("{Ctrl}a快计师", interval=0.025)
    window._find.assert_any_call(center, "TextControl", Name="快计师")
    search.SetFocus.assert_called_once_with()
    window._click.assert_called_once_with(app)


def test_quick_accountant_restores_minimized_window_after_download(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    window = QuickAccountantWindow.__new__(QuickAccountantWindow)
    window.window = SimpleNamespace(NativeWindowHandle=42)
    window.ui = SimpleNamespace(GetForegroundWindow=Mock(side_effect=[10, 42]),
                                IsIconic=lambda _: True, ShowWindow=Mock(),
                                SW=SimpleNamespace(Minimize=6))
    monkeypatch.setattr(window, "_export", Mock(return_value={"status": "ok"}))

    assert window.export() == {"status": "ok"}
    window.ui.ShowWindow.assert_called_once_with(42, 6)


def test_quick_accountant_closes_only_the_order_export_dialog(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    window = QuickAccountantWindow.__new__(QuickAccountantWindow)
    window.window = SimpleNamespace(NativeWindowHandle=42)
    hit = SimpleNamespace(AutomationId="unrelated")
    window.ui = SimpleNamespace(ControlFromPoint=lambda *_: hit, Click=Mock())
    panel = SimpleNamespace(BoundingRectangle=SimpleNamespace(left=690, top=266, right=1290))
    title = SimpleNamespace(BoundingRectangle=SimpleNamespace(left=706), GetParentControl=lambda: panel)
    monkeypatch.setattr(window, "_find", Mock(side_effect=[title, title, None]))
    monkeypatch.setattr(window, "_activate", Mock())
    monkeypatch.setattr(window, "_point_in_window", Mock(return_value=True))

    with pytest.raises(QuickAccountantError, match="无法关闭"):
        window._close_export_dialog(object(), object())
    window.ui.Click.assert_not_called()
    hit.AutomationId = "mono-background-download-modal"
    window._close_export_dialog(object(), object())
    window.ui.Click.assert_called_once_with(1268, 288, waitTime=0)


def test_report_rejects_wrong_grain_and_preserves_text_ids(tmp_path):
    report = tmp_path / "export.csv"
    report.write_text(ORDERS + "1234567890123456789,已退款,100.00\n", encoding="gb18030")
    with pytest.raises(ReportError, match="单号重复"):
        parse_report(report, ReportKind.ORDERS, {})
    report.write_text(
        ORDERS.replace("1234567890123456789", "'1234567890123456789"), encoding="utf-8-sig"
    )
    assert list(parse_report(report, ReportKind.ORDERS, {})) == ["1234567890123456789"]
    report.write_text(ORDERS.replace("子订单编号", "主订单编号"), encoding="utf-8")
    with pytest.raises(ReportError, match="必填列"):
        parse_report(report, ReportKind.ORDERS, {})
    report.write_text(REFUNDS.replace("1234567890123456789", ""), encoding="utf-8")
    with pytest.raises(ReportError, match="缺少关联子订单号"):
        parse_report(report, ReportKind.REFUNDS, {})


def test_imports_one_spreadsheet_from_a_report_archive(tmp_path):
    report = tmp_path / "refund.zip"
    with ZipFile(report, "w") as archive:
        archive.writestr("report.csv", REFUNDS.encode())
    data = parse_report(report, ReportKind.REFUNDS, {})
    assert data["9001"]["order_id"] == "1234567890123456789"
    with ZipFile(report, "a") as archive:
        archive.writestr("other.csv", REFUNDS.encode())
    with pytest.raises(ReportError, match="只包含一份"):
        parse_report(report, ReportKind.REFUNDS, {})


def test_store_sessions_runs_and_record_ids_are_independent(service):
    client, engine, root = service
    signed_in = {}
    calls = []

    def browser(command):
        profile = command["profile"]
        if command["operation"] == "login":
            signed_in[profile] = command["shopName"]
            calls.append(("login", profile))
            return {"identity": command["shopName"]}
        assert signed_in[profile] == command["shopName"] == command["identity"]
        calls.append((command["kind"], profile))
        file = Path(command["destination"]) / "report.csv"
        file.write_bytes((ORDERS if command["kind"] == ReportKind.ORDERS else REFUNDS).encode())
        return {"identity": signed_in[profile], "filename": file.name}

    worker = ShopWorker(root, browser, {})
    profiles = []
    for shop_name in ("海边旗舰店", "山边旗舰店"):
        response = request(client, "POST", "connection/login", json={"shop_name": shop_name})
        assert response.status_code == 202
        profiles.append(response.json()["profile_id"])
        cycle(worker, engine)
    assert len(request(client, "GET", "connections").json()) == 2
    assert request(client, "POST", "runs", json=DATE_WINDOW).status_code == 422
    for profile_id in (*profiles, *profiles):
        response = request(
            client, "POST", "runs", json={**DATE_WINDOW, "connection_id": profile_id}
        )
        assert response.status_code == 202
        cycle(worker, engine)
        query = client.get(
            f"/api/enterprise/shop-sync/runs?tenant_id=tenant&connection_id={profile_id}"
        )
        assert {run["connection_id"] for run in query.json()} == {profile_id}
        assert {run["status"] for run in query.json()} == {RunState.SUCCEEDED}
    assert [Path(profile).name for kind, profile in calls if kind == "login"] == profiles
    with Session(engine) as db:
        assert len(db.exec(select(ShopRecord)).all()) == 4


def test_single_store_database_migrates_with_existing_profile_and_records():
    engine = create_engine("sqlite://")
    with engine.begin() as db:
        db.exec_driver_sql(
            "CREATE TABLE shop_sync_connections (tenant_id VARCHAR PRIMARY KEY, profile_id VARCHAR, "
            "shop_name VARCHAR, identity VARCHAR, login_state VARCHAR, login_error VARCHAR)"
        )
        db.exec_driver_sql(
            "CREATE TABLE shop_sync_runs (id VARCHAR PRIMARY KEY, tenant_id VARCHAR)"
        )
        db.exec_driver_sql(
            "CREATE TABLE shop_sync_records (id VARCHAR PRIMARY KEY, tenant_id VARCHAR, kind VARCHAR, "
            "platform_id VARCHAR, data JSON, updated_at DATETIME)"
        )
        db.exec_driver_sql(
            "INSERT INTO shop_sync_connections VALUES ('tenant', 'old-profile', 'MINISO', 'MINISO', 'connected', NULL)"
        )
        db.exec_driver_sql("INSERT INTO shop_sync_runs VALUES ('run', 'tenant')")
        db.exec_driver_sql(
            "INSERT INTO shop_sync_records VALUES ('record', 'tenant', 'orders', '101', '{}', '2026-12-04')"
        )
        migrate_store_scoping(db)
        migrate_store_scoping(db)
        migrate_open_request(db)
        migrate_shop_session(db)
        migrate_shop_session(db)
        assert db.exec_driver_sql(
            "SELECT profile_id, shop_key, open_requested, account_name, platform_shop_id FROM shop_sync_connections"
        ).one() == ("old-profile", "miniso", 0, None, None)
        assert (
            db.exec_driver_sql("SELECT connection_id FROM shop_sync_runs").scalar() == "old-profile"
        )
        assert (
            db.exec_driver_sql("SELECT connection_id FROM shop_sync_records").scalar()
            == "old-profile"
        )
    engine.dispose()


def test_restarted_worker_keeps_committed_report(service):
    client, engine, root = service
    calls = []

    def browser(command):
        if command["operation"] == "login":
            return {"identity": "test-shop"}
        calls.append(command["kind"])
        if calls == [ReportKind.ORDERS, ReportKind.REFUNDS]:
            raise SystemExit("simulated worker shutdown")
        path = Path(command["destination"]) / "report.csv"
        path.write_bytes((ORDERS if command["kind"] == ReportKind.ORDERS else REFUNDS).encode())
        return {"identity": "test-shop", "filename": path.name}

    worker = ShopWorker(root, browser, {})
    assert (
        request(client, "POST", "connection/login", json={"shop_name": "Fixture"}).status_code
        == 202
    )
    cycle(worker, engine)
    run_id = request(client, "POST", "runs", json=DATE_WINDOW).json()["id"]
    with pytest.raises(SystemExit, match="simulated worker shutdown"):
        cycle(worker, engine)
    interrupted = request(client, "GET", "runs").json()[0]
    assert interrupted["status"] == RunState.RUNNING
    assert [report["kind"] for report in interrupted["reports"]] == ["orders"]

    new_engine = create_engine(engine.url)
    try:
        restarted = ShopWorker(root, browser, {})
        with Session(new_engine) as db:
            restarted.recover(db)
            assert db.get(ShopRun, run_id).status == RunState.QUEUED
        cycle(restarted, new_engine)
    finally:
        new_engine.dispose()
    completed = request(client, "GET", "runs").json()[0]
    assert completed["id"] == run_id
    assert completed["status"] == RunState.SUCCEEDED
    assert calls == [ReportKind.ORDERS, ReportKind.REFUNDS, ReportKind.REFUNDS]


@pytest.mark.parametrize("workbench_open", [False, True])
def test_close_only_idle_collector_after_committed_batch(service, workbench_open):
    client, engine, root = service
    events = []

    def browser(command):
        if command["operation"] == "login":
            return {"identity": "test-shop"}
        events.append(command["kind"])
        content = ORDERS if command["kind"] == ReportKind.ORDERS else REFUNDS
        target = Path(command["destination"]) / "report.csv"
        target.write_bytes(content.encode())
        return {"identity": "test-shop", "filename": target.name, "workbenchOpen": workbench_open}

    def close(profile):
        run = request(client, "GET", "runs").json()[0]
        events.append((profile, run["status"], len(run["reports"])))
        raise OSError("cleanup failed")

    browser.close_profile = close
    worker = ShopWorker(root, browser, {})
    request(client, "POST", "connection/login", json={"shop_name": "Fixture"})
    cycle(worker, engine)
    profile = root / "profiles" / request(client, "GET", "connection").json()["profile_id"]
    assert request(client, "POST", "runs", json=DATE_WINDOW).status_code == 202
    cycle(worker, engine)
    expected = [ReportKind.ORDERS, ReportKind.REFUNDS]
    if not workbench_open:
        expected.append((profile, RunState.SUCCEEDED, 2))
    assert events == expected
    assert request(client, "GET", "runs").json()[0]["status"] == RunState.SUCCEEDED


@pytest.mark.parametrize("refund_download_fails", [False, True])
def test_order_security_prompt_still_attempts_refunds(service, refund_download_fails):
    client, engine, root = service
    verified = False
    calls = []

    def browser(command):
        if command["operation"] == "login":
            return {"identity": "test-shop"}
        calls.append(command["kind"])
        if command["kind"] == ReportKind.ORDERS and not verified:
            raise VerificationRequired("千牛要求安全验证")
        if command["kind"] == ReportKind.REFUNDS and refund_download_fails and not verified:
            raise BrowserError("未收到退款报表附件")
        report = Path(command["destination"]) / "report.csv"
        report.write_bytes((ORDERS if command["kind"] == ReportKind.ORDERS else REFUNDS).encode())
        return {"identity": "test-shop", "filename": report.name}

    closed = []
    browser.close_profile = closed.append
    worker = ShopWorker(root, browser, {})
    login = {"shop_name": "Fixture"}
    assert request(client, "POST", "connection/login", json=login).status_code == 202
    cycle(worker, engine)
    run = request(client, "POST", "runs", json=DATE_WINDOW).json()
    cycle(worker, engine)
    paused = request(client, "GET", "runs").json()[0]
    assert not closed
    assert paused["status"] == RunState.WAITING_LOGIN
    assert [report["kind"] for report in paused["reports"]] == (
        [] if refund_download_fails else [ReportKind.REFUNDS]
    )
    assert "千牛要求安全验证" in paused["error"]
    assert ("未收到退款报表附件" in paused["error"]) == refund_download_fails
    connection = request(client, "GET", "connection").json()
    assert connection["login_state"] == LoginState.REQUIRED
    assert connection["login_error"] == "千牛要求安全验证"
    verified = True
    assert request(client, "POST", "connection/login", json=login).status_code == 202
    cycle(worker, engine)
    cycle(worker, engine)
    completed = request(client, "GET", "runs").json()[0]
    assert completed["id"] == run["id"]
    assert closed == [root / "profiles" / request(client, "GET", "connection").json()["profile_id"]]
    assert completed["status"] == RunState.SUCCEEDED
    expected = [ReportKind.ORDERS, ReportKind.REFUNDS, ReportKind.ORDERS]
    if refund_download_fails:
        expected.append(ReportKind.REFUNDS)
    assert calls == expected


@pytest.mark.parametrize("order_failure", ["date", "file"])
def test_order_failure_imports_refunds_and_retry_only_imports_orders(service, order_failure):
    client, engine, root = service
    calls = []
    fixed = False

    def browser(command):
        if command["operation"] == "login":
            return {"identity": "test-shop"}
        kind = command["kind"]
        calls.append(kind)
        content = ORDERS if kind == ReportKind.ORDERS else REFUNDS
        if kind == ReportKind.ORDERS and not fixed:
            if order_failure == "date":
                raise BrowserError("千牛未应用选定的报表结束时间")
            content = "错误表头,金额\n123,0\n"
        report = Path(command["destination"]) / "report.csv"
        report.write_bytes(content.encode())
        return {"identity": "test-shop", "filename": report.name}

    closed = []
    browser.close_profile = closed.append
    worker = ShopWorker(root, browser, {})
    assert request(client, "POST", "connection/login", json={"shop_name": "Fixture"}).status_code == 202
    cycle(worker, engine)
    run = request(client, "POST", "runs", json=DATE_WINDOW).json()
    cycle(worker, engine)
    partial = request(client, "GET", "runs").json()[0]
    assert not closed
    assert partial["status"] == RunState.FAILED
    assert [report["kind"] for report in partial["reports"]] == [ReportKind.REFUNDS]
    assert request(client, "GET", "connection").json()["login_state"] == LoginState.CONNECTED
    fixed = True
    assert request(client, "POST", f"runs/{run['id']}/retry").status_code == 202
    cycle(worker, engine)
    completed = request(client, "GET", "runs").json()[0]
    assert completed["id"] == run["id"]
    assert closed == [root / "profiles" / request(client, "GET", "connection").json()["profile_id"]]
    assert completed["status"] == RunState.SUCCEEDED
    assert calls == [ReportKind.ORDERS, ReportKind.REFUNDS, ReportKind.ORDERS]


@pytest.mark.parametrize("extension", ["xlsx", "xls"])
def test_spreadsheet_reports_import_and_keep_original_file(service, extension):
    if extension == "xlsx":
        make_workbook = pytest.importorskip("openpyxl").Workbook
    else:
        pytest.importorskip("xlrd")
        make_workbook = pytest.importorskip("xlwt").Workbook
    client, engine, root = service

    def browser(command):
        result = {"identity": "test-shop"}
        if command["operation"] == "login":
            return result
        workbook = make_workbook()
        filename = f"report.{extension}"
        rows = (ORDERS if command["kind"] == ReportKind.ORDERS else REFUNDS).splitlines()
        if extension == "xlsx":
            sheet = workbook.active
            for row in rows:
                sheet.append(row.split(","))
        else:
            sheet = workbook.add_sheet("Export")
            for row_index, row in enumerate(rows):
                for column_index, value in enumerate(row.split(",")):
                    sheet.write(row_index, column_index, value)
        workbook.save(str(Path(command["destination"]) / filename))
        return {**result, "filename": filename}

    worker = ShopWorker(root, browser, {})
    assert (
        request(client, "POST", "connection/login", json={"shop_name": "Fixture"}).status_code
        == 202
    )
    cycle(worker, engine)
    run = request(client, "POST", "runs", json=DATE_WINDOW).json()
    cycle(worker, engine)
    completed = request(client, "GET", "runs").json()[0]
    assert completed["status"] == RunState.SUCCEEDED, completed
    assert {(report["extension"], report["row_count"]) for report in completed["reports"]} == {
        (f".{extension}", 1),
    }
    signature = b"PK" if extension == "xlsx" else bytes.fromhex("d0cf11e0a1b11ae1")
    for kind in TRANSACTION_REPORTS:
        downloaded = request(client, "GET", f"runs/{run['id']}/reports/{kind}")
        assert downloaded.status_code == 200
        assert downloaded.content.startswith(signature)
    with Session(engine) as db:
        records = db.exec(select(ShopRecord)).all()
        assert len(records) == 2
        refund = next(record for record in records if record.kind == ReportKind.REFUNDS)
        assert refund.data["order_id"] == "1234567890123456789"
        assert refund.data["amount"] == "2.50"


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
@pytest.mark.parametrize(("kind", "dimension"), [
    (ReportKind.JD_SHANGZHI_PRODUCTS, "SKU"),
    (ReportKind.JD_SHANGZHI_PRODUCTS_SPU, "SPU"),
    (ReportKind.JD_ORDERS, "订单号"),
])
def test_jd_native_binding_allows_official_security_popup_and_reuses_session(service, native_browser, kind, dimension):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    client, engine, root = service
    project = Path(__file__).parents[2] / "shop-sync-electron"
    browser = native_browser(project / "test-fixture-jd.cjs", project / "jd.example.json")
    worker = ShopWorker(root, browser, {}, platform=ShopPlatform.JD)
    params = {"platform": ShopPlatform.JD}

    assert request(client, "POST", "bindings", params=params).status_code == 202
    cycle(worker, engine)
    binding = request(client, "GET", "bindings/current", params=params).json()
    assert binding["state"] == BindingState.SUCCEEDED, binding["error"]
    shop, = request(client, "GET", "connections", params=params).json()
    assert shop["account_name"] == "测试账号"
    assert shop["shop_name"] == "京东自营业务测试店"
    profile = root / "profiles" / shop["profile_id"]
    browser.close_profile(profile)
    assert request(client, "POST", "connection/open", params=params, json={"connection_id": shop["profile_id"]}).status_code == 202
    cycle(worker, engine)
    assert request(client, "GET", "connections", params=params).json()[0]["login_state"] == LoginState.CONNECTED
    assert (profile / "fixture-security.visits").read_text() == "1"
    with pytest.raises(LoginRequired, match="当前京麦店铺与绑定店铺不一致"):
        browser({"profile": str(profile), "operation": "open", "identity": "2:999"})

    yesterday = (datetime.now(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=1)).isoformat()
    queued = request(client, "POST", "runs", params=params, json={
        "connection_id": shop["profile_id"], "report_kind": kind, "start_date": yesterday, "end_date": yesterday,
    })
    assert queued.status_code == 202
    cycle(worker, engine)
    run, = request(client, "GET", "runs", params=params).json()
    assert run["status"] == RunState.SUCCEEDED, run["error"]
    assert run["reports"] == [{"kind": kind, "row_count": 0, "extension": ".csv"}]
    archived = request(client, "GET", f"runs/{run['id']}/reports/{kind}", params=params)
    assert archived.status_code == 200
    amount = "实付金额" if kind == ReportKind.JD_ORDERS else "成交金额"
    assert archived.content.decode() == f"{dimension},{amount}\n101,23\n"


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
def test_native_pinduoduo_binding_reuses_the_verified_shop_session_and_archives_reports(service, native_browser):
    client, engine, root = service
    project = Path(__file__).parents[2] / "shop-sync-electron"
    browser = native_browser(project / "test-fixture-pinduoduo.cjs", project / "pinduoduo.example.json")
    platform = ShopPlatform.PINDUODUO
    worker = ShopWorker(root, browser, {}, platform=platform)
    params = {"platform": platform}

    assert request(client, "POST", "bindings", params=params).status_code == 202
    cycle(worker, engine)
    binding = request(client, "GET", "bindings/current", params=params).json()
    assert binding["state"] == BindingState.SUCCEEDED, binding["error"]
    shop, = request(client, "GET", "connections", params=params).json()
    assert shop["shop_name"] == "拼多多测试店"
    profile = root / "profiles" / shop["profile_id"]

    assert request(client, "POST", "connection/open", params=params, json={"connection_id": shop["profile_id"]}).status_code == 202
    cycle(worker, engine)
    assert request(client, "GET", "connections", params=params).json()[0]["login_state"] == LoginState.CONNECTED
    with pytest.raises(LoginRequired, match="当前拼多多店铺与绑定店铺不一致"):
        browser({"profile": str(profile), "operation": "open", "identity": "999"})

    kinds = request(client, "GET", f"platforms/{platform}").json()["report_kinds"]
    assert set(kinds) == {"orders", "refunds", "pinduoduo_products", "pinduoduo_promotion", "pinduoduo_funds"}
    for kind in kinds:
        submitted = request(client, "POST", "runs", params=params,
                            json={**DATE_WINDOW, "report_kind": kind, "connection_id": shop["profile_id"]})
        assert submitted.status_code == 202, submitted.text
        run_id = submitted.json()["id"]
        cycle(worker, engine)
        run = next(row for row in request(client, "GET", "runs", params=params).json() if row["id"] == run_id)
        assert run["status"] == RunState.SUCCEEDED, run["error"]
        report = request(client, "GET", f"runs/{run_id}/reports/{kind}", params=params)
        assert report.status_code == 200
        assert report.text == f"报表类型,开始日期,结束日期,金额\n{kind},{DATE_WINDOW['start_date']},{DATE_WINDOW['end_date']},15.25\n"


def test_pinduoduo_restart_requeues_interrupted_report_without_manual_download(service):
    _client, engine, root = service
    with Session(engine) as db:
        shop = ShopConnection(tenant_id="tenant", platform=ShopPlatform.PINDUODUO,
                              shop_name="Recovery", shop_key="recovery", identity="pdd-recovery",
                              login_state=LoginState.CONNECTED)
        db.add(shop)
        db.commit()
        run = ShopRun(tenant_id="tenant", platform=ShopPlatform.PINDUODUO, connection_id=shop.profile_id, created_by="operator",
                      start_date=date(2026, 12, 4), end_date=date(2026, 12, 4),
                      report_kind=ReportKind.ORDERS, status=RunState.WAITING_PLATFORM_DOWNLOAD)
        db.add(run)
        db.commit()
        ShopWorker(root, lambda _command: {}, {}, platform=ShopPlatform.PINDUODUO).recover(db)
        db.refresh(run)
        assert run.status == RunState.QUEUED


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
def test_douyin_native_binding_reuses_session_and_archives_original_reports(service, native_browser):
    client, engine, root = service
    project = Path(__file__).parents[2] / "shop-sync-electron"
    worker = ShopWorker(
        root, native_browser(project / "test-fixture-douyin.cjs", project / "douyin.example.json"),
        {}, platform=ShopPlatform.DOUYIN,
    )
    params = {"platform": "douyin"}
    binding = request(client, "POST", "bindings", params=params)
    assert binding.status_code == 202
    cycle(worker, engine)
    current = request(client, "GET", "bindings/current", params=params).json()
    assert current["state"] == BindingState.SUCCEEDED, current["error"]
    shop, = request(client, "GET", "connections", params=params).json()
    assert shop["account_name"] == "账号 ID 5678"
    connection_id = shop["profile_id"]
    assert request(client, "GET", "connections").json() == []
    assert request(client, "POST", "runs", params=params, json=DATE_WINDOW).status_code == 422
    assert request(client, "POST", "runs", params=params, json={**DATE_WINDOW, "report_kind": ReportKind.CONTENT}).status_code == 422

    order_zip = root / "profiles" / "orders.zip"
    with ZipFile(order_zip, "w") as archive:
        archive.writestr("orders.csv", "order,status\n101,paid\n")
    # The proprietary payload is opaque to ZHERON. Set the encryption flag
    # so attempts to read the entry will require a password.
    archive_bytes = bytearray(order_zip.read_bytes())
    archive_bytes[archive_bytes.index(b"PK\x03\x04") + 6] |= 1
    archive_bytes[archive_bytes.index(b"PK\x01\x02") + 8] |= 1
    order_zip.write_bytes(archive_bytes)

    for kind, suffix in [
        (ReportKind.ORDERS, ".zip"),
        (ReportKind.REFUNDS, ".csv"),
        (ReportKind.DOUYIN_PRODUCT_LIST, ".csv"),
        (ReportKind.DOUYIN_ALLIANCE_ORDERS, ".csv"),
        (ReportKind.DOUYIN_LEADER_DATA, ".csv"),
    ]:
        queued = request(client, "POST", "runs", params=params,
                         json={**DATE_WINDOW, "connection_id": connection_id, "report_kind": kind})
        assert queued.status_code == 202
        run_id = queued.json()["id"]
        cycle(worker, engine)
        run = next(row for row in request(client, "GET", "runs", params=params).json() if row["id"] == run_id)
        assert run["status"] == RunState.SUCCEEDED, run["error"]
        assert run["reports"] == [{"kind": kind, "row_count": 0, "extension": suffix}]
        archived = request(client, "GET", f"runs/{run_id}/reports/{kind}", params=params)
        assert archived.status_code == 200
        if kind == ReportKind.ORDERS:
            assert archived.content == archive_bytes
        if kind == ReportKind.DOUYIN_ALLIANCE_ORDERS:
            assert archived.content.decode() == "联盟订单,费用\n20,5\n"
        if kind == ReportKind.DOUYIN_LEADER_DATA:
            assert archived.content.decode() == "团长订单,费用\n30,5\n"
    with Session(engine) as db:
        assert not db.exec(select(ShopRecord)).all()


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
def test_macos_douyin_reports_from_saved_session(service, native_browser):
    client, engine, root = service
    definitions = request(client, "GET", "platforms").json()
    assert {item["id"]: item["report_kinds"] for item in definitions if item["binding_enabled"]} == {
        "tmall": ["orders", "refunds", "product_ranking", "marketing_content", "marketing_sitewide_cost_ratio",
                  "quick_accountant_orders"],
        "douyin": ["orders", "refunds", "douyin_product_list", "douyin_alliance_orders", "douyin_leader_data"],
        "jd": ["jd_shangzhi_products", "jd_shangzhi_products_spu", "jd_orders"],
        "pinduoduo": ["orders", "refunds", "pinduoduo_products", "pinduoduo_promotion", "pinduoduo_funds"],
    }

    project = Path(__file__).parents[2] / "shop-sync-electron"
    browser = native_browser(project / "test-fixture-douyin.cjs", project / "douyin.example.json")
    worker = ShopWorker(root, browser, {}, platform=ShopPlatform.DOUYIN)
    params = {"platform": "douyin"}
    assert request(client, "POST", "bindings", params=params).status_code == 202
    cycle(worker, engine)
    binding = request(client, "GET", "bindings/current", params=params).json()
    assert binding["state"] == BindingState.SUCCEEDED, binding["error"]
    profile = root / "profiles" / binding["connection_id"]
    confirmations = profile / "fixture-confirmations"
    assert confirmations.read_text().splitlines() == ["confirmed"]

    browser.close_profile(profile)
    archive = profile.parent / "orders.zip"
    with ZipFile(archive, "w") as content:
        content.writestr("orders.csv", "order,status\n101,paid\n")
    report_request = {**DATE_WINDOW, "connection_id": binding["connection_id"]}

    for kind, suffix, expected in (
        (ReportKind.ORDERS, ".zip", archive.read_bytes()),
        (ReportKind.REFUNDS, ".csv", "售后单号,订单号,退款金额\n10,20,5\n".encode()),
        (ReportKind.DOUYIN_PRODUCT_LIST, ".csv", "商品,成交\n10,5\n".encode()),
        (ReportKind.DOUYIN_ALLIANCE_ORDERS, ".csv", "联盟订单,费用\n20,5\n".encode()),
        (ReportKind.DOUYIN_LEADER_DATA, ".csv", "团长订单,费用\n30,5\n".encode()),
    ):
        submitted = request(client, "POST", "runs", params=params,
                            json={**report_request, "report_kind": kind})
        assert submitted.status_code == 202
        run_id = submitted.json()["id"]
        cycle(worker, engine)
        run = next(row for row in request(client, "GET", "runs", params=params).json() if row["id"] == run_id)
        assert run["status"] == RunState.SUCCEEDED, run["error"]
        assert run["reports"] == [{"kind": kind, "row_count": 0, "extension": suffix}]
        downloaded = request(client, "GET", f"runs/{run_id}/reports/{kind}", params=params)
        assert downloaded.status_code == 200 and downloaded.content == expected
        assert str(profile) not in browser.processes
    assert confirmations.read_text().splitlines() == ["confirmed"]


def test_macos_quick_accountant_uses_native_client_and_archives_workbook(service, monkeypatch):
    from types import SimpleNamespace
    from cryptography.fernet import Fernet
    from app.shop_sync import protected_settings, worker as worker_module

    client, engine, root = service
    mac = SimpleNamespace(platform="darwin")
    monkeypatch.setattr(worker_module, "sys", mac)
    monkeypatch.setattr(protected_settings, "sys", mac)
    cipher = Fernet(Fernet.generate_key())
    monkeypatch.setattr(protected_settings, "_mac_cipher", lambda shop, *, create: cipher)
    native_calls = []
    wrong_shop = False
    def browser(command):
        assert command["operation"] == "login", "Mac exports must never use the embedded browser"
        return {"identity": "bound-shop"}
    def native(command, waiting, password):
        native_calls.append(command)
        status = request(client, "GET", f"runs/{command['runId']}/desktop").json()
        assert status["state"] == "running" and "Fixture123" not in str(status)
        assert command["shopName"] == "Fixture Shop" and password == "Fixture123"
        assert not any("password" in key.lower() for key in command)
        if wrong_shop:
            raise QuickAccountantError("快计师当前店铺与已绑定店铺不一致")
        path = Path(command["destination"]) / "report.xlsx"
        with ZipFile(path, "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook />")
        return {"identity": command["identity"], "filename": "report.xlsx"}
    worker = ShopWorker(root, browser, {}, quick_accountant=native)
    request(client, "POST", "connection/login", json={"shop_name": "Fixture Shop"})
    cycle(worker, engine)
    shop = request(client, "GET", "connection").json()
    # Native-client credentials are independent from the embedded browser cookie.
    with Session(engine) as db:
        saved = db.get(ShopConnection, shop["profile_id"])
        saved.login_state = LoginState.REQUIRED
        db.add(saved)
        db.commit()
    settings = request(client, "PUT", f"connections/{shop['profile_id']}/tmall-settings",
                       json={"quick_accountant_export_password": "Fixture123"})
    assert settings.json() == {"quick_accountant_export_password_configured": True}
    kind = ReportKind.QUICK_ACCOUNTANT_ORDERS.value
    payload = {**DATE_WINDOW, "connection_id": shop["profile_id"], "report_kind": kind}
    queued = request(client, "POST", "runs", json=payload)
    assert queued.status_code == 202
    cycle(worker, engine)
    run_id = queued.json()["id"]
    run, = request(client, "GET", "runs").json()
    assert run["status"] == RunState.SUCCEEDED, run["error"]
    assert run["reports"] == [{"kind": kind, "row_count": 0, "extension": ".xlsx"}]
    downloaded = request(client, "GET", f"runs/{run_id}/reports/{kind}")
    assert downloaded.status_code == 200
    assert downloaded.content == next((root / "reports" / run_id).glob("*.xlsx")).read_bytes()
    wrong_shop = True
    different = request(client, "POST", "runs", json=payload)
    cycle(worker, engine)
    rejected = next(row for row in request(client, "GET", "runs").json() if row["id"] == different.json()["id"])
    assert rejected["status"] == RunState.FAILED
    assert rejected["reports"] == [] and "与已绑定店铺不一致" in rejected["error"]
    assert len(native_calls) == 2

    from app import computer_use
    wrong_shop = False
    def interrupt(command, waiting, password):
        if after_archive:
            command["archive_download"](native(command, waiting, password))
        computer_use.current().control("stop")
        computer_use.guard()

    worker.quick_accountant = interrupt
    for after_archive in (False, True):
        queued_id = request(client, "POST", "runs", json=payload).json()["id"]
        cycle(worker, engine)
        stopped = next(r for r in request(client, "GET", "runs").json() if r["id"] == queued_id)
        assert bool(stopped["reports"]) == after_archive
        assert stopped["status"] == (RunState.SUCCEEDED if after_archive else RunState.FAILED)
        if not after_archive:
            assert "已停止" in stopped["error"]


def test_macos_packaged_worker_starts_the_embedded_collectors(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.shop_sync import worker

    contents = tmp_path / "ZHERON.app" / "Contents"
    executable = contents / "MacOS" / "staffdeck"
    collector = contents / "Helpers" / "Electron.app" / "Contents"
    electron = collector / "MacOS" / "Electron"
    project = collector / "Resources" / "app"
    electron.parent.mkdir(parents=True)
    electron.touch()
    project.mkdir(parents=True)
    (project / "entry.cjs").touch()
    config = project / "tmall.example.json"
    config.write_text("{}", encoding="utf-8")

    mac = SimpleNamespace(platform="darwin", executable=str(executable))
    monkeypatch.setattr(worker, "sys", mac)
    calls = []
    monkeypatch.setattr(worker, "_run_worker", lambda *args, **kwargs: calls.append((args, kwargs)))

    worker._run_packaged_worker()

    ((binary, directory, settings_file, settings, _stop), options), = calls
    assert (binary, directory, settings_file, settings) == (str(electron), project, config, {})
    assert options == {"additional_platforms": (ShopPlatform.DOUYIN, ShopPlatform.JD, ShopPlatform.PINDUODUO), "embedded": True}


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
def test_two_native_store_sessions_remain_available_when_switching(tmp_path, native_browser):
    project = Path(__file__).parents[2] / "shop-sync-electron"
    config = tmp_path / "settings.json"
    base = "https://staffdeck-test.taobao.com"
    config.write_text(
        json.dumps(
            {
                "homeUrl": f"{base}/home",
                "shopMarker": "#shop",
                "identityAttribute": "data-id",
                "reports": {
                    "orders": {
                        "url": f"{base}/orders",
                        "startInput": "#start",
                        "endInput": "#end",
                        "exportButton": "#export",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    browser = native_browser(project / "test-fixture.cjs", config)
    contexts = []
    for identity, name in (("store-a", "Shop A"), ("store-b", "Shop B")):
        profile = tmp_path / identity
        profile.mkdir()
        (profile / "fixture-shop.json").write_text(
            json.dumps({"id": identity, "name": name}),
            encoding="utf-8",
        )
        context = {"profile": str(profile), "shopName": name, "identity": identity}
        assert browser({**context, "operation": "login"})["identity"] == identity
        contexts.append(context)
    for context in reversed(contexts):
        assert browser({**context, "operation": "open"})["identity"] == context["identity"]
    with pytest.raises(LoginRequired, match="身份与绑定信息不一致"):
        browser({**contexts[0], "operation": "open", "identity": "store-b"})
    for index, context in enumerate([*contexts, *contexts]):
        archive = tmp_path / f"download-{index}"
        archive.mkdir()
        result = browser(
            {
                **context,
                "operation": "export",
                "kind": "orders",
                "startDate": DATE_WINDOW["start_date"],
                "endDate": DATE_WINDOW["end_date"],
                "destination": str(archive),
            }
        )
        assert result["identity"] == context["identity"]
        assert (archive / result["filename"]).is_file()
    for context in contexts:
        assert (Path(context["profile"]) / "fixture-login-count").read_text() == "1"
        assert (Path(context["profile"]) / "fixture-workspace-opened").is_file()
    choices = json.loads(config.read_text(encoding="utf-8"))
    command = {
        "operation": "export",
        "kind": "orders",
        "startDate": DATE_WINDOW["start_date"],
        "endDate": DATE_WINDOW["end_date"],
        "destination": str(tmp_path / "download-0"),
    }
    choices["reports"]["orders"]["url"] = f"{base}/orders?hiddenVerify=1"
    config.write_text(json.dumps(choices), encoding="utf-8")
    assert browser({**contexts[0], **command})["identity"] == "store-a"
    choices["reports"]["orders"]["url"] = f"{base}/orders?verify=1"
    config.write_text(json.dumps(choices), encoding="utf-8")
    with pytest.raises(VerificationRequired, match="千牛要求安全验证"):
        browser({**contexts[0], **command})
    choices["reports"]["orders"]["url"] = f"{base}/orders"
    config.write_text(json.dumps(choices), encoding="utf-8")
    assert browser({**contexts[1], **command})["identity"] == "store-b"
    choices["reports"]["orders"]["url"] = f"{base}/orders?verify=1"
    config.write_text(json.dumps(choices), encoding="utf-8")
    browser.__exit__()
    browser = native_browser(project / "test-fixture.cjs", config)
    context = contexts[0]
    (Path(context["profile"]) / "fixture-verify-operator").touch()
    assert browser({**context, "operation": "login"})["identity"] == "store-a"
    assert (Path(context["profile"]) / "fixture-verified").is_file()
    assert not (Path(context["profile"]) / "pending-report-verification").exists()
    assert browser({**context, **command})["identity"] == "store-a"


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
def test_native_electron_package_entry_point(tmp_path, native_browser):
    project = Path(__file__).parents[2] / "shop-sync-electron"
    config = tmp_path / "settings.json"
    config.write_text('{"shopMarker":"#shop"}', encoding="utf-8")
    browser = native_browser(project, config)
    with pytest.raises(BrowserError, match="未知采集操作"):
        browser({"profile": str(tmp_path), "operation": "bad-command"})


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
def test_native_qr_binding_reads_authenticated_shop_and_account(service, native_browser):
    client, engine, root = service
    project = Path(__file__).parents[2] / "shop-sync-electron"
    config = root.parent / "settings.json"
    config.write_text(json.dumps({
        "homeUrl": "https://staffdeck-test.taobao.com/home",
        "shopMarker": "#shop",
        "identityAttribute": "data-id",
        "accountMarker": "#account",
        "workbenchSession": True,
    }), encoding="utf-8")
    worker = ShopWorker(root, native_browser(project / "test-fixture.cjs", config), {})
    request(client, "POST", "bindings")
    cycle(worker, engine)
    binding = request(client, "GET", "bindings/current").json()
    assert binding["state"] == BindingState.SUCCEEDED, binding["error"]
    shop, = request(client, "GET", "connections").json()
    assert shop["shop_name"] == "Fixture Shop"
    assert shop["account_name"] == "Fixture Shop:Fixture Operator"
    with Session(engine) as db:
        assert db.get(ShopConnection, shop["profile_id"]).platform_shop_id == "42"
    assert request(client, "POST", "connection/open", json={"connection_id": shop["profile_id"]}).status_code == 202
    cycle(worker, engine)
    assert (root / "profiles" / shop["profile_id"] / "fixture-login-count").read_text() == "1"


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
@pytest.mark.parametrize("expiry_stage", ["page", "download", "popup"])
def test_native_electron_download_and_resume(service, expiry_stage, native_browser):
    client, engine, root = service
    project = Path(__file__).parents[2] / "shop-sync-electron"
    config = root.parent / "settings.json"
    base = "https://staffdeck-test.taobao.com"
    config.write_text(
        json.dumps(
            {
                "homeUrl": f"{base}/home",
                "shopMarker": "#shop",
                "identityAttribute": "data-id",
                "reports": {
                    "orders": {
                        "url": f"{base}/orders?calendar=1",
                        "dateLabel": "创建时间",
                        "startInput": 'input[placeholder="起始日期"]',
                        "endInput": 'input[placeholder="结束日期"]',
                        "datePicker": {
                            "calendar": "#picker",
                            "apply": "#apply",
                            "timeInputs": '#picker input[placeholder="HH:mm:ss"]',
                            **({"endTimeMenu": "#end-menu"} if expiry_stage == "page" else {}),
                        },
                        "timeSuffix": True,
                        "exportButton": "#export",
                        "exportType": {"group": "body", "label": "宝贝销售明细报表"},
                        "exportFields": {
                            "group": ".next-dialog:has(input[type='checkbox'])",
                            "labels": ["子订单编号"],
                        },
                        "confirmExport": "#generateOrder",
                        "confirmText": "生成报表",
                        "acknowledgeExport": {"button": "#acceptOrder", "text": "确认", "optional": True},
                        "generated": {
                            "url": f"{base}/order-files",
                            "rows": "#orderHistory article",
                            "timestamp": "time",
                            "downloadButton": "a",
                            "emptyText": "目前没有已生成的报表",
                            "reloadWhileWaiting": True,
                        },
                    },
                    "refunds": {
                        "url": f"{base}/refunds?expiry={expiry_stage}",
                        "downloadHosts": ["staffdeck-test.oss-cn-zhangjiakou.aliyuncs.com"],
                        "shopMarker": "#report-shop",
                        "identityAttribute": "data-id",
                        "startInput": "#start",
                        "endInput": "#end",
                        "exportButton": "#export",
                        "datePicker": {"calendar": "#picker", "apply": "#apply"},
                        "timeSuffix": True,
                        "exportFields": {"group": "#fieldChoices", "labels": ["退款编号"]},
                        "confirmExport": "#submit",
                        "confirmText": "生成报表",
                        "acknowledgeExport": {"button": "#ack", "text": "确认"},
                        "generated": {
                            "url": f"{base}/files" + ("?popup=cdn" if expiry_stage == "popup" else ""),
                            "autoOpen": True,
                            "shopMarker": "#report-shop",
                            "identityAttribute": "data-id",
                            "rows": "tr:has(.created)",
                            "timestamp": ".created",
                            "dateRange": ".range",
                            "downloadButton": "a",
                            "emptyText": "目前没有已生成的报表",
                        },
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    browser = native_browser(project / "test-fixture.cjs", config)
    worker = ShopWorker(root, browser, {})
    assert (
        request(client, "POST", "connection/login", json={"shop_name": "Fixture Shop"}).status_code
        == 202
    )
    cycle(worker, engine)
    result = request(client, "GET", "connection").json()
    assert result["login_state"] == LoginState.CONNECTED, result
    run = request(client, "POST", "runs", json=DATE_WINDOW).json()
    cycle(worker, engine)
    paused = request(client, "GET", "runs").json()[0]
    assert paused["status"] == RunState.WAITING_LOGIN, paused
    assert [report["kind"] for report in paused["reports"]] == ["orders"], paused
    checkpoint = root / "reports" / run["id"] / ".refunds-pending.json"
    assert checkpoint.exists() == (expiry_stage != "page")
    if expiry_stage == "popup":
        browser.__exit__()
        worker = ShopWorker(root, native_browser(project / "test-fixture.cjs", config), {})
    assert (
        request(client, "POST", "connection/login", json={"shop_name": "Fixture Shop"}).status_code
        == 202
    )
    cycle(worker, engine)
    cycle(worker, engine)
    completed = request(client, "GET", "runs").json()[0]
    assert completed["id"] == run["id"]
    assert completed["status"] == RunState.SUCCEEDED, completed
    assert not checkpoint.exists()
    profile = root / "profiles" / completed["connection_id"]
    assert (profile / "fixture-generation").read_text() == "1"
    for kind in TRANSACTION_REPORTS:
        response = request(client, "GET", f"runs/{run['id']}/reports/{kind}")
        assert response.status_code == 200
    with Session(engine) as db:
        records = db.exec(select(ShopRecord)).all()
        assert len(records) == 2
        order = next(record for record in records if record.kind == ReportKind.ORDERS)
        assert order.data["created_at"] == order.data["paid_at"] == DATE_WINDOW["start_date"]


@pytest.fixture(scope="session")
def embedded_collector(tmp_path_factory):
    import shutil
    import subprocess

    executable = Path(os.environ["STAFFDECK_TEST_ELECTRON"])
    clones = {}

    def for_project(project):
        if project not in clones:
            source = executable.parents[2]
            clone = tmp_path_factory.mktemp("采集 独立测试") / source.name
            shutil.copytree(source, clone, symlinks=True)
            if project.is_file():
                shutil.copy2(project, clone / "Contents" / "Resources" / "app" / "entry.cjs")
                subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(clone)], check=True)
            clones[project] = clone / executable.relative_to(source)
        return clones[project]

    return for_project


@pytest.fixture
def native_browser(request):
    from contextlib import ExitStack

    with ExitStack() as stack:
        if os.environ.get("STAFFDECK_TEST_EMBEDDED_ELECTRON") == "1":
            for_project = request.getfixturevalue("embedded_collector")
            yield lambda project, config: stack.enter_context(
                ElectronBrowser(str(for_project(project)), project, config, embedded=True)
            )
        else:
            yield lambda project, config: stack.enter_context(
                ElectronBrowser(os.environ["STAFFDECK_TEST_ELECTRON"], project, config)
            )


@pytest.mark.skipif(not os.environ.get("STAFFDECK_TEST_ELECTRON"), reason="Requires Electron")
def test_native_marketing_downloads_archive_original_files(service, native_browser):
    client, engine, root = service
    project = Path(__file__).parents[2] / "shop-sync-electron"
    config = root.parent / "settings.json"
    config.write_text(json.dumps({
        "homeUrl": "https://staffdeck-test.taobao.com/home",
        "shopMarker": "#shop",
        "identityAttribute": "data-id",
    }), encoding="utf-8")
    browser = native_browser(project / "test-fixture.cjs", config)
    worker = ShopWorker(root, browser, {})
    assert request(client, "POST", "connection/login", json={"shop_name": "Fixture Shop"}).status_code == 202
    cycle(worker, engine)
    for kind in (ReportKind.PRODUCTS, ReportKind.CONTENT, ReportKind.SITEWIDE_COST_RATIO):
        run = request(client, "POST", "runs", json={**DATE_WINDOW, "report_kind": kind}).json()
        cycle(worker, engine)
        result = next(row for row in request(client, "GET", "runs").json() if row["id"] == run["id"])
        assert result["report_kind"] == kind
        assert result["status"] == RunState.SUCCEEDED, result["error"]
        assert [report["kind"] for report in result["reports"]] == [kind]
        assert request(client, "GET", f"runs/{run['id']}/reports/{kind}").content.decode() == "日期,花费\n2026-12-04,42.50\n"
        browser.reap_idle()
        assert len(browser.idle_deadlines) == 1
    profile, = browser.idle_deadlines
    process, _ = browser.processes[profile]
    browser.idle_deadlines[profile] = 0
    browser.reap_idle()
    assert process.poll() == 0
    assert not browser.processes and not browser.idle_deadlines


@pytest.mark.parametrize("platform", list(ShopPlatform))
def test_login_settings_and_unbind_preserve_history_and_remove_grants(service, platform):
    from app.shop_sync.models import ShopLoginSettings, ShopMcpConnector
    client, engine, _ = service
    with Session(engine) as db:
        shop = ShopConnection(profile_id="settings-store", tenant_id="tenant", shop_name="设置测试", shop_key="settings", platform=platform, login_state=LoginState.CONNECTED)
        db.add(shop)
        db.add(ShopMcpConnector(tenant_id="tenant", label="client", created_by="operator", allowed_shops=[shop.profile_id], collect_shop_ids=[shop.profile_id], token_sha256="fixture"))
        db.commit()
    path = "connections/settings-store"
    assert request(client, "GET", "connections/missing/login-settings").status_code == 404
    saved = request(client, "PUT", path + "/login-settings", json={"username":"fixture-account","password":"Fixture!123"})
    assert saved.status_code == 200
    assert saved.json() == {"username":"fixture-account","password_configured":True}
    assert "Fixture!123" not in request(client, "GET", path + "/login-settings").text
    assert request(client, "PUT", path + "/login-settings", json={"username":"different"}).status_code == 422
    with Session(engine) as db:
        from app.shop_sync.protected_settings import unprotect_login_password
        shop = db.get(ShopConnection, "settings-store")
        encrypted = db.get(ShopLoginSettings, shop.profile_id).password_encrypted
        assert "Fixture!123" not in encrypted
        assert unprotect_login_password(encrypted, shop) == "Fixture!123"
        with pytest.raises(ShopSecretError):
            unprotect_login_password(encrypted, ShopConnection(profile_id="other", tenant_id="tenant",shop_name="other",shop_key="other"))
    assert request(client, "POST", path + "/unbind").status_code == 204
    with Session(engine) as db:
        assert db.get(ShopConnection, "settings-store").login_state == LoginState.UNBOUND
        settings = db.get(ShopLoginSettings, "settings-store")
        assert not settings.password_encrypted and settings.reset_session
        assert not db.exec(select(ShopMcpConnector)).first().allowed_shops


@pytest.mark.parametrize("platform", list(ShopPlatform))
def test_delete_run_history(service, platform):
    client, engine, _ = service
    scope = {"platform": platform}
    with Session(engine) as db:
        for key, state in [("failed", RunState.FAILED), ("done", RunState.SUCCEEDED),
                           ("active", RunState.RUNNING), ("foreign", RunState.FAILED)]:
            db.add(ShopRun(id=key, tenant_id="other" if key == "foreign" else "tenant",
                           platform=platform, connection_id="store", created_by="operator",
                           start_date=date.today(), end_date=date.today(), status=state))
        db.add(shop_sync.ShopReport(run_id="done", kind=ReportKind.ORDERS, extension=".csv", sha256="abc", row_count=1))
        db.commit()
    assert request(client, "DELETE", "runs/foreign", params=scope).status_code == 404
    assert request(client, "DELETE", "runs/active", params=scope).status_code == 409
    wrong = next(p for p in ShopPlatform if p != platform)
    assert request(client, "DELETE", "runs/done", params={"platform": wrong}).status_code == 404
    for key in ("done", "failed"):
        assert request(client, "DELETE", f"runs/{key}", params=scope).status_code == 204
        assert request(client, "DELETE", f"runs/{key}", params=scope).status_code == 404
    assert request(client, "POST", "runs/failed/retry", params=scope).status_code == 404
    history = request(client, "GET", "runs/history", params={**scope, "connection_id": "store"}).json()
    assert history["total"] == 1 and history["latest_run"]["id"] == "active"
    assert [row["id"] for row in request(client, "GET", "runs", params=scope).json()] == ["active"]
    with Session(engine) as db:
        assert db.get(shop_sync.ShopReport, ("done", ReportKind.ORDERS)) is not None


def test_desktop_control_scoped_to_current_tenant(service):
    from app.computer_use import DesktopSession

    client, engine, _ = service
    with Session(engine) as db:
        for tenant in ("tenant", "foreign"):
            db.add(ShopRun(id=tenant, tenant_id=tenant, connection_id="store", created_by="operator",
                           start_date=date.today(), end_date=date.today(), status=RunState.RUNNING,
                           report_kind=ReportKind.QUICK_ACCOUNTANT_ORDERS))
        db.commit()
    path = "runs/tenant/desktop"
    with DesktopSession("tenant", "tenant", {"app"}) as session:
        session.record("测试")
        assert request(client, "GET", path).json()["events"] == ["测试"]
        assert request(client, "POST", "runs/foreign/desktop/stop").status_code == 404
        assert request(client, "POST", path + "/pause").json()["state"] == "pausing"
        assert request(client, "POST", path + "/resume").status_code == 409
        assert request(client, "POST", path + "/stop").json()["state"] == "stop"
    assert request(client, "POST", path + "/resume").status_code == 409
