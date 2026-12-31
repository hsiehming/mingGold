"""MingGold —— 黄金波动智能监测终端。

启动：
    python app.py
访问：
    http://127.0.0.1:5000
"""

from __future__ import annotations

import atexit
import logging
import os
import threading
import time
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from typing import Any

from flask import Flask, Response, jsonify, request, send_from_directory

from config import (
    APP_HOST,
    APP_PORT,
    APP_VERSION,
    LOG_DIR,
    OPEN_BROWSER,
    STATIC_DIR,
)
import ai_client
import audit
from db import Database
from service import GoldService
from utils import as_jsonable, now_local


def setup_logging() -> None:
    log_format = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter(log_format, "%H:%M:%S"))
        root.addHandler(console)
        file_handler = RotatingFileHandler(
            LOG_DIR / "minggold.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(logging.Formatter(log_format))
        root.addHandler(file_handler)
    # WARNING 及以上日志自动写入错误档案，业务代码里的 log.exception 无需改写
    if not any(isinstance(handler, audit.DatabaseLogHandler) for handler in root.handlers):
        root.addHandler(audit.DatabaseLogHandler())


setup_logging()
log = logging.getLogger("minggold")

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/assets")
app.json.ensure_ascii = False
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

db: Database | None = None
service: GoldService | None = None
bootstrap_thread: threading.Thread | None = None


def create_app() -> Flask:
    global db, service
    db = Database()
    db.init()
    # 绑定后，使用日志与错误档案开始写入数据库
    audit.bind_database(db)
    service = GoldService(db)
    service.start_scheduler()
    return app


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/favicon.svg")
def favicon():
    return send_from_directory(STATIC_DIR, "favicon.svg")


@app.get("/api/overview")
def api_overview():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    started = now_local()
    payload = service.overview()
    payload["api_latency_ms"] = round((now_local() - started).total_seconds() * 1000, 1)
    return jsonify({"ok": True, "data": payload})


@app.post("/api/refresh")
def api_refresh():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    if service._refresh_lock.locked():
        return jsonify({"ok": True, "accepted": False, "message": "刷新任务正在执行"}), 202
    threading.Thread(
        target=service.refresh_all,
        kwargs={"trigger": "manual"},
        name="manual-refresh",
        daemon=True,
    ).start()
    return jsonify({"ok": True, "accepted": True, "message": "已开始刷新行情与资讯"}), 202


@app.get("/api/status")
def api_status():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    return jsonify({"ok": True, "data": service.status_payload()})


@app.get("/api/health")
def api_health():
    try:
        counts = db.counts() if db else {}
        jobs: list[dict[str, Any]] = []
        if service and service.scheduler:
            jobs = [
                {
                    "id": job.id,
                    "next_run": job.next_run_time,
                }
                for job in service.scheduler.get_jobs()
            ]
        return jsonify(
            as_jsonable(
                {
                    "ok": True,
                    "time": now_local(),
                    "app_version": APP_VERSION,
                    "database": "connected",
                    "counts": counts,
                    "jobs": jobs,
                }
            )
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("健康检查失败")
        return jsonify({"ok": False, "database": "error", "error": str(exc)}), 500


# --------------------------------------------------------------- 使用日志
def _log_filter_args() -> dict[str, str]:
    args = request.args
    return {
        "days": args.get("days", "all"),
        "keyword": args.get("keyword", ""),
        "category": args.get("category", "all"),
        "status": args.get("status", "all"),
        "level": args.get("level", "all"),
        "trigger": args.get("trigger", "all"),
    }


@app.get("/api/logs/summary")
def api_logs_summary():
    if service is None or db is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        return jsonify({"ok": True, "data": audit.summary(db)})
    except Exception as exc:  # noqa: BLE001
        log.exception("读取日志统计失败")
        return jsonify({"ok": False, "error": f"读取失败：{exc}"}), 500


@app.get("/api/logs/operations")
def api_logs_operations():
    if service is None or db is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    filters = _log_filter_args()
    try:
        page = int(request.args.get("page", "1"))
        page_size = int(request.args.get("page_size", "20"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "page/page_size 必须是整数"}), 400
    try:
        data = audit.operations_page(
            db,
            page,
            page_size,
            category=filters["category"],
            trigger=filters["trigger"],
            status=filters["status"],
            days=filters["days"],
            keyword=filters["keyword"],
        )
        return jsonify({"ok": True, "data": data})
    except Exception as exc:  # noqa: BLE001
        log.exception("读取使用日志失败")
        return jsonify({"ok": False, "error": f"读取失败：{exc}"}), 500


@app.get("/api/logs/errors")
def api_logs_errors():
    if service is None or db is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    filters = _log_filter_args()
    try:
        page = int(request.args.get("page", "1"))
        page_size = int(request.args.get("page_size", "20"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "page/page_size 必须是整数"}), 400
    try:
        data = audit.errors_page(
            db,
            page,
            page_size,
            level=filters["level"],
            category=filters["category"],
            status=filters["status"],
            days=filters["days"],
            keyword=filters["keyword"],
        )
        return jsonify({"ok": True, "data": data})
    except Exception as exc:  # noqa: BLE001
        log.exception("读取错误档案失败")
        return jsonify({"ok": False, "error": f"读取失败：{exc}"}), 500


@app.get("/api/logs/errors/<int:error_id>")
def api_logs_error_detail(error_id: int):
    if service is None or db is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    data = audit.get_error(db, error_id)
    if not data:
        return jsonify({"ok": False, "error": "错误记录不存在或已超过保留期"}), 404
    return jsonify({"ok": True, "data": data})


@app.post("/api/logs/errors/<int:error_id>/status")
def api_logs_error_status(error_id: int):
    if service is None or db is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
    status = payload.get("status", "")
    if not isinstance(status, str):
        return jsonify({"ok": False, "error": "status 必须是文本"}), 400
    note = payload.get("note")
    if note is not None and not isinstance(note, str):
        return jsonify({"ok": False, "error": "备注必须是文本"}), 400
    try:
        data = audit.update_error_status(db, error_id, status, note)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        log.exception("更新错误处理状态失败")
        return jsonify({"ok": False, "error": f"更新失败：{exc}"}), 500
    if not data:
        return jsonify({"ok": False, "error": "错误记录不存在"}), 404
    return jsonify({"ok": True, "data": data})


@app.get("/api/logs/export")
def api_logs_export():
    if service is None or db is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    kind = request.args.get("kind", "operations")
    fmt = request.args.get("format", "csv")
    filters = _log_filter_args()
    try:
        filename, mimetype, content = audit.export_report(db, kind, fmt, filters)
    except Exception as exc:  # noqa: BLE001
        log.exception("导出日志失败")
        return jsonify({"ok": False, "error": f"导出失败：{exc}"}), 500
    response = Response(content, mimetype=mimetype)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/logs/client-errors")
def api_logs_client_error():
    """接收前端脚本异常，统一归档到错误档案（限流，避免刷库）。"""
    if db is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
    message = str(payload.get("message") or "").strip()[:500]
    if not message:
        return jsonify({"ok": False, "error": "message 不能为空"}), 400
    client_key = request.remote_addr or "unknown"
    if not audit.allow_client_error(client_key):
        return jsonify({"ok": True, "accepted": False, "message": "上报频率过高"}), 202
    stack = str(payload.get("stack") or "")[:4000]
    context = {
        "kind": str(payload.get("kind") or "error")[:32],
        "url": str(payload.get("url") or "")[:500],
        "line": payload.get("line") if isinstance(payload.get("line"), int) else None,
        "column": payload.get("column") if isinstance(payload.get("column"), int) else None,
        "user_agent": (request.user_agent.string or "")[:240],
        "source": "browser",
    }
    try:
        audit.record_error(
            message,
            level="error",
            source="frontend",
            category="前端",
            trace_text=stack or None,
            context={key: value for key, value in context.items() if value not in (None, "")},
        )
    except Exception:  # noqa: BLE001
        # 前端错误上报失败不能影响页面
        return jsonify({"ok": True, "accepted": False}), 202
    return jsonify({"ok": True, "accepted": True}), 202


@app.get("/api/algorithm")
def api_algorithm():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    return jsonify({"ok": True, "data": service.algorithm_payload()})


@app.post("/api/algorithm/params")
def api_algorithm_params():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
    params = payload.get("params", payload)
    if not isinstance(params, dict):
        return jsonify({"ok": False, "error": "params 必须是 JSON 对象"}), 400
    try:
        result = service.update_algorithm_params(params)
        return jsonify({"ok": True, "data": as_jsonable(result)}), 200
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except Exception as exc:  # noqa: BLE001
        log.exception("算法参数保存失败")
        return jsonify({"ok": False, "error": f"参数保存失败：{exc}"}), 500


@app.get("/api/forecast/history")
def api_forecast_history():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    run_type = request.args.get("run_type", "all")
    try:
        limit = max(1, min(int(request.args.get("limit", "20")), 100))
        offset = max(0, int(request.args.get("offset", "0")))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "limit/offset 必须是整数"}), 400
    return jsonify(
        {"ok": True, "data": service.forecast_history_payload(run_type, limit, offset)}
    )


