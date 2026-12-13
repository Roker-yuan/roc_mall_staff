import hashlib
import time
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import desktop_release as releases
from app.api import desktop_updates as updates
from app.db.models import User

WINDOWS = "ZHERON-ShopSync-windows-x64-setup.exe"
MAC = "ZHERON-macos-arm64.dmg"
INSTALLER = b"ZHERON installer"


def github_release(tag, name=WINDOWS, *, draft=False, digest=True):
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": "-beta." in tag,
        "published_at": "2026-12-06T00:00:00Z",
        "assets": [{
            "name": name,
            "state": "uploaded",
            "size": len(INSTALLER),
            "digest": f"sha256:{hashlib.sha256(INSTALLER).hexdigest()}" if digest else None,
            "browser_download_url": f"{releases.ASSET_ROOT}/{tag}/{name}",
        }],
    }


def test_find_latest_compatible_release(monkeypatch):
    data = [
        github_release("v0.1.9-beta.11", MAC),
        github_release("v0.1.9-beta.12", draft=True),
        github_release("v0.1.9-beta.13", digest=False),
        github_release("v0.1.9-beta.2"),
        github_release("v0.1.9-beta.10"),
    ]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=data))
    with httpx.Client(transport=transport) as client:
        monkeypatch.setattr(releases.httpx, "get", client.get)
        assert releases.latest_release(WINDOWS).tag == "v0.1.9-beta.10"
        assert releases.latest_release(MAC).tag == "v0.1.9-beta.11"
        assert releases.latest_release("ZHERON-windows-x64-setup.exe") is None

    monkeypatch.setattr(releases.platform, "machine", lambda: "arm64")
    build = releases.DesktopBuild("0.1.8-local.20261206", "macos")
    assert build.asset_name == MAC
    assert build.version_key < releases.Version("v0.1.9-beta.10")
    monkeypatch.setattr(releases.platform, "machine", lambda: "x86_64")
    assert build.asset_name == "ZHERON-macos-x86_64.dmg"


@pytest.mark.parametrize("content", [INSTALLER, b"x" * len(INSTALLER)])
def test_download_verifies_github_asset_and_clears_temporary_file(monkeypatch, tmp_path, content):
    asset = releases._release_asset(github_release("v0.1.9-beta.2"), WINDOWS)
    assert asset is not None

    def response(request: httpx.Request) -> httpx.Response:
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"Location": "https://release-assets.githubusercontent.com/test"})
        return httpx.Response(200, content=content)

    client_class = httpx.Client
    transport = httpx.MockTransport(response)
    monkeypatch.setattr(releases.httpx, "Client", lambda **kw: client_class(transport=transport, **kw))
    target = tmp_path / asset.name
    progress = []
    if content == INSTALLER:
        releases.download_installer(asset, target, progress.append)
        assert target.read_bytes() == content
        assert progress[-1] == len(content)
    else:
        with pytest.raises(releases.UpdateError):
            releases.download_installer(asset, target, progress.append)
        assert not target.exists()
    assert not target.with_suffix(".part").exists()


def test_download_resumes_after_a_network_interruption(monkeypatch, tmp_path):
    asset = releases._release_asset(github_release("v0.1.9-beta.2"), WINDOWS)
    assert asset is not None
    prefix = b"a" * (256 * 1024)
    full = prefix + INSTALLER
    asset = replace(asset, size=len(full), sha256=hashlib.sha256(full).hexdigest())

    class BrokenConnection(httpx.SyncByteStream):
        def __iter__(self):
            yield prefix
            raise httpx.ReadTimeout("test interruption")

    requests = []

    def response(request: httpx.Request) -> httpx.Response:
        requests.append(request.headers.get("range"))
        if len(requests) == 1:
            return httpx.Response(200, stream=BrokenConnection())
        return httpx.Response(206, content=INSTALLER, headers={
            "Content-Range": f"bytes {len(prefix)}-{len(full) - 1}/{len(full)}",
        })

    client_class = httpx.Client
    transport = httpx.MockTransport(response)
    monkeypatch.setattr(releases.httpx, "Client", lambda **kw: client_class(transport=transport, **kw))
    target = tmp_path / asset.name
    releases.download_installer(asset, target, lambda received: None)
    assert requests == [None, f"bytes={len(prefix)}-"]
    assert target.read_bytes() == full


