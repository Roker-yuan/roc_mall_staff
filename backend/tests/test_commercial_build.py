import base64
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.config import get_settings


build = runpy.run_path(str(Path(__file__).resolve().parents[2] / "packaging" / "cloud_settings.py"))


@pytest.fixture(scope="module")
def public_env():
    login = generate_private_key(65537, 2048).public_key()
    license_key = Ed25519PrivateKey.generate().public_key()
    return {
        "ZHERON_COMMERCIAL_BUILD": "true",
        "ZHERON_CLOUD_URL": "https://cloud.example.invalid/api/",
        "ZHERON_CLOUD_ORIGIN": "https://admin.example.invalid",
        "ZHERON_CLOUD_CLIENT_ID": "desktop-test",
        "ZHERON_CLOUD_RSA_PUBLIC_KEY": base64.b64encode(
            login.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        ).decode(),
        "ZHERON_LICENSE_PUBLIC_KEY": base64.b64encode(license_key.public_bytes_raw()).decode(),
    }


@pytest.mark.parametrize("field,bad_value", [
    ("ZHERON_COMMERCIAL_BUILD", "trrue"),
    ("ZHERON_CLOUD_URL", "http://example.invalid"),
    ("ZHERON_CLOUD_URL", "https://user:example@cloud.example.invalid"),
    ("ZHERON_CLOUD_URL", "https://127.0.0.1"),
    ("ZHERON_CLOUD_URL", "https://example.invalid?access=abc"),
    ("ZHERON_CLOUD_ORIGIN", "https://admin.example.invalid/path"),
    ("ZHERON_CLOUD_CLIENT_ID", ""),
    ("ZHERON_LICENSE_PUBLIC_KEY", "YWJj"),
    ("ZHERON_CLOUD_RSA_PUBLIC_KEY", "YWJj"),
])
def test_bad_release_settings_stop_build(public_env, field, bad_value):
    with pytest.raises(ValueError):
        build["public_settings"]({**public_env, field: bad_value})


def test_build_embeds_only_five_public_fields(tmp_path, public_env):
    build["write_module"](tmp_path, {**public_env, "ZHERON_LICENSE_PRIVATE_KEY": "do-not-ship",
                                     "ZHERON_EPAY_PRIVATE_KEY": "do-not-ship", "DB_PWD": "do-not-ship"})
    generated = tmp_path / "_zheron_distribution.py"
    assert "do-not-ship" not in generated.read_text()
    settings = runpy.run_path(str(generated))["CLOUD_SETTINGS"]
    assert set(settings) == {key.lower() for key in public_env if key != "ZHERON_COMMERCIAL_BUILD"}
    assert settings["zheron_cloud_url"] == "https://cloud.example.invalid/api"
    build["write_module"](tmp_path, {})
    assert runpy.run_path(str(generated))["CLOUD_SETTINGS"] == {}


def test_frozen_release_ignores_user_cloud_overrides(public_env, monkeypatch):
    pinned = build["public_settings"](public_env)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setitem(sys.modules, "_zheron_distribution", SimpleNamespace(CLOUD_SETTINGS=pinned))
    monkeypatch.setenv("ZHERON_CLOUD_URL", "https://other.example.invalid")
    monkeypatch.setenv("ZHERON_LICENSE_PUBLIC_KEY", "")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.zheron_cloud_url == pinned["zheron_cloud_url"]
        assert settings.zheron_license_public_key == public_env["ZHERON_LICENSE_PUBLIC_KEY"]
    finally:
        get_settings.cache_clear()