@app.get("/api/forecast/runs/<int:run_id>")
def api_forecast_run(run_id: int):
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    data = service.forecast_run_detail(run_id)
    if not data:
        return jsonify({"ok": False, "error": "预测批次不存在"}), 404
    return jsonify({"ok": True, "data": data})


@app.get("/api/ai/settings")
def api_ai_settings():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    return jsonify({"ok": True, "data": service.ai_settings()})


@app.post("/api/ai/settings")
def api_ai_save_settings():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
    try:
        return jsonify({"ok": True, "data": service.save_ai_settings(payload)})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        log.exception("AI 设置保存失败")
        return jsonify({"ok": False, "error": f"保存失败：{exc}"}), 500


@app.post("/api/ai/test")
def api_ai_test():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
    overrides = payload.get("config", payload)
    if not isinstance(overrides, dict):
        return jsonify({"ok": False, "error": "config 必须是 JSON 对象"}), 400
    try:
        return jsonify({"ok": True, "data": service.test_ai_connection(overrides)})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except ai_client.AIClientError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502
    except Exception as exc:  # noqa: BLE001
        log.exception("AI 连通性测试失败")
        return jsonify({"ok": False, "error": f"测试失败：{exc}"}), 500


@app.get("/api/ai/conversations")
def api_ai_conversations():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        page = max(1, int(request.args.get("page", "1")))
        page_size = max(1, min(int(request.args.get("page_size", "8")), 30))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "page/page_size 必须是整数"}), 400
    return jsonify({"ok": True, "data": service.ai_conversations(page, page_size)})