def test_only_local_admin_can_install_a_verified_update(monkeypatch, tmp_path):
    asset = releases._release_asset(github_release("v0.1.9-beta.2"), WINDOWS)
    assert asset is not None
    version = {"version": asset.tag}
    path = "/api/desktop-updates"
    user = User(tenant_id="test", username="admin", role="admin", password_hash="unused")
    app = FastAPI()
    app.include_router(updates.router)
    app.dependency_overrides[updates.get_current_user] = lambda: user
    monkeypatch.setattr(updates, "_download", None)
    monkeypatch.setattr(updates, "desktop_build", lambda: releases.DesktopBuild("v0.1.8", "windows-shop-sync"))
    monkeypatch.setattr(updates, "latest_release", lambda name: asset)
    monkeypatch.setattr(updates, "user_data_dir", lambda: tmp_path)
    opened = []
    monkeypatch.setattr(updates, "open_installer", opened.append)

    def download(_asset, file, report):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(INSTALLER)
        report(len(INSTALLER))

    monkeypatch.setattr(updates, "download_installer", download)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50900)) as client:
        assert client.get(f"{path}/info").json()["latest"]["update_available"] is True
        assert client.post(f"{path}/download", json=version, headers={"Origin": "https://example.com"}).status_code == 403
        user.role = "member"
        assert not client.get(f"{path}/info").json()["can_update"]
        assert client.post(f"{path}/download", json=version).status_code == 403
        user.role = "admin"
        assert client.post(f"{path}/install", json=version).status_code == 409
        assert client.post(f"{path}/download", json={"version": "v0.1.7"}).status_code == 409
        assert client.post(f"{path}/download", json=version).status_code == 202
        deadline = time.monotonic() + 2
        while client.get(f"{path}/download").json()["status"] == "downloading" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert client.post(f"{path}/install", json=version).json() == {"opened": True}
        opened[0].write_bytes(b"x" * len(INSTALLER))
        assert client.post(f"{path}/install", json=version).status_code == 409
        assert len(opened) == 1
        monkeypatch.setattr(updates, "desktop_build", lambda: releases.DesktopBuild("v0.1.9-beta.3", "windows-shop-sync"))
        assert not client.get(f"{path}/info").json()["latest"]["update_available"]
        assert client.post(f"{path}/download", json=version).status_code == 409


def test_auto_update_preferences_require_local_admin_and_keep_consent(monkeypatch, tmp_path):
    from threading import Event
    monkeypatch.setattr(updates, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(updates, "desktop_build", lambda: releases.DesktopBuild("v0.1.8", "windows-shop-sync"))
    monkeypatch.setattr(updates, "_auto_stop", Event())
    user = User(id="updater", tenant_id="test", username="admin", role="admin", password_hash="unused")
    app = FastAPI()
    app.include_router(updates.router)
    app.dependency_overrides[updates.get_current_user] = lambda: user
    asset = releases._release_asset(github_release("v0.1.9-beta.2"), WINDOWS)
    calls = []
    monkeypatch.setattr(updates, "_download", None)
    monkeypatch.setattr(updates, "latest_release", lambda name: calls.append("check") or asset)
    monkeypatch.setattr(updates, "_begin_download", lambda release, owner: calls.append((release.tag, owner)))
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50900)) as client:
        path = "/api/desktop-updates/preferences"
        assert client.get(path).json() == {"auto_download": False, "can_configure": True}
        updates._auto_update_once()
        assert calls == []
        assert client.put(path, json={"auto_download": True}, headers={"Origin":"https://example.com"}).status_code == 403
        user.role = "member"
        assert client.put(path, json={"auto_download": True}).status_code == 403
        user.role = "admin"
        assert client.put(path, json={"auto_download": True}).json()["auto_download"]
        assert client.get(path).json()["auto_download"]
        updates._auto_update_once()
        assert calls == ["check", (asset.tag, user.id)]
        assert client.put(path, json={"auto_download": False}).status_code == 200
        calls.clear()
        updates._auto_update_once()
        assert calls == []


