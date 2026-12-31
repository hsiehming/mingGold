"""AI 模拟黄金交易。

每个模拟用户拥有独立现金、黄金持仓和投资周期。系统每天根据当前预测、
综合评分和剩余投资天数计算目标黄金仓位：
- 只在目标仓位与实际仓位偏离超过阈值时交易；
- 临近投资周期结束时主动降低仓位；
- 周期到期自动清算、生成总结，并把组合结果回灌到算法参数。
"""

from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta
from typing import Any

import algorithm as algo
import tracking
from utils import json_dumps, now_local, safe_float

log = logging.getLogger(__name__)

MODEL_DISCLAIMER = "模拟交易仅用于算法研究与软件开发，不构成投资建议。"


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


def _round_money(value: Any) -> float:
    return round(safe_float(value, 0.0) or 0.0, 2)


def _floor_grams(value: float) -> float:
    """黄金按 0.01 克向下取整，避免买入超出现金。"""
    return round(math.floor(max(value, 0.0) * 100 + 1e-9) / 100, 2)


def market_context(db: Any) -> dict[str, Any]:
    rows = db.latest_daily("AU9999", limit=5)
    if not rows:
        raise RuntimeError("尚无黄金日线数据，无法执行模拟交易")
    last = rows[-1]
    price = safe_float(last["close_price"])
    price_date = _as_date(last["trade_date"])
    if not price or not price_date:
        raise RuntimeError("黄金行情价格无效")
    run = tracking.latest_live_run(db, "AU9999")
    points = tracking.run_points(db, run["id"]) if run else []
    analysis = db.latest_analysis("AU9999")
    active = algo.get_active_version(db)
    forecast_change = 0.0
    forecast_run_id = None
    if run and points:
        last_point = safe_float(points[-1]["predicted_price"])
        base = safe_float(run["base_price"])
        if last_point and base:
            forecast_change = (last_point / base - 1) * 100
        forecast_run_id = int(run["id"])
    return {
        "price": price,
        "price_date": price_date,
        "analysis": analysis or {},
        "forecast_run_id": forecast_run_id,
        "forecast_change_pct": forecast_change,
        "composite_score": safe_float((analysis or {}).get("composite_score"), 0.0) or 0.0,
        "technical_score": safe_float((analysis or {}).get("technical_score"), 0.0) or 0.0,
        "news_score": safe_float((analysis or {}).get("news_score"), 0.0) or 0.0,
        "stance": (analysis or {}).get("stance") or "中性",
        "algorithm": active,
        "params": active["params"],
    }


def _get_user(db: Any, user_id: int) -> dict[str, Any] | None:
    return db.fetch_one("SELECT * FROM sim_users WHERE id = %s", (int(user_id),))


def _account(user: dict[str, Any], price: float) -> dict[str, float]:
    cash = safe_float(user.get("cash"), 0.0) or 0.0
    grams = safe_float(user.get("gold_grams"), 0.0) or 0.0
    total = cash + grams * price
    initial = safe_float(user.get("initial_cash"), 0.0) or 0.0
    initial_price = safe_float(user.get("initial_gold_price"), 0.0) or 0.0
    return {
        "total_assets": round(total, 2),
        "pnl": round(total - initial, 2),
        "return_pct": round((total / initial - 1) * 100, 4) if initial else 0.0,
        "position_pct": round((grams * price / total) * 100, 2) if total > 0 else 0.0,
        "benchmark_pct": round((price / initial_price - 1) * 100, 4) if initial_price else 0.0,
    }


