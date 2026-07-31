$ErrorActionPreference = "Stop"

# 按“行为 → 风格 → 类型 → 部署配置”的顺序执行，任一步失败立即终止。
& .\.venv\Scripts\python.exe -m pytest
& .\.venv\Scripts\python.exe -m ruff check .
& .\.venv\Scripts\python.exe -m mypy app
docker compose config --quiet
