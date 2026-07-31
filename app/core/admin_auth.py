"""管理员认证：校验 HS256 JWT、权限范围和固定窗口访问频率。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

from app.core.config import Settings


@dataclass(frozen=True)
class AdminPrincipal:
    """认证成功后的管理员身份与权限集合。"""

    subject: str
    scopes: frozenset[str]
    authentication_method: str


class AdminAuthenticator:
    """统一处理 JWT 与仅限开发环境的旧管理令牌。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._windows: dict[tuple[str, int], int] = {}

    def authenticate(
        self,
        *,
        authorization: str,
        legacy_token: str,
        required_scope: str,
    ) -> AdminPrincipal:
        """认证调用方、检查 scope，并对身份维度执行限流。"""

        principal: AdminPrincipal
        if authorization.startswith("Bearer "):
            principal = self._decode_jwt(authorization.removeprefix("Bearer ").strip())
        elif (
            self.settings.allow_legacy_admin_token
            and legacy_token
            and hmac.compare_digest(legacy_token, self.settings.admin_token)
        ):
            principal = AdminPrincipal(
                subject="legacy-admin",
                scopes=frozenset({"*"}),
                authentication_method="legacy-token",
            )
        else:
            raise HTTPException(status_code=401, detail="admin authentication required")
        if "*" not in principal.scopes and required_scope not in principal.scopes:
            raise HTTPException(status_code=403, detail="insufficient admin scope")
        self._check_rate_limit(principal.subject)
        return principal

    def _decode_jwt(self, token: str) -> AdminPrincipal:
        """验证 JWT 签名和声明，不接受算法降级。"""

        try:
            encoded_header, encoded_payload, encoded_signature = token.split(".")
            signing_input = f"{encoded_header}.{encoded_payload}".encode()
            signature = self._decode_segment(encoded_signature)
            expected = hmac.new(
                self.settings.admin_jwt_secret.encode(),
                signing_input,
                hashlib.sha256,
            ).digest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError("signature")
            header = self._decode_json(encoded_header)
            claims = self._decode_json(encoded_payload)
            if header.get("alg") != "HS256":
                raise ValueError("algorithm")
            self._validate_claims(claims)
            scope_claim = claims.get("scope", "")
            scopes = (
                frozenset(scope_claim.split())
                if isinstance(scope_claim, str)
                else frozenset(str(item) for item in scope_claim)
            )
            return AdminPrincipal(
                subject=str(claims["sub"]),
                scopes=scopes,
                authentication_method="jwt",
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=401, detail="invalid admin token") from exc

    def _validate_claims(self, claims: dict[str, Any]) -> None:
        """校验主体、签发方、受众、有效期和生效时间。"""

        now = int(time.time())
        if not claims.get("sub"):
            raise ValueError("subject")
        if claims.get("iss") != self.settings.admin_jwt_issuer:
            raise ValueError("issuer")
        audience = claims.get("aud")
        if audience != self.settings.admin_jwt_audience and not (
            isinstance(audience, list)
            and self.settings.admin_jwt_audience in audience
        ):
            raise ValueError("audience")
        if int(claims.get("exp", 0)) <= now:
            raise ValueError("expired")
        if int(claims.get("nbf", 0)) > now:
            raise ValueError("not-before")

    def _check_rate_limit(self, subject: str) -> None:
        """使用进程内分钟窗口限制单个管理员的请求数量。"""

        window = int(time.time() // 60)
        key = (subject, window)
        count = self._windows.get(key, 0) + 1
        self._windows = {
            existing_key: value
            for existing_key, value in self._windows.items()
            if existing_key[1] >= window - 1
        }
        self._windows[key] = count
        if count > self.settings.admin_rate_limit_per_minute:
            raise HTTPException(status_code=429, detail="admin rate limit exceeded")

    def _decode_json(self, segment: str) -> dict[str, Any]:
        value = json.loads(self._decode_segment(segment))
        if not isinstance(value, dict):
            raise ValueError("JWT segment is not an object")
        return value

    def _decode_segment(self, segment: str) -> bytes:
        return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
