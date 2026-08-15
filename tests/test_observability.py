"""验证关联 ID、安全响应头、健康接口和指标输出。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_request_ids_security_headers_and_metrics(client: TestClient) -> None:
    response = client.get("/health/live", headers={"X-Request-ID": "external-request-01"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "external-request-01"
    assert len(response.headers["X-Trace-ID"]) == 32
    assert response.headers["X-Content-Type-Options"] == "nosniff"

    # 指标端点属于运维接口，先验证未认证请求被拒绝，再验证合法令牌可读取。
    assert client.get("/metrics").status_code == 401
    metrics = client.get(
        "/metrics",
        headers={"X-Metrics-Token": "test-metrics-token"},
    )
    assert metrics.status_code == 200
    assert "hotel_agent_http_requests_total" in metrics.text
    assert 'path="/health/live"' in metrics.text


def test_chat_response_uses_http_request_id(client: TestClient) -> None:
    response = client.post(
        "/api/v1/chat",
        headers={"X-Request-ID": "chat-request-0001"},
        json={
            "message": "现在几点钟",
            "idempotency_key": "observe-key-0001",
            "context": {},
        },
    )

    assert response.json()["request_id"] == "chat-request-0001"


def test_deep_readiness_checks_all_dependencies(client: TestClient) -> None:
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "ready": True,
        "model": True,
        "knowledge": True,
        "short_memory": True,
        "short_memory_backend": "redis",
        "redis": True,
        "mysql": True,
    }
