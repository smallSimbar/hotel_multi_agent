"""可信系统时钟工具和时间问题识别规则。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CURRENT_TIME_PATTERNS = (
    re.compile(r"(现在|当前).{0,4}(几点|时间|日期|几号|星期)"),
    re.compile(r"(今天|今日).{0,4}(几号|日期|星期|周几)"),
    re.compile(r"(what time|current time|today'?s date|day of the week)", re.I),
)
WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def is_current_time_query(message: str) -> bool:
    """判断问题是否必须使用实时系统时钟。"""

    return any(pattern.search(message) for pattern in CURRENT_TIME_PATTERNS)


async def get_current_time(payload: dict[str, Any]) -> dict[str, Any]:
    """按指定 IANA 时区返回带时区偏移的当前日期和时间。"""

    timezone_name = str(payload.get("timezone", "Asia/Shanghai"))
    try:
        timezone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"不支持的时区：{timezone_name}") from exc
    current = datetime.now(timezone)
    return {
        "source": "system_clock",
        "timezone": timezone_name,
        "iso": current.isoformat(timespec="seconds"),
        "date": current.strftime("%Y-%m-%d"),
        "time": current.strftime("%H:%M:%S"),
        "weekday": WEEKDAYS[current.weekday()],
    }
