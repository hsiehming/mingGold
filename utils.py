"""通用工具函数。"""

from __future__ import annotations

import html
import json
import math
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any


def now_local() -> datetime:
    """返回本地（Asia/Shanghai）朴素时间，与 MySQL DATETIME 对齐。"""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def safe_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    if isinstance(value, (int, float, Decimal)):
        result = float(value)
        return result if math.isfinite(result) else default
    text = str(value).strip().replace(",", "").replace("%", "")
    if text in {"", "-", "--", "None", "null"}:
        return default
    try:
        result = float(text)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def round2(value: Any, digits: int = 2) -> float | None:
    number = safe_float(value)
    return round(number, digits) if number is not None else None


def pct_change(current: float | None, previous: float | None) -> float | None:
    if current is None or previous in (None, 0):
        return None
    return round((current - previous) / previous * 100, 4)


def parse_dt(value: Any, default: datetime | None = None) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if not value:
        return default
    text = str(value).strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d",
        "%Y%m%d%H%M%S",
        "%Y%m%d",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return default


def strip_html(value: Any, limit: int = 1200) -> str:
    text = str(value or "")
    text = re.sub(r"<script.*?</script>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def next_weekdays(start: date, count: int) -> list[date]:
    """从 start 的下一天开始，返回 count 个工作日（不含周六日）。"""
    result: list[date] = []
    cursor = start
    while len(result) < count:
        cursor += timedelta(days=1)
        if cursor.weekday() < 5:
            result.append(cursor)
    return result


def as_jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, dict):
        return {str(k): as_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [as_jsonable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def json_dumps(value: Any) -> str:
    return json.dumps(as_jsonable(value), ensure_ascii=False, separators=(",", ":"))