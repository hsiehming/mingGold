"""预测留档、实际验证、误差归因与历史回溯。

预测批次按“自然日 + 类型”保存：
- live：每天更新一份实盘预测快照，下一自然日自动形成新批次；
- backtest：首次启用时用历史数据重建的算法回测批次。
每个批次下保留 15 个交易日的预测点，实际价格产生后写入验证表。
"""

from __future__ import annotations

import bisect
from datetime import date, datetime, time, timedelta
from typing import Any

from algorithm import compute_metrics, get_active_version
from forecast import build_forecast
from utils import json_dumps, now_local, safe_float

MODEL_NAME = "MingGold Quant Ensemble"


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return None
    return None


def _run_id_for(db: Any, symbol: str, run_date: date, run_type: str) -> int | None:
    row = db.fetch_one(
        """
        SELECT id FROM forecast_runs
        WHERE symbol = %s AND run_date = %s AND run_type = %s LIMIT 1
        """,
        (symbol, run_date, run_type),
    )
    return int(row["id"]) if row else None


def persist_forecast_run(
    db: Any,
    forecast: dict[str, Any],
    run_type: str = "live",
    run_date: date | None = None,
) -> int:
    """保存或更新一个预测批次及其 15 个预测点。"""
    symbol = forecast.get("symbol", "AU9999")
    base_date = _as_date(forecast.get("base_date")) or now_local().date()
    run_date = run_date or forecast["generated_at"].date()
    now = now_local()
    db.execute(
        """
        INSERT INTO forecast_runs
            (symbol, run_date, run_type, generated_at, base_date, base_price, horizon,
             algorithm_version_id, model, model_version, confidence, parameters, features,
             summary, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            generated_at = VALUES(generated_at), base_date = VALUES(base_date),
            base_price = VALUES(base_price), horizon = VALUES(horizon),
            algorithm_version_id = VALUES(algorithm_version_id), model = VALUES(model),
            model_version = VALUES(model_version), confidence = VALUES(confidence),
            parameters = VALUES(parameters), features = VALUES(features),
            summary = VALUES(summary), updated_at = VALUES(updated_at)
        """,
        (
            symbol,
            run_date,
            run_type,
            forecast["generated_at"],
            base_date,
            forecast["base_price"],
            forecast["horizon"],
            forecast.get("algorithm_version_id"),
            forecast.get("model_name", MODEL_NAME),
            forecast.get("model_version", "1.3.0"),
            forecast["confidence"],
            json_dumps(forecast.get("params") or {}),
            json_dumps(forecast.get("features") or {}),
            forecast.get("summary") or "",
            now,
            now,
        ),
    )
    run_id = _run_id_for(db, symbol, run_date, run_type)
    if not run_id:
        raise RuntimeError("预测批次写入后未能取得 run_id")

    db.execute("DELETE FROM gold_forecasts WHERE run_id = %s", (run_id,))
    point_rows = [
        (
            run_id,
            symbol,
            forecast.get("model", MODEL_NAME),
            forecast["generated_at"],
            point["target_date"],
            point.get("day_index", index),
            point["predicted_price"],
            point["lower_bound"],
            point["upper_bound"],
            point.get("confidence", 80.0),
            "CNY",
            "元/克",
        )
        for index, point in enumerate(forecast["points"], start=1)
    ]
    db.executemany(
        """
        INSERT INTO gold_forecasts
            (run_id, symbol, model, generated_at, target_date, day_index,
             predicted_price, lower_bound, upper_bound, confidence, currency, unit)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        point_rows,
    )
    return run_id


def _actual_series(db: Any, symbol: str) -> tuple[list[date], dict[date, float]]:
    rows = db.fetch_all(
        "SELECT trade_date, close_price FROM gold_daily WHERE symbol = %s ORDER BY trade_date ASC",
        (symbol,),
    )
    dates: list[date] = []
    prices: dict[date, float] = {}
    for row in rows:
        trade_date = _as_date(row.get("trade_date"))
        close = safe_float(row.get("close_price"))
        if trade_date and close:
            dates.append(trade_date)
            prices[trade_date] = close
    return dates, prices


def _match_actual(
    target_date: date,
    actual_dates: list[date],
    actual_prices: dict[date, float],
    as_of: date,
) -> tuple[date, float] | None:
    """目标日无行情（节假日）时，顺延到之后最近一个已收盘交易日。"""
    index = bisect.bisect_left(actual_dates, target_date)
    if index >= len(actual_dates):
        return None
    actual_date = actual_dates[index]
    if actual_date >= as_of:
        return None
    if (actual_date - target_date).days > 10:
        return None
    return actual_date, actual_prices[actual_date]


def _error_reason(
    actual: float,
    predicted: float,
    lower: float,
    upper: float,
    base_price: float,
    within: bool,
    direction_correct: bool,
    features: dict[str, Any],
) -> str:
    error_pct = (actual - predicted) / predicted * 100 if predicted else 0.0
    if actual > upper:
        if features.get("drift_daily_pct", 0) < 0:
            return "向上突破区间：模型漂移为负，低估了避险或政策驱动的上行脉冲"
        return "向上突破区间：实际上涨强于模型，波动率或趋势斜率估计不足"
    if actual < lower:
        if features.get("drift_daily_pct", 0) > 0:
            return "向下突破区间：模型漂移为正，低估了美元或利率压力的下行冲击"
        return "向下突破区间：实际下跌强于模型，波动率或趋势斜率估计不足"
    if not direction_correct:
        return "区间内方向相反：短期动量与均值回归信号冲突"
    if abs(error_pct) >= 2.5:
        return "区间内幅度偏差较大：漂移估计不足或趋势持续性被低估"
    if abs(error_pct) >= 1.0:
        return "区间内小幅偏差：正常预测误差"
    return "预测与实际基本一致"


def evaluate_forecasts(db: Any, symbol: str = "AU9999", as_of: date | None = None) -> dict[str, Any]:
    """把已到期预测点与真实日线逐条对比，幂等写入验证表。"""
    as_of = as_of or now_local().date()
    actual_dates, actual_prices = _actual_series(db, symbol)
    if not actual_dates:
        return {"evaluated": 0, "pending": 0}

    rows = db.fetch_all(
        """
        SELECT fp.id, fp.run_id, fp.symbol, fp.target_date, fp.day_index,
               fp.predicted_price, fp.lower_bound, fp.upper_bound,
               fr.base_price, fr.features, fr.run_date, fr.run_type
        FROM gold_forecasts fp
        JOIN forecast_runs fr ON fr.id = fp.run_id
        LEFT JOIN forecast_evaluations fe
               ON fe.run_id = fp.run_id AND fe.target_date = fp.target_date
        WHERE fp.symbol = %s AND fp.target_date < %s AND fe.id IS NULL
        ORDER BY fp.target_date ASC
        """,
        (symbol, as_of),
    )
    evaluated = 0
    pending = 0
    now = now_local()
    for row in rows:
        target_date = _as_date(row["target_date"])
        if not target_date:
            continue
        matched = _match_actual(target_date, actual_dates, actual_prices, as_of)
        if not matched:
            pending += 1
            continue
        actual_date, actual = matched
        predicted = safe_float(row["predicted_price"])
        lower = safe_float(row["lower_bound"])
        upper = safe_float(row["upper_bound"])
        base_price = safe_float(row["base_price"])
        if not predicted or lower is None or upper is None or not base_price:
            continue
        error_amount = actual - predicted
        error_pct = error_amount / predicted * 100
        within = 1 if lower <= actual <= upper else 0
        predicted_direction = predicted - base_price
        actual_direction = actual - base_price
        if abs(predicted_direction) / base_price < 0.002:
            direction_correct = 1 if abs(actual_direction) / base_price < 0.002 else 0
        else:
            direction_correct = 1 if (predicted_direction > 0) == (actual_direction > 0) else 0
        try:
            feature_data = json_loads(row.get("features"), {})
        except Exception:  # noqa: BLE001
            feature_data = {}
        reason = _error_reason(
            actual, predicted, lower, upper, base_price, bool(within),
            bool(direction_correct), feature_data,
        )
        diagnostics = {
            "run_type": row.get("run_type"),
            "run_date": row.get("run_date"),
            "target_date": target_date,
            "actual_date": actual_date,
            "base_price": base_price,
            "predicted_price": predicted,
            "actual_price": actual,
            "lower_bound": lower,
            "upper_bound": upper,
            "day_index": row.get("day_index"),
            "features": feature_data,
        }
        db.execute(
            """
            INSERT INTO forecast_evaluations
                (run_id, symbol, target_date, actual_date, day_index, base_price,
                 predicted_price, actual_price, lower_bound, upper_bound, error_amount,
                 error_pct, abs_error, within_interval, direction_correct, error_reason,
                 diagnostics, evaluated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                actual_date = VALUES(actual_date), actual_price = VALUES(actual_price),
                error_amount = VALUES(error_amount), error_pct = VALUES(error_pct),
                abs_error = VALUES(abs_error), within_interval = VALUES(within_interval),
                direction_correct = VALUES(direction_correct), error_reason = VALUES(error_reason),
                diagnostics = VALUES(diagnostics), evaluated_at = VALUES(evaluated_at)
            """,
            (
                row["run_id"],
                symbol,
                target_date,
                actual_date,
                row.get("day_index") or 0,
                base_price,
                predicted,
                actual,
                lower,
                upper,
                round(error_amount, 4),
                round(error_pct, 4),
                round(abs(error_amount), 4),
                within,
                direction_correct,
                reason,
                json_dumps(diagnostics),
                now,
            ),
        )
        evaluated += 1
    return {"evaluated": evaluated, "pending": pending, "as_of": as_of}


def json_loads(value: Any, default: Any) -> Any:
    import json

    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def recent_evaluations(db: Any, symbol: str = "AU9999", limit: int = 500) -> list[dict[str, Any]]:
    return db.fetch_all(
        """
        SELECT * FROM forecast_evaluations
        WHERE symbol = %s
        ORDER BY target_date DESC, id DESC
        LIMIT %s
        """,
        (symbol, int(limit)),
    )


def seed_backtest_history(
    db: Any,
    rows: list[dict[str, Any]],
    run_count: int = 30,
    horizon: int = 15,
) -> dict[str, Any]:
    """首次启用追溯功能时，重建一段历史预测用于回测与自学习。"""
    existing = db.fetch_one(
        "SELECT COUNT(*) AS n FROM forecast_runs WHERE run_type = 'backtest'"
    )
    if existing and int(existing["n"]) > 0:
        return {"seeded": 0, "already": True}

    clean = [row for row in rows if safe_float(row.get("close_price"), 0) > 0]
    clean.sort(key=lambda row: row["trade_date"])
    if len(clean) < 120:
        return {"seeded": 0, "already": False, "reason": "历史数据不足"}
    active = get_active_version(db)
    # 留出 15 个目标交易日，确保回测批次可以被完整验证
    end_index = len(clean) - horizon - 1
    start_index = max(80, end_index - run_count + 1)
    seeded = 0
    for index in range(start_index, end_index + 1):
        row = clean[index]
        base_date = _as_date(row["trade_date"])
        if not base_date:
            continue
        generated_at = datetime.combine(base_date, time(8, 0))
        try:
            forecast = build_forecast(
                clean[: index + 1],
                horizon=horizon,
                generated_at=generated_at,
                params=active["params"],
                model_version=active["version"],
                algorithm_version_id=active["id"],
            )
            persist_forecast_run(
                db, forecast, run_type="backtest", run_date=base_date
            )
            seeded += 1
        except Exception:
            continue
    return {"seeded": seeded, "already": False}


def run_history(
    db: Any,
    symbol: str = "AU9999",
    limit: int = 30,
    offset: int = 0,
    run_type: str | None = None,
) -> list[dict[str, Any]]:
    where = "fr.symbol = %s"
    params: list[Any] = [symbol]
    if run_type in {"live", "backtest"}:
        where += " AND fr.run_type = %s"
        params.append(run_type)
    params.extend([int(limit), int(offset)])
    rows = db.fetch_all(
        f"""
        SELECT fr.*,
               (SELECT predicted_price FROM gold_forecasts fp
                WHERE fp.run_id = fr.id ORDER BY fp.target_date DESC LIMIT 1) AS target_price,
               (SELECT COUNT(*) FROM forecast_evaluations fe WHERE fe.run_id = fr.id) AS eval_count,
               (SELECT AVG(ABS(fe.error_pct)) FROM forecast_evaluations fe WHERE fe.run_id = fr.id) AS mape_pct,
               (SELECT AVG(fe.within_interval) * 100 FROM forecast_evaluations fe WHERE fe.run_id = fr.id) AS coverage_pct,
               (SELECT AVG(fe.direction_correct) * 100 FROM forecast_evaluations fe WHERE fe.run_id = fr.id) AS direction_accuracy_pct,
               (SELECT MAX(fe.actual_date) FROM forecast_evaluations fe WHERE fe.run_id = fr.id) AS last_actual_date
        FROM forecast_runs fr
        WHERE {where}
        ORDER BY fr.run_date DESC, fr.id DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params),
    )
    result = []
    for row in rows:
        base = safe_float(row.get("base_price"))
        target = safe_float(row.get("target_price"))
        result.append(
            {
                "id": row["id"],
                "run_date": row["run_date"],
                "run_type": row["run_type"],
                "generated_at": row["generated_at"],
                "base_date": row["base_date"],
                "base_price": round(base, 2) if base else None,
                "target_price": round(target, 2) if target else None,
                "change_pct": round((target / base - 1) * 100, 2) if base and target else None,
                "model": row["model"],
                "model_version": row["model_version"],
                "eval_count": int(row.get("eval_count") or 0),
                "mape_pct": round(safe_float(row.get("mape_pct"), 0) or 0, 3),
                "coverage_pct": round(safe_float(row.get("coverage_pct"), 0) or 0, 2),
                "direction_accuracy_pct": round(
                    safe_float(row.get("direction_accuracy_pct"), 0) or 0, 2
                ),
                "last_actual_date": row.get("last_actual_date"),
                "summary": row.get("summary") or "",
            }
        )
    return result