def _user_payload(db: Any, user: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    price = context["price"]
    account = _account(user, price)
    end_date = _as_date(user["end_date"])
    start_date = _as_date(user["start_date"])
    today = now_local().date()
    days_left = max(0, (end_date - today).days) if end_date else 0
    report = db.fetch_one("SELECT id FROM sim_reports WHERE user_id = %s", (user["id"],))
    return {
        "id": user["id"],
        "name": user["name"],
        "status": user["status"],
        "initial_cash": round(safe_float(user["initial_cash"], 0.0) or 0.0, 2),
        "cash": round(safe_float(user["cash"], 0.0) or 0.0, 2),
        "gold_grams": round(safe_float(user["gold_grams"], 0.0) or 0.0, 4),
        "avg_cost": round(safe_float(user["avg_cost"], 0.0) or 0.0, 2),
        "initial_gold_price": round(safe_float(user["initial_gold_price"], 0.0) or 0.0, 2),
        "investment_days": int(user["investment_days"]),
        "start_date": start_date,
        "end_date": end_date,
        "days_left": days_left,
        "realized_pnl": round(safe_float(user["realized_pnl"], 0.0) or 0.0, 2),
        "total_fees": round(safe_float(user["total_fees"], 0.0) or 0.0, 2),
        "last_decision": user.get("last_decision"),
        "last_decision_reason": user.get("last_decision_reason"),
        "last_run_at": user.get("last_run_at"),
        "algorithm_version": user.get("algorithm_version"),
        "report_id": report["id"] if report else None,
        **account,
    }


def list_users(db: Any, page: int = 1, page_size: int = 6) -> dict[str, Any]:
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 30))
    total_row = db.fetch_one("SELECT COUNT(*) AS n FROM sim_users")
    total = int(total_row["n"]) if total_row else 0
    rows = db.fetch_all(
        """
        SELECT * FROM sim_users
        ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, created_at DESC
        LIMIT %s OFFSET %s
        """,
        (page_size, (page - 1) * page_size),
    )
    context = market_context(db)
    items = [_user_payload(db, row, context) for row in rows]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, math.ceil(total / page_size)),
        "market": {
            "price": context["price"],
            "price_date": context["price_date"],
            "stance": context["stance"],
            "composite_score": context["composite_score"],
            "forecast_change_pct": context["forecast_change_pct"],
            "algorithm_version": context["algorithm"]["version"],
            "strategy": {
                "base_allocation_pct": round(
                    context["params"]["trade_base_allocation"] * 100, 2
                ),
                "max_allocation_pct": round(
                    context["params"]["trade_max_allocation"] * 100, 2
                ),
                "signal_threshold": round(
                    context["params"]["trade_signal_threshold"], 2
                ),
                "rebalance_threshold_pct": round(
                    context["params"]["trade_rebalance_threshold"] * 100, 2
                ),
                "fee_rate_pct": round(
                    context["params"]["trade_fee_rate"] * 100, 4
                ),
                "end_buffer_days": int(context["params"]["trade_end_buffer_days"]),
            },
        },
    }


def create_user(
    db: Any, name: str, initial_cash: float, investment_days: int
) -> dict[str, Any]:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("用户名称不能为空")
    if len(clean_name) > 64:
        raise ValueError("用户名称不能超过 64 个字符")
    if db.fetch_one("SELECT id FROM sim_users WHERE name = %s", (clean_name,)):
        raise ValueError("该用户名称已存在")
    cash = safe_float(initial_cash)
    if cash is None or cash < 1000:
        raise ValueError("初始资金不能低于 1,000 元")
    if cash > 100_000_000:
        raise ValueError("初始资金过大")
    days = int(investment_days)
    if days < 1 or days > 3650:
        raise ValueError("投资周期需在 1–3650 天之间")
    context = market_context(db)
    today = now_local().date()
    end_date = today + timedelta(days=days)
    active = context["algorithm"]
    user_id = db.insert(
        """
        INSERT INTO sim_users
            (name, initial_cash, cash, gold_grams, avg_cost, initial_gold_price,
             investment_days, start_date, end_date, status, realized_pnl, total_fees,
             last_decision, last_decision_reason, algorithm_version, created_at, updated_at)
        VALUES (%s, %s, %s, 0, 0, %s, %s, %s, %s, 'active', 0, 0,
                'hold', %s, %s, %s, %s)
        """,
        (
            clean_name,
            round(cash, 2),
            round(cash, 2),
            context["price"],
            days,
            today,
            end_date,
            "账户已创建，等待 AI 执行首个交易日决策。",
            active["version"],
            now_local(),
            now_local(),
        ),
    )
    _upsert_snapshot(
        db,
        user_id=user_id,
        snapshot_date=today,
        price=context["price"],
        cash=cash,
        grams=0.0,
        initial_cash=cash,
        initial_gold_price=context["price"],
        decision="hold",
        reason="账户已创建，等待 AI 执行首个交易日决策。",
    )
    user = _get_user(db, user_id)
    return _user_payload(db, user, context)


