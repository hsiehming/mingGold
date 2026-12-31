"""本地预测算法的版本、参数与自学习策略。

- 每套参数以 algorithm_versions 中的一行 JSON 留存；
- 手工调整或每日自学习都会创建新版本，并保留旧版本；
- 参数调整均有硬性边界，避免异常样本导致模型发散。
"""

from __future__ import annotations

import json
import logging
import math
from datetime import date, datetime
from typing import Any

from forecast import (
    DEFAULT_ALGORITHM_PARAMS,
    MODEL_NAME,
    MODEL_VERSION,
    PARAM_BOUNDS,
    normalize_params,
)
from utils import json_dumps, now_local, safe_float

log = logging.getLogger(__name__)

PARAM_META: dict[str, dict[str, Any]] = {
    "momentum5_weight": {
        "label": "短期动量权重",
        "description": "5 日动量在预测漂移中的权重",
        "step": 0.01,
        "visible": True,
    },
    "momentum20_weight": {
        "label": "中期动量权重",
        "description": "20 日动量在预测漂移中的权重",
        "step": 0.01,
        "visible": False,
    },
    "slope20_weight": {
        "label": "趋势斜率权重",
        "description": "20 日对数价格回归斜率的权重",
        "step": 0.01,
        "visible": True,
    },
    "mean_reversion_weight": {
        "label": "均值回归权重",
        "description": "价格偏离 MA20 后的回归修正权重",
        "step": 0.01,
        "visible": True,
    },
    "mean_reversion_strength": {
        "label": "回归强度",
        "description": "MA20 偏离转换为回归漂移的强度",
        "step": 0.001,
        "visible": False,
    },
    "rsi_extreme_adjust": {
        "label": "RSI 极值修正",
        "description": "RSI 超买/超卖时对日漂移的修正量",
        "step": 0.0001,
        "visible": False,
    },
    "volatility_lookback_days": {
        "label": "波动率回看天数",
        "description": "估算日波动率使用的历史收益样本天数",
        "step": 1,
        "visible": False,
    },
    "sigma_floor": {
        "label": "波动率下限",
        "description": "日波动率估算下限",
        "step": 0.0001,
        "visible": False,
    },
    "sigma_cap": {
        "label": "波动率上限",
        "description": "日波动率估算上限",
        "step": 0.0001,
        "visible": False,
    },
    "drift_clip": {
        "label": "单日漂移上限",
        "description": "模型允许的最大单日对数漂移",
        "step": 0.0001,
        "visible": False,
    },
    "drift_bias": {
        "label": "漂移校正量",
        "description": "根据历史偏差自动加入的每日漂移校正",
        "step": 0.00001,
        "display_scale": 100,
        "display_unit": "%/日",
        "visible": True,
    },
    "uncertainty_scale": {
        "label": "波动率尺度",
        "description": "用于放大或收窄 80% 预测区间",
        "step": 0.01,
        "visible": True,
    },
    "confidence_z": {
        "label": "区间置信系数",
        "description": "正态分布区间系数，默认 1.2816 对应 80%",
        "step": 0.001,
        "visible": False,
    },
    "learning_rate": {
        "label": "自学习步长",
        "description": "每次参数校正采用的误差比例",
        "step": 0.01,
        "visible": True,
    },
    "min_evaluations_for_learning": {
        "label": "最小验证样本数",
        "description": "启动自学习所需的最少已验证预测点",
        "step": 1,
        "visible": False,
    },
    "min_learning_interval_days": {
        "label": "自学习最小间隔",
        "description": "两次自动升级之间的最少天数",
        "step": 1,
        "visible": False,
    },
    "trade_base_allocation": {
        "label": "模拟交易基础仓位",
        "description": "AI 模拟交易的中性信号目标黄金仓位",
        "step": 0.01,
        "display_scale": 100,
        "display_unit": "%",
        "visible": True,
    },
    "trade_signal_sensitivity": {
        "label": "信号仓位敏感度",
        "description": "综合评分每 1 分对应的目标仓位变化",
        "step": 0.001,
        "visible": False,
    },
    "trade_max_allocation": {
        "label": "模拟交易最大仓位",
        "description": "AI 模拟交易允许的最高黄金仓位",
        "step": 0.01,
        "display_scale": 100,
        "display_unit": "%",
        "visible": True,
    },
    "trade_signal_threshold": {
        "label": "交易信号阈值",
        "description": "低于该综合评分强度时不主动交易",
        "step": 0.5,
        "visible": True,
    },
    "trade_rebalance_threshold": {
        "label": "调仓偏离阈值",
        "description": "目标仓位与实际仓位偏离超过该值才交易",
        "step": 0.01,
        "display_scale": 100,
        "display_unit": "%",
        "visible": True,
    },
    "trade_fee_rate": {
        "label": "模拟手续费率",
        "description": "模拟买卖单边手续费率",
        "step": 0.0001,
        "display_scale": 100,
        "display_unit": "%",
        "visible": False,
    },
    "trade_end_buffer_days": {
        "label": "期末保护天数",
        "description": "投资周期结束前提前降低仓位的天数",
        "step": 1,
        "visible": False,
    },
}


