import io
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import clipforge
from app.db.models import User
from app.security.auth import get_current_user


def test_desktop_discovery_does_not_disclose_paths_or_follow_redirects(tmp_path, monkeypatch):
    root = tmp_path / "clipforge"
    (root / "logs").mkdir(parents=True)
    record = root / "logs" / "server.log"
    record.write_bytes(b"[main] fork service pid=1472 port=52341\n")
    response = {"db": {"status": "ok"}, "paths": {"dataDir": str(root / "data")}}
    calls = []

    class LocalHealth:
        status = 200

        def __init__(self, host, port, timeout):
            assert host == "127.0.0.1" and port == 52341 and timeout <= 2

        def request(self, method, path):
            calls.append((method, path))

        def getresponse(self):
            result = io.BytesIO(json.dumps(response).encode())
            result.status = self.status
            return result

        def close(self):
            pass

    monkeypatch.setattr(clipforge, "HTTPConnection", LocalHealth)
    assert clipforge._probe(root) == {"state": "ready", "port": 52341}
    response["db"]["status"] = "error"
    assert clipforge._probe(root) == {"state": "database_error"}
    response["paths"]["dataDir"] = str(tmp_path)
    assert not clipforge._probe(root)
    LocalHealth.status = 302
    assert not clipforge._probe(root)
    record.write_bytes(b"[main] fork service pid=1472 port=99999\n")
    assert not clipforge._probe(root)
    assert calls == [("GET", "/api/health")] * 4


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
    monkeypatch.setattr(clipforge, "_probe", lambda root: {"state": "ready", "port": 52110})
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1234)) as client:
        for method, route in [("GET", "status"), ("POST", "launch")]:
            result = client.request(method, "/api/enterprise/clipforge/" + route,
                                    params={"tenant_id": tenant}, headers={"origin": origin})
            assert result.status_code == status
