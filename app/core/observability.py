"""轻量可观测性组件：上下文标识、JSON 日志、指标和 HTTP 中间件。"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections import defaultdict
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

request_id_context: ContextVar[str] = ContextVar("request_id", default="")
trace_id_context: ContextVar[str] = ContextVar("trace_id", default="")
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


def get_request_id() -> str:
    """获取当前异步请求上下文中的业务请求 ID。"""

    return request_id_context.get()


def get_trace_id() -> str:
    """获取当前异步请求上下文中的链路追踪 ID。"""

    return trace_id_context.get()


class JsonFormatter(logging.Formatter):
    """把标准日志记录转换为包含关联标识的单行 JSON。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if request_id := get_request_id():
            payload["request_id"] = request_id
        if trace_id := get_trace_id():
            payload["trace_id"] = trace_id
        for name in ("method", "path", "status_code", "duration_ms", "execution_id"):
            if hasattr(record, name):
                payload[name] = getattr(record, name)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    """安装一次 JSON 日志处理器，并设置根日志级别。"""

    root = logging.getLogger()
    if not any(getattr(handler, "_hotel_json_handler", False) for handler in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        handler._hotel_json_handler = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    root.setLevel(level.upper())


class MetricsRegistry:
    """线程安全的内存指标仓库，输出 Prometheus 文本格式。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = (
            defaultdict(float)
        )

    def increment(self, name: str, **labels: str) -> None:
        """增加带标签的计数器。"""

        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self._counters[key] += 1

    def observe(self, name: str, value: float, **labels: str) -> None:
        """记录观测值的总和与次数，供外部计算平均值。"""

        normalized = tuple(sorted(labels.items()))
        with self._lock:
            self._counters[(f"{name}_sum", normalized)] += value
            self._counters[(f"{name}_count", normalized)] += 1

    def render(self) -> str:
        """序列化所有指标，避免引入额外监控依赖。"""

        with self._lock:
            values = sorted(self._counters.items())
        lines: list[str] = []
        for (name, labels), value in values:
            label_text = ""
            if labels:
                encoded = ",".join(
                    f'{key}="{label.replace(chr(34), chr(92) + chr(34))}"'
                    for key, label in labels
                )
                label_text = f"{{{encoded}}}"
            lines.append(f"hotel_agent_{name}{label_text} {value}")
        return "\n".join(lines) + "\n"


class ObservabilityMiddleware(BaseHTTPMiddleware):
    """为每个 HTTP 请求注入关联 ID、指标、安全响应头和访问日志。"""

    def __init__(self, app: Any, metrics: MetricsRegistry) -> None:
        super().__init__(app)
        self.metrics = metrics
        self.logger = logging.getLogger("hotel_agent.http")

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        """复用合法上游 ID，否则生成新 ID，并保证异常请求同样被记录。"""

        request_id = request.headers.get("X-Request-ID", "")
        if not SAFE_ID.fullmatch(request_id):
            request_id = uuid.uuid4().hex
        trace_id = self._trace_id(request.headers.get("traceparent", ""))
        request_token: Token[str] = request_id_context.set(request_id)
        trace_token: Token[str] = trace_id_context.set(trace_id)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Trace-ID"] = trace_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response
        finally:
            duration = time.perf_counter() - started
            route = request.scope.get("route")
            path = getattr(route, "path", request.url.path)
            self.metrics.increment(
                "http_requests_total",
                method=request.method,
                path=str(path),
                status=str(status_code),
            )
            self.metrics.observe(
                "http_request_duration_seconds",
                duration,
                method=request.method,
                path=str(path),
            )
            self.logger.info(
                "request_completed",
                extra={
                    "method": request.method,
                    "path": str(path),
                    "status_code": status_code,
                    "duration_ms": round(duration * 1000, 2),
                },
            )
            request_id_context.reset(request_token)
            trace_id_context.reset(trace_token)

    def _trace_id(self, traceparent: str) -> str:
        """从标准 traceparent 继承追踪 ID，格式无效时重新生成。"""

        match = TRACEPARENT.fullmatch(traceparent.lower())
        return match.group(1) if match else uuid.uuid4().hex
