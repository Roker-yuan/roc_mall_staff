import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("sync_releases", Path(__file__).parents[2] / "packaging/sync_releases.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


@pytest.fixture
def source(tmp_path):
    installer = tmp_path / "ZHERON-macos-arm64.dmg"
    installer.write_bytes(b"example")
    checksum = installer.with_suffix(".dmg.sha256")
    checksum.write_bytes(f"{sync.digest(installer)[7:]}  {installer.name}\r\n".encode())
    return {
        "tag_name": "v0.1.9-beta.20", "target_commitish": "a" * 40,
        "draft": False, "prerelease": True, "name": "Example", "body": "Notes",
        "assets": [{"name": path.name, "size": path.stat().st_size, "state": "uploaded",
                    "digest": sync.digest(path)} for path in (installer, checksum)],
    }


def test_sync_rejects_corrupt_packages_and_incorrect_sidecar(tmp_path, source):
    sync.prepare(source, tmp_path)
    checksum = tmp_path / source["assets"][1]["name"]
    checksum.write_bytes(b"0" * 64 + checksum.read_bytes()[64:])
    with pytest.raises(ValueError, match="Invalid source"):
        sync.prepare(source, tmp_path)
    source["assets"][1]["digest"] = sync.digest(checksum)
    with pytest.raises(ValueError, match="Checksum file"):
        sync.prepare(source, tmp_path)


def test_legacy_resume_and_publish_only_after_verification(monkeypatch, tmp_path, source):
    files = sync.prepare(source, tmp_path)
    existing = {**source, "id": 1, "draft": True, "assets": list(source["assets"])}
    monkeypatch.setattr(sync, "auth", lambda *_: {})
    actions = []

    def call(method, url, **kwargs):
        if method == "PATCH":
            actions.append("publish")
            existing.update(kwargs["json"])
        return [existing] if "per_page" in url else existing

    def upload(method, url, headers, path):
        name = url.split("name=")[1]
        actions.append(name)
        existing["assets"].append({**source["assets"][0], "name": name})

    monkeypatch.setattr(sync, "call", call)
    monkeypatch.setattr(sync, "upload", upload)
    sync.sync_legacy(source, files)
    sync.sync_legacy(source, files)
    assert actions == ["StaffDeck-macos-arm64.dmg", "publish"]
    existing["assets"][-1]["size"] += 1
    with pytest.raises(ValueError, match="Conflicting asset"):
        sync.sync_legacy(source, files)


def test_gitcode_mirror_must_point_to_exact_commit(monkeypatch, tmp_path, source):
    monkeypatch.setattr(sync, "auth", lambda *_: {})
    monkeypatch.setattr(sync, "gitcode_commit", lambda *_: "b" * 40)
    with pytest.raises(ValueError, match="does not match"):
        sync.sync_gitcode(source, sync.prepare(source, tmp_path))


@pytest.mark.parametrize("prerelease, status", [(True, "pre"), (False, "latest")])
def test_gitcode_mirror_sync_and_attachment_verification(monkeypatch, tmp_path, source, prerelease, status):
    if not prerelease:
        source = {**source, "tag_name": "v0.2.1", "prerelease": False}
    files = sync.prepare(source, tmp_path)
    release = {**source, "assets": []}
    commits = iter([None, source["target_commitish"]])
    operations = []
    monkeypatch.setattr(sync, "auth", lambda *_: {})
    monkeypatch.setattr(sync, "gitcode_commit", lambda *_: next(commits))
    monkeypatch.setattr(sync.time, "sleep", lambda _: None)
    monkeypatch.setattr(sync.httpx, "get", lambda *a, **k: sync.httpx.Response(404))

    def call(method, url, **kwargs):
        if method == "POST":
            if url.endswith("/releases"):
                assert kwargs["json"]["release_status"] == status
            operations.append(url.removeprefix(sync.GITCODE))
            return {}
        if url.endswith("upload_url"):
            return {"url": "https://file.gitcode.com/upload", "headers": {}}
        return release

    def upload(method, url, headers, path):
        assert method == "PUT" and url.host == "file.gitcode.com"
        release["assets"].append({"name": path.name, "digest": sync.digest(path), "size": path.stat().st_size})

    monkeypatch.setattr(sync, "call", call)
    monkeypatch.setattr(sync, "upload", upload)
    sync.sync_gitcode(source, files)
    assert operations == ["/sync_remote_mirror", "/releases"]
    assert len(release["assets"]) == 2


def test_download_and_verify_new_cache(monkeypatch, tmp_path, source):
    from contextlib import contextmanager

    for asset in source["assets"]:
        asset["browser_download_url"] = asset["name"]

    @contextmanager
    def stream(method, url, **kwargs):
        yield sync.httpx.Response(200, content=(tmp_path / url).read_bytes(),
                                  request=sync.httpx.Request(method, "https://example.org/"))

    monkeypatch.setattr(sync.httpx, "stream", stream)
    cache = tmp_path / "cache"
    files = sync.prepare(source, cache)
    assert len(files) == 2
    assert all(path.read_bytes() == (tmp_path / name).read_bytes() for name, (path, _) in files.items())
