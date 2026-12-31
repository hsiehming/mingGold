"""软件使用日志与错误档案。

两部分职责：

1. 使用日志（``operation_logs``）：按时间记录软件做了什么，例如启动回填、行情抓取、
   资讯同步、预测研判、每日维护、模拟交易、AI 对话与配置变更。自动任务与手动操作
   统一留痕，便于回看"什么时间软件自动执行了哪些操作"。
2. 错误档案（``error_logs``）：把接口失败、数据异常、程序 bug 等单独归档。相同异常
   按指纹合并计数避免刷屏，保留异常堆栈、请求上下文与处理状态，并支持导出 CSV /
   JSON / Markdown，方便后续版本升级时定位与验证。

写入通过后台队列异步落库，不阻塞业务线程；数据库不可用时会自动熔断并回退到
``logs/minggold.log``，不会影响主流程。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import queue
import re
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from typing import Any

from config import APP_VERSION, ERROR_LOG_RETENTION_DAYS, OPERATION_LOG_RETENTION_DAYS
from utils import as_jsonable, now_local


OPERATION_CATEGORIES = ("启动", "行情", "资讯", "研判", "维护", "模拟", "AI", "配置", "系统")
ERROR_CATEGORIES = ("网络", "数据库", "AI", "算法", "数据", "前端", "系统")
TRIGGER_LABELS = {"auto": "自动", "manual": "手动", "startup": "启动"}
OPERATION_STATUS_LABELS = {"success": "成功", "failed": "失败", "skipped": "跳过"}
LEVEL_LABELS = {"warning": "警告", "error": "错误", "critical": "严重"}
ERROR_STATUS_LABELS = {"open": "未处理", "fixed": "已修复", "ignored": "已忽略"}

MAX_PAGE_SIZE = 50
EXPORT_LIMIT = 10000
_MAX_MESSAGE = 1000
_MAX_TRACEBACK = 16000
_MAX_CONTEXT = 6000
_DB_RETRY_SECONDS = 60
_CLIENT_ERRORS_PER_MINUTE = 30

_INSERT_OPERATION = """
INSERT INTO operation_logs
    (occurred_at, category, action, trigger_type, status, duration_ms, detail, result_json)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
"""

# 同一指纹的异常只保留一条记录，重复出现时累加次数；已标记修复的异常再次出现会自动
# 重新打开，提示升级后回归。
_INSERT_ERROR = """
INSERT INTO error_logs
    (fingerprint, first_seen_at, last_seen_at, occurrences, level, category, source,
     message, exception_type, traceback, context, status, app_version)
VALUES (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s, %s, 'open', %s)
ON DUPLICATE KEY UPDATE
    last_seen_at = VALUES(last_seen_at),
    occurrences = occurrences + 1,
    level = VALUES(level),
    category = VALUES(category),
    source = VALUES(source),
    message = VALUES(message),
    exception_type = VALUES(exception_type),
    traceback = COALESCE(VALUES(traceback), traceback),
    context = COALESCE(VALUES(context), context),
    app_version = VALUES(app_version),
    status = IF(status = 'fixed', 'open', status)