@app.get("/api/ai/conversations/<int:conversation_id>")
def api_ai_conversation(conversation_id: int):
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    data = service.ai_conversation(conversation_id)
    if not data:
        return jsonify({"ok": False, "error": "会话不存在或已超过 30 天保留期"}), 404
    return jsonify({"ok": True, "data": data})


@app.delete("/api/ai/conversations/<int:conversation_id>")
def api_ai_delete_conversation(conversation_id: int):
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    service.delete_ai_conversation(conversation_id)
    return jsonify({"ok": True})


@app.post("/api/ai/chat")
def api_ai_chat():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
    conversation_id = payload.get("conversation_id")
    if conversation_id in ("", None):
        conversation_id = None
    else:
        try:
            conversation_id = int(conversation_id)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "conversation_id 必须是整数"}), 400
    try:
        data = service.send_ai_message(
            payload.get("message", ""),
            conversation_id,
            payload.get("config") if isinstance(payload.get("config"), dict) else None,
        )
        return jsonify({"ok": True, "data": data})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except ai_client.AIClientError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502
    except Exception as exc:  # noqa: BLE001
        log.exception("AI 对话失败")
        return jsonify({"ok": False, "error": f"AI 对话失败：{exc}"}), 500


@app.post("/api/ai/conversations/<int:conversation_id>/suggestions/<int:message_id>/apply")
def api_ai_apply_suggestion(conversation_id: int, message_id: int):
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        return jsonify(
            {"ok": True, "data": service.apply_ai_suggestion(conversation_id, message_id)}
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except Exception as exc:  # noqa: BLE001
        log.exception("AI 参数建议应用失败")
        return jsonify({"ok": False, "error": f"应用失败：{exc}"}), 500


@app.post("/api/ai/conversations/<int:conversation_id>/suggestions/<int:message_id>/dismiss")
def api_ai_dismiss_suggestion(conversation_id: int, message_id: int):
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        service.dismiss_ai_suggestion(conversation_id, message_id)
        return jsonify({"ok": True})
    except Exception as exc:  # noqa: BLE001
        log.exception("AI 参数建议忽略失败")
        return jsonify({"ok": False, "error": f"操作失败：{exc}"}), 500


@app.get("/api/simulation/users")
def api_simulation_users():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        page = int(request.args.get("page", "1"))
        page_size = int(request.args.get("page_size", "6"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "page/page_size 必须是整数"}), 400
    return jsonify({"ok": True, "data": service.simulation_users(page, page_size)})


@app.post("/api/simulation/users")
def api_simulation_create_user():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
    try:
        user = service.create_simulation_user(
            payload.get("name", ""),
            payload.get("initial_cash", 0),
            payload.get("investment_days", 0),
        )
        return jsonify({"ok": True, "data": user}), 201
    except (TypeError, ValueError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        log.exception("创建模拟用户失败")
        return jsonify({"ok": False, "error": f"创建失败：{exc}"}), 500


@app.get("/api/simulation/users/<int:user_id>")
def api_simulation_user(user_id: int):
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        page = int(request.args.get("page", "1"))
        page_size = int(request.args.get("page_size", "10"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "page/page_size 必须是整数"}), 400
    data = service.simulation_user_detail(user_id, page, page_size)
    if not data:
        return jsonify({"ok": False, "error": "模拟用户不存在"}), 404
    return jsonify({"ok": True, "data": data})


@app.post("/api/simulation/users/<int:user_id>/run")
def api_simulation_run(user_id: int):
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        return jsonify({"ok": True, "data": service.run_simulation_user(user_id)})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except Exception as exc:  # noqa: BLE001
        log.exception("模拟交易执行失败")
        return jsonify({"ok": False, "error": f"执行失败：{exc}"}), 500


@app.post("/api/simulation/users/<int:user_id>/close")
def api_simulation_close(user_id: int):
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        return jsonify({"ok": True, "data": service.close_simulation_user(user_id)})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except Exception as exc:  # noqa: BLE001
        log.exception("模拟账户结算失败")
        return jsonify({"ok": False, "error": f"结算失败：{exc}"}), 500


@app.get("/api/news")
def api_news():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    try:
        page = max(1, int(request.args.get("page", "1")))
        page_size = max(1, min(int(request.args.get("page_size", "10")), 50))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "page/page_size 必须是整数"}), 400
    sentiment = request.args.get("sentiment", "all")
    if sentiment not in {"all", "positive", "negative"}:
        sentiment = "all"
    return jsonify(
        {"ok": True, "data": service.news_page_payload(page, page_size, sentiment)}
    )


