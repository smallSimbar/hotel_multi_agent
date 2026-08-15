"""MySQL 长期住客画像存储，支持加密、保留期限和逻辑删除。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pymysql
from cryptography.fernet import Fernet, InvalidToken
from pymysql.cursors import DictCursor


class LongMemory:
    """MySQL 中经过授权、可过期和可删除的跨入住用户画像。"""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
        encryption_key: str = "",
        retention_days: int = 365,
    ) -> None:
        self.connection_args: dict[str, Any] = {
            "host": host,
            "port": port,
            "user": user,
            "password": password,
            "database": database,
            "charset": "utf8mb4",
            "cursorclass": DictCursor,
            "connect_timeout": 3,
            "autocommit": True,
        }
        self.cipher = Fernet(encryption_key.encode()) if encryption_key else None
        self.retention_days = retention_days

    def _connect(self) -> pymysql.Connection[DictCursor]:
        return pymysql.connect(**self.connection_args)

    async def load(self, guest_id: str) -> dict[str, Any]:
        """在线程池读取未删除且未过期的住客画像。"""

        return await asyncio.to_thread(self._load_sync, guest_id)

    def _load_sync(self, guest_id: str) -> dict[str, Any]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT preferences, complaints, consumption_habits,
                       encrypted_profile, updated_at, expires_at
                FROM guest_memories
                WHERE guest_id=%s AND deleted_at IS NULL
                  AND (expires_at IS NULL OR expires_at > UTC_TIMESTAMP())
                """,
                (guest_id,),
            )
            row = cursor.fetchone()
        if not row:
            return {}
        profile = self._decode_profile(row)
        profile["updated_at"] = row["updated_at"].isoformat()
        profile["expires_at"] = (
            row["expires_at"].isoformat() if row["expires_at"] else None
        )
        return profile

    def _decode_profile(self, row: dict[str, Any]) -> dict[str, Any]:
        """优先解密新格式，并兼容迁移前的明文 JSON 字段。"""

        encrypted = row.get("encrypted_profile")
        if encrypted:
            if self.cipher is None:
                raise RuntimeError("guest memory is encrypted but no key is configured")
            try:
                value = json.loads(self.cipher.decrypt(encrypted.encode()))
            except (InvalidToken, json.JSONDecodeError) as exc:
                raise RuntimeError("guest memory cannot be decrypted") from exc
            return self._normalize_profile(value)
        return self._normalize_profile({
            "preferences": json.loads(row["preferences"]),
            "complaints": json.loads(row["complaints"]),
            "consumption_habits": json.loads(row["consumption_habits"]),
        })

    @staticmethod
    def _normalize_profile(value: Any) -> dict[str, Any]:
        """把数据库内容收紧为固定字段和大小，拒绝污染或损坏的画像结构。"""

        if not isinstance(value, dict):
            raise RuntimeError("guest memory payload is invalid")
        preferences = value.get("preferences")
        complaints = value.get("complaints")
        habits = value.get("consumption_habits")
        if not isinstance(preferences, list) or not all(
            isinstance(item, str) for item in preferences
        ):
            raise RuntimeError("guest memory preferences are invalid")
        if not isinstance(complaints, list) or not all(
            isinstance(item, dict)
            and isinstance(item.get("summary"), str)
            and isinstance(item.get("at"), str)
            for item in complaints
        ):
            raise RuntimeError("guest memory complaints are invalid")
        if not isinstance(habits, dict) or not all(
            isinstance(key, str)
            and isinstance(count, int)
            and not isinstance(count, bool)
            and count >= 0
            for key, count in habits.items()
        ):
            raise RuntimeError("guest memory consumption habits are invalid")
        return {
            "preferences": [item[:80] for item in preferences[:50]],
            "complaints": [
                {"summary": str(item["summary"])[:500], "at": str(item["at"])[:64]}
                for item in complaints[-20:]
            ],
            "consumption_habits": {
                key[:64]: count for key, count in list(habits.items())[:50]
            },
        }

    async def save(
        self,
        guest_id: str,
        *,
        preferences: list[str],
        complaints: list[dict[str, str]],
        consumption_habits: dict[str, int],
    ) -> None:
        """异步保存画像，避免同步数据库驱动阻塞事件循环。"""

        await asyncio.to_thread(
            self._save_sync,
            guest_id,
            preferences,
            complaints,
            consumption_habits,
        )

    def _save_sync(
        self,
        guest_id: str,
        preferences: list[str],
        complaints: list[dict[str, str]],
        consumption_habits: dict[str, int],
    ) -> None:
        profile = {
            "preferences": preferences,
            "complaints": complaints[-20:],
            "consumption_habits": consumption_habits,
        }
        encrypted_profile = (
            self.cipher.encrypt(json.dumps(profile, ensure_ascii=False).encode()).decode()
            if self.cipher
            else None
        )
        expires_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(
            days=self.retention_days
        )
        # 启用加密后清空旧 JSON 列，避免数据库中同时保留明文副本。
        plaintext = profile if self.cipher is None else {
            "preferences": [],
            "complaints": [],
            "consumption_habits": {},
        }
        values = (
            guest_id,
            json.dumps(plaintext["preferences"], ensure_ascii=False),
            json.dumps(plaintext["complaints"], ensure_ascii=False),
            json.dumps(plaintext["consumption_habits"], ensure_ascii=False),
            encrypted_profile,
            expires_at,
        )
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO guest_memories
                  (guest_id, preferences, complaints, consumption_habits,
                   encrypted_profile, consent_at, expires_at, deleted_at)
                VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(), %s, NULL)
                ON DUPLICATE KEY UPDATE
                  preferences=VALUES(preferences),
                  complaints=VALUES(complaints),
                  consumption_habits=VALUES(consumption_habits),
                  encrypted_profile=VALUES(encrypted_profile),
                  consent_at=UTC_TIMESTAMP(),
                  expires_at=VALUES(expires_at),
                  deleted_at=NULL
                """,
                values,
            )

    async def delete(self, guest_id: str) -> bool:
        """清空画像内容并记录删除时间，保留最小审计事实。"""

        return await asyncio.to_thread(self._delete_sync, guest_id)

    def _delete_sync(self, guest_id: str) -> bool:
        with self._connect() as connection, connection.cursor() as cursor:
            return (
                cursor.execute(
                    """
                    UPDATE guest_memories
                    SET preferences=JSON_ARRAY(), complaints=JSON_ARRAY(),
                        consumption_habits=JSON_OBJECT(), encrypted_profile=NULL,
                        deleted_at=UTC_TIMESTAMP()
                    WHERE guest_id=%s AND deleted_at IS NULL
                    """,
                    (guest_id,),
                )
                == 1
            )

    async def purge_expired(self) -> int:
        """物理删除超过保留期限的画像，并返回删除行数。"""

        return await asyncio.to_thread(self._purge_expired_sync)

    def _purge_expired_sync(self) -> int:
        with self._connect() as connection, connection.cursor() as cursor:
            return cursor.execute(
                """
                DELETE FROM guest_memories
                WHERE expires_at IS NOT NULL AND expires_at <= UTC_TIMESTAMP()
                """
            )

    async def ping(self) -> bool:
        """检查 MySQL 连通性，失败时返回 False。"""

        try:
            return await asyncio.to_thread(self._ping_sync)
        except Exception:
            return False

    def _ping_sync(self) -> bool:
        with self._connect() as connection:
            connection.ping(reconnect=True)
        return True
