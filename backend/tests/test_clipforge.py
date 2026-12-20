from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import sqlite3
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import clipforge
from app.db.models import User
from app.security.auth import get_current_user


from app.video_library import prepare_library
from app.video_engine import VideoEngine, bundle_dir


def test_snapshot_keeps_live_wal_paths_and_settings(tmp_path):
    original, target = tmp_path / "旧库", tmp_path / "知鹭" / "video"
    (original / "uploads").mkdir(parents=True)
    (original / "settings").mkdir()
    image = original / "uploads" / "item.png"
    image.write_bytes(b"image")
    prefs = original / "settings" / "product.json"
    prefs.write_text(json.dumps({"path": str(image)}, ensure_ascii=False), encoding="utf-8")
    with closing(sqlite3.connect(original / "sqlite.db")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE projects(name TEXT, path TEXT)")
        db.execute("INSERT INTO projects VALUES(?,?)", ("one", str(image)))
        db.commit()
        prepare_library(target, original)
        assert db.execute("SELECT path FROM projects").fetchone()[0] == str(image)
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
    migrated = target / "uploads" / "item.png"
    assert migrated.read_bytes() == image.read_bytes()
    assert json.loads((target / "settings" / "product.json").read_text(encoding="utf-8"))["path"] == str(migrated)
    with closing(sqlite3.connect(target / "sqlite.db")) as db:
        assert db.execute("SELECT path FROM projects").fetchone() == (str(migrated),)
    migrated.write_bytes(b"new")
    prepare_library(target, original)
    assert migrated.read_bytes() == b"new"
    assert image.read_bytes() == b"image"


def test_damaged_source_never_commits_partial_library(tmp_path):
    source = tmp_path / "old"
    source.mkdir()
    (source / "sqlite.db").write_bytes(b"not a database")
    with pytest.raises(sqlite3.DatabaseError):
        prepare_library(tmp_path / "new", source)
    assert not (tmp_path / "new").exists()


@pytest.mark.skipif(not (bundle_dir() / "host.cjs").exists(), reason="stage video-engine first")
def test_owned_engine_is_private_singleton_and_stops(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRARAG_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    engine = VideoEngine(import_existing=False)
    owner = "http://127.0.0.1:9849"
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: engine.connect(owner, start=True), range(3)))
        assert len({r[0]["port"] for r in results}) == 1
        port = results[0][0]["port"]
        child = engine._child
        assert VideoEngine(import_existing=False).connect(owner, start=True)[0]["state"] == "busy"
        assert engine.stop("http://127.0.0.1:9000") is None
        def request(path, headers):
            conn = HTTPConnection("127.0.0.1", port)
            try:
                conn.request("GET", path, headers=headers)
                return conn.getresponse().status
            finally:
                conn.close()
        headers = {"Cookie": f"zh_video_{port}={results[0][1]}"}
        assert request("/api/project", {}) == 403
        assert request("/api/project", headers | {"Origin": "https://example.org"}) == 403
        assert request("/api/project", headers) == 200
        assert request("/projects", headers) == 200
    finally:
        engine.stop()
    assert child.poll() is not None


@pytest.mark.parametrize(("role", "tenant", "origin", "status"), [
    ("admin", "a", "http://127.0.0.1", 200),
    ("member", "a", "http://127.0.0.1", 403),
    ("admin", "b", "http://127.0.0.1", 403),
    ("admin", "a", "http://other.example", 403),
])
def test_local_admin_only(monkeypatch, role, tenant, origin, status):
    app = FastAPI()
    app.include_router(clipforge.router)
    app.dependency_overrides[get_current_user] = lambda: User(
        id="u", username="test", role=role, tenant_id="a", password_hash="",
    )
    monkeypatch.setenv("APPDATA", "fixture")
    monkeypatch.setattr(clipforge.engine, "connect", lambda owner, start: ({"state": "ready", "port": 52110}, "fixture"))
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1234)) as client:
        for method, route in [("GET", "status"), ("POST", "launch")]:
            result = client.request(method, "/api/enterprise/clipforge/" + route,
                                    params={"tenant_id": tenant}, headers={"origin": origin})
            assert result.status_code == status
