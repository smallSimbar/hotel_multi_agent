"""验证事件证据、影响评估、确定性价格规则和幂等持久化。"""

from __future__ import annotations

import asyncio
import shutil
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.tools import tool

from app.adapters.pms import SimulatedPmsAdapter
from app.core.config import BASE_DIR
from app.core.state_manager import StateManager
from app.revenue.models import DemandSnapshot, EventCandidate, EventEvidence
from app.revenue.service import (
    EventIntelligenceService,
    LocalImpactAgent,
    PricingRecommendationAgent,
    WebEventDiscoveryAgent,
)


def official_event() -> EventCandidate:
    return EventCandidate(
        title="测试大型演唱会长沙站",
        event_type="concert",
        start_date=date(2026, 7, 30),
        venue="长沙贺龙体育场",
        address="长沙市天心区",
        popularity_score=90,
        evidence=[
            EventEvidence(
                title="湖南省文化和旅游厅",
                url="https://whhlyt.hunan.gov.cn/example",
            )
        ],
    )


def test_local_impact_prefers_nearby_official_event() -> None:
    assessed = LocalImpactAgent().assess(official_event())

    assert assessed.proximity_band == "near"
    assert assessed.source_confidence == 0.9
    assert assessed.impact_score >= 0.9
    assert assessed.warnings == []


def test_web_discovery_keeps_only_search_returned_sources() -> None:
    @tool
    async def fixed_search(query: str) -> str:
        """返回固定的事件搜索证据。"""

        del query
        return (
            '{"answer":"测试大型演唱会将于2026-07-30在长沙贺龙体育场举行",'
            '"sources":[{"title":"官方","url":"https://events.gov.cn/item"}]}'
        )

    class ExtractionModel:
        configured = True
        model_name = "fixed"

        async def generate(self, system_prompt: str, user_prompt: str) -> str:
            del system_prompt, user_prompt
            return """
            [
              {
                "title": "测试大型演唱会长沙站",
                "event_type": "concert",
                "start_date": "2026-07-30",
                "venue": "长沙贺龙体育场",
                "address": "长沙市天心区",
                "popularity_score": 90,
                "evidence": [{"title": "模型标题", "url": "https://events.gov.cn/item/"}]
              },
              {
                "title": "无来源活动",
                "event_type": "other",
                "start_date": "2026-07-31",
                "venue": "未知场馆",
                "popularity_score": 50,
                "evidence": [{"title": "未知", "url": "https://made-up.example/event"}]
              }
            ]
            """

    discovery = WebEventDiscoveryAgent(fixed_search, ExtractionModel())
    events = asyncio.run(
        discovery.discover(
            today=date(2026, 7, 29),
            horizon_days=45,
        )
    )

    assert len(events) == 1
    assert events[0].title == "测试大型演唱会长沙站"
    assert events[0].evidence[0].title == "官方"

    truncated = f"[{official_event().model_dump_json()}, {{\"title\": \"未完成"
    salvaged = discovery._parse_candidates(truncated)
    assert [item.title for item in salvaged] == ["测试大型演唱会长沙站"]


def test_pricing_is_deterministic_and_respects_uplift_cap() -> None:
    event = LocalImpactAgent().assess(official_event())
    snapshot = DemandSnapshot(
        stay_date=date(2026, 7, 30),
        room_type_code="DELUXE_KING",
        room_type_name="豪华大床房",
        total_rooms=10,
        reserved_rooms=10,
        occupancy_rate=1,
        standard_rate=688,
        currency="CNY",
    )

    result = PricingRecommendationAgent(max_uplift=0.25).recommend(event, snapshot)

    assert result.adjustment_percent == 0.25
    assert result.suggested_rate == 860
    assert result.confidence < 0.7
    assert any("不会自动写入 PMS" in warning for warning in result.warnings)


def test_simulated_pms_exposes_daily_demand_snapshot() -> None:
    pms = SimulatedPmsAdapter(BASE_DIR / "hotel_data")

    result = asyncio.run(
        pms.get_demand_snapshot(
            {"start_date": "2026-07-30", "end_date": "2026-07-30"}
        )
    )
    by_type = {item["room_type_code"]: item for item in result["snapshots"]}

    assert by_type["DELUXE_KING"]["occupancy_rate"] == 0.5
    assert by_type["DELUXE_TWIN"]["occupancy_rate"] == 1
    assert by_type["EXECUTIVE_SUITE"]["occupancy_rate"] == 0
    assert result["limitations"]


def test_event_scan_is_idempotent(tmp_path: Path) -> None:
    class FixedDiscovery:
        async def discover(
            self, *, today: date, horizon_days: int
        ) -> list[EventCandidate]:
            assert today == date(2026, 7, 29)
            assert horizon_days == 45
            return [official_event()]

    state = StateManager(tmp_path / "revenue.db")
    pms_data = tmp_path / "hotel_data"
    shutil.copytree(BASE_DIR / "hotel_data", pms_data)
    (pms_data / "rates.json").unlink(missing_ok=True)
    pms = SimulatedPmsAdapter(pms_data)
    service = EventIntelligenceService(
        FixedDiscovery(),
        pms,
        state,
        horizon_days=45,
        max_price_uplift=0.3,
    )

    first = asyncio.run(service.scan(date(2026, 7, 29)))
    second = asyncio.run(service.scan(date(2026, 7, 29)))

    assert first["events_found"] == 1
    assert first["recommendations_created"] == 3
    assert second["recommendations_created"] == 3
    assert len(state.list_market_events()) == 1
    assert len(state.list_price_recommendations()) == 3

    recommendations = state.list_price_recommendations()
    published = asyncio.run(
        service.publish_recommendations(
            [str(item["id"]) for item in recommendations],
            operator="revenue-manager",
        )
    )
    assert published["published"] == 3
    assert published["simulated"] is True
    assert len(pms.rate_overrides) == 3
    assert (pms_data / "rates.json").is_file()
    assert len(SimulatedPmsAdapter(pms_data).rate_overrides) == 3

    asyncio.run(service.scan(date(2026, 7, 29)))
    assert {
        item["status"] for item in state.list_price_recommendations()
    } == {"published"}

    recommendation_id = str(recommendations[0]["id"])
    updated = service.update_recommendation(
        recommendation_id,
        700,
        operator="revenue-manager",
    )
    assert updated["suggested_rate"] == 700
    assert updated["status"] == "proposed"
    with pytest.raises(ValueError, match="修改价必须"):
        service.update_recommendation(
            recommendation_id,
            2000,
            operator="revenue-manager",
        )

    duplicate = recommendations[0] | {
        "id": "another-event-recommendation",
        "event_id": "another-event",
        "suggested_rate": float(recommendations[0]["suggested_rate"]) + 20,
    }
    effective = service._effective_pms_rates([recommendations[0], duplicate])
    assert len(effective) == 1
    assert effective[0]["rate"] == duplicate["suggested_rate"]
    assert len(effective[0]["recommendation_ids"]) == 2


def test_revenue_admin_endpoints_require_authentication(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    unauthorized = client.get("/api/v1/admin/revenue/events")
    authorized = client.get(
        "/api/v1/admin/revenue/recommendations",
        headers=admin_headers,
    )

    assert unauthorized.status_code == 401
    assert authorized.status_code == 200
    assert authorized.json() == []
