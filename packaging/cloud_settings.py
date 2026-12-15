"""Build the public connection settings for a signed ZHERON desktop release."""

from __future__ import annotations

import base64
import ipaddress
import re
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key


def _https(value: str, *, origin: bool = False) -> str:
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https" or not host or parsed.username is not None
        or parsed.query or parsed.fragment or (origin and parsed.path not in ("", "/"))
        or host.rstrip(".").lower() == "localhost" or "\\" in value
        or any(c.isspace() for c in value) or parsed.port == 0
    ):
        raise ValueError("商业版需要有效的 HTTPS 云端地址和来源")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if ip.is_loopback or ip.is_unspecified:
            raise ValueError("商业版不能使用本机回环地址")
    return value.rstrip("/")


def public_settings(env: Mapping[str, str]) -> dict[str, str]:
    flag = env.get("ZHERON_COMMERCIAL_BUILD", "").strip().lower()
    if flag in ("", "0", "false"):
        return {}
    if flag not in ("1", "true"):
        raise ValueError("ZHERON_COMMERCIAL_BUILD 仅允许 true 或 false")

    def required(key: str) -> str:
        value = env.get(key, "").strip()
        if not value:
            raise ValueError(f"商业版缺少 {key}")
        return value

    cloud_url = _https(required("ZHERON_CLOUD_URL"))
    origin = _https(required("ZHERON_CLOUD_ORIGIN"), origin=True)
    client = required("ZHERON_CLOUD_CLIENT_ID")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", client):
        raise ValueError("ZHERON_CLOUD_CLIENT_ID 格式错误")
    login = required("ZHERON_CLOUD_RSA_PUBLIC_KEY")
    license_key = required("ZHERON_LICENSE_PUBLIC_KEY")
    try:
        rsa = load_der_public_key(base64.b64decode(login, validate=True))
        if not isinstance(rsa, RSAPublicKey):
            raise ValueError
        Ed25519PublicKey.from_public_bytes(base64.b64decode(license_key, validate=True))
    except ValueError:
        raise ValueError("请检查云端登录 RSA 公钥和授权 Ed25519 公钥格式") from None

    # Never copy environment variables by prefix. Merchant and signing keys are server-only.
    return {
        "zheron_cloud_url": cloud_url,
        "zheron_cloud_origin": origin,
        "zheron_cloud_client_id": client,
        "zheron_cloud_rsa_public_key": login,
        "zheron_license_public_key": license_key,
    }


def write_module(work_dir: Path, env: Mapping[str, str]) -> None:
    settings = public_settings(env)
    (work_dir / "_zheron_distribution.py").write_text(
        f"CLOUD_SETTINGS = {settings!r}\n", encoding="utf-8"
    )
