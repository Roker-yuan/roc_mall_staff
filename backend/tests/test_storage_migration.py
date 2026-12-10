import hashlib
import time
from pathlib import Path
from threading import Event

import pytest
from sqlmodel import Session

from app.shop_sync import storage_migration
from app.shop_sync.models import ReportKind, ShopReport
from app.shop_sync.reports import artifact_path
from app.shop_sync.storage import configure_storage, save_download, storage_directory
from tests import test_report_storage


@pytest.fixture
def service(tmp_path, monkeypatch):
    yield from test_report_storage.service.__wrapped__(tmp_path, monkeypatch)


def add_report(engine, root, run="run", content=b"original report"):
    report = ShopReport(
        run_id=run,
        kind=ReportKind.ORDERS,
        sha256=hashlib.sha256(content).hexdigest(),
        extension=".csv",
        row_count=0,
    )
    with Session(engine) as db:
        db.add(report)
        db.commit()
        file = artifact_path(root, run, report)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)
    return file


def wait_for_job(root):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = storage_migration.status(root)
        if result and result["status"] not in storage_migration.ACTIVE:
            return result
        time.sleep(0.01)
    raise AssertionError("Migration did not finish")


def test_migrates_archives_and_downloads_and_leaves_unrelated_files(service, tmp_path):
    client, engine, _, root = service
    original = add_report(engine, root)
    downloaded = save_download(root, original, "tmall-orders-2026-12-05-2026-12-05.csv")
    unrelated = root / "reports" / "personal.txt"
    unrelated.write_bytes(b"not a report")
    target = tmp_path / "new-disk"
    response = client.post("/api/desktop-storage/migration", json={"directory": str(target)})
    assert response.status_code == 202
    job = wait_for_job(root)
    assert job["status"] == "completed", job
    assert job["total"] == job["completed"] == 2
    assert storage_directory(root) == target
    assert not original.exists() and not downloaded.exists()
    assert unrelated.read_bytes() == b"not a report"
    assert (target / original.parent.name / original.name).read_bytes() == b"original report"
    assert (target / "downloads" / downloaded.name).read_bytes() == b"original report"


def test_failed_copy_keeps_original_location_and_can_retry(service, tmp_path, monkeypatch):
    client, engine, _, root = service
    source = add_report(engine, root)
    before = storage_directory(root)
    target = tmp_path / "new-disk"
    actual = storage_migration.copy_archive

    def fail(*args):
        raise OSError("disk disconnected")

    monkeypatch.setattr(storage_migration, "copy_archive", fail)
    client.post("/api/desktop-storage/migration", json={"directory": str(target)})
    assert wait_for_job(root)["status"] == "failed"
    assert source.read_bytes() == b"original report"
    assert storage_directory(root) == before
    monkeypatch.setattr(storage_migration, "copy_archive", actual)
    client.post("/api/desktop-storage/migration", json={"directory": str(target)})
    assert wait_for_job(root)["status"] == "completed"
    assert storage_directory(root) == target


def test_different_destination_archive_is_never_overwritten(service, tmp_path):
    client, engine, _, root = service
    source = add_report(engine, root)
    target = tmp_path / "target"
    collision = target / source.parent.name / source.name
    collision.parent.mkdir(parents=True)
    collision.write_bytes(b"other content")
    client.post("/api/desktop-storage/migration", json={"directory": str(target)})
    result = wait_for_job(root)
    assert result["status"] == "failed" and "同名" in result["message"]
    assert source.read_bytes() == b"original report"
    assert collision.read_bytes() == b"other content"
    assert storage_directory(root) == root / "reports"


def test_blocks_settings_changes_and_duplicate_migrations_while_copying(
    service, tmp_path, monkeypatch
):
    client, engine, _, root = service
    add_report(engine, root)
    started, release = Event(), Event()
    actual = storage_migration.copy_archive

    def paused(*args):
        started.set()
        assert release.wait(5)
        return actual(*args)

    monkeypatch.setattr(storage_migration, "copy_archive", paused)
    client.post("/api/desktop-storage/migration", json={"directory": str(tmp_path / "target")})
    try:
        assert started.wait(3)
        assert (
            client.get("/api/desktop-storage/migration").json()["status"]
            in storage_migration.ACTIVE
        )
        assert (
            client.put(
                "/api/desktop-storage", json={"directory": str(tmp_path / "other")}
            ).status_code
            == 409
        )
        assert (
            client.post(
                "/api/desktop-storage/migration", json={"directory": str(tmp_path / "other")}
            ).status_code
            == 409
        )
    finally:
        release.set()
    assert wait_for_job(root)["status"] == "completed"


