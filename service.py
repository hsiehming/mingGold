"""业务流程编排：采集、入库、预测、研判、定时调度。"""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime, time as dt_time, timedelta
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

import ai_assistant
import algorithm as algo
import audit
import simulation as sim
import tracking

from config import (
    DISCLAIMER,
    FORECAST_HORIZON,
    MAINTENANCE_HOUR,
    MAINTENANCE_MINUTE,
    NEWS_SYNC_MINUTES,
    PRICE_SYNC_MINUTE,
    SIM_TRADING_HOUR,
    SIM_TRADING_MINUTE,
)
from db import Database
from forecast import build_forecast
from indicators import compute_indicators
from intelligence import (
    aggregate_news_sentiment,
    build_analysis,
    classify_relevance,
    is_duplicate_news_title,
    news_title_key,
    score_news,
)
from market import MarketCollector, MarketDataError
from utils import as_jsonable, json_dumps, now_local, safe_float

log = logging.getLogger(__name__)

# 采集任务类型 → 使用日志的类别与操作名称
TASK_OPERATION_META = {
    "prices": ("行情", "行情抓取"),
    "news": ("资讯", "资讯抓取"),
    "analysis": ("研判", "预测与研判"),
    "maintenance": ("维护", "数据维护"),
    "simulation": ("模拟", "模拟交易执行"),
}

CLEANUP_LABELS = {
    "quotes": "行情快照",
    "hourly": "小时线",
    "news": "资讯",
    "forecasts": "预测点",
    "forecast_runs": "预测批次",
    "forecast_evaluations": "预测验证",
    "sim_snapshots": "模拟快照",
    "sim_trades": "模拟成交",
    "ai_messages": "AI消息",
    "ai_conversations": "AI会话",
    "analysis": "研判",
    "tasks": "任务日志",
    "operations": "使用日志",
    "errors": "错误档案",
}


def _round(value: Any, digits: int = 2) -> float | None:
    number = safe_float(value)
    return round(number, digits) if number is not None else None


def _market_session(now: datetime) -> tuple[bool, str]:
    """AU9999 的近似交易时段，仅用于界面状态提示。"""
    if now.weekday() >= 5:
        return False, "周末休市"
    current = now.time()
    if dt_time(9, 0) <= current <= dt_time(15, 30):
        return True, "日盘交易中"
    if current >= dt_time(21, 0) or current <= dt_time(2, 30):
        return True, "夜盘交易中"
    if dt_time(2, 30) < current < dt_time(9, 0):
        return False, "隔夜休市"
    return False, "日盘已收盘"


