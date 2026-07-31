"""命令行数据库迁移入口。"""

from __future__ import annotations

from app.core.config import settings
from app.core.state_manager import StateManager


def main() -> None:
    """应用当前数据库方言的全部未执行迁移并打印版本。"""

    state = StateManager(settings.state_database, auto_migrate=True)
    print(f"applied database migrations: {', '.join(state.schema_versions())}")


if __name__ == "__main__":
    main()
