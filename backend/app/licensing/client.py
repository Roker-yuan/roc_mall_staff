"""ContiNew account login and rotating refresh cookie for the desktop installation."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from threading import Lock
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key

from app.config import get_settings
from app.paths import user_data_dir

_key_lock = Lock()


class CloudError(Exception):
    pass


def installation_key() -> bytes:
    path = user_data_dir() / ".installation-key"
    with _key_lock:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return path.read_bytes()
        key = Fernet.generate_key()
        with os.fdopen(fd, "wb") as f:
            f.write(key)
        return key


def fingerprint() -> str:
    return hashlib.sha256(installation_key()).hexdigest()


class CloudClient:
    def __init__(self, tenant: str):
        settings = get_settings()
        self.tenant = tenant
        self.url = settings.zheron_cloud_url.rstrip("/")
        url = urlsplit(self.url)
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if not url.hostname or url.username or url.query or url.fragment or (
            url.scheme != "https" and not (local and url.scheme == "http")
        ):
            raise CloudError("请配置安全的云端服务地址")
        self.origin = settings.zheron_cloud_origin or self.url
        self.sid = ""
        self.access = ""
        self.cookie_name = "__Host-refresh_token" if url.scheme == "https" else "refresh_token"
        self.refresh_cookie = ""

    def request(self, method: str, path: str, body=None):
        headers = {"Origin": self.origin}
        if path != "/auth/refresh":
            header = "X-Tenant-Code" if path == "/auth/login" and not self.tenant.isdigit() else "X-Tenant-Id"
            headers[header] = self.tenant
        if self.access:
            headers["Authorization"] = "Bearer " + self.access
        if path == "/auth/refresh":
            headers["Cookie"] = f"{self.cookie_name}={self.refresh_cookie}"
        try:
            response = httpx.request(method, self.url + path, json=body, headers=headers,
                                     timeout=httpx.Timeout(60, connect=5), trust_env=False)
            result = response.json()
            cookie = response.cookies.get(self.cookie_name)
        except (httpx.HTTPError, ValueError) as exc:
            raise CloudError("暂时无法连接云端，请检查网络后重试") from exc
        if not isinstance(result, dict) or not response.is_success or not result.get("success"):
            message = result.get("msg") if isinstance(result, dict) else None
            raise CloudError(str(message or "云端请求失败")[:160])
        if cookie:
            self.refresh_cookie = cookie
        return result.get("data")

    def _authenticate(self, data: dict) -> None:
        try:
            access = data["accessToken"]
            payload = access.split(".")[1]
            sid = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["sid"]
            if not sid or (self.sid and sid != self.sid) or not self.refresh_cookie:
                raise ValueError
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise CloudError("云端会话校验失败，请重新登录") from exc
        self.sid = sid
        self.access = access

    @staticmethod
    def encrypted_password(password: str) -> str:
        settings = get_settings()
        try:
            key = load_der_public_key(base64.b64decode(settings.zheron_cloud_rsa_public_key))
            if not isinstance(key, RSAPublicKey):
                raise ValueError
            encrypted = key.encrypt(password.encode(), PKCS1v15())
        except ValueError as exc:
            raise CloudError("请检查云端登录公钥或密码长度") from exc
        return base64.b64encode(encrypted).decode()

    def login(self, username: str, password: str, captcha: str, uuid: str) -> None:
        settings = get_settings()
        data = self.request("POST", "/auth/login", {
            "username": username, "password": self.encrypted_password(password),
            "authType": "ACCOUNT", "clientId": settings.zheron_cloud_client_id,
            "captcha": captcha, "uuid": uuid,
        })
        tenant_id = str(data.get("tenantId")) if isinstance(data, dict) else ""
        if not re.fullmatch(r"[1-9][0-9]{0,18}", tenant_id) or (
            self.tenant.isdigit() and tenant_id != self.tenant
        ):
            raise CloudError("登录企业与所选企业不一致")
        self._authenticate(data)
        self.tenant = tenant_id

    def encrypted_session(self) -> str:
        payload = [self.url, self.tenant, self.sid, self.refresh_cookie]
        return Fernet(installation_key()).encrypt(json.dumps(payload).encode()).decode()

    def refresh(self, encrypted: str) -> None:
        try:
            url, tenant, self.sid, self.refresh_cookie = json.loads(
                Fernet(installation_key()).decrypt(encrypted.encode())
            )
            if (url, tenant) != (self.url, self.tenant):
                raise ValueError
        except (InvalidToken, ValueError) as exc:
            raise CloudError("请重新登录企业管理员账号") from exc
        data = self.request("POST", "/auth/refresh", {"expectedSessionId": self.sid})
        self._authenticate(data)
