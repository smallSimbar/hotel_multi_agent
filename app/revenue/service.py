"""事件发现、影响评估、需求读取和价格建议的多 Agent 协作服务。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any, Literal, Protocol
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from langchain_core.tools import BaseTool
from pydantic import TypeAdapter, ValidationError

from app.adapters.pms import PmsAdapter
from app.core.agent_router import ModelGateway
from app.core.state_manager import StateManager
from app.revenue.models import (
    AssessedEvent,
    DemandSnapshot,
    EventCandidate,
    EventEvidence,
    PriceRecommendation,
)

_EVENT_LIST = TypeAdapter(list[EventCandidate])
_OFFICIAL_SUFFIXES = (".gov.cn", ".org.cn")
_KNOWN_VENUES: tuple[tuple[tuple[str, ...], str, float], ...] = (
    (("贺龙体育场", "贺龙体育中心"), "约 6 公里；天心区大型场馆", 1.0),
    (("红星国际会展中心", "红星会展"), "约 5 公里；酒店南侧会展场馆", 0.95),
    (("湖南省文化馆",), "约 7 公里；天心区文化场馆", 0.85),
    (("梅溪湖国际文化艺术中心", "梅溪湖大剧院"), "跨区，约 18 公里", 0.45),
    (("长沙国际会展中心",), "跨区，约 15 公里", 0.5),
    (("湖南国际会展中心", "世界之窗"), "跨区，约 15 公里", 0.5),
)


class EventDiscovery(Protocol):
    """外部事件发现能力的最小契约。"""

    async def discover(self, *, today: date, horizon_days: int) -> list[EventCandidate]: ...


class UnavailableEventDiscovery:
    """缺少联网搜索或模型时显式失败，避免伪造热点。"""

    async def discover(self, *, today: date, horizon_days: int) -> list[EventCandidate]:
        del today, horizon_days
        raise RuntimeError("事件扫描需要同时配置联网搜索和大模型")


class WebEventDiscoveryAgent:
    """用联网搜索收集证据，再由模型抽取事件字段。"""

    def __init__(self, web_search: BaseTool, model: ModelGateway) -> None:
        self.web_search = web_search
        self.model = model

    @staticmethod
    def _normalize_url(value: str) -> str:
        """统一模型与搜索工具可能产生的末尾斜杠差异。"""

        return value.rstrip("/")

    async def discover(self, *, today: date, horizon_days: int) -> list[EventCandidate]:
        end = today + timedelta(days=horizon_days)
        queries = (
            f"长沙 {today.isoformat()} 至 {end.isoformat()} 演唱会 音乐节 "
            "官方发布 演出许可 场馆 日期",
            f"长沙 {today.isoformat()} 至 {end.isoformat()} 体育赛事 展会 节庆 "
            "官方日程 场馆 日期",
            f"长沙 最近 网红 带火 打卡地 商圈 活动 客流 热点 "
            f"{today.isoformat()}",
        )
        raw_results = await asyncio.gather(
            *(self.web_search.ainvoke({"query": query}) for query in queries)
        )
        answers: list[str] = []
        source_titles: dict[str, str] = {}
        for raw in raw_results:
            value = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(value, dict):
                continue
            answers.append(str(value.get("answer", "")))
            for source in value.get("sources", []):
                if not isinstance(source, dict):
                    continue
                url = str(source.get("url", ""))
                if url.startswith(("https://", "http://")):
                    normalized = self._normalize_url(url)
                    source_titles[normalized] = str(
                        source.get("title") or urlparse(normalized).netloc
                    )
        if not answers or not source_titles:
            raise RuntimeError("联网搜索没有返回可核验的事件来源")

        extraction = await self.model.generate(
            (
                "你是事件抽取 Agent。只抽取搜索材料明确写出的长沙本地事件，"
                "不能利用常识补全日期、场馆或网址。输出纯 JSON 数组，不要 Markdown。"
                "字段必须为 title,event_type,start_date,end_date,venue,address,"
                "popularity_score,evidence。event_type 只能是 concert、sport、"
                "exhibition、festival、trend、other；日期为 YYYY-MM-DD；"
                "evidence 是 [{{title,url}}]。没有明确日期或明确场馆的热点不要输出。"
                "最多返回5个对酒店住宿需求影响最大的事件。"
            ),
            (
                f"允许日期范围：{today.isoformat()} 至 {end.isoformat()}。\n"
                f"允许引用的网址：{json.dumps(list(source_titles), ensure_ascii=False)}\n"
                f"搜索材料：{json.dumps(answers, ensure_ascii=False)}"
            ),
        )
        candidates = self._parse_candidates(extraction)
        allowed_urls = set(source_titles)
        verified: list[EventCandidate] = []
        for candidate in candidates:
            if candidate.start_date < today or candidate.start_date > end:
                continue
            end_date = candidate.end_date or candidate.start_date
            if end_date < candidate.start_date:
                continue
            evidence = []
            for item in candidate.evidence:
                normalized = self._normalize_url(str(item.url))
                if normalized in allowed_urls:
                    evidence.append(
                        EventEvidence.model_validate(
                            {
                                "title": source_titles[normalized],
                                "url": normalized,
                            }
                        )
                    )
            if not evidence:
                continue
            verified.append(candidate.model_copy(update={"evidence": evidence}))
        return self._deduplicate(verified)

    def _parse_candidates(self, value: str) -> list[EventCandidate]:
        text = value.strip()
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
        if fenced:
            text = fenced.group(1)
        start = text.find("[")
        end = text.rfind("]")
        if start < 0 or end < start:
            raise RuntimeError("事件抽取 Agent 没有返回 JSON 数组")
        try:
            return _EVENT_LIST.validate_json(text[start : end + 1])
        except ValidationError as exc:
            # 模型达到输出上限时，保留截断前已经完整闭合且通过校验的对象，
            # 不让末尾一个不完整对象导致整批可核验证据丢失。
            partial = self._parse_complete_prefix(text[start + 1 :])
            if partial:
                return partial
            raise RuntimeError("事件抽取 Agent 返回的字段不符合契约") from exc

    def _parse_complete_prefix(self, value: str) -> list[EventCandidate]:
        decoder = json.JSONDecoder()
        position = 0
        candidates: list[EventCandidate] = []
        while position < len(value):
            while position < len(value) and value[position] in " \r\n\t,":
                position += 1
            if position >= len(value) or value[position] == "]":
                break
            try:
                item, position = decoder.raw_decode(value, position)
            except json.JSONDecodeError:
                break
            try:
                candidates.append(EventCandidate.model_validate(item))
            except ValidationError:
                continue
        return candidates

    def _deduplicate(self, events: Sequence[EventCandidate]) -> list[EventCandidate]:
        unique: dict[tuple[str, date, str], EventCandidate] = {}
        for event in events:
            key = (re.sub(r"\s+", "", event.title).lower(), event.start_date, event.venue)
            existing = unique.get(key)
            if existing is None or len(event.evidence) > len(existing.evidence):
                unique[key] = event
        return list(unique.values())


class LocalImpactAgent:
    """结合铁道学院附近的位置、场馆和来源质量评估本地影响。"""

    def assess(self, event: EventCandidate) -> AssessedEvent:
        venue_text = f"{event.venue} {event.address}"
        proximity_band: Literal["near", "city", "far", "unknown"] = "unknown"
        distance_note = "缺少地图服务，距离待人工核验"
        proximity_score = 0.35
        for aliases, note, score in _KNOWN_VENUES:
            if any(alias in venue_text for alias in aliases):
                distance_note = note
                proximity_score = score
                proximity_band = "near" if score >= 0.8 else "city"
                break
        if proximity_band == "unknown" and "天心区" in venue_text:
            proximity_band = "near"
            proximity_score = 0.8
            distance_note = "与酒店同在天心区；精确距离待地图服务核验"
        elif proximity_band == "unknown" and "长沙" in venue_text:
            proximity_band = "city"
            proximity_score = 0.5
            distance_note = "长沙市内；精确距离待地图服务核验"

        domains = {urlparse(str(item.url)).hostname or "" for item in event.evidence}
        official = any(domain.endswith(_OFFICIAL_SUFFIXES) for domain in domains)
        source_confidence = 0.9 if official else 0.72 if len(domains) >= 2 else 0.55
        type_weight = {
            "concert": 1.0,
            "sport": 0.85,
            "exhibition": 0.7,
            "festival": 0.65,
            "trend": 0.45,
            "other": 0.5,
        }[event.event_type]
        popularity = event.popularity_score / 100
        impact = min(
            1.0,
            round(0.45 * proximity_score + 0.35 * popularity + 0.2 * type_weight, 3),
        )
        warnings: list[str] = []
        if not official:
            warnings.append("未发现政府或机构官网证据，建议人工复核")
        if proximity_band == "unknown":
            warnings.append("场馆距离尚未核验")
        digest = hashlib.sha256(
            f"{event.title}|{event.start_date}|{event.venue}".encode()
        ).hexdigest()[:24]
        return AssessedEvent(
            **event.model_dump(),
            event_id=digest,
            proximity_band=proximity_band,
            distance_note=distance_note,
            impact_score=impact,
            source_confidence=source_confidence,
            warnings=warnings,
        )


class PricingRecommendationAgent:
    """基于事件影响和在手入住率生成有上限、可解释的建议价。"""

    def __init__(self, max_uplift: float) -> None:
        self.max_uplift = max_uplift

    def recommend(
        self, event: AssessedEvent, snapshot: DemandSnapshot
    ) -> PriceRecommendation:
        occupancy = snapshot.occupancy_rate
        occupancy_adjustment = (
            -0.05
            if occupancy < 0.4
            else 0.0
            if occupancy < 0.6
            else 0.05
            if occupancy < 0.75
            else 0.12
            if occupancy < 0.9
            else 0.2
        )
        event_adjustment = event.impact_score * 0.12
        adjustment = max(-0.1, min(self.max_uplift, occupancy_adjustment + event_adjustment))
        suggested = round(snapshot.standard_rate * (1 + adjustment) / 10) * 10
        confidence = round(event.source_confidence * 0.65, 2)
        warnings = [
            *event.warnings,
            "当前 PMS 仅提供在手入住率，未提供历史预订节奏、取消率和竞品价格",
            "建议价仅供人工决策，系统不会自动写入 PMS",
        ]
        reason = (
            f"在手入住率 {occupancy:.0%}；事件影响分 {event.impact_score:.2f}；"
            f"综合建议调整 {adjustment:+.0%}。{event.distance_note}"
        )
        return PriceRecommendation(
            event_id=event.event_id,
            event_title=event.title,
            stay_date=snapshot.stay_date,
            room_type_code=snapshot.room_type_code,
            room_type_name=snapshot.room_type_name,
            standard_rate=snapshot.standard_rate,
            suggested_rate=float(suggested),
            currency=snapshot.currency,
            occupancy_rate=occupancy,
            adjustment_percent=round(adjustment, 3),
            confidence=confidence,
            reason=reason,
            warnings=warnings,
        )


class EventIntelligenceService:
    """按发现→影响→需求→价格建议顺序编排各 Agent。"""

    def __init__(
        self,
        discovery: EventDiscovery,
        pms: PmsAdapter,
        state: StateManager,
        *,
        horizon_days: int,
        max_price_uplift: float,
        timezone: str = "Asia/Shanghai",
    ) -> None:
        self.discovery = discovery
        self.pms = pms
        self.state = state
        self.horizon_days = horizon_days
        self.timezone = ZoneInfo(timezone)
        self.max_price_uplift = max_price_uplift
        self.impact_agent = LocalImpactAgent()
        self.pricing_agent = PricingRecommendationAgent(max_price_uplift)
        self._scan_lock = asyncio.Lock()

    async def scan(self, today: date | None = None) -> dict[str, Any]:
        scan_date = today or datetime.now(self.timezone).date()
        async with self._scan_lock:
            candidates = await self.discovery.discover(
                today=scan_date,
                horizon_days=self.horizon_days,
            )
            events = [self.impact_agent.assess(item) for item in candidates]
            recommendations: list[PriceRecommendation] = []
            for event in events:
                # 收益扫描运行在 API/后台事件循环中，同步数据库写入必须移到工作线程。
                await asyncio.to_thread(
                    self.state.upsert_market_event, event.model_dump(mode="json")
                )
                if event.impact_score < 0.35:
                    continue
                end_date = event.end_date or event.start_date
                raw_snapshots = await self.pms.get_demand_snapshot(
                    {
                        "start_date": event.start_date.isoformat(),
                        "end_date": end_date.isoformat(),
                    }
                )
                for raw in raw_snapshots.get("snapshots", []):
                    snapshot = DemandSnapshot.model_validate(raw)
                    recommendation = self.pricing_agent.recommend(event, snapshot)
                    await asyncio.to_thread(
                        self.state.upsert_price_recommendation,
                        recommendation.model_dump(mode="json"),
                    )
                    recommendations.append(recommendation)
            await asyncio.to_thread(
                self.state.audit,
                "event-intelligence",
                "event_scan_completed",
                {
                    "events": len(events),
                    "recommendations": len(recommendations),
                    "hotel_location": "长沙市铁道学院附近",
                },
            )
            return {
                "status": "completed",
                "scanned_at": scan_date.isoformat(),
                "events_found": len(events),
                "recommendations_created": len(recommendations),
            }

    def update_recommendation(
        self,
        recommendation_id: str,
        suggested_rate: float,
        *,
        operator: str,
    ) -> dict[str, Any]:
        """应用人工价格修改，并执行相对标准价的硬上限。"""

        recommendation = self.state.get_price_recommendation(recommendation_id)
        if recommendation is None:
            raise LookupError("房价建议不存在")
        standard_rate = float(recommendation["standard_rate"])
        minimum = round(standard_rate * 0.7, 2)
        maximum = round(standard_rate * (1 + self.max_price_uplift), 2)
        if not minimum <= suggested_rate <= maximum:
            raise ValueError(
                f"修改价必须在 ¥{minimum:.2f} 至 ¥{maximum:.2f} 之间"
            )
        if not self.state.update_price_recommendation(
            recommendation_id,
            suggested_rate,
        ):
            raise RuntimeError("房价建议更新失败")
        self.state.audit(
            recommendation_id,
            "price_recommendation_updated",
            {
                "operator": operator,
                "previous_rate": recommendation["suggested_rate"],
                "suggested_rate": suggested_rate,
            },
        )
        updated = self.state.get_price_recommendation(recommendation_id)
        if updated is None:
            raise RuntimeError("无法读取更新后的房价建议")
        return updated

    async def publish_recommendations(
        self,
        recommendation_ids: Sequence[str],
        *,
        operator: str,
    ) -> dict[str, Any]:
        """把经理明确选择的待发布建议一次性写入 PMS。"""

        unique_ids = list(dict.fromkeys(recommendation_ids))
        recommendations = await asyncio.to_thread(
            self.state.get_price_recommendations,
            unique_ids,
            only_proposed=True,
        )
        if len(recommendations) != len(unique_ids):
            raise ValueError("部分建议不存在或已经发布，请刷新后重试")
        identity = "|".join(
            f"{item['id']}:{item['updated_at']}" for item in recommendations
        )
        publish_id = hashlib.sha256(identity.encode()).hexdigest()
        rates = self._effective_pms_rates(recommendations)
        result = await self.pms.update_room_rates(
            {
                "publish_id": publish_id,
                "rates": rates,
            }
        )
        if result.get("status") not in {"succeeded", "success", "ok"}:
            raise RuntimeError("PMS 未确认房价发布成功")
        published = await asyncio.to_thread(
            self.state.mark_price_recommendations_published,
            unique_ids,
            operator=operator,
            publish_result=result,
        )
        if published != len(unique_ids):
            raise RuntimeError("PMS 已接收价格，但本地发布状态写入不完整")
        await asyncio.to_thread(
            self.state.audit,
            publish_id,
            "price_recommendations_published",
            {
                "operator": operator,
                "recommendation_count": published,
                "effective_rate_count": len(rates),
                "pms_mode": self.pms.mode,
                "simulated": bool(result.get("simulated")),
            },
        )
        return {
            "status": "published",
            "published": published,
            "rates_published": len(rates),
            "publish_id": publish_id,
            "pms_mode": self.pms.mode,
            "simulated": bool(result.get("simulated")),
        }

    def _effective_pms_rates(
        self,
        recommendations: Sequence[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """同日同房型只发布一个有效价，多个事件冲突时采用最高建议价。"""

        grouped: dict[tuple[str, str], dict[str, Any]] = {}
        for item in recommendations:
            key = (str(item["stay_date"]), str(item["room_type_code"]))
            current = grouped.get(key)
            if current is None:
                grouped[key] = {
                    "recommendation_ids": [item["id"]],
                    "event_ids": [item["event_id"]],
                    "stay_date": item["stay_date"],
                    "room_type_code": item["room_type_code"],
                    "rate": item["suggested_rate"],
                    "currency": item["currency"],
                }
                continue
            current["recommendation_ids"].append(item["id"])
            current["event_ids"].append(item["event_id"])
            current["rate"] = max(
                float(current["rate"]),
                float(item["suggested_rate"]),
            )
        return list(grouped.values())