class GoldService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.collector = MarketCollector()
        self.scheduler: BackgroundScheduler | None = None
        self._refresh_lock = threading.Lock()
        self._sim_lock = threading.Lock()
        self._bootstrap_done = False
        self._last_error: str | None = None
        self._started_at = now_local()
        self._task_context: dict[int, dict[str, Any]] = {}

    # ------------------------------------------------------------- 任务记录
    def _start_task(self, task_type: str, trigger: str = "auto") -> int:
        started_at = now_local()
        task_id = self.db.insert(
            "INSERT INTO task_runs (task_type, started_at, status, item_count) VALUES (%s, %s, 'running', 0)",
            (task_type, started_at),
        )
        self._task_context[int(task_id)] = {
            "task_type": task_type,
            "trigger": trigger if trigger in {"auto", "manual", "startup"} else "auto",
            "started_at": started_at,
        }
        return task_id

    def _finish_task(self, task_id: int, status: str, count: int, message: str = "") -> None:
        finished_at = now_local()
        self.db.execute(
            """
            UPDATE task_runs
            SET finished_at = %s, status = %s, item_count = %s, message = %s
            WHERE id = %s
            """,
            (finished_at, status, count, message[:1000], task_id),
        )
        context = self._task_context.pop(int(task_id), None)
        if not context:
            return
        category, action = TASK_OPERATION_META.get(
            context["task_type"], ("系统", context["task_type"])
        )
        elapsed_ms = int((finished_at - context["started_at"]).total_seconds() * 1000)
        detail = message or "已完成"
        if count:
            detail = f"{detail} · 处理 {count} 条"
        audit.record_operation(
            action,
            category=category,
            trigger=context["trigger"],
            status="success" if status == "success" else "failed",
            detail=detail,
            result={"task": context["task_type"], "status": status, "item_count": count},
            duration_ms=elapsed_ms,
            occurred_at=finished_at,
        )

    # --------------------------------------------------------------- 数据同步
    def bootstrap_history(self) -> None:
        primary = self.db.fetch_one(
            "SELECT COUNT(*) AS n, MAX(trade_date) AS last_date FROM gold_daily WHERE symbol = 'AU9999'"
        )
        count = int(primary["n"]) if primary else 0
        last_date = primary["last_date"] if primary else None
        stale = not last_date or (now_local().date() - last_date).days > 5
        if count < 500 or stale:
            log.info("首次/增量回填日线数据（%s 条已存在）", count)
            self.collector.sync_daily(self.db, limit=2000)
        else:
            self.collector.sync_daily(self.db, limit=90)

        # 每次启动补齐最近 300 根小时线，保证 1 小时粒度的历史可查
        try:
            self.collector.sync_hourly(self.db, limit=300)
        except Exception as exc:  # noqa: BLE001
            log.warning("小时线回填失败：%s", exc)

        xau = self.db.fetch_one("SELECT COUNT(*) AS n FROM gold_daily WHERE symbol = 'XAU'")
        if not xau or int(xau["n"]) < 50:
            self.collector.sync_xau_daily(self.db)

    def sync_prices(self) -> dict[str, Any]:
        """抓取实时行情、写入快照并更新日线。"""
        quotes: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        try:
            quotes = self.collector.fetch_sina_quotes()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"新浪行情: {exc}")
            log.warning("新浪行情失败：%s", exc)

        if "XAU" not in quotes:
            fallback = self.collector.fetch_xau_fallback()
            if fallback:
                quotes["XAU"] = fallback

        for symbol in ("AU9999", "XAU"):
            quote = quotes.get(symbol)
            if not quote:
                continue
            self.collector.save_quote(self.db, quote)
            self.collector.update_today_from_quote(self.db, quote)

        usd_cny = safe_float((quotes.get("USDCNY") or {}).get("price"))
        if usd_cny:
            self.db.set_meta("usd_cny", f"{usd_cny:.4f}")

        if "AU9999" not in quotes:
            raise MarketDataError("沪金 AU9999 行情获取失败；" + "；".join(errors))

        try:
            hourly_count = self.collector.sync_hourly(self.db, limit=16)
            self.db.set_meta("last_hourly_sync", now_local().isoformat(sep=" "))
        except Exception as exc:  # noqa: BLE001
            hourly_count = 0
            log.warning("小时线增量同步失败：%s", exc)

        self.db.set_meta("last_price_sync", now_local().isoformat(sep=" "))
        self.db.set_meta("last_price_source", quotes["AU9999"].get("source", "sina"))
        return {
            "quotes": len([key for key in quotes if key != "USDCNY"]),
            "hourly": hourly_count,
            "usd_cny": usd_cny,
        }

    def sync_news(self) -> dict[str, Any]:
        items = self.collector.fetch_news()
        count = self.collector.save_news(self.db, items)
        self.db.set_meta("last_news_sync", now_local().isoformat(sep=" "))
        return {"fetched": len(items), "saved": count}

    def rescore_stored_news(self) -> dict[str, int]:
        """模型升级后重算历史资讯情绪，并移除已不符合相关性的旧条目。"""
        rows = self.db.fetch_all(
            "SELECT id, title, summary FROM gold_news WHERE published_at >= %s",
            (now_local() - timedelta(days=180),),
        )
        updates: list[tuple[Any, ...]] = []
        deletions: list[tuple[int]] = []
        for row in rows:
            relevance = classify_relevance(row.get("title") or "", row.get("summary") or "")
            if not relevance:
                deletions.append((row["id"],))
                continue
            sentiment = score_news(row.get("title") or "", row.get("summary") or "")
            updates.append(
                (
                    sentiment["sentiment_score"],
                    sentiment["sentiment_label"],
                    relevance,
                    sentiment["keywords"],
                    row["id"],
                )
            )
        if updates:
            self.db.executemany(
                """
                UPDATE gold_news
                SET sentiment_score = %s, sentiment_label = %s, relevance = %s, keywords = %s
                WHERE id = %s
                """,
                updates,
            )
        if deletions:
            self.db.executemany("DELETE FROM gold_news WHERE id = %s", deletions)
        log.info("历史资讯重算完成：更新 %d 条，移除 %d 条", len(updates), len(deletions))
        return {"updated": len(updates), "removed": len(deletions)}

    # --------------------------------------------------------------- AI 计算
    def _tracking_cycle(self, backtest_rows: list[dict[str, Any]]) -> dict[str, Any]:
        """回填一次历史回测、执行预测验证并触发每日自学习。"""
        result: dict[str, Any] = {
            "backtest_seeded": 0,
            "evaluated": 0,
            "learned": False,
            "learning_reason": "",
        }
        try:
            seeded = tracking.seed_backtest_history(
                self.db, backtest_rows, run_count=30, horizon=FORECAST_HORIZON
            )
            result["backtest_seeded"] = int(seeded.get("seeded", 0))
            if result["backtest_seeded"]:
                backtest_total = self.db.fetch_one(
                    "SELECT COUNT(*) AS n FROM forecast_runs WHERE run_type = 'backtest'"
                )
                self.db.set_meta(
                    "backtest_seeded",
                    str(int(backtest_total["n"]) if backtest_total else 0),
                )
        except Exception as exc:  # noqa: BLE001
            result["backtest_error"] = str(exc)
            log.exception("历史预测回测初始化失败")

        try:
            evaluation = tracking.evaluate_forecasts(self.db)
            result["evaluated"] = int(evaluation.get("evaluated", 0))
            result["pending"] = int(evaluation.get("pending", 0))
            evaluations = tracking.recent_evaluations(self.db, limit=800)
            learning = algo.maybe_learn(
                self.db,
                evaluations,
                force=bool(result["backtest_seeded"]),
            )
            result["learned"] = bool(learning.get("learned"))
            result["learning_reason"] = learning.get("reason") or ""
            result["evaluation_metrics"] = learning.get("metrics") or {}
        except Exception as exc:  # noqa: BLE001
            result["tracking_error"] = str(exc)
            log.exception("预测验证或自学习失败")
        self.db.set_meta("last_tracking_at", now_local().isoformat(sep=" "))
        return result

    def rebuild_intelligence(self) -> dict[str, Any]:
        rows = self.db.latest_daily("AU9999", limit=600)
        if len(rows) < 25:
            raise MarketDataError("日线样本不足，暂时无法生成预测")
        news_rows = self.db.fetch_all(
            """
            SELECT * FROM gold_news
            WHERE published_at >= %s
            ORDER BY published_at DESC LIMIT 300
            """,
            (now_local() - timedelta(days=4),),
        )
        tracking_result = self._tracking_cycle(self.db.latest_daily("AU9999", limit=2000))
        active = algo.get_active_version(self.db)
        generated_at = now_local()
        forecast = build_forecast(
            rows,
            horizon=FORECAST_HORIZON,
            generated_at=generated_at,
            params=active["params"],
            model_version=active["version"],
            algorithm_version_id=active["id"],
        )
        run_id = tracking.persist_forecast_run(self.db, forecast, run_type="live")
        analysis = build_analysis(
            rows,
            news_rows,
            forecast,
            symbol="AU9999",
            name="黄金9999",
            generated_at=generated_at,
        )
        self.db.execute(
            """
            INSERT INTO gold_analysis
                (symbol, generated_at, price, technical_score, news_score, composite_score,
                 stance, summary, recommendation, highlights, risks, model)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                "AU9999",
                analysis["generated_at"],
                analysis["price"],
                analysis["technical_score"],
                analysis["news_score"],
                analysis["composite_score"],
                analysis["stance"],
                analysis["summary"],
                analysis["recommendation"],
                json_dumps(analysis["highlights"]),
                json_dumps(analysis["risks"]),
                forecast["model"],
            ),
        )
        self.db.set_meta("last_analysis_at", generated_at.isoformat(sep=" "))
        self.db.set_meta("last_forecast_at", generated_at.isoformat(sep=" "))
        self.db.set_meta("last_forecast_run_id", str(run_id))
        self.db.set_meta("active_algorithm_version", active["version"])
        return {
            "forecast_points": len(forecast["points"]),
            "stance": analysis["stance"],
            "composite": analysis["composite_score"],
            "run_id": run_id,
            "algorithm_version": active["version"],
            "tracking": tracking_result,
        }

    # --------------------------------------------------------------- 全量刷新
    def refresh_all(self, trigger: str = "scheduler") -> dict[str, Any]:
        if not self._refresh_lock.acquire(blocking=False):
            audit.record_operation(
                "全量刷新",
                category="系统",
                trigger="manual" if trigger == "manual" else "auto",
                status="skipped",
                detail=f"已有刷新任务正在执行（trigger={trigger}），本轮跳过",
            )
            return {"skipped": True, "reason": "已有刷新任务正在执行"}
        started = now_local()
        log.info("开始刷新（trigger=%s）", trigger)
        results: dict[str, Any] = {}
        cycle_errors: list[str] = []
        try:
            price_task = self._start_task("prices", trigger)
            try:
                price_result = self.sync_prices()
                self._finish_task(
                    price_task,
                    "success",
                    price_result["quotes"],
                    f"小时线 {price_result['hourly']} 根；USD/CNY={price_result.get('usd_cny')}",
                )
                results["prices"] = {"status": "success", **price_result}
            except Exception as exc:  # noqa: BLE001
                cycle_errors.append(f"行情：{exc}")
                log.exception("行情刷新失败")
                self._finish_task(price_task, "error", 0, str(exc))
                results["prices"] = {"status": "error", "error": str(exc)}

            news_task = self._start_task("news", trigger)
            try:
                news_result = self.sync_news()
                self._finish_task(
                    news_task,
                    "success",
                    news_result["fetched"],
                    f"入库 {news_result['saved']} 条",
                )
                results["news"] = {"status": "success", **news_result}
            except Exception as exc:  # noqa: BLE001
                cycle_errors.append(f"资讯：{exc}")
                log.exception("资讯刷新失败")
                self._finish_task(news_task, "error", 0, str(exc))
                results["news"] = {"status": "error", "error": str(exc)}

            analysis_task = self._start_task("analysis", trigger)
            try:
                analysis_result = self.rebuild_intelligence()
                self._finish_task(analysis_task, "success", analysis_result["forecast_points"], "预测与研判已更新")
                results["analysis"] = {"status": "success", **analysis_result}
            except Exception as exc:  # noqa: BLE001
                cycle_errors.append(f"研判：{exc}")
                log.exception("预测研判失败")
                self._finish_task(analysis_task, "error", 0, str(exc))
                results["analysis"] = {"status": "error", "error": str(exc)}

            self._last_error = "；".join(cycle_errors)[:1000] if cycle_errors else None
            self.db.set_meta("last_refresh", started.isoformat(sep=" "))
            self.db.set_meta("last_refresh_trigger", trigger)
            return {"skipped": False, "results": results}
        finally:
            self._refresh_lock.release()
            log.info("刷新结束，耗时 %.1fs", (now_local() - started).total_seconds())

    def bootstrap(self) -> None:
        if self._refresh_lock.locked():
            return
        started = now_local()
        try:
            log.info("启动初始化：回填历史数据")
            self.bootstrap_history()
        except Exception as exc:  # noqa: BLE001
            self._last_error = str(exc)
            log.exception("历史数据回填失败")
            audit.record_operation(
                "启动数据回填",
                category="启动",
                trigger="startup",
                status="failed",
                detail=str(exc)[:500],
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
        else:
            audit.record_operation(
                "启动数据回填",
                category="启动",
                trigger="startup",
                status="success",
                detail="日线、小时线与伦敦金历史已补齐",
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
        finally:
            self._bootstrap_done = True
        started = now_local()
        try:
            rescored = self.rescore_stored_news()
            audit.record_operation(
                "历史资讯重算",
                category="资讯",
                trigger="startup",
                status="success",
                detail=f"更新 {rescored['updated']} 条，移除 {rescored['removed']} 条",
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("历史资讯重算失败")
            audit.record_operation(
                "历史资讯重算",
                category="资讯",
                trigger="startup",
                status="failed",
                detail=str(exc)[:500],
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
        try:
            self.refresh_all(trigger="startup")
        except Exception as exc:  # noqa: BLE001
            log.exception("启动刷新失败")
            audit.record_operation(
                "启动全量刷新",
                category="启动",
                trigger="startup",
                status="failed",
                detail=str(exc)[:500],
            )

    def maintenance(self) -> None:
        task_id = self._start_task("maintenance")
        try:
            self.rescore_stored_news()
            counts = self.db.cleanup()
            cleaned = "，".join(
                f"{CLEANUP_LABELS.get(name, name)} {value}"
                for name, value in counts.items()
                if value
            )
            self._finish_task(
                task_id,
                "success",
                sum(max(0, n) for n in counts.values()),
                f"清理过期数据：{cleaned or '无需要清理的数据'}",
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("自动维护失败")
            self._finish_task(task_id, "error", 0, str(exc))

    # --------------------------------------------------------------- 查询接口
    def _serialize_quote(self, quote: dict[str, Any] | None, usd_cny: float | None) -> dict[str, Any]:
        if not quote:
            return {}
        price = safe_float(quote.get("price"))
        xau_quote = self.db.latest_quote("XAU")
        xau_price = safe_float((xau_quote or {}).get("price"))
        xau_change = safe_float((xau_quote or {}).get("change_pct"))
        cny_g = None
        if quote.get("symbol") == "AU9999":
            cny_g = price
        elif price and usd_cny:
            cny_g = price / 31.1034768 * usd_cny
        return {
            "symbol": quote.get("symbol"),
            "name": quote.get("name"),
            "source": quote.get("source"),
            "price": _round(price),
            "prev_close": _round(quote.get("prev_close")),
            "open": _round(quote.get("open_price")),
            "high": _round(quote.get("high_price")),
            "low": _round(quote.get("low_price")),
            "change_pct": _round(quote.get("change_pct"), 4),
            "change": _round(price - safe_float(quote.get("prev_close"), 0))
            if price and quote.get("prev_close")
            else None,
            "currency": quote.get("currency"),
            "unit": quote.get("unit"),
            "quote_time": quote.get("quote_time"),
            "collected_at": quote.get("collected_at"),
            "cny_per_gram": _round(cny_g),
            "xau_usd_oz": _round(xau_price),
            "xau_change_pct": _round(xau_change, 4),
            "usd_cny": _round(usd_cny, 4),
        }

    def _forecast_payload(self) -> dict[str, Any] | None:
        run = tracking.latest_live_run(self.db, "AU9999")
        if not run:
            return None
        rows = tracking.run_points(self.db, run["id"])
        if not rows:
            return None
        points = [
            {
                "date": row["target_date"],
                "price": _round(row["predicted_price"]),
                "lower": _round(row["lower_bound"]),
                "upper": _round(row["upper_bound"]),
            }
            for row in rows
        ]
        target = points[-1]
        base = safe_float(run.get("base_price"))
        change_pct = _round((target["price"] / base - 1) * 100) if base and target["price"] else None
        trend = "上行" if change_pct and change_pct > 1.2 else "下行" if change_pct and change_pct < -1.2 else "震荡"
        summary = run.get("summary") or ""
        if not summary and base and target["price"] and change_pct is not None:
            summary = (
                f"模型对未来 {len(points)} 个交易日给出{trend}路径，中枢约 {target['price']:.2f}，"
                f"较基准价 {change_pct:+.2f}%；80% 统计区间 {target['lower']:.2f}–{target['upper']:.2f}。"
            )
        return {
            "run_id": run["id"],
            "run_date": run["run_date"],
            "base_date": run["base_date"],
            "summary": summary,
            "model": f"{run['model']} v{run['model_version']}",
            "model_name": run["model"],
            "model_version": run["model_version"],
            "algorithm_version_id": run.get("algorithm_version_id"),
            "generated_at": run["generated_at"],
            "confidence": _round(run["confidence"]),
            "horizon": len(points),
            "base_price": _round(base),
            "target_price": target["price"],
            "target_date": target["date"],
            "range_low": target["lower"],
            "range_high": target["upper"],
            "change_pct": change_pct,
            "direction": trend,
            "points": points,
        }

    def _news_payload(self, limit: int = 18) -> list[dict[str, Any]]:
        # 多抓 3 倍候选，按标题去重后再截断，避免同一快讯被多个源重复展示
        rows = self.db.fetch_all(
            "SELECT * FROM gold_news ORDER BY published_at DESC LIMIT %s", (max(int(limit) * 3, 30),)
        )
        result: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        for row in rows:
            title_key = news_title_key(row.get("title"))
            if title_key and is_duplicate_news_title(title_key, seen_titles):
                continue
            if title_key:
                seen_titles.add(title_key)
            result.append(
                {
                    "id": row["id"],
                    "source": row["source"],
                    "title": row["title"],
                    "summary": row["summary"],
                    "url": row["url"],
                    "published_at": row["published_at"],
                    "sentiment_score": _round(row["sentiment_score"], 3),
                    "sentiment_label": row["sentiment_label"],
                    "relevance": row["relevance"],
                    "keywords": row["keywords"],
                }
            )
            if len(result) >= int(limit):
                break
        return result

    def news_page_payload(
        self, page: int = 1, page_size: int = 10, sentiment: str = "all"
    ) -> dict[str, Any]:
        page = max(1, int(page))
        page_size = max(1, min(int(page_size), 50))
        rows = self.db.fetch_all(
            """
            SELECT * FROM gold_news
            WHERE published_at >= %s
            ORDER BY published_at DESC LIMIT 3000
            """,
            (now_local() - timedelta(days=180),),
        )
        seen_titles: set[str] = set()
        deduped_all: list[dict[str, Any]] = []
        for row in rows:
            title_key = news_title_key(row.get("title"))
            if title_key and is_duplicate_news_title(title_key, seen_titles):
                continue
            if title_key:
                seen_titles.add(title_key)
            deduped_all.append(row)
        deduped = deduped_all
        if sentiment == "positive":
            deduped = [row for row in deduped_all if row.get("sentiment_label") == "利好"]
        elif sentiment == "negative":
            deduped = [row for row in deduped_all if row.get("sentiment_label") == "利空"]
        total = len(deduped)
        start = (page - 1) * page_size
        page_rows = deduped[start : start + page_size]
        items = [
            {
                "id": row["id"],
                "source": row["source"],
                "title": row["title"],
                "summary": row["summary"],
                "url": row["url"],
                "published_at": row["published_at"],
                "sentiment_score": _round(row["sentiment_score"], 3),
                "sentiment_label": row["sentiment_label"],
                "relevance": row["relevance"],
                "keywords": row["keywords"],
            }
            for row in page_rows
        ]
        counts = {
            "all": len(deduped_all),
            "positive": sum(
                1 for row in deduped_all if row.get("sentiment_label") == "利好"
            ),
            "negative": sum(
                1 for row in deduped_all if row.get("sentiment_label") == "利空"
            ),
        }
        return as_jsonable(
            {
                "items": items,
                "total": total,
                "page": page,
                "page_size": page_size,
                "pages": max(1, (total + page_size - 1) // page_size),
                "sentiment": sentiment,
                "counts": counts,
            }
        )

    def _analysis_payload(self, news_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        row = self.db.latest_analysis("AU9999")
        if not row:
            return None
        try:
            highlights = json.loads(row.get("highlights") or "[]")
        except ValueError:
            highlights = []
        try:
            risks = json.loads(row.get("risks") or "[]")
        except ValueError:
            risks = []
        sentiment = aggregate_news_sentiment(news_rows)
        return {
            "generated_at": row["generated_at"],
            "price": _round(row["price"]),
            "technical_score": _round(row["technical_score"]),
            "news_score": _round(row["news_score"]),
            "composite_score": _round(row["composite_score"]),
            "stance": row["stance"],
            "summary": row["summary"],
            "recommendation": row["recommendation"],
            "highlights": highlights,
            "risks": risks,
            "news_sentiment": sentiment,
            "model": row["model"],
        }

    def algorithm_payload(self) -> dict[str, Any]:
        active = algo.get_active_version(self.db)
        evaluations = tracking.recent_evaluations(self.db, "AU9999", limit=1000)
        metrics = algo.compute_metrics(evaluations)
        history = tracking.run_history(self.db, "AU9999", limit=30)
        versions = algo.recent_versions(self.db, limit=10)
        counts = {
            "forecast_runs": self.db.fetch_one(
                "SELECT COUNT(*) AS n FROM forecast_runs"
            )["n"],
            "evaluations": self.db.fetch_one(
                "SELECT COUNT(*) AS n FROM forecast_evaluations"
            )["n"],
            "versions": self.db.fetch_one(
                "SELECT COUNT(*) AS n FROM algorithm_versions"
            )["n"],
        }
        return as_jsonable(
            {
                "active": {
                    "id": active["id"],
                    "version": active["version"],
                    "created_at": active["created_at"],
                    "source": active["source"],
                    "params": active["params"],
                    "change_reason": active["change_reason"],
                    "metrics": active["metrics"],
                },
                "performance": metrics,
                "versions": versions,
                "history": history,
                "param_meta": algo.param_metadata(),
                "counts": counts,
                "last_learning_date": self.db.get_meta("last_algorithm_learning_date"),
                "last_tracking_at": self.db.get_meta("last_tracking_at"),
                "backtest_seeded": int(
                    self.db.fetch_one(
                        "SELECT COUNT(*) AS n FROM forecast_runs WHERE run_type = 'backtest'"
                    )["n"]
                ),
                "model_name": "MingGold Quant Ensemble",
            }
        )

    def forecast_run_detail(self, run_id: int) -> dict[str, Any] | None:
        return as_jsonable(tracking.run_detail(self.db, run_id))

    def forecast_history_payload(
        self, run_type: str = "all", limit: int = 20, offset: int = 0
    ) -> dict[str, Any]:
        selected_type = run_type if run_type in {"live", "backtest"} else None
        rows = tracking.run_history(
            self.db,
            "AU9999",
            limit=max(1, min(int(limit), 100)),
            offset=max(0, int(offset)),
            run_type=selected_type,
        )
        total = tracking.run_history_total(self.db, "AU9999", selected_type)
        return as_jsonable(
            {
                "items": rows,
                "total": total,
                "limit": limit,
                "offset": offset,
                "run_type": run_type,
            }
        )

    def update_algorithm_params(self, updates: dict[str, Any]) -> dict[str, Any]:
        if not self._refresh_lock.acquire(blocking=False):
            raise RuntimeError("正在执行行情刷新或研判，请稍后再保存参数")
        started = now_local()
        try:
            evaluations = tracking.recent_evaluations(self.db, "AU9999", limit=1000)
            metrics = algo.compute_metrics(evaluations)
            result = algo.apply_manual_params(self.db, updates, metrics)
            rebuild_result: dict[str, Any] | None = None
            if result.get("changed"):
                rebuild_result = self.rebuild_intelligence()
            active = algo.get_active_version(self.db)
            changes = result.get("changes") or []
            audit.record_operation(
                "算法参数调整",
                category="配置",
                trigger="manual",
                status="success" if result.get("changed") else "skipped",
                detail=(
                    f"生成算法版本 v{active['version']}：{'；'.join(changes)}"
                    if result.get("changed")
                    else "参数没有变化，未生成新版本"
                ),
                result={
                    "changed": bool(result.get("changed")),
                    "version": active["version"],
                    "changes": changes,
                },
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            return {
                "changed": bool(result.get("changed")),
                "changes": changes,
                "active": {
                    "id": active["id"],
                    "version": active["version"],
                    "created_at": active["created_at"],
                    "source": active["source"],
                    "params": active["params"],
                    "change_reason": active["change_reason"],
                },
                "rebuild": rebuild_result,
            }
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "算法参数调整",
                category="配置",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            raise
        finally:
            self._refresh_lock.release()

    # --------------------------------------------------------------- AI 接入
    def ai_settings(self) -> dict[str, Any]:
        return as_jsonable(ai_assistant.public_settings(self.db))

    def save_ai_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        started = now_local()
        try:
            settings = ai_assistant.save_settings(self.db, payload)
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "保存 AI 配置",
                category="AI",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            raise
        audit.record_operation(
            "保存 AI 配置",
            category="AI",
            trigger="manual",
            status="success",
            detail=(
                f"服务商 {settings.get('provider')} · 模型 {settings.get('model')} · "
                f"鉴权 {settings.get('auth_mode')} · "
                f"{'配置可用' if settings.get('configured') else '尚未填写密钥'}"
            ),
            result={
                "provider": settings.get("provider"),
                "model": settings.get("model"),
                "auth_mode": settings.get("auth_mode"),
                "configured": settings.get("configured"),
            },
            duration_ms=int((now_local() - started).total_seconds() * 1000),
        )
        return as_jsonable(settings)

    def test_ai_connection(self, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        started = now_local()
        try:
            result = ai_assistant.test_connection(self.db, overrides)
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "AI 连通性测试",
                category="AI",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            raise
        audit.record_operation(
            "AI 连通性测试",
            category="AI",
            trigger="manual",
            status="success",
            detail=(
                f"模型 {result.get('model')} · 延迟 {result.get('latency_ms')} ms · "
                f"回复：{str(result.get('reply') or '')[:80]}"
            ),
            result={
                "model": result.get("model"),
                "latency_ms": result.get("latency_ms"),
            },
            duration_ms=int((now_local() - started).total_seconds() * 1000),
        )
        return as_jsonable(result)

    def ai_conversations(self, page: int = 1, page_size: int = 8) -> dict[str, Any]:
        return as_jsonable(ai_assistant.list_conversations(self.db, page, page_size))

    def ai_conversation(self, conversation_id: int) -> dict[str, Any] | None:
        return as_jsonable(ai_assistant.get_conversation(self.db, conversation_id))

    def delete_ai_conversation(self, conversation_id: int) -> None:
        try:
            ai_assistant.delete_conversation(self.db, conversation_id)
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "删除 AI 会话",
                category="AI",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
            )
            raise
        audit.record_operation(
            "删除 AI 会话",
            category="AI",
            trigger="manual",
            status="success",
            detail=f"会话 #{conversation_id} 已删除",
        )

    def send_ai_message(
        self,
        message: str,
        conversation_id: int | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        started = now_local()
        try:
            result = ai_assistant.send_message(
                self.db, message, conversation_id, overrides
            )
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "AI 对话",
                category="AI",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
                result={"conversation_id": conversation_id},
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            raise
        conversation = result.get("conversation") or {}
        reply = result.get("message") or {}
        usage = result.get("usage") or {}
        usage_text = ""
        if isinstance(usage, dict) and usage.get("total_tokens") is not None:
            usage_text = f" · {usage.get('total_tokens')} tokens"
        audit.record_operation(
            "AI 对话",
            category="AI",
            trigger="manual",
            status="success",
            detail=(
                f"会话 #{conversation.get('id')} · 模型 {reply.get('model') or '--'} · "
                f"回复 {len(str(reply.get('content') or ''))} 字{usage_text}"
            ),
            result={
                "conversation_id": conversation.get("id"),
                "model": reply.get("model"),
            },
            duration_ms=int((now_local() - started).total_seconds() * 1000),
        )
        return as_jsonable(result)

    def apply_ai_suggestion(
        self, conversation_id: int, message_id: int
    ) -> dict[str, Any]:
        pending = ai_assistant.get_pending_suggestion(
            self.db, conversation_id, message_id
        )
        if not self._refresh_lock.acquire(blocking=False):
            raise RuntimeError("行情刷新或研判正在执行，请稍后再应用参数")
        started = now_local()
        try:
            updates = pending["suggestions"]["updates"]
            evaluations = tracking.recent_evaluations(self.db, "AU9999", limit=1000)
            metrics = algo.compute_metrics(evaluations)
            result = algo.apply_manual_params(
                self.db,
                updates,
                metrics,
                reason_prefix=f"AI对话调参（会话#{conversation_id}/消息#{message_id}）",
                source="ai",
            )
            rebuild = None
            if result.get("changed"):
                rebuild = self.rebuild_intelligence()
            ai_assistant.mark_suggestion_status(self.db, message_id, "applied")
            active = algo.get_active_version(self.db)
            changes = result.get("changes") or []
            audit.record_operation(
                "应用 AI 参数建议",
                category="AI",
                trigger="manual",
                status="success" if result.get("changed") else "skipped",
                detail=(
                    f"会话 #{conversation_id} · 生成算法版本 v{active['version']}："
                    f"{'；'.join(changes)}"
                    if result.get("changed")
                    else f"会话 #{conversation_id} · 建议没有产生参数变化"
                ),
                result={
                    "conversation_id": conversation_id,
                    "message_id": message_id,
                    "changed": bool(result.get("changed")),
                    "version": active["version"],
                    "changes": changes,
                },
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            return {
                "changed": bool(result.get("changed")),
                "changes": changes,
                "active": {
                    "id": active["id"],
                    "version": active["version"],
                    "created_at": active["created_at"],
                    "source": active["source"],
                    "params": active["params"],
                    "change_reason": active["change_reason"],
                },
                "rebuild": rebuild,
                "message_id": message_id,
            }
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "应用 AI 参数建议",
                category="AI",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
                result={"conversation_id": conversation_id, "message_id": message_id},
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            raise
        finally:
            self._refresh_lock.release()

    def dismiss_ai_suggestion(self, conversation_id: int, message_id: int) -> None:
        ai_assistant.get_pending_suggestion(self.db, conversation_id, message_id)
        ai_assistant.mark_suggestion_status(self.db, message_id, "dismissed")
        audit.record_operation(
            "忽略 AI 参数建议",
            category="AI",
            trigger="manual",
            status="success",
            detail=f"会话 #{conversation_id} · 消息 #{message_id}",
        )

    # ------------------------------------------------------------- 模拟交易
    def simulation_users(self, page: int = 1, page_size: int = 6) -> dict[str, Any]:
        return as_jsonable(sim.list_users(self.db, page=page, page_size=page_size))

    def create_simulation_user(
        self, name: str, initial_cash: float, investment_days: int
    ) -> dict[str, Any]:
        started = now_local()
        try:
            user = sim.create_user(self.db, name, initial_cash, investment_days)
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "创建模拟账户",
                category="模拟",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            raise
        audit.record_operation(
            "创建模拟账户",
            category="模拟",
            trigger="manual",
            status="success",
            detail=(
                f"{user.get('name')} · 初始资金 {user.get('initial_cash')} 元 · "
                f"投资周期 {user.get('investment_days')} 天"
            ),
            result={
                "user_id": user.get("id"),
                "initial_cash": user.get("initial_cash"),
                "investment_days": user.get("investment_days"),
            },
            duration_ms=int((now_local() - started).total_seconds() * 1000),
        )
        return as_jsonable(user)

    def simulation_user_detail(
        self, user_id: int, page: int = 1, page_size: int = 10
    ) -> dict[str, Any] | None:
        return as_jsonable(
            sim.get_user_detail(self.db, user_id, trade_page=page, page_size=page_size)
        )

    def run_simulation_user(self, user_id: int) -> dict[str, Any]:
        if not self._sim_lock.acquire(blocking=False):
            raise RuntimeError("另一项模拟交易任务正在执行，请稍后重试")
        started = now_local()
        try:
            result = sim.run_user(self.db, int(user_id))
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "模拟交易决策",
                category="模拟",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            raise
        finally:
            self._sim_lock.release()
        decision = result.get("decision")
        executed = bool(result.get("executed"))
        labels = {"buy": "买入", "sell": "卖出", "hold": "持有", "finalize": "结算"}
        reason = str(result.get("reason") or "")
        detail = f"{labels.get(decision, '决策')}：{reason}" if decision else reason
        audit.record_operation(
            "模拟交易决策",
            category="模拟",
            trigger="manual",
            status="success" if executed else "skipped",
            detail=detail[:500] or "已评估，无需交易",
            result={
                "user_id": int(user_id),
                "decision": decision,
                "executed": executed,
            },
            duration_ms=int((now_local() - started).total_seconds() * 1000),
        )
        return as_jsonable(result)

    def close_simulation_user(self, user_id: int) -> dict[str, Any]:
        if not self._sim_lock.acquire(blocking=False):
            raise RuntimeError("另一项模拟交易任务正在执行，请稍后重试")
        started = now_local()
        try:
            result = sim.close_user(self.db, int(user_id))
        except Exception as exc:  # noqa: BLE001
            audit.record_operation(
                "模拟账户结算",
                category="模拟",
                trigger="manual",
                status="failed",
                detail=str(exc)[:500],
                duration_ms=int((now_local() - started).total_seconds() * 1000),
            )
            raise
        finally:
            self._sim_lock.release()
        executed = bool(result.get("executed"))
        report = result.get("report") or {}
        detail = str(result.get("reason") or ("账户已结算" if executed else "账户此前已结算"))
        if executed and isinstance(report, dict) and report.get("return_pct") is not None:
            detail += (
                f" · 收益率 {report.get('return_pct')}%"
                f" · 超额收益 {report.get('alpha_pct')}%"
            )
        audit.record_operation(
            "模拟账户结算",
            category="模拟",
            trigger="manual",
            status="success" if executed else "skipped",
            detail=detail[:500],
            result={
                "user_id": int(user_id),
                "return_pct": (report or {}).get("return_pct") if isinstance(report, dict) else None,
            },
            duration_ms=int((now_local() - started).total_seconds() * 1000),
        )
        return as_jsonable(result)

    def run_simulation_cycle(self) -> dict[str, Any]:
        if not self._sim_lock.acquire(blocking=False):
            audit.record_operation(
                "模拟交易执行",
                category="模拟",
                trigger="auto",
                status="skipped",
                detail="另一项模拟交易任务正在执行，本轮跳过",
            )
            return {"skipped": True, "reason": "模拟交易任务正在执行"}
        task_id = self._start_task("simulation")
        try:
            result = sim.run_all_active(self.db)
            traded = sum(
                1
                for item in result.get("results", [])
                if item.get("decision") in {"buy", "sell"}
            )
            self._finish_task(
                task_id,
                "success",
                int(result.get("executed", 0)),
                f"评估 {result.get('users', 0)} 个模拟账户，执行 {traded} 笔调仓",
            )
            return result
        except Exception as exc:  # noqa: BLE001
            self._finish_task(task_id, "error", 0, str(exc))
            raise
        finally:
            self._sim_lock.release()

    def _chart_payload(self) -> dict[str, Any]:
        rows = self.db.latest_daily("AU9999", limit=2000)
        indicators = compute_indicators(rows)
        all_series = indicators["series"]
        dates = [row["trade_date"] for row in rows]
        candles = [
            [
                _round(row["open_price"]),
                _round(row["close_price"]),
                _round(row["low_price"]),
                _round(row["high_price"]),
            ]
            for row in rows
        ]
        volumes = [
            {
                "value": _round(row.get("volume"), 0) or 0,
                "up": safe_float(row.get("close_price"), 0) >= safe_float(row.get("open_price"), 0),
            }
            for row in rows
        ]
        indicator_payload = {
            key: [_round(value, 3) for value in values]
            for key, values in all_series.items()
        }
        return {
            "dates": dates,
            "candles": candles,
            "volumes": volumes,
            "close": [_round(row["close_price"]) for row in rows],
            "indicators": indicator_payload,
            "metrics": {key: _round(value, 4) for key, value in indicators["metrics"].items()},
            "count": len(rows),
        }

    def overview(self) -> dict[str, Any]:
        usd_cny = safe_float(self.db.get_meta("usd_cny"))
        quote = self.db.latest_quote("AU9999")
        chart = self._chart_payload()
        forecast = self._forecast_payload()
        news = self._news_payload(30)
        news_for_analysis = self.db.fetch_all(
            """
            SELECT * FROM gold_news WHERE published_at >= %s
            ORDER BY published_at DESC LIMIT 300
            """,
            (now_local() - timedelta(days=4),),
        )
        analysis = self._analysis_payload(news_for_analysis)
        latest_daily = self.db.latest_daily("AU9999", limit=1)
        last_daily = latest_daily[0] if latest_daily else None
        if not forecast and len(chart["dates"]) >= 25:
            active = algo.get_active_version(self.db)
            transient = build_forecast(
                self.db.latest_daily("AU9999", limit=600),
                params=active["params"],
                model_version=active["version"],
                algorithm_version_id=active["id"],
            )
            forecast = {
                "summary": transient["summary"],
                "model": transient["model"],
                "model_version": transient["model_version"],
                "algorithm_version_id": transient["algorithm_version_id"],
                "run_date": transient["generated_at"].date(),
                "base_date": transient["base_date"],
                "generated_at": transient["generated_at"],
                "confidence": transient["confidence"],
                "horizon": transient["horizon"],
                "base_price": transient["base_price"],
                "target_price": transient["target_price"],
                "target_date": transient["target_date"],
                "range_low": transient["range_low"],
                "range_high": transient["range_high"],
                "change_pct": transient["change_pct"],
                "direction": transient["direction"],
                "points": [
                    {
                        "date": point["target_date"],
                        "price": point["predicted_price"],
                        "lower": point["lower_bound"],
                        "upper": point["upper_bound"],
                    }
                    for point in transient["points"]
                ],
            }
        if not analysis and len(chart["dates"]) >= 25 and last_daily:
            transient_forecast = forecast or {}
            transient = build_analysis(
                self.db.latest_daily("AU9999", limit=600),
                news_for_analysis,
                {
                    "horizon": transient_forecast.get("horizon", FORECAST_HORIZON),
                    "change_pct": transient_forecast.get("change_pct", 0),
                    "target_price": transient_forecast.get("target_price", 0),
                    "range_low": transient_forecast.get("range_low", 0),
                    "range_high": transient_forecast.get("range_high", 0),
                    "direction": transient_forecast.get("direction", "震荡"),
                },
            )
            analysis = {
                "generated_at": transient["generated_at"],
                "price": transient["price"],
                "technical_score": transient["technical_score"],
                "news_score": transient["news_score"],
                "composite_score": transient["composite_score"],
                "stance": transient["stance"],
                "summary": transient["summary"],
                "recommendation": transient["recommendation"],
                "highlights": transient["highlights"],
                "risks": transient["risks"],
                "news_sentiment": transient["news_sentiment"],
                "model": transient.get("model", "MingGold Quant Ensemble"),
            }

        metrics = chart["metrics"]
        quote_payload = self._serialize_quote(quote, usd_cny)
        if not quote_payload and last_daily:
            quote_payload = {
                "symbol": "AU9999",
                "name": "黄金9999",
                "source": last_daily.get("source"),
                "price": _round(last_daily["close_price"]),
                "prev_close": _round(last_daily.get("prev_close")),
                "open": _round(last_daily["open_price"]),
                "high": _round(last_daily["high_price"]),
                "low": _round(last_daily["low_price"]),
                "change_pct": _round(last_daily.get("change_pct"), 4),
                "change": _round(
                    safe_float(last_daily["close_price"]) - safe_float(last_daily.get("prev_close"), 0)
                )
                if last_daily.get("prev_close")
                else None,
                "currency": "CNY",
                "unit": "元/克",
                "quote_time": last_daily["trade_date"],
                "collected_at": last_daily["updated_at"],
                "cny_per_gram": _round(last_daily["close_price"]),
                "xau_usd_oz": _round((self.db.latest_quote("XAU") or {}).get("price")),
                "xau_change_pct": _round((self.db.latest_quote("XAU") or {}).get("change_pct"), 4),
                "usd_cny": _round(usd_cny, 4),
            }

        now = now_local()
        is_open, session_label = _market_session(now)
        last_price_sync = self.db.get_meta("last_price_sync")
        last_news_sync = self.db.get_meta("last_news_sync")
        next_news = now.replace(second=0, microsecond=0) + timedelta(
            minutes=(NEWS_SYNC_MINUTES - now.minute % NEWS_SYNC_MINUTES) % NEWS_SYNC_MINUTES or NEWS_SYNC_MINUTES
        )
        price_next = now.replace(minute=PRICE_SYNC_MINUTE, second=0, microsecond=0)
        if price_next <= now:
            price_next += timedelta(hours=1)

        tasks = self.db.fetch_all(
            "SELECT * FROM task_runs ORDER BY id DESC LIMIT 6"
        )
        return as_jsonable(
            {
                "ready": bool(chart["dates"]) and bool(quote_payload),
                "server_time": now,
                "market": {"is_open": is_open, "label": session_label, "currency": "CNY", "unit": "元/克"},
                "quote": quote_payload,
                "chart": chart,
                "forecast": forecast,
                "analysis": analysis,
                "news": news,
                "news_sentiment": aggregate_news_sentiment(news_for_analysis),
                "status": {
                    "bootstrap_done": self._bootstrap_done,
                    "last_price_sync": last_price_sync,
                    "last_news_sync": last_news_sync,
                    "last_refresh": self.db.get_meta("last_refresh"),
                    "last_error": self._last_error,
                    "next_price_sync": price_next,
                    "next_news_sync": next_news,
                    "data_source": self.db.get_meta("last_price_source", "sina"),
                    "algorithm_version": self.db.get_meta("active_algorithm_version"),
                    "last_tracking_at": self.db.get_meta("last_tracking_at"),
                    "tasks": tasks,
                    "counts": self.db.counts(),
                    "uptime_seconds": int((now - self._started_at).total_seconds()),
                },
                "disclaimer": DISCLAIMER,
            }
        )

    def status_payload(self) -> dict[str, Any]:
        latest_task = self.db.fetch_one("SELECT * FROM task_runs ORDER BY id DESC LIMIT 1")
        now = now_local()
        price_next = now.replace(minute=PRICE_SYNC_MINUTE, second=0, microsecond=0)
        if price_next <= now:
            price_next += timedelta(hours=1)
        return as_jsonable(
            {
                "now": now,
                "bootstrap_done": self._bootstrap_done,
                "refreshing": self._refresh_lock.locked(),
                "last_error": self._last_error,
                "latest_task": latest_task,
                "next_price_sync": price_next,
                "counts": self.db.counts(),
            }
        )

    # --------------------------------------------------------------- 调度器
    def start_scheduler(self) -> None:
        if self.scheduler:
            return
        scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
        scheduler.add_job(
            lambda: self._scheduled_refresh("hourly"),
            CronTrigger(minute=PRICE_SYNC_MINUTE, timezone="Asia/Shanghai"),
            id="price_hourly",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        scheduler.add_job(
            lambda: self._scheduled_refresh("news"),
            CronTrigger(minute=f"*/{NEWS_SYNC_MINUTES}", timezone="Asia/Shanghai"),
            id="news_15min",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        scheduler.add_job(
            self.maintenance,
            CronTrigger(
                hour=MAINTENANCE_HOUR,
                minute=MAINTENANCE_MINUTE,
                timezone="Asia/Shanghai",
            ),
            id="daily_maintenance",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        scheduler.add_job(
            self.run_simulation_cycle,
            CronTrigger(
                day_of_week="mon-fri",
                hour=SIM_TRADING_HOUR,
                minute=SIM_TRADING_MINUTE,
                timezone="Asia/Shanghai",
            ),
            id="sim_daily_trading",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        scheduler.start()
        self.scheduler = scheduler
        log.info(
            "定时任务已启动：行情每小时第 %s 分钟，资讯每 %s 分钟，模拟交易交易日 %02d:%02d",
            PRICE_SYNC_MINUTE,
            NEWS_SYNC_MINUTES,
            SIM_TRADING_HOUR,
            SIM_TRADING_MINUTE,
        )

    def _scheduled_refresh(self, kind: str) -> None:
        """定时任务：每小时完整刷新；15 分钟任务只更新资讯并复算研判。"""
        if kind == "hourly":
            self.refresh_all(trigger="hourly")
            return
        if not self._refresh_lock.acquire(blocking=False):
            audit.record_operation(
                "资讯与研判刷新",
                category="资讯",
                trigger="auto",
                status="skipped",
                detail="行情刷新或研判正在执行，本轮 15 分钟刷新跳过",
            )
            return
        errors: list[str] = []
        try:
            news_task = self._start_task("news")
            try:
                result = self.sync_news()
                self._finish_task(news_task, "success", result["fetched"], f"入库 {result['saved']} 条")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"资讯：{exc}")
                log.exception("资讯刷新失败")
                self._finish_task(news_task, "error", 0, str(exc))
            analysis_task = self._start_task("analysis")
            try:
                result = self.rebuild_intelligence()
                self._finish_task(analysis_task, "success", result["forecast_points"], "资讯驱动研判更新")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"研判：{exc}")
                log.exception("预测研判失败")
                self._finish_task(analysis_task, "error", 0, str(exc))
            self._last_error = "；".join(errors)[:1000] if errors else None
        finally:
            self._refresh_lock.release()

    def shutdown(self) -> None:
        if self.scheduler:
            try:
                self.scheduler.shutdown(wait=False)
            except Exception:
                pass