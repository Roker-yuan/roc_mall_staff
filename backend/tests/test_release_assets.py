import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("release_assets", Path(__file__).parents[2] / "packaging/release_assets.py")
release_assets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_assets)


def test_release_cannot_publish_with_missing_installer_or_checksum(monkeypatch):
    monkeypatch.setenv("VERSION", "v0.1.9-beta.18")
    installers = release_assets.expected_installers("all")
    assert len(installers) == 3
    assets = []
    for name in installers:
        assets.extend([{"name": name, "state": "uploaded", "size": 100, "digest": "sha256:" + "a" * 64},
                       {"name": name + ".sha256"}])
    release_assets.verify_assets({"assets": assets}, "all")
    with pytest.raises(RuntimeError, match="Missing published checksum"):
        release_assets.verify_assets({"assets": assets[:-1]}, "all")
    with pytest.raises(RuntimeError, match="Missing installers"):
        release_assets.verify_assets({"assets": []}, "all")
    assets[0]["digest"] = ""
    with pytest.raises(RuntimeError, match="Missing GitHub checksum"):
        release_assets.verify_assets({"assets": assets}, "all")


def test_stable_and_mac_only_releases_have_correct_installer_requirements(monkeypatch):
    monkeypatch.setenv("VERSION", "v0.2.0")
    assert "ZHERON-ShopSync-windows-x64-setup.exe" in release_assets.expected_installers("all")
    assert "ZHERON-windows-x64-setup.exe" in release_assets.expected_installers("all")
    assert len(release_assets.expected_installers("macos")) == 2


def test_unpublished_draft_uses_authenticated_list_instead_of_tag_endpoint(monkeypatch):
    draft = {"id": 123, "tag_name": "v0.1.9-beta.18", "draft": True}
    paths = []
    def fake_api(method, path):
        paths.append(path)
        assert "/releases/tags/" not in path
        return [draft]
    monkeypatch.setattr(release_assets, "api", fake_api)
    assert release_assets.find_release("repos/example/product", draft["tag_name"]) is draft
    assert len(paths) == 1