def test_verified_update_is_recovered_without_another_download(monkeypatch, tmp_path):
    asset = releases._release_asset(github_release("v0.1.9-beta.2"), WINDOWS)
    destination = tmp_path / "updates" / str(asset.version) / asset.name
    destination.parent.mkdir(parents=True)
    destination.write_bytes(INSTALLER)
    monkeypatch.setattr(updates, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(updates, "_download", None)
    monkeypatch.setattr(updates, "download_installer", lambda *args: pytest.fail("Verified installer should be reused"))
    status = updates._begin_download(asset, "operator")
    assert status.status == "ready"
    assert status.received == asset.size


def test_turning_off_auto_download_during_check_prevents_download(monkeypatch, tmp_path):
    import json
    from threading import Event
    monkeypatch.setattr(updates, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(updates, "_auto_stop", Event())
    monkeypatch.setattr(updates, "_download", None)
    monkeypatch.setattr(updates, "desktop_build", lambda: releases.DesktopBuild("v0.1.8", "windows-shop-sync"))
    path = tmp_path / "updates" / "preferences.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"auto_download":True,"owner":"operator"}))
    def latest(_name):
        path.write_text(json.dumps({"auto_download":False,"owner":"operator"}))
        return releases._release_asset(github_release("v0.1.9-beta.2"), WINDOWS)
    monkeypatch.setattr(updates, "latest_release", latest)
    monkeypatch.setattr(updates, "_begin_download", lambda *args: pytest.fail("Consent has been withdrawn"))
    updates._auto_update_once()


def test_rebrand_accepts_previous_release_asset(monkeypatch):
    data = [github_release("v0.1.9-beta.17", "StaffDeck-ShopSync-windows-x64-setup.exe")]
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=data))) as client:
        monkeypatch.setattr(releases.httpx, "get", client.get)
        asset = releases.latest_release(WINDOWS)
        assert asset is not None
        assert asset.name == "StaffDeck-ShopSync-windows-x64-setup.exe"


def feed_item(tag, root):
    item = github_release(tag)
    package = item["assets"][0]
    package["browser_download_url"] = f"{root}/{tag}/{WINDOWS}"
    if root == releases.GITCODE_ROOT:
        item.pop("draft")
        item["release_status"] = "pre"
        package.pop("state")
        package["type"] = "attach"
    return item


def test_multi_channel_priority_and_failover(monkeypatch):
    tag = "v0.1.9-beta.20"
    endpoints = {url: [feed_item(tag, root)] for url, root in releases.CHANNELS}
    gitcode, project, legacy = [url for url, _ in releases.CHANNELS]
    endpoints[gitcode].insert(0, feed_item("v0.1.9-beta.12", releases.GITCODE_ROOT))

    def respond(request):
        url = str(request.url).split("?")[0]
        return httpx.Response(200, json=endpoints[url]) if url in endpoints else httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(releases.httpx, "get", client.get)
        best = releases.latest_release(WINDOWS)
        assert best.tag == tag and best.url.startswith(releases.GITCODE_ROOT)
        assert len(best.mirrors) == 2
        endpoints[gitcode][1]["assets"][0]["size"] += 1
        with pytest.raises(releases.UpdateError, match="不一致"):
            releases.latest_release(WINDOWS)
        endpoints[gitcode].pop()
        assert releases.latest_release(WINDOWS).url.startswith(releases.PROJECT_ROOT)
        del endpoints[gitcode], endpoints[project]
        assert releases.latest_release(WINDOWS).url.startswith(releases.ASSET_ROOT)
        del endpoints[legacy]
        with pytest.raises(releases.UpdateError, match="网络"):
            releases.latest_release(WINDOWS)