def _upsert_snapshot(
    db: Any,
    user_id: int,
    snapshot_date: date,
    price: float,
    cash: float,
    grams: float,
    initial_cash: float,
    initial_gold_price: float,
    decision: str,
    reason: str,
) -> None:
    price = safe_float(price, 0.0) or 0.0
    cash = safe_float(cash, 0.0) or 0.0
    grams = safe_float(grams, 0.0) or 0.0
    initial_cash = safe_float(initial_cash, 0.0) or 0.0
    initial_gold_price = safe_float(initial_gold_price, 0.0) or 0.0
    total = cash + grams * price
    pnl = total - initial_cash
    pnl_pct = (total / initial_cash - 1) * 100 if initial_cash else 0.0
    benchmark = (price / initial_gold_price - 1) * 100 if initial_gold_price else 0.0
    position = grams * price / total * 100 if total > 0 else 0.0
    db.execute(
        """
        INSERT INTO sim_snapshots
            (user_id, snapshot_date, gold_price, cash, gold_grams, total_assets,
             pnl, pnl_pct, position_pct, benchmark_pct, decision, decision_reason, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            gold_price = VALUES(gold_price), cash = VALUES(cash), gold_grams = VALUES(gold_grams),
            total_assets = VALUES(total_assets), pnl = VALUES(pnl), pnl_pct = VALUES(pnl_pct),
            position_pct = VALUES(position_pct), benchmark_pct = VALUES(benchmark_pct),
            decision = VALUES(decision), decision_reason = VALUES(decision_reason)
        """,
        (
            int(user_id),
            snapshot_date,
            price,
            round(cash, 2),
            round(grams, 4),
            round(total, 2),
            round(pnl, 2),
            round(pnl_pct, 4),
            round(position, 2),
            round(benchmark, 4),
            decision,
            reason[:500],
            now_local(),
        ),
    )


