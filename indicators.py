"""常用行情指标：均线、布林带、RSI、MACD、ATR。"""

from __future__ import annotations

import math
import statistics
from typing import Any, Iterable

from utils import safe_float


def _values(rows: Iterable[dict[str, Any]], key: str = "close_price") -> list[float]:
    result: list[float] = []
    for row in rows:
        value = safe_float(row.get(key))
        if value is not None and value > 0:
            result.append(value)
    return result


def sma_series(values: list[float], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return result
    rolling = sum(values[:period])
    result[period - 1] = rolling / period
    for i in range(period, len(values)):
        rolling += values[i] - values[i - period]
        result[i] = rolling / period
    return result


def ema_series(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (period + 1)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1 - alpha) * result[-1])
    return result


def macd_series(values: list[float]) -> dict[str, list[float | None]]:
    if not values:
        return {"dif": [], "dea": [], "hist": []}
    ema12 = ema_series(values, 12)
    ema26 = ema_series(values, 26)
    dif = [a - b for a, b in zip(ema12, ema26)]
    dea = ema_series(dif, 9)
    hist = [2 * (a - b) for a, b in zip(dif, dea)]
    return {"dif": dif, "dea": dea, "hist": hist}


def rsi_series(values: list[float], period: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return result
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, period + 1):
        delta = values[i] - values[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    result[period] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    for i in range(period + 1, len(values)):
        delta = values[i] - values[i - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        result[i] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return result


def bollinger_series(
    values: list[float], period: int = 20, mult: float = 2.0
) -> dict[str, list[float | None]]:
    mid = sma_series(values, period)
    upper: list[float | None] = [None] * len(values)
    lower: list[float | None] = [None] * len(values)
    for i in range(period - 1, len(values)):
        window = values[i - period + 1 : i + 1]
        std = statistics.pstdev(window)
        if mid[i] is not None:
            upper[i] = mid[i] + mult * std
            lower[i] = mid[i] - mult * std
    return {"mid": mid, "upper": upper, "lower": lower}


def atr_series(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> list[float]:
    if not closes:
        return []
    true_ranges: list[float] = [max(highs[0] - lows[0], 0.0)]
    for i in range(1, len(closes)):
        true_ranges.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )
    # Wilder 平滑
    result: list[float] = [true_ranges[0]]
    for i in range(1, len(true_ranges)):
        if i < period:
            result.append(sum(true_ranges[: i + 1]) / (i + 1))
        else:
            result.append((result[-1] * (period - 1) + true_ranges[i]) / period)
    return result


def daily_returns(values: list[float]) -> list[float]:
    result: list[float] = []
    for previous, current in zip(values, values[1:]):
        if previous > 0 and current > 0:
            result.append(math.log(current / previous))
    return result


def compute_indicators(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """返回最新指标及与日线等长的序列，供图表与研判共用。"""
    closes = _values(rows, "close_price")
    highs = _values(rows, "high_price")
    lows = _values(rows, "low_price")
    volumes = [safe_float(row.get("volume"), 0.0) or 0.0 for row in rows]
    n = len(closes)
    if n == 0:
        return {"series": {}, "metrics": {}}

    ma5 = sma_series(closes, 5)
    ma10 = sma_series(closes, 10)
    ma20 = sma_series(closes, 20)
    ma50 = sma_series(closes, 50)
    boll = bollinger_series(closes, 20)
    macd = macd_series(closes)
    rsi = rsi_series(closes, 14)
    atr = atr_series(highs, lows, closes, 14)
    returns = daily_returns(closes)
    recent_returns = returns[-60:]
    volatility_20 = (
        statistics.pstdev(returns[-20:]) * math.sqrt(252) * 100 if len(returns) >= 20 else None
    )
    volatility_60 = (
        statistics.pstdev(returns[-60:]) * math.sqrt(252) * 100 if len(returns) >= 60 else None
    )

    price = closes[-1]
    metrics = {
        "price": price,
        "ma5": ma5[-1],
        "ma10": ma10[-1],
        "ma20": ma20[-1],
        "ma50": ma50[-1],
        "boll_upper": boll["upper"][-1],
        "boll_lower": boll["lower"][-1],
        "rsi14": rsi[-1],
        "macd_dif": macd["dif"][-1] if macd["dif"] else None,
        "macd_dea": macd["dea"][-1] if macd["dea"] else None,
        "macd_hist": macd["hist"][-1] if macd["hist"] else None,
        "atr14": atr[-1] if atr else None,
        "atr_pct": (atr[-1] / price * 100) if atr and price else None,
        "volatility20": volatility_20,
        "volatility60": volatility_60,
        "momentum5": (closes[-1] / closes[-6] - 1) * 100 if n >= 6 else None,
        "momentum20": (closes[-1] / closes[-21] - 1) * 100 if n >= 21 else None,
        "high20": max(highs[-20:]) if n >= 20 else max(highs),
        "low20": min(lows[-20:]) if n >= 20 else min(lows),
        "high52w": max(highs[-252:]) if n >= 252 else max(highs),
        "low52w": min(lows[-252:]) if n >= 252 else min(lows),
        "sample_size": n,
        "avg_volume20": sum(volumes[-20:]) / min(20, n) if n else None,
    }
    for key, value in list(metrics.items()):
        if isinstance(value, float) and not math.isfinite(value):
            metrics[key] = None

    series = {
        "ma5": ma5,
        "ma10": ma10,
        "ma20": ma20,
        "ma50": ma50,
        "boll_upper": boll["upper"],
        "boll_lower": boll["lower"],
        "rsi14": rsi,
        "macd_dif": macd["dif"],
        "macd_dea": macd["dea"],
        "macd_hist": macd["hist"],
    }
    return {"series": series, "metrics": metrics}


def technical_score(metrics: dict[str, Any]) -> float:
    """把趋势/动量/超买超卖信号压缩到 -100 ~ 100。"""
    price = safe_float(metrics.get("price"))
    if not price:
        return 0.0
    score = 0.0
    checks = (
        ("ma20", 14),
        ("ma50", 9),
    )
    for key, weight in checks:
        level = safe_float(metrics.get(key))
        if level:
            score += weight if price > level else -weight
    ma5 = safe_float(metrics.get("ma5"))
    ma20 = safe_float(metrics.get("ma20"))
    if ma5 and ma20:
        score += 9 if ma5 > ma20 else -9
    hist = safe_float(metrics.get("macd_hist"))
    if hist is not None:
        score += 8 if hist > 0 else -8
    momentum20 = safe_float(metrics.get("momentum20"))
    if momentum20 is not None:
        score += max(-12.0, min(12.0, momentum20 * 1.2))
    rsi = safe_float(metrics.get("rsi14"))
    if rsi is not None:
        if rsi >= 72:
            score -= 7
        elif rsi <= 28:
            score += 5
        elif 45 <= rsi <= 62:
            score += 3
    return round(max(-100.0, min(100.0, score)), 2)