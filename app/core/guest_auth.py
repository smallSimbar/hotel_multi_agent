"""住客会话签发与校验，隔离浏览器输入和可信入住身份。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings

GUEST_SESSION_COOKIE = "hotel_guest_session"
_TOKEN_AUDIENCE = "hotel-guest"
_TOKEN_VERSION = 1


class GuestSessionRequest(BaseModel):
    """住客使用 PMS 可核验字段申请本地会话。"""

    model_config = ConfigDict(extra="forbid")

    guest_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    room_number: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    memory_consent: bool = False


class GuestSessionResponse(BaseModel):
    """会话签发结果；浏览器实际使用 HttpOnly Cookie。"""

    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    session_id: str
    simulated: bool


class GuestChatContext(BaseModel):
    """允许客户端提供的非身份型业务上下文。"""

    model_config = ConfigDict(extra="forbid")

    check_in_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    check_out_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    arrival_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    departure_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    room_type_code: str | None = Field(
        default=None,
        max_length=32,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    locale: str | None = Field(default=None, max_length=16, pattern=r"^[A-Za-z0-9_-]+$")


class GuestChatRequest(BaseModel):
    """住客公开对话契约，不接受 session_id、房号或住客编号。"""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=8, max_length=128)
    context: GuestChatContext = Field(default_factory=GuestChatContext)


@dataclass(frozen=True, slots=True)
class GuestPrincipal:
    """通过签名校验后的可信住客主体。"""

    guest_id: str
    room_number: str
    stay_id: str
    session_id: str
    memory_consent: bool
    expected_check_out_at: str | None
    expires_at: int
    simulated: bool


class GuestAuthenticationError(ValueError):
    """住客凭据缺失、损坏或过期。"""


class GuestVerificationRateLimitError(RuntimeError):
    """同一客户端在固定窗口内核验次数过多。"""


class GuestVerificationRateLimiter:
    """本地单进程住客核验限流，降低枚举住客与房号的风险。"""

    def __init__(self, limit_per_minute: int) -> None:
        self.limit_per_minute = limit_per_minute
        self._windows: dict[tuple[str, int], int] = {}

    def check(self, client_id: str) -> None:
        window = int(time.time() // 60)
        key = (client_id, window)
        count = self._windows.get(key, 0) + 1
        self._windows = {
            existing_key: value
            for existing_key, value in self._windows.items()
            if existing_key[1] >= window - 1
        }
        self._windows[key] = count
        if count > self.limit_per_minute:
            raise GuestVerificationRateLimitError("住客信息核验过于频繁，请稍后重试")


class GuestSessionAuthenticator:
    """使用 HMAC 签发紧凑令牌；不依赖或改变任何模型调用。"""

    def __init__(self, settings: Settings) -> None:
        self._secret = settings.guest_session_secret.encode("utf-8")
        self.ttl_seconds = settings.guest_session_ttl_seconds

    @staticmethod
    def _encode(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    @staticmethod
    def _decode(value: str) -> bytes:
        padding = "=" * (-len(value) % 4)
        try:
            return base64.b64decode(value + padding, altchars=b"-_", validate=True)
        except (ValueError, TypeError) as exc:
            raise GuestAuthenticationError("住客会话凭据无效") from exc

    def issue(
        self,
        *,
        guest_id: str,
        room_number: str,
        stay_id: str,
        memory_consent: bool,
        expected_check_out_at: str | None,
        simulated: bool,
    ) -> tuple[str, GuestPrincipal]:
        """签发新会话；每次签发生成独立 session_id，避免跨入住串话。"""

        issued_at = int(time.time())
        payload: dict[str, Any] = {
            "aud": _TOKEN_AUDIENCE,
            "v": _TOKEN_VERSION,
            "guest_id": guest_id,
            "room": room_number,
            "stay_id": stay_id,
            "session_id": uuid.uuid4().hex,
            "memory_consent": memory_consent,
            "expected_check_out_at": expected_check_out_at,
            "simulated": simulated,
            "iat": issued_at,
            "exp": issued_at + self.ttl_seconds,
        }
        encoded_payload = self._encode(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
                "utf-8"
            )
        )
        signature = hmac.new(
            self._secret,
            encoded_payload.encode("ascii"),
            hashlib.sha256,
        ).digest()
        token = f"{encoded_payload}.{self._encode(signature)}"
        return token, self._principal(payload)

    def authenticate(self, credential: str | None) -> GuestPrincipal:
        """验证 Bearer/Cookie 中的紧凑令牌并返回可信主体。"""

        if not credential:
            raise GuestAuthenticationError("请先核验住客编号和房间号")
        token = credential.removeprefix("Bearer ").removeprefix("bearer ").strip()
        try:
            encoded_payload, encoded_signature = token.split(".", maxsplit=1)
        except ValueError as exc:
            raise GuestAuthenticationError("住客会话凭据无效") from exc
        expected_signature = hmac.new(
            self._secret,
            encoded_payload.encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(expected_signature, self._decode(encoded_signature)):
            raise GuestAuthenticationError("住客会话凭据无效")
        try:
            payload = json.loads(self._decode(encoded_payload))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise GuestAuthenticationError("住客会话凭据无效") from exc
        if not isinstance(payload, dict):
            raise GuestAuthenticationError("住客会话凭据无效")
        return self._principal(payload)

    @staticmethod
    def _principal(payload: dict[str, Any]) -> GuestPrincipal:
        """严格检查令牌声明，拒绝宽松类型转换造成的身份混淆。"""

        required_strings = ("guest_id", "room", "stay_id", "session_id")
        if payload.get("aud") != _TOKEN_AUDIENCE or payload.get("v") != _TOKEN_VERSION:
            raise GuestAuthenticationError("住客会话凭据无效")
        if any(
            not isinstance(payload.get(field), str) or not payload[field]
            for field in required_strings
        ):
            raise GuestAuthenticationError("住客会话凭据无效")
        expires_at = payload.get("exp")
        if not isinstance(expires_at, int) or expires_at <= int(time.time()):
            raise GuestAuthenticationError("住客会话已过期，请重新核验")
        memory_consent = payload.get("memory_consent")
        simulated = payload.get("simulated")
        expected_check_out_at = payload.get("expected_check_out_at")
        if not isinstance(memory_consent, bool) or not isinstance(simulated, bool):
            raise GuestAuthenticationError("住客会话凭据无效")
        if expected_check_out_at is not None and not isinstance(expected_check_out_at, str):
            raise GuestAuthenticationError("住客会话凭据无效")
        return GuestPrincipal(
            guest_id=payload["guest_id"],
            room_number=payload["room"],
            stay_id=payload["stay_id"],
            session_id=payload["session_id"],
            memory_consent=memory_consent,
            expected_check_out_at=expected_check_out_at,
            expires_at=expires_at,
            simulated=simulated,
        )

    @staticmethod
    def expires_at(principal: GuestPrincipal) -> datetime:
        """把令牌时间戳转换为带 UTC 时区的 API 时间。"""

        return datetime.fromtimestamp(principal.expires_at, tz=UTC)