def test_gitcode_requires_verified_attachment():
    root = releases.GITCODE_ROOT
    item = feed_item("v0.1.9-beta.20", root)
    stable = feed_item("v0.2.1", root)
    for status in ("latest", "none"):
        assert releases._release_asset({**stable, "release_status": status}, WINDOWS, root).tag == "v0.2.1"
    for change in ({"type": "source"}, {"digest": None}, {"browser_download_url": "https://gitcode.com/elsewhere"}):
        assert releases._release_asset({**item, "assets": [{**item["assets"][0], **change}]}, WINDOWS, root) is None
    assert releases._release_asset({**item, "release_status": "draft"}, WINDOWS, root) is None


def test_download_retries_verified_mirror(monkeypatch, tmp_path):
    root = releases.GITCODE_ROOT
    asset = releases._release_asset(feed_item("v0.1.9-beta.20", root), WINDOWS, root)
    mirror = asset.url.replace(root, releases.PROJECT_ROOT)
    asset = replace(asset, mirrors=(mirror,))
    seen = []

    def respond(request):
        seen.append(request.url.host)
        if request.url.host == "gitcode.com":
            return httpx.Response(302, headers={"Location": "https://file-cdn.gitcode.com/test"})
        if request.url.host == "file-cdn.gitcode.com":
            return httpx.Response(503)
        return httpx.Response(200, content=INSTALLER)

    client_class = httpx.Client
    monkeypatch.setattr(releases.httpx, "Client", lambda **kw: client_class(transport=httpx.MockTransport(respond), **kw))
    releases.download_installer(asset, tmp_path / WINDOWS, lambda _: None)
    assert seen == ["gitcode.com", "file-cdn.gitcode.com", "github.com"]
    assert releases.verified_installer(tmp_path / WINDOWS, asset)


def test_mac_install_only_requests_exit_after_preparation(monkeypatch, tmp_path):
    from app import macos_update

    asset = releases._release_asset(github_release("v0.1.9-beta.21", MAC), MAC)
    user = User(tenant_id="test", username="admin", role="admin", password_hash="unused")
    app = FastAPI()
    app.include_router(updates.router)
    app.dependency_overrides[updates.get_current_user] = lambda: user
    monkeypatch.setattr(releases.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(updates, "desktop_build", lambda: releases.DesktopBuild("v0.1.9-beta.20", "macos"))
    monkeypatch.setattr(updates, "_download", None)
    monkeypatch.setattr(updates, "_restarting", False)
    monkeypatch.setattr(updates, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(updates, "latest_release", lambda _: asset)
    monkeypatch.setattr(updates, "download_installer", lambda *args: None)
    prepared = object()
    actions = []

    def stage(path, package):
        assert package == asset
        assert updates._download.status == "preparing"
        actions.append("stage")
        return prepared

    def restart(candidate):
        assert candidate is prepared
        actions.append("restart")
        return lambda: actions.append("exit")

    monkeypatch.setattr(macos_update, "prepare_update", stage)
    monkeypatch.setattr(macos_update, "prepare_restart", restart)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50900)) as client:
        url = "/api/desktop-updates"
        version = {"version": asset.tag}
        assert client.post(url + "/download", json=version).status_code == 202
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if client.get(url + "/download").json()["restart_ready"]:
                break
            time.sleep(0.01)
        assert updates._begin_download(asset, user.id).restart_ready
        assert actions == ["stage"]
        assert client.post(url + "/install", json=version).status_code == 200
        assert client.post(url + "/install", json=version).status_code == 409
        assert actions == ["stage", "restart", "exit"]
