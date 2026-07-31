"""收益管理 Agent 之间传递的结构化数据。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class EventEvidence(BaseModel):
    """可回到原网页核验的事件证据。"""

    title: str = Field(min_length=1, max_length=200)
    url: HttpUrl


class EventCandidate(BaseModel):
    """事件发现 Agent 输出的、尚未进行本地影响评估的候选事件。"""

    title: str = Field(min_length=2, max_length=200)
    event_type: Literal["concert", "sport", "exhibition", "festival", "trend", "other"]
    start_date: date
    end_date: date | None = None
    venue: str = Field(min_length=1, max_length=160)
    address: str = Field(default="", max_length=300)
    popularity_score: int = Field(default=50, ge=0, le=100)
    evidence: list[EventEvidence] = Field(min_length=1, max_length=5)


class AssessedEvent(EventCandidate):
    """地理影响 Agent 为酒店补充的影响范围与证据置信度。"""

    event_id: str
    proximity_band: Literal["near", "city", "far", "unknown"]
    distance_note: str
    impact_score: float = Field(ge=0, le=1)
    source_confidence: float = Field(ge=0, le=1)
    warnings: list[str] = Field(default_factory=list)


class DemandSnapshot(BaseModel):
    """PMS 针对入住日和房型提供的在手预订快照。"""

    stay_date: date
    room_type_code: str
    room_type_name: str
    total_rooms: int = Field(ge=0)
    reserved_rooms: int = Field(ge=0)
    occupancy_rate: float = Field(ge=0, le=1)
    standard_rate: float = Field(gt=0)
    currency: str = "CNY"


class PriceRecommendation(BaseModel):
    """价格建议 Agent 的确定性输出；不代表已写入 PMS。"""

    event_id: str
    event_title: str
    stay_date: date
    room_type_code: str
    room_type_name: str
    standard_rate: float
    suggested_rate: float
    currency: str
    occupancy_rate: float
    adjustment_percent: float
    confidence: float = Field(ge=0, le=1)
    reason: str
    warnings: list[str] = Field(default_factory=list)


class PriceRecommendationUpdate(BaseModel):
    """经理人工修改单条建议价。"""

    suggested_rate: float = Field(gt=0, le=100000)


class PublishRecommendationsRequest(BaseModel):
    """一次发布到 PMS 的明确建议集合。"""

    recommendation_ids: list[str] = Field(min_length=1, max_length=200)
