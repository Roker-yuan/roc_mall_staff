"""Verify signed Zheron Cloud entitlements without network access."""

from __future__ import annotations

import base64
import binascii
import json
import re
import time
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, ValidationError


OFFLINE_SECONDS = 7 * 24 * 60 * 60
REFRESH_SECONDS = 24 * 60 * 60
HEADER = {"alg": "EdDSA", "typ": "zheron-license+jwt"}


class InvalidLicense(ValueError):
    """A credential cannot be used on this installation."""


class ExpiredLicense(InvalidLicense):
    """An authentic credential has reached its offline deadline."""


class SubscriptionExpired(ExpiredLicense):
    """The subscription itself has ended."""


class Entitlements(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    limits: dict[str, NonNegativeInt]
    features: list[str]
    allocated: dict[str, NonNegativeInt] = Field(default_factory=dict)

    def has_capacity(self, resource: str, used: int) -> bool:
        return 0 <= used < self.limits.get(resource, 0)


class LicenseClaims(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    iss: Literal["zheron-cloud"]
    aud: Literal["zheron-desktop"]
    tenant_id: str = Field(alias="tenantId", pattern=r"^[1-9][0-9]{0,18}$")
    device_id: str = Field(alias="deviceId", pattern=r"^[1-9][0-9]{0,18}$")
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    plan_code: Literal["TRIAL", "PRO", "TEAM", "ENTERPRISE"] = Field(alias="planCode")
    iat: NonNegativeInt
    exp: NonNegativeInt
    subscription_expires_at: NonNegativeInt = Field(alias="subscriptionExpiresAt")
    entitlements: Entitlements

    def refresh_due(self, now: int) -> bool:
        return now >= min(self.iat + REFRESH_SECONDS, self.exp)


def _decode(segment: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", segment):
        raise InvalidLicense("授权凭证编码无效")
    raw = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != segment:
        raise InvalidLicense("授权凭证编码无效")
    return raw


def verify_license(
    token: str,
    *,
    public_key: str,
    tenant_id: str,
    fingerprint: str,
    device_id: str | None = None,
    now: int | None = None,
) -> LicenseClaims:
    """Validate an Ed25519 JWS using only the locally trusted raw public key."""
    if len(token) > 16384 or token.count(".") != 2:
        raise InvalidLicense("授权凭证格式无效")
    header, payload, signature = token.split(".")
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key, validate=True))
        key.verify(_decode(signature), f"{header}.{payload}".encode("ascii"))
        if json.loads(_decode(header)) != HEADER:
            raise InvalidLicense("授权凭证类型不匹配")
        claims = LicenseClaims.model_validate_json(_decode(payload))
    except (ValueError, binascii.Error, InvalidSignature, ValidationError) as exc:
        raise InvalidLicense("授权凭证校验失败") from exc

    if any(count > claims.entitlements.limits.get(key, -1)
           for key, count in claims.entitlements.allocated.items()):
        raise InvalidLicense("本机分配超出企业额度")
    if claims.tenant_id != tenant_id or claims.fingerprint != fingerprint:
        raise InvalidLicense("凭证与当前企业或安装标识不匹配")
    if device_id is not None and device_id != claims.device_id:
        raise InvalidLicense("凭证与当前设备不匹配")
    current = int(time.time()) if now is None else now
    if claims.iat > current + 60 or not 0 < claims.exp - claims.iat <= OFFLINE_SECONDS:
        raise InvalidLicense("授权时间范围无效")
    if claims.exp > claims.subscription_expires_at:
        raise InvalidLicense("离线授权超出订阅有效期")
    if current >= claims.subscription_expires_at:
        raise SubscriptionExpired("订阅已到期，请购买套餐或兑换会员后继续使用")
    if current >= claims.exp:
        raise ExpiredLicense("离线授权已到期，请联网续签")
    return claims