def _json_load(value: Any, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _version_entity(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "version": row["version"],
        "created_at": row["created_at"],
        "source": row["source"],
        "params": normalize_params(_json_load(row.get("params"), {})),
        "metrics": _json_load(row.get("metrics"), {}),
        "change_reason": row.get("change_reason") or "",
        "is_active": bool(row.get("is_active")),
    }


def get_active_version(db: Any) -> dict[str, Any]:
    row = db.fetch_one(
        "SELECT * FROM algorithm_versions WHERE is_active = 1 ORDER BY id DESC LIMIT 1"
    )
    if row:
        return _version_entity(row)
    return create_version(
        db,
        params=dict(DEFAULT_ALGORITHM_PARAMS),
        source="initial",
        metrics={},
        change_reason="初始算法参数：动量、趋势斜率、均值回归与波动率区间。",
        version=MODEL_VERSION,
    )


def create_version(
    db: Any,
    params: dict[str, Any],
    source: str,
    metrics: dict[str, Any],
    change_reason: str,
    version: str | None = None,
) -> dict[str, Any]:
    normalized = normalize_params(params)
    if not version:
        row = db.fetch_one("SELECT COUNT(*) AS n FROM algorithm_versions")
        count = int(row["n"]) if row else 0
        version = MODEL_VERSION if count == 0 else f"1.3.{count}"
    now = now_local()
    payload = (version, now, source, json_dumps(normalized), json_dumps(metrics), change_reason, 1)
    with db.connection(autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE algorithm_versions SET is_active = 0 WHERE is_active = 1")
            cur.execute(
                """
                INSERT INTO algorithm_versions
                    (version, created_at, source, params, metrics, change_reason, is_active)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                payload,
            )
            version_id = int(cur.lastrowid)
        conn.commit()
    db.set_meta("active_algorithm_version_id", str(version_id))
    row = db.fetch_one("SELECT * FROM algorithm_versions WHERE id = %s", (version_id,))
    entity = _version_entity(row) if row else {
        "id": version_id,
        "version": version,
        "created_at": now,
        "source": source,
        "params": normalized,
        "metrics": metrics,
        "change_reason": change_reason,
        "is_active": True,
    }
    log.info("算法版本已更新：v%s（%s）", version, change_reason[:120])
    return entity


def compute_metrics(evaluations: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [row for row in evaluations if row.get("actual_price") is not None]
    if not rows:
        return {
            "n": 0,
            "mape_pct": None,
            "rmse": None,
            "coverage_pct": None,
            "direction_accuracy_pct": None,
            "mean_error_pct": None,
            "avg_interval_width_pct": None,
            "avg_day_index": None,
            "reason_counts": {},
        }
    errors_pct = [safe_float(row.get("error_pct"), 0.0) or 0.0 for row in rows]
    abs_errors = [abs(value) for value in errors_pct]
    within = [1 if row.get("within_interval") else 0 for row in rows]
    directions = [1 if row.get("direction_correct") else 0 for row in rows]
    amounts = [safe_float(row.get("error_amount"), 0.0) or 0.0 for row in rows]
    interval_widths = []
    day_indexes = []
    for row in rows:
        predicted = safe_float(row.get("predicted_price"))
        lower = safe_float(row.get("lower_bound"))
        upper = safe_float(row.get("upper_bound"))
        if predicted and lower is not None and upper is not None:
            interval_widths.append((upper - lower) / predicted * 100)
        day = safe_float(row.get("day_index"))
        if day:
            day_indexes.append(day)
    reason_counts: dict[str, int] = {}
    for row in rows:
        reason = str(row.get("error_reason") or "未归类")
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    n = len(rows)
    return {
        "n": n,
        "mape_pct": round(sum(abs_errors) / n, 3),
        "rmse": round(math.sqrt(sum(value * value for value in amounts) / n), 3),
        "coverage_pct": round(sum(within) / n * 100, 2),
        "direction_accuracy_pct": round(sum(directions) / n * 100, 2),
        "mean_error_pct": round(sum(errors_pct) / n, 3),
        "avg_interval_width_pct": round(sum(interval_widths) / len(interval_widths), 2)
        if interval_widths
        else None,
        "avg_day_index": round(sum(day_indexes) / len(day_indexes), 2) if day_indexes else None,
        "reason_counts": reason_counts,
    }


def derive_parameter_updates(
    active_params: dict[str, Any], metrics: dict[str, Any]
) -> tuple[dict[str, float], list[str]]:
    params = normalize_params(active_params)
    updated = dict(params)
    reasons: list[str] = []
    n = int(metrics.get("n") or 0)
    minimum = int(params["min_evaluations_for_learning"])
    if n < minimum:
        return updated, [f"验证样本 {n} 个，少于自学习门槛 {minimum}，本轮不调整参数。"]

    learning_rate = float(params["learning_rate"])

    coverage = safe_float(metrics.get("coverage_pct"))
    if coverage is not None:
        factor = 1.0
        if coverage < 65:
            factor = 1.10
            reasons.append(f"区间覆盖率仅 {coverage:.1f}%，模型低估了波动风险")
        elif coverage < 75:
            factor = 1.05
            reasons.append(f"区间覆盖率 {coverage:.1f}%，略低于 80% 目标")
        elif coverage > 92:
            factor = 0.97
            reasons.append(f"区间覆盖率 {coverage:.1f}%，区间偏宽，适度收窄")
        if factor != 1.0:
            old_scale = float(updated["uncertainty_scale"])
            updated["uncertainty_scale"] = round(
                max(0.7, min(2.0, old_scale * factor)), 6
            )
            reasons.append(
                f"波动率尺度由 {old_scale:.2f} 调整为 {updated['uncertainty_scale']:.2f}"
            )

    mean_error_pct = safe_float(metrics.get("mean_error_pct"))
    avg_day_index = safe_float(metrics.get("avg_day_index"), 1.0) or 1.0
    if mean_error_pct is not None and abs(mean_error_pct) > 0.08:
        adjustment = learning_rate * (mean_error_pct / 100.0) / max(avg_day_index, 1.0)
        adjustment = max(-0.0004, min(0.0004, adjustment))
        old_bias = float(updated["drift_bias"])
        new_bias = max(-0.002, min(0.002, old_bias + adjustment))
        if abs(new_bias - old_bias) > 1e-8:
            updated["drift_bias"] = round(new_bias, 7)
            reasons.append(
                f"验证点平均偏差 {mean_error_pct:+.3f}%，"
                f"漂移校正由 {old_bias * 100:+.4f}%/日 调整为 {new_bias * 100:+.4f}%/日"
            )

    direction_accuracy = safe_float(metrics.get("direction_accuracy_pct"))
    wrong_direction_share = 0.0
    if n:
        wrong_direction_share = sum(
            1
            for count_reason, count in (metrics.get("reason_counts") or {}).items()
            if "方向" in str(count_reason)
            for _ in range(int(count))
        ) / n
    if (
        direction_accuracy is not None
        and direction_accuracy < 48
        and wrong_direction_share >= 0.25
    ):
        old_momentum = float(updated["momentum5_weight"])
        old_reversion = float(updated["mean_reversion_weight"])
        updated["momentum5_weight"] = round(old_momentum * 0.95, 6)
        updated["mean_reversion_weight"] = round(
            min(0.5, old_reversion * 1.05), 6
        )
        reasons.append(
            f"方向准确率 {direction_accuracy:.1f}% 且反向误差占比 {wrong_direction_share * 100:.1f}%，"
            "轻微降低短期动量权重并提高均值回归权重"
        )

    if not reasons:
        reasons.append("近期验证指标处于合理区间，本轮无需调整参数。")
    return normalize_params(updated), reasons


def maybe_learn(
    db: Any,
    evaluations: list[dict[str, Any]],
    force: bool = False,
) -> dict[str, Any]:
    active = get_active_version(db)
    params = active["params"]
    metrics = compute_metrics(evaluations)
    n = int(metrics.get("n") or 0)
    if n < int(params["min_evaluations_for_learning"]):
        return {
            "learned": False,
            "reason": f"已验证样本 {n} 个，未达到 {params['min_evaluations_for_learning']} 个的学习门槛",
            "metrics": metrics,
            "active": active,
        }

    last_date = db.get_meta("last_algorithm_learning_date")
    last_eval_count = int(db.get_meta("last_algorithm_learning_eval_count", "0") or 0)
    today = now_local().date()
    interval = int(params["min_learning_interval_days"])
    if not force and n <= last_eval_count:
        return {
            "learned": False,
            "reason": f"尚无新增验证点（{n} 个已学习），本轮不调整参数",
            "metrics": metrics,
            "active": active,
        }
    if not force and last_date:
        try:
            previous = date.fromisoformat(last_date)
            if (today - previous).days < interval:
                return {
                    "learned": False,
                    "reason": f"距上次自学习不足 {interval} 天，暂不重复调参",
                    "metrics": metrics,
                    "active": active,
                }
        except ValueError:
            pass

    updated_params, reasons = derive_parameter_updates(params, metrics)
    changed = any(
        abs(float(updated_params[key]) - float(params[key])) > 1e-7 for key in PARAM_BOUNDS
    )
    reason_text = "；".join(reasons)
    if not changed:
        db.execute(
            "UPDATE algorithm_versions SET metrics = %s WHERE id = %s",
            (json_dumps(metrics), active["id"]),
        )
        db.set_meta("last_algorithm_learning_date", today.isoformat())
        db.set_meta("last_algorithm_learning_eval_count", str(n))
        active["metrics"] = metrics
        return {
            "learned": False,
            "reason": reason_text,
            "metrics": metrics,
            "active": active,
        }

    entity = create_version(
        db,
        params=updated_params,
        source="learned",
        metrics=metrics,
        change_reason="自学习调参：" + reason_text,
    )
    db.set_meta("last_algorithm_learning_date", today.isoformat())
    db.set_meta("last_algorithm_learning_eval_count", str(n))
    return {
        "learned": True,
        "reason": reason_text,
        "metrics": metrics,
        "active": entity,
    }


def apply_manual_params(
    db: Any,
    updates: dict[str, Any],
    metrics: dict[str, Any] | None = None,
    reason_prefix: str = "手工实时调参",
    source: str = "manual",
) -> dict[str, Any]:
    active = get_active_version(db)
    params = dict(active["params"])
    invalid: list[str] = []
    changes: list[str] = []
    for key, raw in updates.items():
        if key not in PARAM_BOUNDS:
            invalid.append(f"未知参数 {key}")
            continue
        number = safe_float(raw)
        if number is None:
            invalid.append(f"{key} 不是有效数字")
            continue
        low, high = PARAM_BOUNDS[key]
        if number < low or number > high:
            invalid.append(f"{key} 超出范围 [{low}, {high}]")
            continue
        if key in {
            "volatility_lookback_days",
            "min_evaluations_for_learning",
            "min_learning_interval_days",
            "trade_end_buffer_days",
        }:
            number = int(round(number))
        old_value = float(params[key])
        if abs(float(number) - old_value) > 1e-9:
            params[key] = float(number)
            changes.append(f"{PARAM_META.get(key, {}).get('label', key)} {old_value:g}→{float(number):g}")
    if invalid:
        raise ValueError("；".join(invalid))
    if not changes:
        return {"changed": False, "active": active, "changes": []}
    entity = create_version(
        db,
        params=params,
        source=source,
        metrics=metrics or active.get("metrics") or {},
        change_reason=reason_prefix + "：" + "；".join(changes),
    )
    return {"changed": True, "active": entity, "changes": changes}


def recent_versions(db: Any, limit: int = 10) -> list[dict[str, Any]]:
    rows = db.fetch_all(
        "SELECT * FROM algorithm_versions ORDER BY id DESC LIMIT %s", (int(limit),)
    )
    return [_version_entity(row) for row in rows]


def param_metadata() -> list[dict[str, Any]]:
    result = []
    for key, bounds in PARAM_BOUNDS.items():
        meta = PARAM_META.get(key, {"label": key, "description": ""})
        item = {
            "key": key,
            "label": meta.get("label", key),
            "description": meta.get("description", ""),
            "min": bounds[0],
            "max": bounds[1],
            "step": meta.get("step", 0.01),
            "visible": bool(meta.get("visible", False)),
            "display_scale": meta.get("display_scale", 1),
            "display_unit": meta.get("display_unit", ""),
        }
        result.append(item)
    return result