def _insert_trade(
    db: Any,
    user_id: int,
    trade_date: date,
    side: str,
    price: float,
    grams: float,
    amount: float,
    fee: float,
    realized_pnl: float,
    cash_after: float,
    grams_after: float,
    position_pct: float,
    reason: str,
    context: dict[str, Any],
) -> None:
    now = now_local()
    db.execute(
        """
        INSERT INTO sim_trades
            (user_id, trade_date, trade_time, side, price, grams, amount, fee,
             realized_pnl, cash_after, grams_after, position_pct, reason,
             forecast_run_id, algorithm_version, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            int(user_id),
            trade_date,
            now,
            side,
            price,
            round(grams, 4),
            round(amount, 2),
            round(fee, 2),
            round(realized_pnl, 2),
            round(cash_after, 2),
            round(grams_after, 4),
            round(position_pct, 2),
            reason[:500],
            context.get("forecast_run_id"),
            context["algorithm"]["version"],
            now,
        ),
    )


def _user_trades(db: Any, user_id: int, limit: int = 20) -> list[dict[str, Any]]:
    return db.fetch_all(
        "SELECT * FROM sim_trades WHERE user_id = %s ORDER BY trade_time DESC LIMIT %s",
        (int(user_id), int(limit)),
    )


def _execute_buy(
    db: Any,
    user: dict[str, Any],
    context: dict[str, Any],
    target_pct: float,
    signal_text: str,
) -> dict[str, Any]:
    price = context["price"]
    params = context["params"]
    fee_rate = params["trade_fee_rate"]
    cash = safe_float(user["cash"], 0.0) or 0.0
    grams = safe_float(user["gold_grams"], 0.0) or 0.0
    total = cash + grams * price
    target_value = total * target_pct
    current_value = grams * price
    gap = target_value - current_value
    if gap <= 0:
        return {"traded": False}
    quantity = _floor_grams(min(gap / (price * (1 + fee_rate)), cash / (price * (1 + fee_rate))))
    if quantity < 0.01:
        return {"traded": False}
    gross = quantity * price
    fee = gross * fee_rate
    total_cost = gross + fee
    if total_cost > cash:
        quantity = _floor_grams(cash / (price * (1 + fee_rate)))
        gross = quantity * price
        fee = gross * fee_rate
        total_cost = gross + fee
    if quantity < 0.01:
        return {"traded": False}
    new_cash = cash - total_cost
    new_grams = grams + quantity
    old_cost = grams * (safe_float(user["avg_cost"], 0.0) or 0.0)
    new_avg_cost = (old_cost + gross + fee) / new_grams if new_grams > 0 else 0.0
    position_pct = new_grams * price / (new_cash + new_grams * price) * 100 if total > 0 else 0.0
    reason = (
        f"{signal_text}；目标仓位 {target_pct * 100:.1f}%，原仓位 "
        f"{current_value / total * 100 if total else 0:.1f}%，AI 买入 {quantity:.2f} 克。"
    )
    _insert_trade(
        db,
        user["id"],
        context["price_date"],
        "buy",
        price,
        quantity,
        gross,
        fee,
        0.0,
        new_cash,
        new_grams,
        position_pct,
        reason,
        context,
    )
    db.execute(
        """
        UPDATE sim_users
        SET cash = %s, gold_grams = %s, avg_cost = %s, total_fees = total_fees + %s,
            last_trade_date = %s, last_decision = 'buy', last_decision_reason = %s,
            last_run_at = %s, algorithm_version = %s, updated_at = %s
        WHERE id = %s
        """,
        (
            round(new_cash, 2),
            round(new_grams, 4),
            round(new_avg_cost, 4),
            round(fee, 2),
            context["price_date"],
            reason[:500],
            now_local(),
            context["algorithm"]["version"],
            now_local(),
            user["id"],
        ),
    )
    return {
        "traded": True,
        "side": "buy",
        "price": price,
        "grams": quantity,
        "amount": round(gross, 2),
        "fee": round(fee, 2),
        "reason": reason,
        "cash": round(new_cash, 2),
        "gold_grams": round(new_grams, 4),
    }


def _execute_sell(
    db: Any,
    user: dict[str, Any],
    context: dict[str, Any],
    target_pct: float,
    signal_text: str,
    liquidate: bool = False,
) -> dict[str, Any]:
    price = context["price"]
    params = context["params"]
    fee_rate = params["trade_fee_rate"]
    cash = safe_float(user["cash"], 0.0) or 0.0
    grams = safe_float(user["gold_grams"], 0.0) or 0.0
    if grams <= 0:
        return {"traded": False}
    total = cash + grams * price
    target_value = 0.0 if liquidate else total * target_pct
    current_value = grams * price
    gap = current_value - target_value
    if gap <= 0:
        return {"traded": False}
    quantity = min(grams, _floor_grams(gap / price))
    if liquidate:
        quantity = round(grams, 4)
    if quantity < 0.01:
        return {"traded": False}
    gross = quantity * price
    fee = gross * fee_rate
    net = gross - fee
    avg_cost = safe_float(user["avg_cost"], 0.0) or 0.0
    realized = quantity * (price - avg_cost) - fee
    new_cash = cash + net
    new_grams = max(0.0, grams - quantity)
    new_avg_cost = avg_cost if new_grams > 0 else 0.0
    new_total = new_cash + new_grams * price
    position_pct = new_grams * price / new_total * 100 if new_total > 0 else 0.0
    reason = (
        "投资周期结束，AI 清算全部持仓"
        if liquidate
        else (
            f"{signal_text}；目标仓位 {target_pct * 100:.1f}%，原仓位 "
            f"{current_value / total * 100 if total else 0:.1f}%，AI 卖出 {quantity:.2f} 克。"
        )
    )
    _insert_trade(
        db,
        user["id"],
        context["price_date"],
        "sell",
        price,
        quantity,
        gross,
        fee,
        realized,
        new_cash,
        new_grams,
        position_pct,
        reason,
        context,
    )
    db.execute(
        """
        UPDATE sim_users
        SET cash = %s, gold_grams = %s, avg_cost = %s,
            total_fees = total_fees + %s, realized_pnl = realized_pnl + %s,
            last_trade_date = %s, last_decision = 'sell', last_decision_reason = %s,
            last_run_at = %s, algorithm_version = %s, updated_at = %s
        WHERE id = %s
        """,
        (
            round(new_cash, 2),
            round(new_grams, 4),
            round(new_avg_cost, 4),
            round(fee, 2),
            round(realized, 2),
            context["price_date"],
            reason[:500],
            now_local(),
            context["algorithm"]["version"],
            now_local(),
            user["id"],
        ),
    )
    return {
        "traded": True,
        "side": "sell",
        "price": price,
        "grams": quantity,
        "amount": round(gross, 2),
        "fee": round(fee, 2),
        "realized_pnl": round(realized, 2),
        "reason": reason,
        "cash": round(new_cash, 2),
        "gold_grams": round(new_grams, 4),
    }


def run_user(db: Any, user_id: int) -> dict[str, Any]:
    user = _get_user(db, user_id)
    if not user:
        raise ValueError("模拟用户不存在")
    if user["status"] != "active":
        return {"executed": False, "reason": "该账户已完成结算", "user": _user_payload(db, user, market_context(db))}
    context = market_context(db)
    today = now_local().date()
    end_date = _as_date(user["end_date"])
    if end_date and today >= end_date:
        return close_user(db, user_id, reason="投资周期到期，自动清算并生成总结")

    if context["price_date"] != today:
        return {
            "executed": False,
            "reason": f"最新行情日期为 {context['price_date']}，今日尚无新行情，暂不交易",
            "user": _user_payload(db, user, context),
        }
    last_run = user.get("last_run_at")
    if isinstance(last_run, datetime) and last_run.date() == today:
        return {
            "executed": False,
            "reason": "今日 AI 决策已执行，明日再评估",
            "user": _user_payload(db, user, context),
        }

    params = context["params"]
    base = context["price"]
    cash = safe_float(user["cash"], 0.0) or 0.0
    grams = safe_float(user["gold_grams"], 0.0) or 0.0
    total = cash + grams * base
    current_pct = grams * base / total if total > 0 else 0.0
    days_left = max(0, (end_date - today).days) if end_date else 0
    target = (
        params["trade_base_allocation"]
        + context["composite_score"] * params["trade_signal_sensitivity"]
        + max(-5.0, min(5.0, context["forecast_change_pct"])) * 0.02
    )
    threshold_signal = params["trade_signal_threshold"]
    # 强空头信号不建仓；中度空头仅保留极低仓位；强多头才提高目标仓位
    if (
        context["composite_score"] <= -threshold_signal * 2
        or (
            context["composite_score"] <= -threshold_signal
            and context["forecast_change_pct"] <= -1.5
        )
    ):
        target = 0.0
    elif context["composite_score"] <= -threshold_signal:
        target = min(target, params["trade_base_allocation"] * 0.35)
    elif (
        context["composite_score"] >= threshold_signal
        and context["forecast_change_pct"] >= 1.0
    ):
        target = max(
            target,
            min(
                params["trade_max_allocation"],
                params["trade_base_allocation"] + 0.10,
            ),
        )
    if days_left <= int(params["trade_end_buffer_days"]):
        target = 0.0
    target = max(0.0, min(params["trade_max_allocation"], target))
    signal_text = (
        f"综合评分 {context['composite_score']:+.1f}（{context['stance']}），"
        f"15 日预测 {context['forecast_change_pct']:+.2f}%"
    )
    deviation = target - current_pct
    threshold = params["trade_rebalance_threshold"]
    if abs(deviation) < threshold:
        reason = (
            f"{signal_text}，目标仓位 {target * 100:.1f}%，当前仓位 {current_pct * 100:.1f}%，"
            f"偏离 {abs(deviation) * 100:.1f}% 未达到 {threshold * 100:.1f}% 调仓阈值，今日持有不动。"
        )
        db.execute(
            """
            UPDATE sim_users SET last_decision = 'hold', last_decision_reason = %s,
                last_run_at = %s, algorithm_version = %s, updated_at = %s
            WHERE id = %s
            """,
            (reason[:500], now_local(), context["algorithm"]["version"], now_local(), user["id"]),
        )
        _upsert_snapshot(
            db, user["id"], today, base, cash, grams, user["initial_cash"],
            user["initial_gold_price"], "hold", reason,
        )
        user = _get_user(db, user_id)
        return {"executed": True, "decision": "hold", "reason": reason, "user": _user_payload(db, user, context)}

    if target > current_pct:
        result = _execute_buy(db, user, context, target, signal_text)
        decision = "buy"
    else:
        result = _execute_sell(db, user, context, target, signal_text)
        decision = "sell"
    user = _get_user(db, user_id)
    if not result.get("traded"):
        reason = f"{signal_text}，目标仓位 {target * 100:.1f}%，因可交易数量不足，今日未成交。"
        db.execute(
            "UPDATE sim_users SET last_decision = 'hold', last_decision_reason = %s, last_run_at = %s, updated_at = %s WHERE id = %s",
            (reason[:500], now_local(), now_local(), user["id"]),
        )
        _upsert_snapshot(
            db, user["id"], today, base, safe_float(user["cash"]), safe_float(user["gold_grams"]),
            user["initial_cash"], user["initial_gold_price"], "hold", reason,
        )
        user = _get_user(db, user_id)
        return {"executed": True, "decision": "hold", "reason": reason, "user": _user_payload(db, user, context)}

    user = _get_user(db, user_id)
    _upsert_snapshot(
        db, user["id"], today, base, safe_float(user["cash"]), safe_float(user["gold_grams"]),
        user["initial_cash"], user["initial_gold_price"], decision, result["reason"],
    )
    return {
        "executed": True,
        "decision": decision,
        "trade": result,
        "reason": result["reason"],
        "user": _user_payload(db, _get_user(db, user_id), context),
    }


def _portfolio_review(db: Any, current: dict[str, Any]) -> dict[str, Any]:
    previous = db.fetch_all(
        "SELECT * FROM sim_reports ORDER BY generated_at DESC LIMIT 20"
    )
    samples = [
        {
            "return_pct": safe_float(row["return_pct"], 0.0) or 0.0,
            "alpha_pct": safe_float(row["alpha_pct"], 0.0) or 0.0,
            "win_rate_pct": safe_float(row["win_rate_pct"], 0.0) or 0.0,
            "max_drawdown_pct": safe_float(row["max_drawdown_pct"], 0.0) or 0.0,
            "trade_count": int(row.get("trade_count") or 0),
        }
        for row in previous
    ]
    samples.append(current)
    samples = [sample for sample in samples if int(sample.get("trade_count") or 0) > 0]
    if not samples:
        active = algo.get_active_version(db)
        return {
            "metrics": {
                "n_reports": 0,
                "avg_return_pct": 0.0,
                "avg_alpha_pct": 0.0,
                "avg_win_rate_pct": 0.0,
                "avg_max_drawdown_pct": 0.0,
            },
            "changed": False,
            "adjustment": "本期及近期已完成账户均无实际成交，缺少可用于调参的交易样本，本轮不调整参数。",
            "version_before": active["version"],
            "version_after": active["version"],
        }
    n = len(samples)
    avg_alpha = sum(sample["alpha_pct"] for sample in samples) / n
    avg_return = sum(sample["return_pct"] for sample in samples) / n
    avg_win = sum(sample["win_rate_pct"] for sample in samples) / n
    avg_dd = sum(sample["max_drawdown_pct"] for sample in samples) / n
    metrics = {
        "n_reports": n,
        "avg_return_pct": round(avg_return, 3),
        "avg_alpha_pct": round(avg_alpha, 3),
        "avg_win_rate_pct": round(avg_win, 2),
        "avg_max_drawdown_pct": round(avg_dd, 3),
    }
    active = algo.get_active_version(db)
    params = dict(active["params"])
    old = dict(params)
    reasons: list[str] = []
    learning = float(params["learning_rate"])

    if avg_alpha < -0.3 or avg_win < 50:
        params["trade_signal_threshold"] = min(
            30.0, params["trade_signal_threshold"] + 1.5
        )
        params["trade_base_allocation"] = max(
            0.0, params["trade_base_allocation"] - 0.02
        )
        params["mean_reversion_weight"] = min(
            0.8, params["mean_reversion_weight"] * (1 + 0.02 + learning * 0.02)
        )
        params["momentum5_weight"] = max(
            0.05, params["momentum5_weight"] * (1 - 0.01 - learning * 0.01)
        )
        params["uncertainty_scale"] = min(
            2.0, params["uncertainty_scale"] * 1.015
        )
        reasons.append(
            f"组合平均超额收益 {avg_alpha:+.2f}%、平均胜率 {avg_win:.1f}%，"
            "提高交易信号阈值、降低基础仓位，并轻微降低短期动量权重"
        )
    elif avg_alpha > 1.0 and avg_win >= 55 and avg_dd < 12:
        params["trade_signal_threshold"] = max(
            2.0, params["trade_signal_threshold"] - 0.5
        )
        params["trade_base_allocation"] = min(
            params["trade_max_allocation"],
            params["trade_base_allocation"] + 0.02,
        )
        params["momentum5_weight"] = min(
            0.8, params["momentum5_weight"] * (1 + 0.01 + learning * 0.01)
        )
        params["uncertainty_scale"] = max(0.75, params["uncertainty_scale"] * 0.995)
        reasons.append(
            f"组合平均超额收益 {avg_alpha:+.2f}%、胜率 {avg_win:.1f}%、回撤 {avg_dd:.1f}%，"
            "组合表现优于基准，小幅提高基础仓位并降低交易阈值"
        )
    if avg_dd > 15:
        params["trade_max_allocation"] = max(
            params["trade_base_allocation"],
            params["trade_max_allocation"] * 0.95,
        )
        params["trade_rebalance_threshold"] = min(
            0.3, params["trade_rebalance_threshold"] + 0.01
        )
        reasons.append(f"组合平均最大回撤 {avg_dd:.1f}% 偏高，收缩最大仓位并提高调仓阈值")

    params = algo.normalize_params(params)
    changed = any(abs(float(params[key]) - float(old[key])) > 1e-7 for key in old)
    adjustment_text = "；".join(reasons) if reasons else "组合表现未触发参数调整阈值。"
    version_after = active["version"]
    if changed:
        entity = algo.create_version(
            db,
            params=params,
            source="portfolio",
            metrics=metrics,
            change_reason="模拟组合期末复盘：" + adjustment_text,
        )
        version_after = entity["version"]
    return {
        "metrics": metrics,
        "changed": changed,
        "adjustment": adjustment_text,
        "version_before": active["version"],
        "version_after": version_after,
    }


def close_user(db: Any, user_id: int, reason: str = "用户主动结算") -> dict[str, Any]:
    user = _get_user(db, user_id)
    if not user:
        raise ValueError("模拟用户不存在")
    if user["status"] == "completed":
        detail = get_user_detail(db, user_id)
        return {
            "executed": False,
            "reason": "该账户已完成结算",
            "report": detail.get("report") if detail else None,
            "user": detail.get("user") if detail else None,
        }
    context = market_context(db)
    if safe_float(user.get("gold_grams"), 0.0):
        _execute_sell(db, user, context, 0.0, "投资周期结束", liquidate=True)
    user = _get_user(db, user_id)
    cash = safe_float(user["cash"], 0.0) or 0.0
    grams = safe_float(user["gold_grams"], 0.0) or 0.0
    price = context["price"]
    total = cash + grams * price
    initial = safe_float(user["initial_cash"], 0.0) or 0.0
    start_date = _as_date(user["start_date"])
    end_date = _as_date(user["end_date"])
    trades = db.fetch_all(
        "SELECT * FROM sim_trades WHERE user_id = %s ORDER BY trade_time ASC", (user_id,)
    )
    snapshots = db.fetch_all(
        "SELECT * FROM sim_snapshots WHERE user_id = %s ORDER BY snapshot_date ASC", (user_id,)
    )
    # 写入最终资产快照
    final_date = now_local().date()
    _upsert_snapshot(
        db, user_id, final_date, price, cash, grams, initial,
        user["initial_gold_price"], "finalize", reason,
    )
    snapshot_values = [safe_float(row["total_assets"], 0.0) or 0.0 for row in snapshots]
    snapshot_values.append(total)
    peak = initial
    max_drawdown = 0.0
    for value in snapshot_values:
        peak = max(peak, value)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - value) / peak * 100)
    sells = [row for row in trades if row["side"] == "sell"]
    wins = sum(1 for row in sells if safe_float(row["realized_pnl"], 0.0) > 0)
    win_rate = wins / len(sells) * 100 if sells else 0.0
    return_pct = (total / initial - 1) * 100 if initial else 0.0
    benchmark = (
        (price / (safe_float(user["initial_gold_price"], 0.0) or 1) - 1) * 100
    )
    alpha = return_pct - benchmark
    realized = safe_float(user["realized_pnl"], 0.0) or 0.0
    early_note = ""
    if end_date and final_date < end_date:
        early_note = f"（提前结算于 {final_date}）"
    report_summary = (
        f"账户「{user['name']}」模拟周期 {start_date} 至 {end_date}{early_note}："
        f"期初 {initial:,.2f} 元，期末 {total:,.2f} 元，收益率 {return_pct:+.2f}%；"
        f"同期黄金买入持有 {benchmark:+.2f}%，超额收益 {alpha:+.2f}%。"
        f"共交易 {len(trades)} 次（买入 {sum(1 for t in trades if t['side'] == 'buy')} 次、"
        f"卖出 {len(sells)} 次），卖出胜率 {win_rate:.1f}%，最大回撤 {max_drawdown:.2f}%，"
        f"累计手续费 {(safe_float(user['total_fees'], 0.0) or 0.0):,.2f} 元。"
    )
    if not trades:
        ai_review = "本周期 AI 未找到满足仓位偏离阈值的机会，保持空仓等待；无交易样本不能证明策略有效，需在后续周期继续观察。"
    elif alpha > 0.5 and total >= initial:
        ai_review = "AI 的仓位管理与择时取得正收益并跑赢黄金买入持有基准，说明信号与仓位节奏基本匹配。"
    elif total >= initial:
        ai_review = "账户取得正收益，但未显著跑赢黄金基准，择时带来的超额有限，后续应提高有效信号阈值。"
    elif alpha >= 0:
        ai_review = "账户出现亏损，但回撤小于同期黄金下跌，仓位保护发挥了作用，可继续优化入场时机。"
    else:
        ai_review = "账户亏损且弱于黄金基准，说明交易节奏或信号确认不足，需要降低交易频率并强化趋势确认。"
    current_metrics = {
        "return_pct": round(return_pct, 4),
        "alpha_pct": round(alpha, 4),
        "win_rate_pct": round(win_rate, 2),
        "max_drawdown_pct": round(max_drawdown, 4),
        "trade_count": len(trades),
    }
    review = _portfolio_review(db, current_metrics)
    report_json = {
        "summary": report_summary,
        "ai_review": ai_review,
        "metrics": current_metrics,
        "portfolio_learning": review,
    }
    db.execute(
        """
        INSERT INTO sim_reports
            (user_id, generated_at, start_date, end_date, initial_cash, final_assets,
             return_pct, benchmark_return_pct, alpha_pct, realized_pnl, total_fees,
             trade_count, buy_count, sell_count, win_rate_pct, max_drawdown_pct,
             summary, ai_review, parameter_adjustment, algorithm_version_before,
             algorithm_version_after, report_json, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            generated_at = VALUES(generated_at), final_assets = VALUES(final_assets),
            return_pct = VALUES(return_pct), benchmark_return_pct = VALUES(benchmark_return_pct),
            alpha_pct = VALUES(alpha_pct), realized_pnl = VALUES(realized_pnl),
            total_fees = VALUES(total_fees), trade_count = VALUES(trade_count),
            buy_count = VALUES(buy_count), sell_count = VALUES(sell_count),
            win_rate_pct = VALUES(win_rate_pct), max_drawdown_pct = VALUES(max_drawdown_pct),
            summary = VALUES(summary), ai_review = VALUES(ai_review),
            parameter_adjustment = VALUES(parameter_adjustment),
            algorithm_version_before = VALUES(algorithm_version_before),
            algorithm_version_after = VALUES(algorithm_version_after),
            report_json = VALUES(report_json)
        """,
        (
            user_id,
            now_local(),
            start_date,
            end_date,
            initial,
            round(total, 2),
            round(return_pct, 4),
            round(benchmark, 4),
            round(alpha, 4),
            round(realized, 2),
            round(safe_float(user["total_fees"], 0.0) or 0.0, 2),
            len(trades),
            sum(1 for t in trades if t["side"] == "buy"),
            len(sells),
            round(win_rate, 2),
            round(max_drawdown, 4),
            report_summary,
            ai_review,
            review["adjustment"],
            review["version_before"],
            review["version_after"],
            json_dumps(report_json),
            now_local(),
        ),
    )
    db.execute(
        "UPDATE sim_users SET status = 'completed', last_decision = 'finalize', last_decision_reason = %s, last_run_at = %s, updated_at = %s WHERE id = %s",
        (reason[:500], now_local(), now_local(), user_id),
    )
    return {
        "executed": True,
        "reason": reason,
        "report": get_user_detail(db, user_id).get("report"),
        "user": get_user_detail(db, user_id).get("user"),
    }


def get_user_detail(db: Any, user_id: int, trade_page: int = 1, page_size: int = 10) -> dict[str, Any] | None:
    user = _get_user(db, user_id)
    if not user:
        return None
    context = market_context(db)
    trade_page = max(1, int(trade_page))
    page_size = max(1, min(int(page_size), 50))
    total_trades = db.fetch_one(
        "SELECT COUNT(*) AS n FROM sim_trades WHERE user_id = %s", (user_id,)
    )
    total = int(total_trades["n"]) if total_trades else 0
    trades = db.fetch_all(
        """
        SELECT * FROM sim_trades WHERE user_id = %s
        ORDER BY trade_time DESC LIMIT %s OFFSET %s
        """,
        (user_id, page_size, (trade_page - 1) * page_size),
    )
    snapshots = db.fetch_all(
        "SELECT * FROM sim_snapshots WHERE user_id = %s ORDER BY snapshot_date ASC",
        (user_id,),
    )
    report = db.fetch_one("SELECT * FROM sim_reports WHERE user_id = %s", (user_id,))
    return {
        "user": _user_payload(db, user, context),
        "trades": {
            "items": trades,
            "total": total,
            "page": trade_page,
            "page_size": page_size,
            "pages": max(1, math.ceil(total / page_size)),
        },
        "snapshots": snapshots,
        "report": report,
        "strategy": {
            "base_allocation_pct": round(context["params"]["trade_base_allocation"] * 100, 2),
            "max_allocation_pct": round(context["params"]["trade_max_allocation"] * 100, 2),
            "signal_threshold": round(context["params"]["trade_signal_threshold"], 2),
            "rebalance_threshold_pct": round(
                context["params"]["trade_rebalance_threshold"] * 100, 2
            ),
            "fee_rate_pct": round(context["params"]["trade_fee_rate"] * 100, 4),
            "end_buffer_days": int(context["params"]["trade_end_buffer_days"]),
        },
        "market": {
            "price": context["price"],
            "price_date": context["price_date"],
            "stance": context["stance"],
            "composite_score": context["composite_score"],
            "forecast_change_pct": context["forecast_change_pct"],
        },
        "disclaimer": MODEL_DISCLAIMER,
    }


def run_all_active(db: Any) -> dict[str, Any]:
    users = db.fetch_all("SELECT id, name FROM sim_users WHERE status = 'active' ORDER BY id ASC")
    results = []
    for user in users:
        try:
            result = run_user(db, int(user["id"]))
            results.append(
                {
                    "user_id": user["id"],
                    "name": user["name"],
                    "executed": result.get("executed"),
                    "decision": result.get("decision"),
                    "reason": result.get("reason", "")[:200],
                }
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("模拟用户 %s AI交易失败", user["id"])
            results.append(
                {"user_id": user["id"], "name": user["name"], "executed": False, "error": str(exc)}
            )
    return {
        "users": len(users),
        "executed": sum(1 for item in results if item.get("executed")),
        "results": results,
    }