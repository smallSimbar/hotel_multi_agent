"""集中读取环境变量，并在启动阶段拒绝不安全的生产配置。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env.local")


def project_path(value: str | Path) -> Path:
    """把相对路径稳定解析到项目根目录，避免启动目录影响数据加载。"""

    path = Path(value)
    return path if path.is_absolute() else BASE_DIR / path


@dataclass(frozen=True)
class Settings:
    """应用运行配置；字段默认值仅面向本地开发。"""

    environment: str = os.getenv("HOTEL_ENV", "development")
    process_role: str = os.getenv("HOTEL_PROCESS_ROLE", "api")
    database_path: Path = Path(os.getenv("HOTEL_DB_PATH", BASE_DIR / "data" / "hotel.db"))
    database_url: str = os.getenv("HOTEL_DATABASE_URL", "")
    auto_migrate: bool = os.getenv("HOTEL_AUTO_MIGRATE", "true").lower() == "true"
    pms_adapter: str = os.getenv("HOTEL_PMS_ADAPTER", "simulated").lower()
    pms_data_path: Path = project_path(
        os.getenv("HOTEL_PMS_DATA_PATH", "hotel_data")
    )
    pms_base_url: str = os.getenv("HOTEL_PMS_BASE_URL", "")
    pms_api_key: str = os.getenv("HOTEL_PMS_API_KEY", "")
    admin_token: str = os.getenv("HOTEL_ADMIN_TOKEN", "dev-admin-change-me")
    allow_legacy_admin_token: bool = (
        os.getenv("HOTEL_ALLOW_LEGACY_ADMIN_TOKEN", "true").lower() == "true"
    )
    admin_jwt_secret: str = os.getenv("HOTEL_ADMIN_JWT_SECRET", "")
    admin_jwt_issuer: str = os.getenv("HOTEL_ADMIN_JWT_ISSUER", "hotel-identity")
    admin_jwt_audience: str = os.getenv("HOTEL_ADMIN_JWT_AUDIENCE", "hotel-agent-admin")
    admin_rate_limit_per_minute: int = int(
        os.getenv("HOTEL_ADMIN_RATE_LIMIT_PER_MINUTE", "120")
    )
    action_adapter: str = os.getenv("HOTEL_ACTION_ADAPTER", "simulated")
    action_adapter_url: str = os.getenv("HOTEL_ACTION_ADAPTER_URL", "")
    action_adapter_api_key: str = os.getenv("HOTEL_ACTION_ADAPTER_API_KEY", "")
    log_level: str = os.getenv("HOTEL_LOG_LEVEL", "INFO")
    metrics_token: str = os.getenv("HOTEL_METRICS_TOKEN", "")
    readiness_cache_seconds: int = int(
        os.getenv("HOTEL_READINESS_CACHE_SECONDS", "60")
    )
    qdrant_url: str = os.getenv("HOTEL_QDRANT_URL", "http://127.0.0.1:6333")
    qdrant_collection: str = os.getenv(
        "HOTEL_QDRANT_COLLECTION", "hotel_knowledge_qwen_v1"
    )
    qdrant_alias: str = os.getenv("HOTEL_QDRANT_ALIAS", "hotel_knowledge_active")
    knowledge_sync_seconds: float = float(
        os.getenv("HOTEL_KNOWLEDGE_SYNC_SECONDS", "2")
    )
    short_memory_backend: str = os.getenv(
        "HOTEL_SHORT_MEMORY_BACKEND", "redis"
    ).lower()
    redis_url: str = os.getenv("HOTEL_REDIS_URL", "redis://127.0.0.1:6379/0")
    session_ttl_seconds: int = int(os.getenv("HOTEL_SESSION_TTL_SECONDS", "604800"))
    # 住客身份会话与对话记忆使用不同密钥和有效期，避免权限边界相互耦合。
    guest_session_secret: str = os.getenv(
        "HOTEL_GUEST_SESSION_SECRET", "dev-guest-session-secret-change-me"
    )
    guest_session_ttl_seconds: int = int(
        os.getenv("HOTEL_GUEST_SESSION_TTL_SECONDS", "14400")
    )
    guest_verification_rate_limit_per_minute: int = int(
        os.getenv("HOTEL_GUEST_VERIFICATION_RATE_LIMIT_PER_MINUTE", "10")
    )
    post_stay_memory_days: int = int(os.getenv("HOTEL_POST_STAY_MEMORY_DAYS", "7"))
    conversation_retention_days: int = int(
        os.getenv("HOTEL_CONVERSATION_RETENTION_DAYS", "30")
    )
    memory_retention_days: int = int(os.getenv("HOTEL_MEMORY_RETENTION_DAYS", "365"))
    memory_purge_interval_seconds: int = int(
        os.getenv("HOTEL_MEMORY_PURGE_INTERVAL_SECONDS", "86400")
    )
    memory_encryption_key: str = os.getenv("HOTEL_MEMORY_ENCRYPTION_KEY", "")
    require_memory_consent: bool = (
        os.getenv("HOTEL_REQUIRE_MEMORY_CONSENT", "true").lower() == "true"
    )
    timezone: str = os.getenv("HOTEL_TIMEZONE", "Asia/Shanghai")
    web_search_enabled: bool = os.getenv("HOTEL_WEB_SEARCH_ENABLED", "true").lower() == "true"
    hotel_market_address: str = os.getenv(
        "HOTEL_MARKET_ADDRESS",
        "长沙市天心区铁道学院附近（待配置酒店精确地址）",
    )
    event_horizon_days: int = int(os.getenv("HOTEL_EVENT_HORIZON_DAYS", "45"))
    event_scan_interval_seconds: int = int(
        os.getenv("HOTEL_EVENT_SCAN_INTERVAL_SECONDS", "7200")
    )
    event_max_price_uplift: float = float(
        os.getenv("HOTEL_EVENT_MAX_PRICE_UPLIFT", "0.30")
    )
    mysql_host: str = os.getenv("HOTEL_MYSQL_HOST", "127.0.0.1")
    mysql_port: int = int(os.getenv("HOTEL_MYSQL_PORT", "3306"))
    mysql_user: str = os.getenv("HOTEL_MYSQL_USER", "hotel_agent")
    mysql_password: str = os.getenv("HOTEL_MYSQL_PASSWORD", "hotel_agent_dev")
    mysql_database: str = os.getenv("HOTEL_MYSQL_DATABASE", "hotel_agent")
    dashscope_api_key: str = os.getenv("DASHSCOPE_API_KEY", "")
    dashscope_base_url: str = os.getenv(
        "DASHSCOPE_BASE_URL",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    chat_model: str = os.getenv("HOTEL_CHAT_MODEL", "qwen-plus")
    embedding_model: str = os.getenv("HOTEL_EMBEDDING_MODEL", "text-embedding-v4")
    embedding_dimensions: int = int(os.getenv("HOTEL_EMBEDDING_DIMENSIONS", "1024"))
    retrieval_score_threshold: float = float(
        os.getenv("HOTEL_RETRIEVAL_SCORE_THRESHOLD", "0.35")
    )
    tool_timeout_seconds: float = float(os.getenv("HOTEL_TOOL_TIMEOUT_SECONDS", "2"))
    tool_max_attempts: int = int(os.getenv("HOTEL_TOOL_MAX_ATTEMPTS", "2"))
    execution_poll_interval_seconds: float = float(
        os.getenv("HOTEL_EXECUTION_POLL_INTERVAL_SECONDS", "1")
    )
    execution_lease_seconds: int = int(
        os.getenv("HOTEL_EXECUTION_LEASE_SECONDS", "60")
    )
    execution_batch_size: int = int(os.getenv("HOTEL_EXECUTION_BATCH_SIZE", "20"))

    @property
    def state_database(self) -> Path | str:
        """优先返回数据库 URL，未配置时回退到本地 SQLite 文件。"""

        return self.database_url or self.database_path

    def __post_init__(self) -> None:
        """执行跨字段安全校验，避免生产环境误用开发默认值。"""

        if self.environment == "production" and self.admin_token == "dev-admin-change-me":
            raise RuntimeError("production requires a non-default HOTEL_ADMIN_TOKEN")
        if self.environment == "production" and self.mysql_password == "hotel_agent_dev":
            raise RuntimeError("production requires a non-default HOTEL_MYSQL_PASSWORD")
        if (
            self.environment == "production"
            and self.auto_migrate
            and self.process_role != "migration"
        ):
            raise RuntimeError("production requires HOTEL_AUTO_MIGRATE=false")
        if self.environment == "production" and self.allow_legacy_admin_token:
            raise RuntimeError("production requires HOTEL_ALLOW_LEGACY_ADMIN_TOKEN=false")
        if self.environment == "production" and len(self.admin_jwt_secret) < 32:
            raise RuntimeError("production requires a strong HOTEL_ADMIN_JWT_SECRET")
        if self.pms_adapter not in {"simulated", "http"}:
            raise RuntimeError("HOTEL_PMS_ADAPTER 必须是 simulated 或 http")
        if self.pms_adapter == "simulated" and not self.pms_data_path.is_dir():
            raise RuntimeError("HOTEL_PMS_DATA_PATH 必须指向有效的模拟 PMS 数据目录")
        if self.pms_adapter == "http" and not self.pms_base_url.startswith("https://"):
            raise RuntimeError("真实 PMS 适配器必须使用 HTTPS 地址")
        if self.pms_adapter == "http" and not self.pms_api_key:
            raise RuntimeError("真实 PMS 适配器必须配置 HOTEL_PMS_API_KEY")
        if self.environment == "production" and self.pms_adapter == "simulated":
            raise RuntimeError("生产环境必须连接真实 PMS 适配器")
        if self.action_adapter not in {"simulated", "http"}:
            raise RuntimeError("HOTEL_ACTION_ADAPTER 必须是 simulated 或 http")
        if self.environment == "production" and self.action_adapter == "simulated":
            raise RuntimeError("生产环境必须使用非模拟业务动作适配器")
        if self.action_adapter == "http" and not self.action_adapter_url.startswith(
            "https://"
        ):
            raise RuntimeError("HTTP action adapter requires an HTTPS URL")
        if self.action_adapter == "http" and not self.action_adapter_api_key:
            raise RuntimeError("HTTP action adapter requires HOTEL_ACTION_ADAPTER_API_KEY")
        if not 0 < self.tool_timeout_seconds <= 30:
            raise RuntimeError("HOTEL_TOOL_TIMEOUT_SECONDS must be between 0 and 30")
        if not 1 <= self.tool_max_attempts <= 5:
            raise RuntimeError("HOTEL_TOOL_MAX_ATTEMPTS must be between 1 and 5")
        if self.execution_poll_interval_seconds <= 0:
            raise RuntimeError("HOTEL_EXECUTION_POLL_INTERVAL_SECONDS must be greater than zero")
        if self.execution_lease_seconds <= self.tool_timeout_seconds + 5:
            raise RuntimeError(
                "HOTEL_EXECUTION_LEASE_SECONDS must exceed the action timeout by 5 seconds"
            )
        if not 1 <= self.execution_batch_size <= 100:
            raise RuntimeError("HOTEL_EXECUTION_BATCH_SIZE must be between 1 and 100")
        if self.environment == "production" and not self.memory_encryption_key:
            raise RuntimeError("production requires HOTEL_MEMORY_ENCRYPTION_KEY")
        if not 1 <= self.memory_retention_days <= 3650:
            raise RuntimeError("HOTEL_MEMORY_RETENTION_DAYS must be between 1 and 3650")
        if not 0 <= self.post_stay_memory_days <= 30:
            raise RuntimeError("HOTEL_POST_STAY_MEMORY_DAYS must be between 0 and 30")
        if not 1 <= self.conversation_retention_days <= 90:
            raise RuntimeError("HOTEL_CONVERSATION_RETENTION_DAYS must be between 1 and 90")
        if 0 < self.memory_purge_interval_seconds < 300:
            raise RuntimeError(
                "HOTEL_MEMORY_PURGE_INTERVAL_SECONDS must be zero or at least 300"
            )
        if self.environment == "production" and len(self.metrics_token) < 24:
            raise RuntimeError("production requires a strong HOTEL_METRICS_TOKEN")
        if self.short_memory_backend not in {"redis", "memory"}:
            raise RuntimeError("HOTEL_SHORT_MEMORY_BACKEND must be redis or memory")
        if self.knowledge_sync_seconds <= 0:
            raise RuntimeError("HOTEL_KNOWLEDGE_SYNC_SECONDS must be greater than zero")
        if not 1 <= self.event_horizon_days <= 90:
            raise RuntimeError("HOTEL_EVENT_HORIZON_DAYS must be between 1 and 90")
        if self.event_scan_interval_seconds < 0:
            raise RuntimeError("HOTEL_EVENT_SCAN_INTERVAL_SECONDS cannot be negative")
        if not 0 <= self.event_max_price_uplift <= 0.5:
            raise RuntimeError("HOTEL_EVENT_MAX_PRICE_UPLIFT must be between 0 and 0.5")
        if self.environment == "production" and self.short_memory_backend != "redis":
            raise RuntimeError("production requires Redis short memory")
        if not 300 <= self.guest_session_ttl_seconds <= 86400:
            raise RuntimeError("HOTEL_GUEST_SESSION_TTL_SECONDS must be between 300 and 86400")
        if not 1 <= self.guest_verification_rate_limit_per_minute <= 120:
            raise RuntimeError(
                "HOTEL_GUEST_VERIFICATION_RATE_LIMIT_PER_MINUTE must be between 1 and 120"
            )
        if self.environment == "production" and (
            len(self.guest_session_secret) < 32
            or self.guest_session_secret == "dev-guest-session-secret-change-me"
        ):
            raise RuntimeError("production requires a strong HOTEL_GUEST_SESSION_SECRET")


settings = Settings()
