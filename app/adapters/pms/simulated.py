"""由 hotel_data 驱动的可查询模拟 PMS。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any


class SimulatedPmsAdapter:
    """加载相互关联的模拟数据，并提供与真实 PMS 一致的查询边界。"""

    mode = "simulated"
    _ACTIVE_RESERVATION_STATUSES = {"confirmed", "checked_in"}

    def __init__(self, data_path: Path) -> None:
        self.data_path = data_path
        self.hotel = self._load_object("hotel.json")
        self.room_types = self._load_list("room_types.json")
        self.rooms = self._load_list("rooms.json")
        self.guests = self._load_list("guests.json")
        self.reservations = self._load_list("reservations.json")
        self.stays = self._load_list("stays.json")
        self.folios = self._load_list("folios.json")
        self.rate_file = self.data_path / "rates.json"
        self._rate_lock = asyncio.Lock()
        self.rate_records = self._load_rate_records()
        self.rate_overrides = {
            (str(item["stay_date"]), str(item["room_type_code"])): float(item["rate"])
            for item in self.rate_records
        }
        self._validate_relationships()

    def _load_object(self, filename: str) -> dict[str, Any]:
        value = json.loads((self.data_path / filename).read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError(f"{filename} 必须是 JSON 对象")
        return value

    def _load_list(self, filename: str) -> list[dict[str, Any]]:
        value = json.loads((self.data_path / filename).read_text(encoding="utf-8"))
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise ValueError(f"{filename} 必须是 JSON 对象数组")
        return value

    def _load_rate_records(self) -> list[dict[str, Any]]:
        """加载已经发布的逐日房型价；旧数据目录没有该文件时从空表开始。"""

        if not self.rate_file.exists():
            return []
        value = json.loads(self.rate_file.read_text(encoding="utf-8"))
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise ValueError("rates.json 必须是 JSON 对象数组")
        room_type_codes = {str(item["code"]) for item in self.room_types}
        for item in value:
            date.fromisoformat(str(item["stay_date"]))
            if str(item["room_type_code"]) not in room_type_codes:
                raise ValueError("rates.json 引用了不存在的房型")
            if float(item["rate"]) <= 0:
                raise ValueError("rates.json 房价必须大于 0")
        return value

    def _persist_rate_records(self) -> None:
        """原子替换日期价文件，避免进程中断留下半份 JSON。"""

        pending = self.data_path / f".rates.{uuid.uuid4().hex}.pending"
        records = sorted(
            self.rate_records,
            key=lambda item: (str(item["stay_date"]), str(item["room_type_code"])),
        )
        try:
            pending.write_text(
                json.dumps(records, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(pending, self.rate_file)
        finally:
            pending.unlink(missing_ok=True)

    def _validate_relationships(self) -> None:
        """启动时检查引用完整性，拒绝带着互相矛盾的数据运行。"""

        room_type_codes = {str(item["code"]) for item in self.room_types}
        room_numbers = {str(item["number"]) for item in self.rooms}
        guest_ids = {str(item["guest_id"]) for item in self.guests}
        reservation_ids = {str(item["reservation_id"]) for item in self.reservations}
        stay_ids = {str(item["stay_id"]) for item in self.stays}

        for room in self.rooms:
            if room.get("room_type_code") not in room_type_codes:
                raise ValueError(f"房间 {room.get('number')} 引用了不存在的房型")
        for reservation in self.reservations:
            if reservation.get("guest_id") not in guest_ids:
                raise ValueError(f"预订 {reservation.get('reservation_id')} 缺少有效住客")
            if reservation.get("room_type_code") not in room_type_codes:
                raise ValueError(f"预订 {reservation.get('reservation_id')} 缺少有效房型")
            room_number = reservation.get("room_number")
            if room_number is not None and room_number not in room_numbers:
                raise ValueError(f"预订 {reservation.get('reservation_id')} 引用了不存在的房间")
        for stay in self.stays:
            if stay.get("reservation_id") not in reservation_ids:
                raise ValueError(f"入住 {stay.get('stay_id')} 缺少有效预订")
            if stay.get("guest_id") not in guest_ids:
                raise ValueError(f"入住 {stay.get('stay_id')} 缺少有效住客")
            if stay.get("room_number") not in room_numbers:
                raise ValueError(f"入住 {stay.get('stay_id')} 缺少有效房间")
        for folio in self.folios:
            if folio.get("stay_id") not in stay_ids:
                raise ValueError(f"账单 {folio.get('folio_id')} 缺少有效入住记录")

    async def health(self) -> bool:
        """数据已在初始化阶段完成加载和一致性校验，因此可直接返回健康。"""

        return True

    def _business_date(self) -> date:
        return date.fromisoformat(str(self.hotel["business_date"]))

    def _availability_dates(self, payload: dict[str, Any]) -> tuple[date, date]:
        arrival_value = payload.get("arrival_date") or payload.get("check_in_date")
        departure_value = payload.get("departure_date") or payload.get("check_out_date")
        message = str(payload.get("message", ""))
        message_dates = re.findall(r"\d{4}-\d{2}-\d{2}", message)
        if not arrival_value and message_dates:
            arrival_value = message_dates[0]
        if not departure_value and len(message_dates) > 1:
            departure_value = message_dates[1]
        arrival = (
            date.fromisoformat(str(arrival_value))
            if arrival_value
            else self._business_date() + timedelta(days=1)
        )
        departure = (
            date.fromisoformat(str(departure_value))
            if departure_value
            else arrival + timedelta(days=1)
        )
        if departure <= arrival:
            raise ValueError("离店日期必须晚于到店日期")
        return arrival, departure

    async def search_availability(self, payload: dict[str, Any]) -> dict[str, Any]:
        """根据房间、停用房和有效预订实时计算可售数量。"""

        arrival, departure = self._availability_dates(payload)
        requested_type = payload.get("room_type_code")
        availability: list[dict[str, Any]] = []
        for room_type in self.room_types:
            code = str(room_type["code"])
            if requested_type and requested_type != code:
                continue
            sellable_rooms = [
                room
                for room in self.rooms
                if room.get("room_type_code") == code and not room.get("out_of_order")
            ]
            occupied = sum(
                1
                for reservation in self.reservations
                if reservation.get("room_type_code") == code
                and reservation.get("status") in self._ACTIVE_RESERVATION_STATUSES
                and date.fromisoformat(str(reservation["arrival_date"])) < departure
                and date.fromisoformat(str(reservation["departure_date"])) > arrival
            )
            available = max(0, len(sellable_rooms) - occupied)
            availability.append(
                {
                    "room_type_code": code,
                    "room_type_name": room_type["name"],
                    "available_rooms": available,
                    "standard_rate": room_type["standard_rate"],
                    "currency": self.hotel["currency"],
                }
            )
        return {
            "simulated": True,
            "source": "simulated_pms",
            "property_id": self.hotel["property_id"],
            "arrival_date": arrival.isoformat(),
            "departure_date": departure.isoformat(),
            "available": any(item["available_rooms"] > 0 for item in availability),
            "availability": availability,
            "message": "房态来自 hotel_data 模拟 PMS，价格和最终预订仍需酒店确认。",
        }

    async def verify_guest(self, payload: dict[str, Any]) -> dict[str, Any]:
        """只在住客编号与当前在住房间同时匹配时核验成功。"""

        guest_id = str(payload.get("guest_id", ""))
        room_number = str(payload.get("room", payload.get("room_number", "")))
        stay = next(
            (
                item
                for item in self.stays
                if item.get("guest_id") == guest_id
                and item.get("room_number") == room_number
                and item.get("status") == "in_house"
            ),
            None,
        )
        return {
            "simulated": True,
            "source": "simulated_pms",
            "verified": stay is not None,
            "stay": stay,
            "reason": None if stay else "住客编号与当前在住房间不匹配",
        }

    async def get_reservation(self, payload: dict[str, Any]) -> dict[str, Any]:
        reservation_id = str(payload.get("reservation_id", ""))
        reservation = next(
            (
                item
                for item in self.reservations
                if item.get("reservation_id") == reservation_id
            ),
            None,
        )
        return {
            "simulated": True,
            "source": "simulated_pms",
            "found": reservation is not None,
            "reservation": reservation,
        }

    async def get_stay(self, payload: dict[str, Any]) -> dict[str, Any]:
        stay_id = str(payload.get("stay_id", ""))
        guest_id = str(payload.get("guest_id", ""))
        stay = next(
            (
                item
                for item in self.stays
                if (stay_id and item.get("stay_id") == stay_id)
                or (guest_id and item.get("guest_id") == guest_id)
            ),
            None,
        )
        return {
            "simulated": True,
            "source": "simulated_pms",
            "found": stay is not None,
            "stay": stay,
        }

    async def get_room_status(self, payload: dict[str, Any]) -> dict[str, Any]:
        room_number = str(payload.get("room", payload.get("room_number", "")))
        room = next(
            (item for item in self.rooms if item.get("number") == room_number),
            None,
        )
        return {
            "simulated": True,
            "source": "simulated_pms",
            "found": room is not None,
            "room": room,
        }

    async def get_guest_folio(self, payload: dict[str, Any]) -> dict[str, Any]:
        stay_id = str(payload.get("stay_id", ""))
        folio = next(
            (item for item in self.folios if item.get("stay_id") == stay_id),
            None,
        )
        balance = (
            sum(float(item["amount"]) for item in folio.get("transactions", []))
            if folio
            else None
        )
        return {
            "simulated": True,
            "source": "simulated_pms",
            "found": folio is not None,
            "folio": folio,
            "balance": balance,
        }

    async def get_demand_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        """按日期生成在手预订快照；模拟数据不声称具备历史 pickup。"""

        start = date.fromisoformat(str(payload["start_date"]))
        end = date.fromisoformat(str(payload.get("end_date") or start))
        if end < start:
            raise ValueError("end_date 不能早于 start_date")
        snapshots: list[dict[str, Any]] = []
        current = start
        while current <= end:
            for room_type in self.room_types:
                code = str(room_type["code"])
                total_rooms = sum(
                    1
                    for room in self.rooms
                    if room.get("room_type_code") == code
                    and not room.get("out_of_order")
                )
                reserved_rooms = sum(
                    1
                    for reservation in self.reservations
                    if reservation.get("room_type_code") == code
                    and reservation.get("status") in self._ACTIVE_RESERVATION_STATUSES
                    and date.fromisoformat(str(reservation["arrival_date"])) <= current
                    and date.fromisoformat(str(reservation["departure_date"])) > current
                )
                snapshots.append(
                    {
                        "stay_date": current.isoformat(),
                        "room_type_code": code,
                        "room_type_name": room_type["name"],
                        "total_rooms": total_rooms,
                        "reserved_rooms": min(reserved_rooms, total_rooms),
                        "occupancy_rate": (
                            min(reserved_rooms, total_rooms) / total_rooms
                            if total_rooms
                            else 0
                        ),
                        "standard_rate": room_type["standard_rate"],
                        "currency": self.hotel["currency"],
                    }
                )
            current += timedelta(days=1)
        return {
            "source": "simulated_pms",
            "simulated": True,
            "snapshots": snapshots,
            "limitations": ["不包含历史预订节奏、取消率、竞品价格或日期现价"],
        }

    async def update_room_rates(self, payload: dict[str, Any]) -> dict[str, Any]:
        """把日期价原子写入 hotel_data/rates.json，并更新进程内索引。"""

        room_type_codes = {str(item["code"]) for item in self.room_types}
        rates = payload.get("rates")
        if not isinstance(rates, list) or not rates:
            raise ValueError("rates 必须是非空数组")
        async with self._rate_lock:
            previous_records = self.rate_records
            previous_overrides = self.rate_overrides.copy()
            by_key = {
                (str(item["stay_date"]), str(item["room_type_code"])): item
                for item in self.rate_records
            }
            updated: list[dict[str, Any]] = []
            timestamp = datetime.now(UTC).isoformat()
            for item in rates:
                if not isinstance(item, dict):
                    raise ValueError("rate item 必须是对象")
                stay_date = date.fromisoformat(str(item["stay_date"])).isoformat()
                room_type_code = str(item["room_type_code"])
                amount = float(item["rate"])
                if room_type_code not in room_type_codes:
                    raise ValueError(f"未知房型：{room_type_code}")
                if amount <= 0:
                    raise ValueError("房价必须大于 0")
                record = {
                    "stay_date": stay_date,
                    "room_type_code": room_type_code,
                    "rate": amount,
                    "currency": str(item.get("currency") or self.hotel["currency"]),
                    "event_id": item.get("event_id"),
                    "recommendation_id": item.get("recommendation_id"),
                    "event_ids": item.get("event_ids", []),
                    "recommendation_ids": item.get("recommendation_ids", []),
                    "publish_id": payload.get("publish_id"),
                    "updated_at": timestamp,
                }
                by_key[(stay_date, room_type_code)] = record
                self.rate_overrides[(stay_date, room_type_code)] = amount
                updated.append(record)
            self.rate_records = list(by_key.values())
            try:
                await asyncio.to_thread(self._persist_rate_records)
            except Exception:
                self.rate_records = previous_records
                self.rate_overrides = previous_overrides
                raise
        return {
            "status": "succeeded",
            "simulated": True,
            "source": "simulated_pms",
            "publish_id": payload.get("publish_id"),
            "rate_file": str(self.rate_file),
            "updated": updated,
        }