@app.get("/api/history")
def api_history():
    if service is None:
        return jsonify({"ok": False, "error": "服务尚未初始化"}), 503
    symbol = request.args.get("symbol", "AU9999").upper()
    if symbol not in {"AU9999", "XAU"}:
        return jsonify({"ok": False, "error": "不支持的品种"}), 400
    try:
        limit = max(10, min(int(request.args.get("limit", "300")), 2000))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "limit 必须是整数"}), 400
    rows = db.latest_daily(symbol, limit=limit) if db else []
    return jsonify({"ok": True, "data": as_jsonable(rows)})


@app.errorhandler(404)
def not_found(_error):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    return send_from_directory(STATIC_DIR, "index.html")


@app.errorhandler(500)
def server_error(error):
    log.exception("请求处理失败", exc_info=error)
    return jsonify({"ok": False, "error": "服务器内部错误，请查看 logs/minggold.log"}), 500


def _shutdown() -> None:
    if service:
        service.shutdown()
    try:
        audit.record_operation(
            "软件退出",
            category="启动",
            trigger="startup",
            status="success",
            detail="进程正常退出，定时任务已停止",
        )
    except Exception:  # noqa: BLE001
        pass
    # 尽量写完队列中剩余的使用日志与错误档案
    audit.flush(2.0)


def _browser_ready_url() -> str:
    host = "127.0.0.1" if APP_HOST in {"0.0.0.0", "::"} else APP_HOST
    return f"http://{host}:{APP_PORT}/"


def _open_browser_when_ready() -> None:
    """轮询健康检查，服务真正可访问后再打开浏览器，避免打开过早。"""
    base_url = _browser_ready_url()
    health_url = base_url + "api/health"
    for _ in range(60):
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as response:
                if response.status == 200:
                    opened = webbrowser.open(base_url)
                    log.info("已打开浏览器：%s（webbrowser=%s）", base_url, opened)
                    return
        except Exception:
            pass
        time.sleep(0.5)
    log.warning("服务已启动，但未能在 30 秒内自动打开浏览器，请手动访问 %s", base_url)


def main() -> None:
    global bootstrap_thread
    log.info("MingGold 正在初始化数据库与调度器……")
    create_app()
    audit.install_exception_hooks()
    audit.record_operation(
        "软件启动",
        category="启动",
        trigger="startup",
        status="success",
        detail=(
            f"版本 v{APP_VERSION} · 监听 {APP_HOST}:{APP_PORT} · "
            f"数据库 {db.database if db else '--'} · 定时任务已启动"
        ),
    )
    log.info("MingGold 已启动：http://%s:%s", APP_HOST, APP_PORT)
    if os.getenv("MINGGOLD_NO_BOOTSTRAP") != "1":
        bootstrap_thread = threading.Thread(
            target=service.bootstrap, name="bootstrap", daemon=True
        )
        bootstrap_thread.start()
    if OPEN_BROWSER:
        threading.Thread(
            target=_open_browser_when_ready, name="open-browser", daemon=True
        ).start()
    atexit.register(_shutdown)
    app.run(host=APP_HOST, port=APP_PORT, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()