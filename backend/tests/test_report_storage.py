from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine

from app.api import desktop_storage, shop_sync
from app.db import get_session
from app.db.models import User
from app.security.auth import get_current_user
from app.shop_sync.models import ReportKind, RunState, ShopReport, ShopRun
from app.shop_sync.reports import artifact_path
from app.shop_sync.storage import (
    StorageError,
    archive_file,
    configure_storage,
    copy_archive,
    save_download,
    storage_directory,
)


def test_old_reports_survive_switching_between_directories(tmp_path):
    root = tmp_path / "local" / "shop-sync"
    old = archive_file(root, "run-old", "orders.csv", existing=False)
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old report")
    first, second = tmp_path / "disk-a", tmp_path / "disk-b"
    configure_storage(root, str(first))
    assert archive_file(root, "run-old", "orders.csv") == old
    source = tmp_path / "staged.csv"
    source.write_bytes(b"new report")
    new = archive_file(root, "run-new", "orders.csv", existing=False)
    copy_archive(source, new)
    assert new.is_relative_to(first)
    configure_storage(root, str(second))
    assert archive_file(root, "run-new", "orders.csv") == new
    assert archive_file(root, "run-old", "orders.csv") == old
    configure_storage(root, None)
    assert storage_directory(root) == root / "reports"
    assert archive_file(root, "run-new", "orders.csv") == new


def test_download_does_not_overwrite_previous_download(tmp_path):
    root = tmp_path / "local"
    configure_storage(root, str(tmp_path / "selected"))
    source = tmp_path / "report.csv"
    source.write_bytes(b"original")
    first = save_download(root, source, "订单.csv")
    second = save_download(root, source, "订单.csv")
    assert first.parent == tmp_path / "selected" / "downloads"
    assert second.name == "订单 (1).csv"
    assert first.read_bytes() == second.read_bytes() == b"original"


def test_invalid_destination_does_not_change_existing_setting(tmp_path):
    root = tmp_path / "local"
    selected = configure_storage(root, str(tmp_path / "valid"))
    file = tmp_path / "not-a-folder"
    file.touch()
    for target in ("relative/path", str(Path(tmp_path.anchor)), str(file)):
        with pytest.raises(StorageError):
            configure_storage(root, target)
        assert storage_directory(root) == selected