def run_history_total(db: Any, symbol: str = "AU9999", run_type: str | None = None) -> int:
    where = "symbol = %s"
    params: list[Any] = [symbol]
    if run_type in {"live", "backtest"}:
        where += " AND run_type = %s"
        params.append(run_type)
    row = db.fetch_one(f"SELECT COUNT(*) AS n FROM forecast_runs WHERE {where}", tuple(params))
    return int(row["n"]) if row else 0


def run_detail(db: Any, run_id: int) -> dict[str, Any] | None:
    run = db.fetch_one("SELECT * FROM forecast_runs WHERE id = %s", (int(run_id),))
    if not run:
        return None
    rows = db.fetch_all(
        """
        SELECT fp.target_date, fp.day_index, fp.predicted_price, fp.lower_bound, fp.upper_bound,
               fe.actual_date, fe.actual_price, fe.error_pct, fe.within_interval,
               fe.direction_correct, fe.error_reason
        FROM gold_forecasts fp
        LEFT JOIN forecast_evaluations fe
               ON fe.run_id = fp.run_id AND fe.target_date = fp.target_date
        WHERE fp.run_id = %s
        ORDER BY fp.day_index ASC, fp.target_date ASC
        """,
        (int(run_id),),
    )
    points = []
    for row in rows:
        points.append(
            {
                "target_date": row["target_date"],
                "day_index": row["day_index"],
                "predicted_price": safe_float(row["predicted_price"]),
                "lower_bound": safe_float(row["lower_bound"]),
                "upper_bound": safe_float(row["upper_bound"]),
                "actual_date": row.get("actual_date"),
                "actual_price": safe_float(row.get("actual_price")),
                "error_pct": safe_float(row.get("error_pct")),
                "within_interval": bool(row.get("within_interval")) if row.get("actual_price") is not None else None,
                "direction_correct": bool(row.get("direction_correct")) if row.get("actual_price") is not None else None,
                "error_reason": row.get("error_reason"),
            }
        )
    metrics = compute_metrics(rows) if any(row.get("actual_price") is not None for row in rows) else {}
    return {
        "id": run["id"],
        "run_date": run["run_date"],
        "run_type": run["run_type"],
        "generated_at": run["generated_at"],
        "base_date": run["base_date"],
        "base_price": safe_float(run["base_price"]),
        "model": run["model"],
        "model_version": run["model_version"],
        "summary": run.get("summary"),
        "parameters": json_loads(run.get("parameters"), {}),
        "features": json_loads(run.get("features"), {}),
        "metrics": metrics,
        "points": points,
    }


def latest_live_run(db: Any, symbol: str = "AU9999") -> dict[str, Any] | None:
    return db.fetch_one(
        """
        SELECT * FROM forecast_runs
        WHERE symbol = %s AND run_type = 'live'
        ORDER BY run_date DESC, updated_at DESC, id DESC LIMIT 1
        """,
        (symbol,),
    )


def run_points(db: Any, run_id: int) -> list[dict[str, Any]]:
    return db.fetch_all(
        "SELECT * FROM gold_forecasts WHERE run_id = %s ORDER BY target_date ASC",
        (int(run_id),),
    )