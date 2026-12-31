"""AI 预测引擎：动量 + 均值回归 + 波动率区间的统计集成模型。

说明：这是可解释的本地时间序列模型，不依赖外部大模型，也不会假装拥有
确定性的未来信息。15 个交易日路径用于可视化研究，区间代表 80% 统计置信带。
"""

from __future__ import annotations

import math
import statistics
from datetime import date, datetime
from typing import Any

from config import FORECAST_HORIZON
from indicators import compute_indicators, daily_returns, technical_score
from utils import now_local, next_weekdays, safe_float

MODEL_NAME = "MingGold Quant Ensemble"
MODEL_VERSION = "1.3.0"
MODEL_SIGNATURE = "momentum+mean-reversion+volatility-band"

# 可持久化、可由数据库/API 实时调整的算法参数
DEFAULT_ALGORITHM_PARAMS: dict[str, float] = {
    "momentum5_weight": 0.42,
    "momentum20_weight": 0.18,
    "slope20_weight": 0.28,
    "mean_reversion_weight": 0.12,
    "mean_reversion_strength": 0.035,
    "rsi_extreme_adjust": 0.00035,
    "volatility_lookback_days": 60,
    "sigma_floor": 0.0035,
    "sigma_cap": 0.018,
    "drift_clip": 0.0032,
    "drift_bias": 0.0,
    "uncertainty_scale": 1.0,
    "confidence_z": 1.2816,
    "learning_rate": 0.2,
    "min_evaluations_for_learning": 30,
    "min_learning_interval_days": 1,
    # 模拟交易策略参数（与预测参数一起版本化）
    "trade_base_allocation": 0.30,
    "trade_signal_sensitivity": 0.006,
    "trade_max_allocation": 0.80,
    "trade_signal_threshold": 8.0,
    "trade_rebalance_threshold": 0.05,
    "trade_fee_rate": 0.0005,
    "trade_end_buffer_days": 2,
}

PARAM_BOUNDS: dict[str, tuple[float, float]] = {
    "momentum5_weight": (0.0, 1.0),
    "momentum20_weight": (0.0, 1.0),
    "slope20_weight": (0.0, 1.0),
    "mean_reversion_weight": (0.0, 1.0),
    "mean_reversion_strength": (0.005, 0.1),
    "rsi_extreme_adjust": (0.0, 0.0015),
    "volatility_lookback_days": (20, 120),
    "sigma_floor": (0.001, 0.02),
    "sigma_cap": (0.005, 0.05),
    "drift_clip": (0.0005, 0.01),
    "drift_bias": (-0.002, 0.002),
    "uncertainty_scale": (0.7, 2.0),
    "confidence_z": (0.8, 2.5),
    "learning_rate": (0.0, 0.6),
    "min_evaluations_for_learning": (10, 1000),
    "min_learning_interval_days": (1, 30),
    "trade_base_allocation": (0.0, 0.8),
    "trade_signal_sensitivity": (0.001, 0.02),
    "trade_max_allocation": (0.1, 1.0),
    "trade_signal_threshold": (0.0, 50.0),
    "trade_rebalance_threshold": (0.01, 0.5),
    "trade_fee_rate": (0.0, 0.005),
    "trade_end_buffer_days": (0, 10),
}


def normalize_params(params: dict[str, Any] | None = None) -> dict[str, float]:
    merged = dict(DEFAULT_ALGORITHM_PARAMS)
    for key, value in (params or {}).items():
        if key not in PARAM_BOUNDS:
            continue
        number = safe_float(value)
        if number is None:
            continue
        low, high = PARAM_BOUNDS[key]
        if key in {
            "volatility_lookback_days",
            "min_evaluations_for_learning",
            "min_learning_interval_days",
            "trade_end_buffer_days",
        }:
            number = int(round(number))
        merged[key] = max(low, min(high, float(number)))
    if merged["sigma_cap"] <= merged["sigma_floor"]:
        merged["sigma_cap"] = merged["sigma_floor"] + 0.001
    if merged["trade_max_allocation"] < merged["trade_base_allocation"]:
        merged["trade_max_allocation"] = merged["trade_base_allocation"]
    return merged


def _linear_slope(values: list[float]) -> float | None:
    n = len(values)
    if n < 5:
        return None
    x_mean = (n - 1) / 2
    y_mean = sum(values) / n
    denom = sum((i - x_mean) ** 2 for i in range(n))
    if denom == 0:
        return None
    return sum((i - x_mean) * (values[i] - y_mean) for i in range(n)) / denom


