"""MySQL 访问层：自动建库、建表和数据清理。"""

from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from datetime import timedelta
from typing import Any, Iterable, Iterator, Sequence

import pymysql
from pymysql.cursors import DictCursor

from config import (
    BASE_DIR,
    DB_CONFIG,
    ERROR_LOG_RETENTION_DAYS,
    OPERATION_LOG_RETENTION_DAYS,
)
from utils import now_local

log = logging.getLogger(__name__)


class Database:
    def __init__(self) -> None:
        self.config = dict(DB_CONFIG)
        self.database = self.config["database"]
        if not re.fullmatch(r"[A-Za-z0-9_]+", self.database):
            raise ValueError("数据库名称只能包含字母、数字和下划线")
        self._schema_sql = (BASE_DIR / "schema.sql").read_text(encoding="utf-8")

    def _connect(self, with_database: bool = True, autocommit: bool = True):
        kwargs = dict(self.config)
        kwargs.pop("database", None)
        if with_database:
            kwargs["database"] = self.database
        return pymysql.connect(
            cursorclass=DictCursor,
            autocommit=autocommit,
            init_command="SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci",
            **kwargs,
        )

    @contextmanager
    def connection(self, with_database: bool = True, autocommit: bool = True) -> Iterator[Any]:
        conn = self._connect(with_database=with_database, autocommit=autocommit)
        try:
            yield conn
        finally:
            conn.close()

    def init(self) -> None:
        """创建数据库、数据表，并初始化元数据。"""
        with self.connection(with_database=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{self.database}` "
                    "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )

        # 去掉行注释后按分号拆分为建表语句
        sql = re.sub(r"(?m)^\s*--.*$", "", self._schema_sql)
        statements = [part.strip() for part in sql.split(";") if part.strip()]
        with self.connection() as conn:
            with conn.cursor() as cur:
                for statement in statements:
                    cur.execute(statement)
        self._migrate()
        # 上次退出时未完成的任务标记为中断，避免状态一直显示 running
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE task_runs
                    SET status = 'interrupted', finished_at = COALESCE(finished_at, started_at),
                        message = COALESCE(message, '进程退出导致任务中断')
                    WHERE status = 'running'
                    """
                )
        self.set_meta("schema_version", "3")
        log.info("数据库 %s 初始化完成，共 %d 张表", self.database, len(statements))

    def _column_exists(self, table: str, column: str) -> bool:
        row = self.fetch_one(
            """
            SELECT 1 AS ok FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s LIMIT 1
            """,
            (self.database, table, column),
        )
        return bool(row)

    def _index_exists(self, table: str, index_name: str) -> bool:
        row = self.fetch_one(
            """
            SELECT 1 AS ok FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND INDEX_NAME = %s LIMIT 1
            """,
            (self.database, table, index_name),
        )
        return bool(row)

    def _migrate(self) -> None:
        """兼容早期数据库：自动补充可追溯预测所需字段与索引。"""
        additions = (
            (
                "gold_forecasts",
                "run_id",
                "BIGINT UNSIGNED DEFAULT NULL COMMENT '所属预测批次ID（forecast_runs.id）' AFTER id",
            ),
            (
                "gold_forecasts",
                "day_index",
                "TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '未来第N个交易日' AFTER target_date",
            ),
        )
        for table, column, definition in additions:
            if not self._column_exists(table, column):
                self.execute(f"ALTER TABLE `{table}` ADD COLUMN `{column}` {definition}")
                log.info("数据库迁移：%s 新增字段 %s", table, column)
        if not self._index_exists("gold_forecasts", "idx_forecast_run"):
            self.execute("ALTER TABLE gold_forecasts ADD INDEX idx_forecast_run (run_id)")
            log.info("数据库迁移：gold_forecasts 新增索引 idx_forecast_run")
        self.execute(
            "ALTER TABLE gold_forecasts COMMENT = 'AI 预测点（按批次留存，可追溯）'"
        )

    def fetch_one(self, sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params or ())
                return cur.fetchone()

    def fetch_all(self, sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params or ())
                return list(cur.fetchall())

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> int:
        with self.connection() as conn:
            with conn.cursor() as cur:
                return cur.execute(sql, params or ())

    def insert(self, sql: str, params: Sequence[Any] | None = None) -> int:
        """在同一连接内执行 INSERT 并返回自增主键。"""
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params or ())
                return int(cur.lastrowid or 0)

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> int:
        with self.connection() as conn:
            with conn.cursor() as cur:
                return cur.executemany(sql, list(rows))

    def set_meta(self, key: str, value: Any) -> None:
        self.execute(
            """
            INSERT INTO app_meta (meta_key, meta_value, updated_at)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE meta_value = VALUES(meta_value), updated_at = VALUES(updated_at)
            """,
            (key, str(value), now_local()),
        )

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.fetch_one("SELECT meta_value FROM app_meta WHERE meta_key = %s", (key,))
        return row["meta_value"] if row else default

    def latest_daily(self, symbol: str, limit: int = 2000) -> list[dict[str, Any]]:
        rows = self.fetch_all(
            "SELECT * FROM gold_daily WHERE symbol = %s ORDER BY trade_date DESC LIMIT %s",
            (symbol, int(limit)),
        )
        rows.reverse()
        return rows

    def latest_quote(self, symbol: str) -> dict[str, Any] | None:
        return self.fetch_one(
            "SELECT * FROM gold_quotes WHERE symbol = %s ORDER BY quote_time DESC, id DESC LIMIT 1",
            (symbol,),
        )

    def latest_analysis(self, symbol: str) -> dict[str, Any] | None:
        return self.fetch_one(
            "SELECT * FROM gold_analysis WHERE symbol = %s ORDER BY generated_at DESC LIMIT 1",
            (symbol,),
        )

    def latest_forecast(self, symbol: str) -> list[dict[str, Any]]:
        latest = self.fetch_one(
            "SELECT generated_at FROM gold_forecasts WHERE symbol = %s ORDER BY generated_at DESC LIMIT 1",
            (symbol,),
        )
        if not latest:
            return []
        return self.fetch_all(
            """
            SELECT * FROM gold_forecasts
            WHERE symbol = %s AND generated_at = %s
            ORDER BY target_date ASC
            """,
            (symbol, latest["generated_at"]),
        )

    def cleanup(self) -> dict[str, int]:
        """自动维护：清理过期的快照、资讯与任务日志，保留日线与近期预测。"""
        now = now_local()
        statements = {
            "quotes": (
                "DELETE FROM gold_quotes WHERE collected_at < %s",
                (now - timedelta(days=400),),
            ),
            "hourly": (
                "DELETE FROM gold_hourly WHERE candle_time < %s",
                (now - timedelta(days=400),),
            ),
            "news": (
                "DELETE FROM gold_news WHERE published_at < %s",
                (now - timedelta(days=180),),
            ),
            "forecasts": (
                "DELETE FROM gold_forecasts WHERE generated_at < %s",
                (now - timedelta(days=1825),),
            ),
            "forecast_runs": (
                "DELETE FROM forecast_runs WHERE run_date < %s",
                (now - timedelta(days=1825),),
            ),
            "forecast_evaluations": (
                "DELETE FROM forecast_evaluations WHERE target_date < %s",
                (now - timedelta(days=1825),),
            ),
            "sim_snapshots": (
                "DELETE FROM sim_snapshots WHERE snapshot_date < %s",
                (now - timedelta(days=1825),),
            ),
            "sim_trades": (
                "DELETE FROM sim_trades WHERE trade_date < %s",
                (now - timedelta(days=1825),),
            ),
            "ai_messages": (
                "DELETE FROM ai_messages WHERE created_at < %s",
                (now - timedelta(days=30),),
            ),
            "ai_conversations": (
                "DELETE FROM ai_conversations WHERE last_message_at < %s",
                (now - timedelta(days=30),),
            ),
            "analysis": (
                "DELETE FROM gold_analysis WHERE generated_at < %s",
                (now - timedelta(days=120),),
            ),
            "tasks": (
                "DELETE FROM task_runs WHERE started_at < %s",
                (now - timedelta(days=60),),
            ),
            "operations": (
                "DELETE FROM operation_logs WHERE occurred_at < %s",
                (now - timedelta(days=OPERATION_LOG_RETENTION_DAYS),),
            ),
            "errors": (
                "DELETE FROM error_logs WHERE last_seen_at < %s",
                (now - timedelta(days=ERROR_LOG_RETENTION_DAYS),),
            ),
        }
        counts: dict[str, int] = {}
        for name, (sql, params) in statements.items():
            try:
                counts[name] = self.execute(sql, params)
            except Exception:
                log.exception("清理 %s 失败", name)
                counts[name] = -1
        log.info("自动维护完成：%s", counts)
        return counts

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for name, table in (
            ("daily", "gold_daily"),
            ("hourly", "gold_hourly"),
            ("quotes", "gold_quotes"),
            ("news", "gold_news"),
            ("forecasts", "gold_forecasts"),
            ("forecast_runs", "forecast_runs"),
            ("evaluations", "forecast_evaluations"),
            ("algorithm_versions", "algorithm_versions"),
            ("sim_users", "sim_users"),
            ("sim_trades", "sim_trades"),
            ("sim_reports", "sim_reports"),
            ("ai_conversations", "ai_conversations"),
            ("ai_messages", "ai_messages"),
            ("analysis", "gold_analysis"),
        ):
            row = self.fetch_one(f"SELECT COUNT(*) AS n FROM {table}")
            result[name] = int(row["n"]) if row else 0
        return result