"""

_db: Any = None
_db_failure_until = 0.0
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()
_queue: queue.Queue[tuple[str, tuple[Any, ...]] | None] = queue.Queue(maxsize=2000)
_rate_lock = threading.Lock()
_client_window: dict[str, tuple[float, int]] = {}


# ------------------------------------------------------------------ 基础工具
def normalize_message(value: Any) -> str:
    """把动态数字、时间、长十六进制串归一化，便于相同异常共享指纹。"""
    text = str(value or "").strip()
    text = re.sub(r"\d{4}[-/]\d{2}[-/]\d{2}[ T]\d{2}:\d{2}(?::\d{2})?", "<时间>", text)
    text = re.sub(r"\b[0-9a-f]{8,}\b", "<哈希>", text, flags=re.I)
    text = re.sub(r"\d+(?:\.\d+)?", "#", text)
    text = re.sub(r"\s+", " ", text)
    return text[:300]


def make_fingerprint(
    level: str, source: str, exception_type: str | None, message: str
) -> str:
    key = "|".join(
        [level or "", source or "", exception_type or "", normalize_message(message)]
    )
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def classify_error(
    message: str, source: str = "", exception_type: str | None = None
) -> str:
    """按来源、异常类型与关键字推断错误归类，供界面筛选。"""
    source_text = str(source or "").lower()
    text = f"{source_text} {exception_type or ''} {message or ''}".lower()
    if source_text.startswith(("frontend", "browser")):
        return "前端"
    if source_text.startswith(("ai_client", "ai_assistant", "ai_")):
        return "AI"
    if source_text.startswith(("market", "collector")):
        return "网络"
    if source_text.startswith(("algorithm", "forecast", "tracking", "simulation")):
        return "算法"
    if source_text.startswith(("db", "database")) or "pymysql" in text:
        return "数据库"
    if "aiclient" in text or "千帆" in text:
        return "AI"
    if any(
        token in text
        for token in (
            "databaseerror",
            "operationalerror",
            "interfaceerror",
            "integrityerror",
            "lost connection",
            "mysql",
        )
    ):
        return "数据库"
    if any(
        token in text
        for token in (
            "connectionerror",
            "connection aborted",
            "remote end closed",
            "timeout",
            "timed out",
            "urlopen",
            "requests.",
            "httperror",
            "network",
        )
    ):
        return "网络"
    if any(
        token in text
        for token in (
            "jsondecode",
            "keyerror",
            "indexerror",
            "typeerror",
            "valueerror",
            "格式异常",
            "解析失败",
        )
    ):
        return "数据"
    if any(token in text for token in ("算法", "预测", "回测", "参数")):
        return "算法"
    return "系统"


def _fmt_time(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value or "")[:19]


def _json_text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    try:
        text = json.dumps(as_jsonable(value), ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(value)
    return text[:limit]


def _load_json(value: Any, default: Any = None) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


# -------------------------------------------------------------------- 写入
def bind_database(db: Any) -> None:
    """绑定数据库连接层；在此之前产生的日志只会写入文件日志。"""
    global _db
    _db = db


def _ensure_worker() -> None:
    global _worker
    if _worker is not None and _worker.is_alive():
        return
    with _worker_lock:
        if _worker is not None and _worker.is_alive():
            return
        worker = threading.Thread(target=_worker_loop, name="audit-writer", daemon=True)
        worker.start()
        _worker = worker


def _enqueue(kind: str, values: tuple[Any, ...]) -> bool:
    _ensure_worker()
    try:
        _queue.put_nowait((kind, values))
        return True
    except queue.Full:
        return False


def _worker_loop() -> None:
    while True:
        item = _queue.get()
        try:
            if item is None:
                return
            kind, values = item
            _write(kind, values)
        except Exception:  # noqa: BLE001 - 日志写入失败不能影响业务
            continue
        finally:
            _queue.task_done()


def _write(kind: str, values: tuple[Any, ...]) -> None:
    global _db_failure_until
    db = _db
    if db is None:
        return
    if time.monotonic() < _db_failure_until:
        return
    try:
        if kind == "operation":
            db.execute(_INSERT_OPERATION, values)
        else:
            db.execute(_INSERT_ERROR, values)
    except Exception:  # noqa: BLE001
        _db_failure_until = time.monotonic() + _DB_RETRY_SECONDS


def flush(timeout: float = 2.0) -> None:
    """尽力写完队列中剩余记录（进程退出前调用）。"""
    if _worker is None or not _worker.is_alive():
        return
    try:
        _queue.put(None, timeout=0.5)
    except queue.Full:
        return
    _worker.join(timeout)


def record_operation(
    action: str,
    *,
    category: str = "系统",
    trigger: str = "auto",
    status: str = "success",
    detail: str = "",
    result: Any = None,
    duration_ms: int | None = None,
    occurred_at: datetime | None = None,
) -> bool:
    """记录一次使用日志：什么时间、软件执行了什么操作、结果如何。"""
    if not action:
        return False
    occurred = occurred_at if isinstance(occurred_at, datetime) else now_local()
    duration = None
    if duration_ms is not None:
        try:
            duration = max(0, int(duration_ms))
        except (TypeError, ValueError):
            duration = None
    values = (
        occurred,
        category if category in OPERATION_CATEGORIES else "系统",
        str(action)[:64],
        trigger if trigger in TRIGGER_LABELS else "auto",
        status if status in OPERATION_STATUS_LABELS else "success",
        duration,
        str(detail or "")[:_MAX_MESSAGE],
        _json_text(result, 8000),
    )
    return _enqueue("operation", values)


def _request_context() -> dict[str, Any] | None:
    try:
        from flask import has_request_context, request as flask_request

        if not has_request_context():
            return None
        return {
            "method": flask_request.method,
            "path": flask_request.path,
            "remote_addr": (flask_request.remote_addr or "")[:64],
            "user_agent": (flask_request.user_agent.string or "")[:240],
        }
    except Exception:  # noqa: BLE001
        return None


def record_error(
    message: str,
    *,
    level: str = "error",
    source: str = "minggold",
    exception: BaseException | None = None,
    trace_text: str | None = None,
    context: dict[str, Any] | None = None,
    category: str | None = None,
    occurred_at: datetime | None = None,
) -> bool:
    """记录一条错误档案；相同指纹自动合并并累加次数。"""
    if not message and exception is None:
        return False
    occurred = occurred_at if isinstance(occurred_at, datetime) else now_local()
    exc_type = type(exception).__name__ if exception is not None else None
    if trace_text is None and exception is not None:
        try:
            trace_text = "".join(
                traceback.format_exception(type(exception), exception, exception.__traceback__)
            )
        except Exception:  # noqa: BLE001
            trace_text = None
    if not message and exc_type:
        message = f"{exc_type}: {exception}"
    merged_context = dict(context or {})
    merged_context.setdefault("app_version", APP_VERSION)
    merged_context.setdefault("thread", threading.current_thread().name)
    # 前端上报的错误只保留页面信息，不叠加“上报接口”本身的请求上下文
    if str(source or "").lower() not in {"frontend", "browser"}:
        for key, value in (_request_context() or {}).items():
            merged_context.setdefault(key, value)
    level_value = level if level in LEVEL_LABELS else "error"
    category_value = category or classify_error(message, source, exc_type)
    if category_value not in ERROR_CATEGORIES:
        category_value = "系统"
    text = str(message or "")[:_MAX_MESSAGE]
    values = (
        make_fingerprint(level_value, source, exc_type, text),
        occurred,
        occurred,
        level_value,
        category_value,
        str(source or "minggold")[:96],
        text,
        str(exc_type)[:128] if exc_type else None,
        (trace_text or "")[:_MAX_TRACEBACK] or None,
        _json_text(merged_context, _MAX_CONTEXT),
        str(APP_VERSION)[:32],
    )
    return _enqueue("error", values)


class DatabaseLogHandler(logging.Handler):
    """把 WARNING 及以上的日志自动写入错误档案。

    业务代码里已有的 ``log.warning`` / ``log.exception`` 无需改写即可进入错误档案。
    """

    def __init__(self, level: int = logging.WARNING) -> None:
        super().__init__(level)

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith(("audit", "werkzeug")):
            return
        if record.levelno < logging.WARNING:
            return
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            message = str(record.msg)
        exception: BaseException | None = None
        trace_text: str | None = None
        if record.exc_info and record.exc_info[0]:
            exception = record.exc_info[1]
            try:
                trace_text = "".join(traceback.format_exception(*record.exc_info))
            except Exception:  # noqa: BLE001
                trace_text = None
        if record.levelno >= logging.CRITICAL:
            level = "critical"
        elif record.levelno >= logging.ERROR:
            level = "error"
        else:
            level = "warning"
        context = {
            "logger": record.name,
            "file": f"{record.pathname}:{record.lineno}",
            "function": record.funcName,
            "thread": record.threadName,
            "app_version": APP_VERSION,
        }
        try:
            record_error(
                message,
                level=level,
                source=record.name,
                exception=exception,
                trace_text=trace_text,
                context=context,
            )
        except Exception:  # noqa: BLE001 - 记录日志失败不能影响业务日志
            pass


def install_exception_hooks() -> None:
    """把主线程与后台线程的未捕获异常写入错误档案。"""
    original_hook = sys.excepthook
    if getattr(original_hook, "_minggold_audit", False):
        return

    def _hook(exc_type, exc_value, exc_tb) -> None:
        if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            try:
                record_error(
                    f"未捕获异常：{exc_type.__name__}: {exc_value}",
                    level="critical",
                    source="uncaught",
                    exception=exc_value,
                    trace_text="".join(
                        traceback.format_exception(exc_type, exc_value, exc_tb)
                    ),
                    context={"thread": threading.current_thread().name},
                )
            except Exception:  # noqa: BLE001
                pass
        original_hook(exc_type, exc_value, exc_tb)

    _hook._minggold_audit = True  # type: ignore[attr-defined]
    sys.excepthook = _hook

    original_thread_hook = threading.excepthook

    def _thread_hook(args) -> None:
        if not issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
            thread_name = args.thread.name if args.thread else "unknown"
            try:
                record_error(
                    f"后台线程未捕获异常：{args.exc_type.__name__}: {args.exc_value}",
                    level="critical",
                    source="uncaught-thread",
                    exception=args.exc_value,
                    trace_text="".join(
                        traceback.format_exception(
                            args.exc_type, args.exc_value, args.exc_traceback
                        )
                    ),
                    context={"thread": thread_name},
                )
            except Exception:  # noqa: BLE001
                pass
        original_thread_hook(args)

    threading.excepthook = _thread_hook


def allow_client_error(client_key: str, limit: int = _CLIENT_ERRORS_PER_MINUTE) -> bool:
    """前端错误上报限流，避免页面异常循环刷库。"""
    now = time.monotonic()
    key = str(client_key or "unknown")[:64]
    with _rate_lock:
        window_start, count = _client_window.get(key, (now, 0))
        if now - window_start >= 60:
            window_start, count = now, 0
        if count >= limit:
            return False
        _client_window[key] = (window_start, count + 1)
        if len(_client_window) > 500:
            expired = [
                name
                for name, (started, _count) in _client_window.items()
                if now - started >= 60
            ]
            for name in expired:
                _client_window.pop(name, None)
        return True


# -------------------------------------------------------------------- 查询
def _safe_days(days: Any) -> int | None:
    if days in (None, "", "all", "0", 0, "none"):
        return None
    try:
        value = int(days)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _paging(page: Any, page_size: Any) -> tuple[int, int]:
    try:
        current = max(1, int(page))
    except (TypeError, ValueError):
        current = 1
    try:
        size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    except (TypeError, ValueError):
        size = 20
    return current, size


def _like(value: Any) -> str | None:
    token = str(value or "").strip()
    if not token:
        return None
    return f"%{token[:80]}%"


def _operation_where(
    category: str = "all",
    trigger: str = "all",
    status: str = "all",
    days: Any = None,
    keyword: str = "",
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    day_count = _safe_days(days)
    if day_count:
        clauses.append("occurred_at >= %s")
        params.append(now_local() - timedelta(days=day_count))
    if category in OPERATION_CATEGORIES:
        clauses.append("category = %s")
        params.append(category)
    if trigger in TRIGGER_LABELS:
        clauses.append("trigger_type = %s")
        params.append(trigger)
    if status in OPERATION_STATUS_LABELS:
        clauses.append("status = %s")
        params.append(status)
    like = _like(keyword)
    if like:
        clauses.append("(action LIKE %s OR detail LIKE %s)")
        params.extend([like, like])
    return ((" WHERE " + " AND ".join(clauses)) if clauses else ""), params


def _error_where(
    level: str = "all",
    category: str = "all",
    status: str = "all",
    days: Any = None,
    keyword: str = "",
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    day_count = _safe_days(days)
    if day_count:
        clauses.append("last_seen_at >= %s")
        params.append(now_local() - timedelta(days=day_count))
    if level in LEVEL_LABELS:
        clauses.append("level = %s")
        params.append(level)
    if category in ERROR_CATEGORIES:
        clauses.append("category = %s")
        params.append(category)
    if status in ERROR_STATUS_LABELS:
        clauses.append("status = %s")
        params.append(status)
    like = _like(keyword)
    if like:
        clauses.append(
            "(message LIKE %s OR source LIKE %s OR exception_type LIKE %s OR note LIKE %s)"
        )
        params.extend([like, like, like, like])
    return ((" WHERE " + " AND ".join(clauses)) if clauses else ""), params


def _operation_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "occurred_at": row["occurred_at"],
        "category": row["category"],
        "action": row["action"],
        "trigger": row.get("trigger_type") or "auto",
        "status": row["status"],
        "duration_ms": row.get("duration_ms"),
        "detail": row.get("detail") or "",
        "result": _load_json(row.get("result_json")),
    }


def _error_item(row: dict[str, Any], detail: bool = False) -> dict[str, Any]:
    item = {
        "id": row["id"],
        "first_seen_at": row["first_seen_at"],
        "last_seen_at": row["last_seen_at"],
        "occurrences": int(row.get("occurrences") or 0),
        "level": row["level"],
        "category": row["category"],
        "source": row["source"],
        "message": row["message"],
        "exception_type": row.get("exception_type"),
        "status": row["status"],
        "note": row.get("note"),
        "app_version": row.get("app_version"),
    }
    if detail:
        item["traceback"] = row.get("traceback") or ""
        item["context"] = _load_json(row.get("context"), {})
    return item


def summary(db: Any) -> dict[str, Any]:
    """日志页顶部统计。"""
    now = now_local()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_ago = now - timedelta(days=1)

    def count(sql: str, params: tuple[Any, ...]) -> int:
        row = db.fetch_one(sql, params)
        return int(row["n"]) if row else 0

    def latest(table: str, column: str) -> Any:
        row = db.fetch_one(f"SELECT MAX({column}) AS value FROM {table}")
        return row["value"] if row else None

    return as_jsonable(
        {
            "app_version": APP_VERSION,
            "operations_total": count("SELECT COUNT(*) AS n FROM operation_logs", ()),
            "operations_today": count(
                "SELECT COUNT(*) AS n FROM operation_logs WHERE occurred_at >= %s",
                (today_start,),
            ),
            "operations_failed_24h": count(
                "SELECT COUNT(*) AS n FROM operation_logs "
                "WHERE occurred_at >= %s AND status = 'failed'",
                (day_ago,),
            ),
            "errors_total": count("SELECT COUNT(*) AS n FROM error_logs", ()),
            "errors_open": count(
                "SELECT COUNT(*) AS n FROM error_logs WHERE status = 'open'", ()
            ),
            "errors_24h": count(
                "SELECT COUNT(*) AS n FROM error_logs WHERE last_seen_at >= %s",
                (day_ago,),
            ),
            "last_operation_at": latest("operation_logs", "occurred_at"),
            "last_error_at": latest("error_logs", "last_seen_at"),
            "retention": {
                "operations_days": OPERATION_LOG_RETENTION_DAYS,
                "errors_days": ERROR_LOG_RETENTION_DAYS,
            },
        }
    )


def operations_page(
    db: Any,
    page: Any = 1,
    page_size: Any = 20,
    category: str = "all",
    trigger: str = "all",
    status: str = "all",
    days: Any = 7,
    keyword: str = "",
) -> dict[str, Any]:
    current, size = _paging(page, page_size)
    where, params = _operation_where(category, trigger, status, days, keyword)
    row = db.fetch_one(f"SELECT COUNT(*) AS n FROM operation_logs{where}", params)
    total = int(row["n"]) if row else 0
    rows = db.fetch_all(
        f"SELECT * FROM operation_logs{where} "
        "ORDER BY occurred_at DESC, id DESC LIMIT %s OFFSET %s",
        [*params, size, (current - 1) * size],
    )
    return as_jsonable(
        {
            "items": [_operation_item(item) for item in rows],
            "total": total,
            "page": current,
            "page_size": size,
            "pages": max(1, (total + size - 1) // size),
            "filters": {
                "category": category,
                "trigger": trigger,
                "status": status,
                "days": days,
                "keyword": keyword,
            },
        }
    )


def errors_page(
    db: Any,
    page: Any = 1,
    page_size: Any = 20,
    level: str = "all",
    category: str = "all",
    status: str = "all",
    days: Any = 30,
    keyword: str = "",
) -> dict[str, Any]:
    current, size = _paging(page, page_size)
    where, params = _error_where(level, category, status, days, keyword)
    row = db.fetch_one(f"SELECT COUNT(*) AS n FROM error_logs{where}", params)
    total = int(row["n"]) if row else 0
    rows = db.fetch_all(
        f"SELECT * FROM error_logs{where} "
        "ORDER BY last_seen_at DESC, id DESC LIMIT %s OFFSET %s",
        [*params, size, (current - 1) * size],
    )
    return as_jsonable(
        {
            "items": [_error_item(item) for item in rows],
            "total": total,
            "page": current,
            "page_size": size,
            "pages": max(1, (total + size - 1) // size),
            "filters": {
                "level": level,
                "category": category,
                "status": status,
                "days": days,
                "keyword": keyword,
            },
        }
    )


def get_error(db: Any, error_id: Any) -> dict[str, Any] | None:
    try:
        target = int(error_id)
    except (TypeError, ValueError):
        return None
    row = db.fetch_one("SELECT * FROM error_logs WHERE id = %s", (target,))
    return as_jsonable(_error_item(row, detail=True)) if row else None


def update_error_status(
    db: Any, error_id: Any, status: str, note: str | None = None
) -> dict[str, Any] | None:
    if status not in ERROR_STATUS_LABELS:
        raise ValueError("状态必须是 open / fixed / ignored")
    existing = get_error(db, error_id)
    if not existing:
        return None
    fields = ["status = %s"]
    params: list[Any] = [status]
    if note is not None:
        fields.append("note = %s")
        params.append(str(note)[:500] or None)
    params.append(existing["id"])
    db.execute(
        f"UPDATE error_logs SET {', '.join(fields)} WHERE id = %s", params
    )
    return get_error(db, existing["id"])


# -------------------------------------------------------------------- 导出
def _fetch_for_export(
    db: Any,
    kind: str,
    filters: dict[str, Any],
    limit: int = EXPORT_LIMIT,
) -> list[dict[str, Any]]:
    if kind == "errors":
        where, params = _error_where(
            filters.get("level", "all"),
            filters.get("category", "all"),
            filters.get("status", "all"),
            filters.get("days"),
            filters.get("keyword", ""),
        )
        rows = db.fetch_all(
            f"SELECT * FROM error_logs{where} "
            "ORDER BY last_seen_at DESC, id DESC LIMIT %s",
            [*params, limit],
        )
        return [_error_item(row, detail=True) for row in rows]
    where, params = _operation_where(
        filters.get("category", "all"),
        filters.get("trigger", "all"),
        filters.get("status", "all"),
        filters.get("days"),
        filters.get("keyword", ""),
    )
    rows = db.fetch_all(
        f"SELECT * FROM operation_logs{where} "
        "ORDER BY occurred_at DESC, id DESC LIMIT %s",
        [*params, limit],
    )
    return [_operation_item(row) for row in rows]


def _csv_report(kind: str, items: list[dict[str, Any]]) -> str:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    if kind == "errors":
        writer.writerow(
            [
                "首次出现",
                "最近出现",
                "次数",
                "级别",
                "类别",
                "来源",
                "错误摘要",
                "异常类型",
                "处理状态",
                "软件版本",
                "备注",
                "运行上下文",
                "堆栈",
            ]
        )
        for item in items:
            writer.writerow(
                [
                    _fmt_time(item.get("first_seen_at")),
                    _fmt_time(item.get("last_seen_at")),
                    item.get("occurrences"),
                    LEVEL_LABELS.get(item.get("level"), item.get("level")),
                    item.get("category"),
                    item.get("source"),
                    item.get("message"),
                    item.get("exception_type"),
                    ERROR_STATUS_LABELS.get(item.get("status"), item.get("status")),
                    item.get("app_version"),
                    item.get("note"),
                    _json_text(item.get("context"), _MAX_CONTEXT),
                    item.get("traceback"),
                ]
            )
    else:
        writer.writerow(["时间", "类别", "操作", "触发方式", "结果", "耗时(ms)", "详情"])
        for item in items:
            writer.writerow(
                [
                    _fmt_time(item.get("occurred_at")),
                    item.get("category"),
                    item.get("action"),
                    TRIGGER_LABELS.get(item.get("trigger"), item.get("trigger")),
                    OPERATION_STATUS_LABELS.get(item.get("status"), item.get("status")),
                    item.get("duration_ms"),
                    item.get("detail"),
                ]
            )
    return "﻿" + out.getvalue()


def _md_cell(value: Any) -> str:
    text = str(value if value is not None else "").replace("|", "\\|")
    return text.replace("\r\n", "<br>").replace("\n", "<br>")


def _md_report(kind: str, items: list[dict[str, Any]], filters: dict[str, Any]) -> str:
    now = now_local().strftime("%Y-%m-%d %H:%M:%S")
    scope = "，".join(
        f"{key}={value}" for key, value in filters.items() if value not in (None, "", "all")
    )
    lines = [
        "# 明金 MingGold 错误档案" if kind == "errors" else "# 明金 MingGold 使用日志",
        "",
        f"- 导出时间：{now}",
        f"- 软件版本：v{APP_VERSION}",
        f"- 筛选条件：{scope or '全部'}",
        f"- 记录数：{len(items)}",
        "",
    ]
    if kind == "errors":
        for index, item in enumerate(items, start=1):
            lines.append(
                f"## {index}. [{LEVEL_LABELS.get(item.get('level'), item.get('level'))}] "
                f"{item.get('message') or '（无摘要）'}"
            )
            lines.append("")
            lines.append(
                f"- 首次出现：{_fmt_time(item.get('first_seen_at'))} · "
                f"最近出现：{_fmt_time(item.get('last_seen_at'))} · "
                f"次数：{item.get('occurrences')}"
            )
            lines.append(
                f"- 类别：{item.get('category')} · 来源：{item.get('source')} · "
                f"异常：{item.get('exception_type') or '—'}"
            )
            lines.append(
                f"- 状态：{ERROR_STATUS_LABELS.get(item.get('status'), item.get('status'))}"
                f" · 软件版本：v{item.get('app_version') or '—'}"
                f" · 备注：{item.get('note') or '—'}"
            )
            lines.append("")
            if item.get("context"):
                lines.append("运行上下文：")
                lines.append("")
                lines.append("```json")
                lines.append(
                    json.dumps(item["context"], ensure_ascii=False, indent=2)[:4000]
                )
                lines.append("```")
                lines.append("")
            if item.get("traceback"):
                lines.append("异常堆栈：")
                lines.append("")
                lines.append("```text")
                lines.append(item["traceback"].rstrip())
                lines.append("```")
                lines.append("")
        return "\n".join(lines)
    lines.extend(["| 时间 | 类别 | 操作 | 触发 | 结果 | 耗时(ms) | 详情 |", "| --- | --- | --- | --- | --- | --- | --- |"])
    for item in items:
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_cell(_fmt_time(item.get("occurred_at"))),
                    _md_cell(item.get("category")),
                    _md_cell(item.get("action")),
                    _md_cell(TRIGGER_LABELS.get(item.get("trigger"), item.get("trigger"))),
                    _md_cell(
                        OPERATION_STATUS_LABELS.get(item.get("status"), item.get("status"))
                    ),
                    _md_cell(item.get("duration_ms") if item.get("duration_ms") is not None else "—"),
                    _md_cell(item.get("detail")),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def export_report(
    db: Any,
    kind: str = "operations",
    fmt: str = "csv",
    filters: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    """生成导出报告，返回 ``(文件名, MIME 类型, 文本内容)``。"""
    filters = dict(filters or {})
    kind_value = "errors" if kind == "errors" else "operations"
    fmt_value = fmt if fmt in {"csv", "json", "md"} else "csv"
    items = _fetch_for_export(db, kind_value, filters)
    if fmt_value == "json":
        content = json.dumps(
            as_jsonable(
                {
                    "kind": kind_value,
                    "app_version": APP_VERSION,
                    "exported_at": now_local(),
                    "filters": filters,
                    "count": len(items),
                    "items": items,
                }
            ),
            ensure_ascii=False,
            indent=2,
        )
        mimetype = "application/json"
    elif fmt_value == "md":
        content = _md_report(kind_value, items, filters)
        mimetype = "text/markdown"
    else:
        content = _csv_report(kind_value, items)
        mimetype = "text/csv"
    stamp = now_local().strftime("%Y%m%d-%H%M%S")
    filename = f"minggold-{kind_value}-{stamp}.{fmt_value}"
    return filename, mimetype, content