def _clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def build_forecast(
    rows: list[dict[str, Any]],
    horizon: int = FORECAST_HORIZON,
    generated_at: datetime | None = None,
    params: dict[str, Any] | None = None,
    model_version: str = MODEL_VERSION,
    algorithm_version_id: int | None = None,
) -> dict[str, Any]:
    generated_at = generated_at or now_local()
    tuned = normalize_params(params)
    clean = [
        row
        for row in rows
        if safe_float(row.get("close_price"), 0) > 0
    ]
    clean.sort(key=lambda row: row["trade_date"])
    closes = [float(row["close_price"]) for row in clean]
    if len(closes) < 25:
        raise ValueError("生成预测至少需要 25 个交易日的日线数据")

    indicators = compute_indicators(clean)
    metrics = indicators["metrics"]
    price = closes[-1]
    returns = daily_returns(closes)
    lookback = int(tuned["volatility_lookback_days"])
    sample = returns[-lookback:] if len(returns) >= 20 else returns
    sigma_daily = statistics.pstdev(sample) if len(sample) >= 3 else 0.008
    sigma_daily = _clip(sigma_daily, tuned["sigma_floor"], tuned["sigma_cap"])

    ma20 = safe_float(metrics.get("ma20"), price)
    ma50 = safe_float(metrics.get("ma50"), price)
    rsi = safe_float(metrics.get("rsi14"), 50)
    momentum5 = (closes[-1] / closes[-6] - 1) if len(closes) >= 6 else 0.0
    momentum20 = (closes[-1] / closes[-21] - 1) if len(closes) >= 21 else 0.0
    slope_window = math.log(closes[-20] / closes[-21]) if len(closes) >= 21 else 0.0
    log_values = [math.log(value) for value in closes[-25:]]
    slope20 = _linear_slope(log_values) or slope_window
    mean_reversion = _clip(
        (ma20 / price - 1) * tuned["mean_reversion_strength"], -0.0012, 0.0012
    )

    drift = (
        tuned["momentum5_weight"] * (momentum5 / 5)
        + tuned["momentum20_weight"] * (momentum20 / 20)
        + tuned["slope20_weight"] * slope20
        + tuned["mean_reversion_weight"] * mean_reversion
        + tuned["drift_bias"]
    )
    if rsi >= 72:
        drift -= tuned["rsi_extreme_adjust"]
    elif rsi <= 28:
        drift += tuned["rsi_extreme_adjust"]
    drift = _clip(drift, -tuned["drift_clip"], tuned["drift_clip"])

    last_date = clean[-1]["trade_date"]
    if isinstance(last_date, datetime):
        last_date = last_date.date()
    if not isinstance(last_date, date):
        last_date = generated_at.date()
    future_dates = next_weekdays(last_date, horizon)

    z = tuned["confidence_z"]  # 默认对应 80% 双侧区间
    points: list[dict[str, Any]] = []
    cumulative = 0.0
    for index, target_date in enumerate(future_dates, start=1):
        decay = 0.965 ** index
        cumulative += drift * decay
        center = price * math.exp(cumulative)
        sigma_h = sigma_daily * math.sqrt(index) * tuned["uncertainty_scale"]
        lower = center * math.exp(-z * sigma_h)
        upper = center * math.exp(z * sigma_h)
        points.append(
            {
                "target_date": target_date,
                "day_index": index,
                "predicted_price": round(center, 2),
                "lower_bound": round(lower, 2),
                "upper_bound": round(upper, 2),
                "confidence": 80.0,
            }
        )

    final = points[-1]
    change_pct = (final["predicted_price"] / price - 1) * 100
    direction = "上行" if change_pct > 1.2 else "下行" if change_pct < -1.2 else "震荡"
    confidence_note = (
        "路径方向较为明确"
        if abs(change_pct) > 3
        else "方向信号有限，区间比点位更有参考价值"
    )
    summary = (
        f"模型对未来 {horizon} 个交易日给出{direction}路径，"
        f"中枢约 {final['predicted_price']:.2f}，较最新价 {change_pct:+.2f}%；"
        f"80% 统计区间 {final['lower_bound']:.2f}–{final['upper_bound']:.2f}。"
        f"{confidence_note}。"
    )

    return {
        "symbol": clean[-1].get("symbol", "AU9999"),
        "model": f"{MODEL_NAME} v{model_version}",
        "model_name": MODEL_NAME,
        "model_version": model_version,
        "model_signature": MODEL_SIGNATURE,
        "algorithm_version_id": algorithm_version_id,
        "params": tuned,
        "generated_at": generated_at,
        "base_price": round(price, 2),
        "base_date": last_date,
        "horizon": horizon,
        "confidence": 80.0,
        "direction": direction,
        "change_pct": round(change_pct, 2),
        "target_price": final["predicted_price"],
        "target_date": final["target_date"],
        "range_low": final["lower_bound"],
        "range_high": final["upper_bound"],
        "summary": summary,
        "points": points,
        "features": {
            "momentum5": round(momentum5 * 100, 2),
            "momentum20": round(momentum20 * 100, 2),
            "slope20": round(slope20 * 100, 4),
            "drift_daily_pct": round(drift * 100, 4),
            "sigma_daily_pct": round(sigma_daily * 100, 3),
            "uncertainty_scale": tuned["uncertainty_scale"],
            "drift_bias_pct": round(tuned["drift_bias"] * 100, 4),
            "rsi14": round(rsi, 2) if rsi is not None else None,
            "ma20": round(ma20, 2) if ma20 is not None else None,
            "ma50": round(ma50, 2) if ma50 is not None else None,
        },
        "technical_score": technical_score(metrics),
        "metrics": metrics,
    }


def forecast_point_to_meta(point: dict[str, Any]) -> dict[str, Any]:
    """把预测点转换为数据库插入行所需字段。"""
    return {
        "target_date": point["target_date"],
        "predicted_price": point["predicted_price"],
        "lower_bound": point["lower_bound"],
        "upper_bound": point["upper_bound"],
        "confidence": point["confidence"],
    }