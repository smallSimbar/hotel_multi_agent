"""业务状态仓库：兼容 SQLite/MySQL，并管理迁移、审批、执行和审计。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import pymysql
from pydantic import BaseModel, Field
from pymysql.cursors import DictCursor

from app.core.config import BASE_DIR
from app.core.observability import get_trace_id


class Intent(StrEnum):
    """系统支持的业务意图。"""

    PMS = "pms"
    ROOM_SERVICE = "room_service"
    FACILITY = "facility"
    COMPLAINT = "complaint"
    INVOICE = "invoice"
    FAQ = "faq"


class ResultStatus(StrEnum):
    """Agent 或聚合响应的业务状态。"""

    COMPLETED = "completed"
    NEEDS_APPROVAL = "needs_approval"
    DEGRADED = "degraded"
    REFUSED = "refused"


class ApprovalStatus(StrEnum):
    """人工审批状态。"""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ExecutionStatus(StrEnum):
    """审批后任务的可靠执行状态。"""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ChatRequest(BaseModel):
    """住客对话请求及其幂等键、业务上下文。"""

    session_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    message: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=8, max_length=128)
    context: dict[str, str] = Field(default_factory=dict)


class Source(BaseModel):
    """回答引用的知识库或网页来源。"""

    id: str
    title: str
    section: str
    url: str | None = None


class AgentResult(BaseModel):
    """单个 Agent 的标准输出。"""

    intent: Intent
    agent: str
    status: ResultStatus
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    sources: list[Source] = Field(default_factory=list)
    approval_id: str | None = None
    # Skill 身份与版本进入响应和审计，便于回溯某次业务行为使用的能力定义。
    skill_id: str | None = None
    skill_version: str | None = None


class ChatResponse(BaseModel):
    """一次对话请求的聚合响应。"""

    request_id: str
    session_id: str
    status: ResultStatus
    results: list[AgentResult]
    human_handoff: bool = False


class ApprovalDecision(BaseModel):
    """管理员提交的审批决定；操作人最终以认证身份为准。"""

    decision: str = Field(pattern=r"^(approved|rejected)$")
    reason: str = Field(min_length=2, max_length=500)
    operator: str | None = Field(default=None, min_length=2, max_length=80)


class RetentionPolicyUpdate(BaseModel):
    """管理员可调整的脱敏对话保留上限。"""

    conversation_retention_days: int = Field(ge=1, le=90)


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


class StateManager:
    """封装数据库方言差异，并提供原子业务状态操作。"""

    def __init__(self, target: Path | str, *, auto_migrate: bool = True) -> None:
        self._lock = threading.Lock()
        self.dialect, self.connection_config = self._parse_target(target)
        if self.dialect == "sqlite":
            path = Path(self.connection_config["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
        if auto_migrate:
            self.migrate()
        else:
            self.verify_schema()

    def _parse_target(self, target: Path | str) -> tuple[str, dict[str, Any]]:
        """解析本地路径或数据库 URL，拒绝未支持的数据库方言。"""

        if isinstance(target, Path):
            return "sqlite", {"path": str(target)}
        if "://" not in target:
            return "sqlite", {"path": target}
        parsed = urlparse(target)
        if parsed.scheme == "sqlite":
            path = unquote(parsed.path)
            if parsed.netloc:
                path = f"//{parsed.netloc}{path}"
            if path.startswith("/") and len(path) > 2 and path[2] == ":":
                path = path[1:]
            return "sqlite", {"path": path}
        if parsed.scheme in {"mysql", "mysql+pymysql"}:
            return "mysql", {
                "host": parsed.hostname or "127.0.0.1",
                "port": parsed.port or 3306,
                "user": unquote(parsed.username or ""),
                "password": unquote(parsed.password or ""),
                "database": parsed.path.lstrip("/"),
            }
        raise ValueError(f"unsupported database URL scheme: {parsed.scheme}")

    def _sqlite_connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.connection_config["path"], timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def _mysql_connect(self) -> pymysql.Connection[DictCursor]:
        return pymysql.connect(
            **self.connection_config,
            charset="utf8mb4",
            cursorclass=DictCursor,
            connect_timeout=5,
            autocommit=False,
        )

    def _query(self, sql: str) -> str:
        return sql if self.dialect == "sqlite" else sql.replace("?", "%s")

    def _read_all(
        self, sql: str, params: Sequence[object] = ()
    ) -> list[dict[str, Any]]:
        query = self._query(sql)
        if self.dialect == "sqlite":
            with self._sqlite_connect() as db:
                rows = db.execute(query, params).fetchall()
                return [dict(row) for row in rows]
        mysql_db = self._mysql_connect()
        try:
            cursor = mysql_db.cursor()
            try:
                cursor.execute(query, params)
                return list(cursor.fetchall())
            finally:
                cursor.close()
        finally:
            mysql_db.close()

    def _read_one(
        self, sql: str, params: Sequence[object] = ()
    ) -> dict[str, Any] | None:
        rows = self._read_all(sql, params)
        return rows[0] if rows else None

    def _write(self, sql: str, params: Sequence[object] = ()) -> int:
        query = self._query(sql)
        if self.dialect == "sqlite":
            with self._sqlite_connect() as db:
                sqlite_cursor = db.execute(query, params)
                return sqlite_cursor.rowcount
        mysql_db = self._mysql_connect()
        try:
            mysql_cursor = mysql_db.cursor()
            try:
                mysql_cursor.execute(query, params)
                mysql_db.commit()
                return mysql_cursor.rowcount
            finally:
                mysql_cursor.close()
        finally:
            mysql_db.close()

    def migrate(self) -> None:
        """按文件名顺序应用未执行迁移，并兼容早期 SQLite 表结构。"""

        with self._lock:
            self._ensure_migration_table()
            applied = {
                row["version"]
                for row in self._read_all("SELECT version FROM schema_migrations")
            }
            migration_dir = BASE_DIR / "migrations" / self.dialect
            for path in sorted(migration_dir.glob("*.sql")):
                version = path.stem.split("_", maxsplit=1)[0]
                if version in applied:
                    continue
                self._apply_migration(version, path.read_text(encoding="utf-8"))
            self._upgrade_legacy_schema()

    def _ensure_migration_table(self) -> None:
        if self.dialect == "sqlite":
            with self._sqlite_connect() as db:
                db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                      version TEXT PRIMARY KEY,
                      applied_at TEXT NOT NULL
                    )
                    """
                )
            return
        mysql_db = self._mysql_connect()
        try:
            cursor = mysql_db.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                  version VARCHAR(32) PRIMARY KEY,
                  applied_at VARCHAR(40) NOT NULL
                ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
                """
            )
            mysql_db.commit()
            cursor.close()
        finally:
            mysql_db.close()

    def _apply_migration(self, version: str, script: str) -> None:
        """在单个数据库事务中执行一个迁移版本。"""

        statements = [statement.strip() for statement in script.split(";") if statement.strip()]
        if self.dialect == "sqlite":
            with self._sqlite_connect() as db:
                for statement in statements:
                    db.execute(statement)
                db.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (version, now_iso()),
                )
            return
        mysql_db = self._mysql_connect()
        cursor = mysql_db.cursor()
        try:
            try:
                for statement in statements:
                    cursor.execute(statement)
                cursor.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (%s, %s)",
                    (version, now_iso()),
                )
                mysql_db.commit()
            except Exception:
                mysql_db.rollback()
                raise
        finally:
            cursor.close()
            mysql_db.close()

    def _upgrade_legacy_schema(self) -> None:
        """按字段存在性补齐旧表，兼容不支持 ADD COLUMN IF NOT EXISTS 的数据库。"""

        if self.dialect == "sqlite":
            columns = {
                row["name"] for row in self._read_all("PRAGMA table_info(approvals)")
            }
            if "updated_at" not in columns:
                self._write("ALTER TABLE approvals ADD COLUMN updated_at TEXT")
                self._write(
                    "UPDATE approvals SET updated_at=COALESCE(decided_at, created_at)"
                )
            return
        row = self._read_one(
            """
            SELECT COUNT(*) AS count
            FROM information_schema.columns
            WHERE table_schema=? AND table_name='approvals' AND column_name='updated_at'
            """,
            (self.connection_config["database"],),
        )
        if row and int(row["count"]) == 0:
            self._write("ALTER TABLE approvals ADD COLUMN updated_at VARCHAR(40)")
            self._write(
                "UPDATE approvals SET updated_at=COALESCE(decided_at, created_at)"
            )
        guest_columns = {
            "encrypted_profile": "LONGTEXT",
            "consent_at": "DATETIME(6)",
            "expires_at": "DATETIME(6)",
            "deleted_at": "DATETIME(6)",
        }
        for column, definition in guest_columns.items():
            row = self._read_one(
                """
                SELECT COUNT(*) AS count
                FROM information_schema.columns
                WHERE table_schema=? AND table_name='guest_memories'
                  AND column_name=?
                """,
                (self.connection_config["database"], column),
            )
            if row and int(row["count"]) == 0:
                self._write(
                    f"ALTER TABLE guest_memories ADD COLUMN {column} {definition}"
                )

    def verify_schema(self) -> None:
        """生产启动时只校验迁移，不隐式修改数据库。"""

        try:
            rows = self._read_all("SELECT version FROM schema_migrations")
        except Exception as exc:
            raise RuntimeError(
                "database schema is missing; run `python -m app.storage.migrate`"
            ) from exc
        available = {
            path.stem.split("_", maxsplit=1)[0]
            for path in (BASE_DIR / "migrations" / self.dialect).glob("*.sql")
        }
        applied = {row["version"] for row in rows}
        missing = sorted(available - applied)
        if missing:
            raise RuntimeError(
                f"database migrations are pending ({', '.join(missing)}); "
                "run `python -m app.storage.migrate`"
            )

    def schema_versions(self) -> list[str]:
        return [
            str(row["version"])
            for row in self._read_all(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ]

    def audit(self, request_id: str, event_type: str, detail: dict[str, Any]) -> None:
        """写入结构化审计，并自动附带当前 trace ID。"""

        trace_id = get_trace_id()
        audited_detail = detail | ({"trace_id": trace_id} if trace_id else {})
        self._write(
            """
            INSERT INTO audit_events
              (id, request_id, event_type, detail, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex,
                request_id,
                event_type,
                json.dumps(audited_detail, ensure_ascii=False),
                now_iso(),
            ),
        )

    def create_approval(self, request_id: str, action: str, payload: dict[str, Any]) -> str:
        """为高风险动作创建待审批记录。"""

        approval_id = uuid.uuid4().hex
        timestamp = now_iso()
        self._write(
            """
            INSERT INTO approvals
              (id, request_id, action, payload, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                approval_id,
                request_id,
                action,
                json.dumps(payload, ensure_ascii=False),
                timestamp,
                timestamp,
            ),
        )
        return approval_id

    def list_approvals(self) -> list[dict[str, Any]]:
        rows = self._read_all("SELECT * FROM approvals ORDER BY created_at DESC")
        return [row | {"payload": json.loads(row["payload"])} for row in rows]

    def create_service_task(
        self,
        *,
        task_id: str,
        request_id: str,
        session_id: str,
        category: str,
        summary: str,
        status: str,
        payload: dict[str, Any],
    ) -> None:
        """持久化普通酒店服务任务，便于运营后台统一跟进。"""

        timestamp = now_iso()
        serialized = json.dumps(payload, ensure_ascii=False)
        if self.dialect == "sqlite":
            self._write(
                """
                INSERT OR IGNORE INTO service_tasks
                  (id, request_id, session_id, category, summary, status,
                   payload, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    request_id,
                    session_id,
                    category,
                    summary,
                    status,
                    serialized,
                    timestamp,
                    timestamp,
                ),
            )
            return
        self._write(
            """
            INSERT IGNORE INTO service_tasks
              (id, request_id, session_id, category, summary, status,
               payload, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                request_id,
                session_id,
                category,
                summary,
                status,
                serialized,
                timestamp,
                timestamp,
            ),
        )

    def list_service_tasks(self, limit: int = 100) -> list[dict[str, Any]]:
        """按创建时间倒序返回普通服务任务。"""

        rows = self._read_all(
            "SELECT * FROM service_tasks ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [row | {"payload": json.loads(row["payload"])} for row in rows]

    def upsert_market_event(self, event: dict[str, Any]) -> None:
        """按稳定事件 ID 保存最新判断，同时保留首次发现时间。"""

        timestamp = now_iso()
        values = (
            event["event_id"],
            event["title"],
            event["event_type"],
            event["start_date"],
            event.get("end_date"),
            event["venue"],
            event.get("address", ""),
            event["proximity_band"],
            event["distance_note"],
            event["impact_score"],
            event["source_confidence"],
            event["popularity_score"],
            json.dumps(event["evidence"], ensure_ascii=False),
            json.dumps(event.get("warnings", []), ensure_ascii=False),
            timestamp,
            timestamp,
        )
        if self.dialect == "sqlite":
            self._write(
                """
                INSERT INTO market_events
                  (event_id, title, event_type, start_date, end_date, venue, address,
                   proximity_band, distance_note, impact_score, source_confidence,
                   popularity_score, evidence, warnings, first_seen_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                  title=excluded.title, event_type=excluded.event_type,
                  start_date=excluded.start_date, end_date=excluded.end_date,
                  venue=excluded.venue, address=excluded.address,
                  proximity_band=excluded.proximity_band,
                  distance_note=excluded.distance_note,
                  impact_score=excluded.impact_score,
                  source_confidence=excluded.source_confidence,
                  popularity_score=excluded.popularity_score,
                  evidence=excluded.evidence, warnings=excluded.warnings,
                  last_seen_at=excluded.last_seen_at
                """,
                values,
            )
            return
        self._write(
            """
            INSERT INTO market_events
              (event_id, title, event_type, start_date, end_date, venue, address,
               proximity_band, distance_note, impact_score, source_confidence,
               popularity_score, evidence, warnings, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON DUPLICATE KEY UPDATE
              title=VALUES(title), event_type=VALUES(event_type),
              start_date=VALUES(start_date), end_date=VALUES(end_date),
              venue=VALUES(venue), address=VALUES(address),
              proximity_band=VALUES(proximity_band),
              distance_note=VALUES(distance_note),
              impact_score=VALUES(impact_score),
              source_confidence=VALUES(source_confidence),
              popularity_score=VALUES(popularity_score),
              evidence=VALUES(evidence), warnings=VALUES(warnings),
              last_seen_at=VALUES(last_seen_at)
            """,
            values,
        )

    def list_market_events(self, limit: int = 100) -> list[dict[str, Any]]:
        """返回最近活动日期的本地事件及原始证据链接。"""

        rows = self._read_all(
            """
            SELECT * FROM market_events
            ORDER BY start_date ASC, impact_score DESC LIMIT ?
            """,
            (limit,),
        )
        return [
            row
            | {
                "evidence": json.loads(row["evidence"]),
                "warnings": json.loads(row["warnings"]),
            }
            for row in rows
        ]

    def upsert_price_recommendation(self, recommendation: dict[str, Any]) -> None:
        """幂等保存建议，同一事件、入住日和房型只保留最新计算。"""

        identity = (
            f"{recommendation['event_id']}|{recommendation['stay_date']}|"
            f"{recommendation['room_type_code']}"
        )
        recommendation_id = hashlib.sha256(identity.encode()).hexdigest()
        timestamp = now_iso()
        existing = self._read_one(
            """
            SELECT status, suggested_rate, published_at, published_by, publish_result
            FROM price_recommendations
            WHERE event_id=? AND stay_date=? AND room_type_code=?
            """,
            (
                recommendation["event_id"],
                recommendation["stay_date"],
                recommendation["room_type_code"],
            ),
        )
        preserve_publication = bool(
            existing
            and existing["status"] == "published"
            and float(existing["suggested_rate"])
            == float(recommendation["suggested_rate"])
        )
        values = (
            recommendation_id,
            recommendation["event_id"],
            recommendation["event_title"],
            recommendation["stay_date"],
            recommendation["room_type_code"],
            recommendation["room_type_name"],
            recommendation["standard_rate"],
            recommendation["suggested_rate"],
            recommendation["currency"],
            recommendation["occupancy_rate"],
            recommendation["adjustment_percent"],
            recommendation["confidence"],
            recommendation["reason"],
            json.dumps(recommendation.get("warnings", []), ensure_ascii=False),
            "published" if preserve_publication else "proposed",
            existing.get("published_at") if preserve_publication and existing else None,
            existing.get("published_by") if preserve_publication and existing else None,
            existing.get("publish_result") if preserve_publication and existing else None,
            timestamp,
            timestamp,
        )
        if self.dialect == "sqlite":
            self._write(
                """
                INSERT INTO price_recommendations
                  (id, event_id, event_title, stay_date, room_type_code,
                   room_type_name, standard_rate, suggested_rate, currency,
                   occupancy_rate, adjustment_percent, confidence, reason,
                   warnings, status, published_at, published_by, publish_result,
                   created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id, stay_date, room_type_code) DO UPDATE SET
                  event_title=excluded.event_title,
                  room_type_name=excluded.room_type_name,
                  standard_rate=excluded.standard_rate,
                  suggested_rate=excluded.suggested_rate,
                  currency=excluded.currency,
                  occupancy_rate=excluded.occupancy_rate,
                  adjustment_percent=excluded.adjustment_percent,
                  confidence=excluded.confidence, reason=excluded.reason,
                  warnings=excluded.warnings, status=excluded.status,
                  published_at=excluded.published_at,
                  published_by=excluded.published_by,
                  publish_result=excluded.publish_result,
                  updated_at=excluded.updated_at
                """,
                values,
            )
            return
        self._write(
            """
            INSERT INTO price_recommendations
              (id, event_id, event_title, stay_date, room_type_code,
               room_type_name, standard_rate, suggested_rate, currency,
               occupancy_rate, adjustment_percent, confidence, reason,
               warnings, status, published_at, published_by, publish_result,
               created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON DUPLICATE KEY UPDATE
              event_title=VALUES(event_title),
              room_type_name=VALUES(room_type_name),
              standard_rate=VALUES(standard_rate),
              suggested_rate=VALUES(suggested_rate),
              currency=VALUES(currency),
              occupancy_rate=VALUES(occupancy_rate),
              adjustment_percent=VALUES(adjustment_percent),
              confidence=VALUES(confidence), reason=VALUES(reason),
              warnings=VALUES(warnings), status=VALUES(status),
              published_at=VALUES(published_at),
              published_by=VALUES(published_by),
              publish_result=VALUES(publish_result),
              updated_at=VALUES(updated_at)
            """,
            values,
        )

    def list_price_recommendations(self, limit: int = 200) -> list[dict[str, Any]]:
        """按入住日返回全部建议及其发布状态。"""

        rows = self._read_all(
            """
            SELECT * FROM price_recommendations
            ORDER BY stay_date ASC, room_type_code ASC LIMIT ?
            """,
            (limit,),
        )
        return [self._deserialize_price_recommendation(row) for row in rows]

    def get_price_recommendation(
        self, recommendation_id: str
    ) -> dict[str, Any] | None:
        """按 ID 读取单条建议。"""

        row = self._read_one(
            "SELECT * FROM price_recommendations WHERE id=?",
            (recommendation_id,),
        )
        return self._deserialize_price_recommendation(row) if row else None

    def get_price_recommendations(
        self,
        recommendation_ids: Sequence[str],
        *,
        only_proposed: bool = False,
    ) -> list[dict[str, Any]]:
        """读取一次发布所指定的建议集合，不接受空集合。"""

        unique_ids = list(dict.fromkeys(recommendation_ids))
        if not unique_ids:
            return []
        placeholders = ", ".join("?" for _ in unique_ids)
        status_clause = " AND status='proposed'" if only_proposed else ""
        rows = self._read_all(
            f"""
            SELECT * FROM price_recommendations
            WHERE id IN ({placeholders}){status_clause}
            ORDER BY stay_date, room_type_code
            """,
            unique_ids,
        )
        return [self._deserialize_price_recommendation(row) for row in rows]

    def update_price_recommendation(
        self,
        recommendation_id: str,
        suggested_rate: float,
    ) -> bool:
        """保存经理修改价；已发布建议修改后重新回到待发布状态。"""

        row = self._read_one(
            """
            SELECT standard_rate FROM price_recommendations WHERE id=?
            """,
            (recommendation_id,),
        )
        if row is None:
            return False
        standard_rate = float(row["standard_rate"])
        adjustment = (suggested_rate / standard_rate) - 1
        return (
            self._write(
                """
                UPDATE price_recommendations
                SET suggested_rate=?, adjustment_percent=?, status='proposed',
                    published_at=NULL, published_by=NULL, publish_result=NULL,
                    updated_at=?
                WHERE id=?
                """,
                (
                    suggested_rate,
                    round(adjustment, 3),
                    now_iso(),
                    recommendation_id,
                ),
            )
            == 1
        )

    def mark_price_recommendations_published(
        self,
        recommendation_ids: Sequence[str],
        *,
        operator: str,
        publish_result: dict[str, Any],
    ) -> int:
        """在 PMS 成功返回后批量标记发布状态和回执。"""

        unique_ids = list(dict.fromkeys(recommendation_ids))
        if not unique_ids:
            return 0
        placeholders = ", ".join("?" for _ in unique_ids)
        timestamp = now_iso()
        return self._write(
            f"""
            UPDATE price_recommendations
            SET status='published', published_at=?, published_by=?,
                publish_result=?, updated_at=?
            WHERE id IN ({placeholders}) AND status='proposed'
            """,
            (
                timestamp,
                operator,
                json.dumps(publish_result, ensure_ascii=False),
                timestamp,
                *unique_ids,
            ),
        )

    def _deserialize_price_recommendation(
        self, row: dict[str, Any]
    ) -> dict[str, Any]:
        publish_result = row.get("publish_result")
        return row | {
            "warnings": json.loads(row["warnings"]),
            "publish_result": json.loads(publish_result) if publish_result else None,
        }

    def decide_approval(
        self, approval_id: str, decision: str, reason: str, operator: str
    ) -> bool:
        return (
            self._write(
                """
                UPDATE approvals
                SET status=?, reason=?, operator=?, decided_at=?, updated_at=?
                WHERE id=? AND status='pending'
                """,
                (decision, reason, operator, now_iso(), now_iso(), approval_id),
            )
            == 1
        )

    def decide_and_enqueue(
        self,
        approval_id: str,
        decision: str,
        reason: str,
        operator: str,
        max_attempts: int,
    ) -> tuple[bool, str | None]:
        """原子提交审批；批准时在同一事务创建执行任务。"""

        if self.dialect == "sqlite":
            return self._decide_and_enqueue_sqlite(
                approval_id, decision, reason, operator, max_attempts
            )
        return self._decide_and_enqueue_mysql(
            approval_id, decision, reason, operator, max_attempts
        )

    def _decide_and_enqueue_sqlite(
        self,
        approval_id: str,
        decision: str,
        reason: str,
        operator: str,
        max_attempts: int,
    ) -> tuple[bool, str | None]:
        with self._lock, self._sqlite_connect() as db:
            db.execute("BEGIN IMMEDIATE")
            approval = db.execute(
                "SELECT * FROM approvals WHERE id=? AND status='pending'",
                (approval_id,),
            ).fetchone()
            if approval is None:
                return False, None
            timestamp = now_iso()
            db.execute(
                """
                UPDATE approvals
                SET status=?, reason=?, operator=?, decided_at=?, updated_at=?
                WHERE id=?
                """,
                (decision, reason, operator, timestamp, timestamp, approval_id),
            )
            if decision != ApprovalStatus.APPROVED:
                return True, None
            execution_id = uuid.uuid4().hex
            db.execute(
                """
                INSERT INTO execution_jobs
                  (id, approval_id, request_id, action, payload, status,
                   max_attempts, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?)
                """,
                (
                    execution_id,
                    approval_id,
                    approval["request_id"],
                    approval["action"],
                    approval["payload"],
                    max_attempts,
                    timestamp,
                    timestamp,
                ),
            )
            return True, execution_id

    def _decide_and_enqueue_mysql(
        self,
        approval_id: str,
        decision: str,
        reason: str,
        operator: str,
        max_attempts: int,
    ) -> tuple[bool, str | None]:
        with self._lock:
            db = self._mysql_connect()
            cursor = db.cursor()
            try:
                cursor.execute(
                    "SELECT * FROM approvals WHERE id=%s AND status='pending' FOR UPDATE",
                    (approval_id,),
                )
                approval = cursor.fetchone()
                if approval is None:
                    db.rollback()
                    return False, None
                timestamp = now_iso()
                cursor.execute(
                    """
                    UPDATE approvals
                    SET status=%s, reason=%s, operator=%s, decided_at=%s, updated_at=%s
                    WHERE id=%s
                    """,
                    (decision, reason, operator, timestamp, timestamp, approval_id),
                )
                execution_id: str | None = None
                if decision == ApprovalStatus.APPROVED:
                    execution_id = uuid.uuid4().hex
                    cursor.execute(
                        """
                        INSERT INTO execution_jobs
                          (id, approval_id, request_id, action, payload, status,
                           max_attempts, created_at, updated_at)
                        VALUES (%s, %s, %s, %s, %s, 'queued', %s, %s, %s)
                        """,
                        (
                            execution_id,
                            approval_id,
                            approval["request_id"],
                            approval["action"],
                            approval["payload"],
                            max_attempts,
                            timestamp,
                            timestamp,
                        ),
                    )
                db.commit()
                return True, execution_id
            except Exception:
                db.rollback()
                raise
            finally:
                cursor.close()
                db.close()

    def get_execution(self, execution_id: str) -> dict[str, Any] | None:
        row = self._read_one("SELECT * FROM execution_jobs WHERE id=?", (execution_id,))
        return self._deserialize_execution(row) if row else None

    def list_executions(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._read_all(
            "SELECT * FROM execution_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [self._deserialize_execution(row) for row in rows]

    def queued_execution_ids(self, limit: int = 20) -> list[str]:
        """返回等待执行的任务 ID；真正的并发互斥由 claim_execution 保证。"""

        return [
            str(row["id"])
            for row in self._read_all(
                """
                SELECT id FROM execution_jobs
                WHERE status='queued'
                ORDER BY created_at
                LIMIT ?
                """,
                (limit,),
            )
        ]

    def recover_stale_executions(self, lease_seconds: int) -> int:
        """回收 Worker 崩溃后遗留的运行中任务，耗尽次数时标记失败。"""

        cutoff = (datetime.now(UTC) - timedelta(seconds=lease_seconds)).isoformat()
        timestamp = now_iso()
        return self._write(
            """
            UPDATE execution_jobs
            SET status=CASE WHEN attempts < max_attempts THEN 'queued' ELSE 'failed' END,
                last_error='worker_lease_expired',
                lease_token=NULL,
                completed_at=CASE WHEN attempts >= max_attempts THEN ? ELSE NULL END,
                updated_at=?
            WHERE status='running' AND started_at < ?
            """,
            (timestamp, timestamp, cutoff),
        )

    def claim_execution(self, execution_id: str) -> dict[str, Any] | None:
        """以条件更新方式认领任务，防止多个执行器重复处理。"""

        timestamp = now_iso()
        lease_token = uuid.uuid4().hex
        with self._lock:
            updated = self._write(
                """
                UPDATE execution_jobs
                SET status='running', attempts=attempts+1,
                    started_at=?, updated_at=?, last_error=NULL, lease_token=?
                WHERE id=? AND status='queued' AND attempts < max_attempts
                """,
                (timestamp, timestamp, lease_token, execution_id),
            )
        return self.get_execution(execution_id) if updated == 1 else None

    def complete_execution(
        self,
        execution_id: str,
        result: dict[str, Any],
        lease_token: str,
    ) -> bool:
        """仅允许当前租约持有者保存外部结果并标记成功。"""

        timestamp = now_iso()
        return (
            self._write(
                """
                UPDATE execution_jobs
                SET status='succeeded', result=?, completed_at=?, updated_at=?,
                    lease_token=NULL
                WHERE id=? AND status='running' AND lease_token=?
                """,
                (
                    json.dumps(result, ensure_ascii=False),
                    timestamp,
                    timestamp,
                    execution_id,
                    lease_token,
                ),
            )
            == 1
        )

    def fail_execution(
        self,
        execution_id: str,
        error: str,
        lease_token: str,
    ) -> bool:
        """当前租约记录失败；未耗尽次数时重新排队，否则终止。"""

        job = self.get_execution(execution_id)
        if (
            not job
            or job["status"] != ExecutionStatus.RUNNING
            or job.get("lease_token") != lease_token
        ):
            return False
        exhausted = int(job["attempts"]) >= int(job["max_attempts"])
        status = ExecutionStatus.FAILED if exhausted else ExecutionStatus.QUEUED
        return (
            self._write(
                """
                UPDATE execution_jobs
                SET status=?, last_error=?, updated_at=?,
                    lease_token=NULL,
                    completed_at=CASE WHEN ?='failed' THEN ? ELSE NULL END
                WHERE id=? AND status='running' AND lease_token=?
                """,
                (
                    status.value,
                    error[:1000],
                    now_iso(),
                    status.value,
                    now_iso(),
                    execution_id,
                    lease_token,
                ),
            )
            == 1
        )

    def retry_execution(self, execution_id: str) -> bool:
        """把终止失败任务重置为可执行状态，成功任务不可重放。"""

        return (
            self._write(
                """
                UPDATE execution_jobs
                SET status='queued', attempts=0, last_error=NULL,
                    completed_at=NULL, updated_at=?, lease_token=NULL
                WHERE id=? AND status='failed'
                """,
                (now_iso(), execution_id),
            )
            == 1
        )

    def _deserialize_execution(self, row: dict[str, Any]) -> dict[str, Any]:
        result = row.get("result")
        return row | {
            "payload": json.loads(row["payload"]),
            "result": json.loads(result) if result else None,
        }

    def get_idempotent(self, key: str) -> dict[str, Any] | None:
        """读取已完成请求的缓存响应。"""

        row = self._read_one("SELECT result FROM idempotency WHERE `key`=?", (key,))
        return json.loads(row["result"]) if row else None

    def put_idempotent(self, key: str, result: dict[str, Any]) -> None:
        """首次写入幂等响应，重复键保持原结果不被覆盖。"""

        payload = json.dumps(result, ensure_ascii=False)
        if self.dialect == "sqlite":
            self._write(
                "INSERT OR IGNORE INTO idempotency (`key`, result, created_at) VALUES (?, ?, ?)",
                (key, payload, now_iso()),
            )
        else:
            self._write(
                """
                INSERT IGNORE INTO idempotency (`key`, result, created_at)
                VALUES (?, ?, ?)
                """,
                (key, payload, now_iso()),
            )

    def audit_events(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._read_all(
            "SELECT * FROM audit_events ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [row | {"detail": json.loads(row["detail"])} for row in rows]

    def update_session(self, session_id: str, state: dict[str, Any]) -> None:
        payload = json.dumps(state, ensure_ascii=False)
        if self.dialect == "sqlite":
            self._write(
                """
                INSERT INTO session_state (session_id, state, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                  state=excluded.state, updated_at=excluded.updated_at
                """,
                (session_id, payload, now_iso()),
            )
        else:
            self._write(
                """
                INSERT INTO session_state (session_id, state, updated_at)
                VALUES (?, ?, ?)
                ON DUPLICATE KEY UPDATE
                  state=VALUES(state), updated_at=VALUES(updated_at)
                """,
                (session_id, payload, now_iso()),
            )

    def get_setting(self, key: str) -> str | None:
        """读取管理员维护的运行策略值。"""

        row = self._read_one("SELECT value FROM system_settings WHERE `key`=?", (key,))
        return str(row["value"]) if row else None

    def put_setting(self, key: str, value: str, operator: str) -> None:
        """保存运行策略，并记录最后修改人和时间。"""

        if self.dialect == "sqlite":
            self._write(
                """
                INSERT INTO system_settings (`key`, value, updated_by, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(`key`) DO UPDATE SET
                  value=excluded.value,
                  updated_by=excluded.updated_by,
                  updated_at=excluded.updated_at
                """,
                (key, value, operator, now_iso()),
            )
        else:
            self._write(
                """
                INSERT INTO system_settings (`key`, value, updated_by, updated_at)
                VALUES (?, ?, ?, ?)
                ON DUPLICATE KEY UPDATE
                  value=VALUES(value),
                  updated_by=VALUES(updated_by),
                  updated_at=VALUES(updated_at)
                """,
                (key, value, operator, now_iso()),
            )