def test_migrates_previous_locations_into_current_directory(service, tmp_path):
    client, engine, _, root = service
    original = add_report(engine, root)
    target = configure_storage(root, str(tmp_path / "current"))
    client.post("/api/desktop-storage/migration", json={"directory": str(target)})
    assert wait_for_job(root)["status"] == "completed"
    assert not original.exists()
    assert (target / original.parent.name / original.name).is_file()


def test_rejects_nested_destination_without_touching_originals(service):
    client, engine, _, root = service
    source = add_report(engine, root)
    target = root / "reports" / "nested"
    client.post("/api/desktop-storage/migration", json={"directory": str(target)})
    assert wait_for_job(root)["status"] == "failed"
    assert source.is_file() and not target.exists()


def test_verification_failure_keeps_originals_and_does_not_switch(service, tmp_path, monkeypatch):
    client, engine, _, root = service
    source = add_report(engine, root)
    digest = storage_migration._digest

    def corrupt_staged(path):
        return "bad digest" if ".staffdeck-migration-" in str(path) else digest(path)

    monkeypatch.setattr(storage_migration, "_digest", corrupt_staged)
    client.post("/api/desktop-storage/migration", json={"directory": str(tmp_path / "target")})
    job = wait_for_job(root)
    assert job["status"] == "failed" and "校验" in job["message"]
    assert source.read_bytes() == b"original report"
    assert storage_directory(root) == root / "reports"


def test_cleanup_failure_keeps_verified_target_and_reports_old_copy(service, tmp_path, monkeypatch):
    client, engine, _, root = service
    source = add_report(engine, root)
    unlink = Path.unlink

    def in_use(path, *args, **kwargs):
        if path == source:
            raise PermissionError("file in use")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", in_use)
    target = tmp_path / "target"
    client.post("/api/desktop-storage/migration", json={"directory": str(target)})
    job = wait_for_job(root)
    assert job["status"] == "completed" and job["remaining"] == 1
    assert "旧副本未能清理" in job["message"]
    assert source.is_file()
    assert (target / source.parent.name / source.name).read_bytes() == b"original report"


def test_insufficient_space_keeps_original_location(service, tmp_path, monkeypatch):
    from types import SimpleNamespace

    client, engine, _, root = service
    source = add_report(engine, root)
    monkeypatch.setattr(
        storage_migration.shutil, "disk_usage", lambda path: SimpleNamespace(free=0)
    )
    client.post("/api/desktop-storage/migration", json={"directory": str(tmp_path / "target")})
    job = wait_for_job(root)
    assert job["status"] == "failed" and "空间不足" in job["message"]
    assert source.is_file() and storage_directory(root) == root / "reports"


def test_restart_recovery_reuses_verified_staging_files(service, tmp_path, monkeypatch):
    import json

    client, engine, _, root = service
    source = add_report(engine, root)
    target = tmp_path / "target"
    job_id = "a" * 32
    stage = target / (".staffdeck-migration-" + job_id)
    stage.mkdir(parents=True)
    (stage / "0").write_bytes(source.read_bytes())
    (root / "storage-migration.json").write_text(
        json.dumps(
            {
                "id": job_id,
                "status": "copying",
                "destination": str(target),
                "total": 1,
                "completed": 0,
            }
        ),
        encoding="utf-8",
    )
    assert client.get("/api/desktop-storage/migration").json()["status"] == "failed"

    def no_recopy(*args):
        raise AssertionError("Already verified staging data should be reused")

    monkeypatch.setattr(storage_migration, "copy_archive", no_recopy)
    client.post("/api/desktop-storage/migration", json={"directory": str(target)})
    assert wait_for_job(root)["status"] == "completed"
    assert not source.exists()
    assert (target / source.parent.name / source.name).read_bytes() == b"original report"