def test_copy_failure_never_publishes_partial_file(tmp_path, monkeypatch):
    from app.shop_sync import storage

    source, target = tmp_path / "source.csv", tmp_path / "archive" / "report.csv"
    source.write_bytes(b"original")

    def failed_copy(original, destination):
        destination.write(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(storage.shutil, "copyfileobj", failed_copy)
    with pytest.raises(StorageError, match="磁盘空间"):
        copy_archive(source, target)
    assert not target.exists()
    assert list(target.parent.iterdir()) == []
    assert source.read_bytes() == b"original"


@pytest.fixture
def service(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)
    user = User(id="admin", username="admin", tenant_id="tenant", role="admin", password_hash="-")
    app = FastAPI()
    app.include_router(desktop_storage.router)
    app.include_router(shop_sync.router)

    def db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = db
    app.dependency_overrides[get_current_user] = lambda: user
    monkeypatch.setattr(desktop_storage, "user_data_dir", lambda: tmp_path / "app-data")
    monkeypatch.setattr(shop_sync, "user_data_dir", lambda: tmp_path / "app-data")
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        yield client, engine, user, tmp_path / "app-data" / "shop-sync"
    engine.dispose()


def test_local_admin_settings_and_cancelled_picker(service, tmp_path, monkeypatch):
    from app import desktop_folders

    client, _, user, root = service
    path = "/api/desktop-storage"
    assert client.get(path).json()["directory"] == str(root / "reports")
    new = str(tmp_path / "报表 存储")
    assert client.put(path, json={"directory": new}).json()["directory"] == new
    monkeypatch.setattr(desktop_folders, "choose_directory", lambda: None)
    assert client.post(path + "/browse").json() == {"directory": None}
    assert client.get(path).json()["directory"] == new
    assert client.put(path, json={"directory": "relative"}).status_code == 422
    assert (
        client.put(
            path, json={"directory": new}, headers={"Origin": "https://outside.example"}
        ).status_code
        == 403
    )
    user.role = "member"
    assert client.get(path).json()["directory"] == ""
    assert client.put(path, json={"directory": new}).status_code == 403


def test_archive_download_api_resolves_old_location_and_saves_to_new_location(service, tmp_path):
    client, engine, _, root = service
    run = ShopRun(
        id="run",
        tenant_id="tenant",
        connection_id="shop",
        created_by="admin",
        start_date=date(2026, 12, 5),
        end_date=date(2026, 12, 5),
        status=RunState.SUCCEEDED,
    )
    report = ShopReport(
        run_id="run", kind=ReportKind.ORDERS, extension=".csv", sha256="fixture", row_count=1
    )
    file = artifact_path(root, "run", report)
    file.parent.mkdir(parents=True)
    file.write_bytes(b"archived orders")
    with Session(engine) as db:
        db.add(run)
        db.add(report)
        db.commit()
    selected = tmp_path / "new-storage"
    client.put("/api/desktop-storage", json={"directory": str(selected)})
    route = "/api/enterprise/shop-sync/runs/run/reports/orders"
    assert client.get(route, params={"tenant_id": "tenant"}).content == b"archived orders"
    result = client.post(route + "/save", params={"tenant_id": "tenant"})
    assert result.status_code == 200, result.text
    saved = Path(result.json()["path"])
    assert saved.is_relative_to(selected / "downloads")
    assert saved.read_bytes() == b"archived orders"
    assert file.is_file()
    assert client.post(route + "/save", params={"tenant_id": "other"}).status_code == 403


def test_new_report_import_uses_selected_directory(service, tmp_path):
    from app.shop_sync.reports import import_report

    client, engine, _, root = service
    selected = tmp_path / "new-storage"
    client.put("/api/desktop-storage", json={"directory": str(selected)})
    run = ShopRun(
        id="import",
        tenant_id="tenant",
        connection_id="shop",
        created_by="admin",
        start_date=date(2026, 12, 5),
        end_date=date(2026, 12, 5),
        report_kind="product_ranking",
    )
    staged = tmp_path / "product.csv"
    staged.write_bytes(b"product,value\n1,2")
    with Session(engine) as db:
        db.add(run)
        db.commit()
        import_report(db, root, run, ReportKind.PRODUCTS, staged, {})
        report = db.get(ShopReport, ("import", ReportKind.PRODUCTS))
        actual = artifact_path(root, "import", report)
        assert actual.is_relative_to(selected)
        assert actual.read_bytes() == staged.read_bytes()
    assert not (root / "reports" / "import").exists()


def test_manual_quick_accountant_archive_and_download(service):
    import io
    from zipfile import ZipFile
    client, engine, user, _root = service
    run = ShopRun(id="manual", tenant_id="tenant", connection_id="shop", created_by="admin",
                  start_date=date(2026, 12, 10), end_date=date(2026, 12, 10),
                  report_kind=ReportKind.QUICK_ACCOUNTANT_ORDERS, status=RunState.FAILED)
    with Session(engine) as db:
        db.add(run)
        db.commit()
    path = "/api/enterprise/shop-sync/runs/manual/manual-quick-accountant"
    params = {"filename": "report.xlsx", "confirmed": "true", "tenant_id": "tenant"}
    assert client.post(path, params={"filename": "report.xlsx", "tenant_id": "tenant"}, content=b"bad").status_code == 422
    assert client.post(path, params=params, content=b"bad").status_code == 422
    with Session(engine) as db:
        assert db.get(ShopRun, "manual").status == RunState.FAILED
    payload = io.BytesIO()
    with ZipFile(payload, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook />")
    user.tenant_id = "other"
    params["tenant_id"] = "other"
    assert client.post(path, params=params, content=payload.getvalue()).status_code == 404
    user.tenant_id = "tenant"
    params["tenant_id"] = "tenant"
    response = client.post(path, params=params, content=payload.getvalue())
    assert response.status_code == 200, response.text
    with Session(engine) as db:
        saved = db.get(ShopRun, "manual")
        assert saved.status == RunState.SUCCEEDED and "手动导入" in saved.error
    downloaded = client.get("/api/enterprise/shop-sync/runs/manual/reports/quick_accountant_orders?tenant_id=tenant")
    assert downloaded.status_code == 200 and downloaded.content == payload.getvalue()
    assert client.post(path, params=params, content=payload.getvalue()).status_code == 409
