"""百度千帆 AI 接入、会话留存与参数调优建议。

会话和消息只保留最近 30 天，便于后续升级软件后继续查看或延续会话。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

import ai_client
import algorithm as algo
import tracking
from forecast import PARAM_BOUNDS, normalize_params
from utils import json_dumps, now_local, safe_float

log = logging.getLogger(__name__)

PROVIDER = "qianfan"
DEFAULT_AUTH_MODE = "token_plan"
DEFAULT_TEMPERATURE = 0.30
RETENTION_DAYS = 30
PARAM_UPDATE_PATTERN = re.compile(
    r"<PARAM_UPDATE>\s*(.*?)\s*</PARAM_UPDATE>", re.S
)
INT_PARAMS = {
    "volatility_lookback_days",
    "min_evaluations_for_learning",
    "min_learning_interval_days",
    "trade_end_buffer_days",
}


def _mask(value: Any) -> str | None:
    text = str(value or "")
    if not text:
        return None
    if len(text) <= 6:
        return "••••••"
    return "••••" + text[-4:]


def _json_load(value: Any, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _settings_row(db: Any) -> dict[str, Any]:
    row = db.fetch_one("SELECT * FROM ai_settings WHERE id = 1")
    if row:
        return row
    now = now_local()
    db.execute(
        """
        INSERT INTO ai_settings
            (id, provider, auth_mode, base_url, api_key, secret_key, model,
             temperature, enabled, created_at, updated_at)
        VALUES (1, %s, %s, %s, NULL, NULL, %s, %s, 0, %s, %s)
        """,
        (
            PROVIDER,
            DEFAULT_AUTH_MODE,
            ai_client.QIANFAN_TOKEN_PLAN_BASE,
            ai_client.QIANFAN_TOKEN_PLAN_DEFAULT_MODEL,
            DEFAULT_TEMPERATURE,
            now,
            now,
        ),
    )
    return db.fetch_one("SELECT * FROM ai_settings WHERE id = 1") or {}


def _is_configured(row: dict[str, Any]) -> bool:
    auth_mode = row.get("auth_mode") or DEFAULT_AUTH_MODE
    if auth_mode == "ak_sk":
        return bool(row.get("api_key")) and bool(row.get("secret_key"))
    return bool(row.get("api_key"))


def public_settings(db: Any) -> dict[str, Any]:
    row = _settings_row(db)
    auth_mode = row.get("auth_mode") or DEFAULT_AUTH_MODE
    plan_label = "Token Plan 个人版" if auth_mode == "token_plan" else (
        "AK/SK 传统模式" if auth_mode == "ak_sk" else "标准 API Key"
    )
    default_base = (
        ai_client.QIANFAN_AKSK_BASE
        if auth_mode == "ak_sk"
        else (ai_client.QIANFAN_TOKEN_PLAN_BASE if auth_mode == "token_plan" else ai_client.QIANFAN_V2_BASE)
    )
    return {
        "provider": row.get("provider") or PROVIDER,
        "provider_label": f"百度千帆 · {plan_label}",
        "auth_mode": auth_mode,
        "plan_label": plan_label,
        "base_url": row.get("base_url") or default_base,
        "model": ai_client.normalize_model_name(auth_mode, row.get("model") or ""),
        "temperature": float(row.get("temperature") or DEFAULT_TEMPERATURE),
        "enabled": bool(row.get("enabled")),
        "configured": _is_configured(row),
        "has_api_key": bool(row.get("api_key")),
        "has_secret_key": bool(row.get("secret_key")),
        "api_key_masked": _mask(row.get("api_key")),
        "secret_key_masked": _mask(row.get("secret_key")),
        "updated_at": row.get("updated_at"),
        "retention_days": RETENTION_DAYS,
    }


def merge_connection_config(
    db: Any, overrides: dict[str, Any] | None = None
) -> dict[str, Any]:
    saved = _settings_row(db)
    overrides = overrides or {}
    auth_mode = str(overrides.get("auth_mode") or saved.get("auth_mode") or DEFAULT_AUTH_MODE)
    api_key = str(overrides.get("api_key") or "").strip() or str(saved.get("api_key") or "")
    secret_key = str(overrides.get("secret_key") or "").strip() or str(
        saved.get("secret_key") or ""
    )
    if auth_mode == "ak_sk":
        default_base = ai_client.QIANFAN_AKSK_BASE
        default_model = ai_client.QIANFAN_AKSK_DEFAULT_MODEL
    elif auth_mode == "token_plan":
        default_base = ai_client.QIANFAN_TOKEN_PLAN_BASE
        default_model = ai_client.QIANFAN_TOKEN_PLAN_DEFAULT_MODEL
    else:
        default_base = ai_client.QIANFAN_V2_BASE
        default_model = ai_client.QIANFAN_V2_DEFAULT_MODEL
    model = str(overrides.get("model") or saved.get("model") or default_model)
    return {
        "provider": PROVIDER,
        "auth_mode": auth_mode,
        "base_url": str(overrides.get("base_url") or saved.get("base_url") or default_base),
        "api_key": api_key,
        "secret_key": secret_key,
        "model": ai_client.normalize_model_name(auth_mode, model),
        "temperature": safe_float(overrides.get("temperature"), saved.get("temperature") or DEFAULT_TEMPERATURE),
    }


def save_settings(db: Any, payload: dict[str, Any]) -> dict[str, Any]:
    saved = _settings_row(db)
    auth_mode = str(payload.get("auth_mode") or saved.get("auth_mode") or DEFAULT_AUTH_MODE)
    if auth_mode not in {"token_plan", "api_key", "ak_sk"}:
        raise ValueError("不支持的千帆鉴权方式")
    base_url = str(payload.get("base_url") or "").strip()
    if not base_url:
        if auth_mode == "ak_sk":
            base_url = ai_client.QIANFAN_AKSK_BASE
        elif auth_mode == "token_plan":
            base_url = ai_client.QIANFAN_TOKEN_PLAN_BASE
        else:
            base_url = ai_client.QIANFAN_V2_BASE
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("API 地址必须是有效的 http/https URL")
    model = ai_client.normalize_model_name(
        auth_mode, str(payload.get("model") or "").strip()
    )
    if not model:
        raise ValueError("模型名称不能为空")
    temperature = safe_float(payload.get("temperature"), DEFAULT_TEMPERATURE)
    if temperature is None or not 0 <= temperature <= 1:
        raise ValueError("temperature 必须在 0–1 之间")
    api_key = str(payload.get("api_key") or "").strip()
    secret_key = str(payload.get("secret_key") or "").strip()
    if not api_key:
        api_key = str(saved.get("api_key") or "")
    if not secret_key:
        secret_key = str(saved.get("secret_key") or "")
    if payload.get("clear_api_key"):
        api_key = ""
    if payload.get("clear_secret_key"):
        secret_key = ""
    configured = bool(api_key) and (auth_mode != "ak_sk" or bool(secret_key))
    now = now_local()
    db.execute(
        """
        UPDATE ai_settings
        SET provider = %s, auth_mode = %s, base_url = %s, api_key = %s,
            secret_key = %s, model = %s, temperature = %s, enabled = %s,
            updated_at = %s
        WHERE id = 1
        """,
        (
            PROVIDER,
            auth_mode,
            base_url,
            api_key or None,
            secret_key or None,
            model,
            temperature,
            1 if configured else 0,
            now,
        ),
    )
    return public_settings(db)


def test_connection(db: Any, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    config = merge_connection_config(db, overrides)
    if not config["api_key"] or (config["auth_mode"] == "ak_sk" and not config["secret_key"]):
        raise ValueError("请先填写完整的千帆 API Key / Secret Key")
    try:
        result = ai_client.test_connection(config)
        result["configured"] = True
        return result
    except ai_client.AIClientError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ai_client.AIClientError(f"千帆连接测试失败：{exc}") from None


def _build_system_prompt(db: Any) -> str:
    active = algo.get_active_version(db)
    params = json_dumps(active["params"])
    meta = []
    for key, (low, high) in PARAM_BOUNDS.items():
        info = algo.PARAM_META.get(key, {})
        meta.append(
            f"- {key}（{info.get('label', key)}）：{low:g} ~ {high:g}"
        )
    run = tracking.latest_live_run(db, "AU9999")
    analysis = db.latest_analysis("AU9999")
    forecast_text = "暂无预测"
    if run:
        points = tracking.run_points(db, run["id"])
        base = safe_float(run.get("base_price"))
        target = safe_float(points[-1]["predicted_price"]) if points else None
        if base and target:
            change = (target / base - 1) * 100
            forecast_text = (
                f"基准价 {base:.2f} 元/克；未来 {len(points)} 个交易日预测中枢 "
                f"{target:.2f} 元/克（{change:+.2f}%）；模型 "
                f"{run['model']} v{run['model_version']}；预测批次 "
                f"{run['run_date']}。"
            )
    stance = (analysis or {}).get("stance") or "暂无研判"
    composite = safe_float((analysis or {}).get("composite_score"), 0.0)
    return f"""你是「明金 MingGold」黄金量化终端的 AI 策略助手，接入百度千帆。
你负责：
1. 解释黄金行情、预测、模拟交易和算法参数；
2. 根据用户需求，提出可执行、可验证的参数调整建议；
3. 对风险、模型局限性和不确定性保持诚实，不承诺收益。

当前算法版本：v{active['version']}。
当前综合研判：{stance}，综合评分 {composite:+.1f}。
当前预测：{forecast_text}
当前全部算法参数（JSON）：
{params}

可调整参数及边界：
{chr(10).join(meta)}

参数调整协议：
- 如果确实需要调整参数，必须只使用上列参数名，且数值必须在边界内；
- 在回复正文末尾单独追加一行：
<PARAM_UPDATE>{{"updates":{{"参数名":数值}},"reason":"一句话说明调整依据"}}</PARAM_UPDATE>
- 没有调整时不要输出该标签；
- 不要输出 API 密钥，不要声称能保证收益；
- 回答使用中文，尽量简洁，涉及交易时提示模拟研究性质。

用户可能只是询问行情，也可能要求你调整参数。先理解目标，再给出建议。"""


def _message_payload(row: dict[str, Any]) -> dict[str, Any]:
    suggestions = _json_load(row.get("suggestions"), None)
    return {
        "id": row["id"],
        "conversation_id": row["conversation_id"],
        "role": row["role"],
        "content": row["content"],
        "suggestions": suggestions,
        "suggestion_status": row.get("suggestion_status") or "none",
        "provider": row.get("provider"),
        "model": row.get("model"),
        "created_at": row["created_at"],
    }


def list_conversations(db: Any, page: int = 1, page_size: int = 8) -> dict[str, Any]:
    cutoff = now_local() - timedelta(days=RETENTION_DAYS)
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 30))
    total_row = db.fetch_one(
        "SELECT COUNT(*) AS n FROM ai_conversations WHERE COALESCE(last_message_at, updated_at) >= %s",
        (cutoff,),
    )
    total = int(total_row["n"]) if total_row else 0
    rows = db.fetch_all(
        """
        SELECT * FROM ai_conversations
        WHERE COALESCE(last_message_at, updated_at) >= %s
        ORDER BY COALESCE(last_message_at, updated_at) DESC, id DESC
        LIMIT %s OFFSET %s
        """,
        (cutoff, page_size, (page - 1) * page_size),
    )
    return {
        "items": [
            {
                "id": row["id"],
                "title": row["title"],
                "model": row.get("model"),
                "provider": row.get("provider"),
                "message_count": row.get("message_count") or 0,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "last_message_at": row.get("last_message_at"),
            }
            for row in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
        "retention_days": RETENTION_DAYS,
    }


def get_conversation(db: Any, conversation_id: int) -> dict[str, Any] | None:
    cutoff = now_local() - timedelta(days=RETENTION_DAYS)
    conversation = db.fetch_one(
        "SELECT * FROM ai_conversations WHERE id = %s", (int(conversation_id),)
    )
    if not conversation:
        return None
    rows = db.fetch_all(
        """
        SELECT * FROM ai_messages
        WHERE conversation_id = %s AND created_at >= %s
        ORDER BY id ASC
        """,
        (int(conversation_id), cutoff),
    )
    return {
        "conversation": {
            "id": conversation["id"],
            "title": conversation["title"],
            "model": conversation.get("model"),
            "provider": conversation.get("provider"),
            "message_count": conversation.get("message_count") or 0,
            "created_at": conversation["created_at"],
            "updated_at": conversation["updated_at"],
            "last_message_at": conversation.get("last_message_at"),
        },
        "messages": [_message_payload(row) for row in rows],
        "retention_days": RETENTION_DAYS,
    }


def delete_conversation(db: Any, conversation_id: int) -> None:
    db.execute("DELETE FROM ai_messages WHERE conversation_id = %s", (int(conversation_id),))
    db.execute("DELETE FROM ai_conversations WHERE id = %s", (int(conversation_id),))


def _get_or_create_conversation(
    db: Any, conversation_id: int | None, first_message: str, model: str
) -> dict[str, Any]:
    if conversation_id:
        row = db.fetch_one(
            "SELECT * FROM ai_conversations WHERE id = %s", (int(conversation_id),)
        )
        if not row:
            raise ValueError("对话不存在或已超过30天保留期")
        return row
    title = re.sub(r"\s+", " ", str(first_message or "")).strip()[:40] or "新的对话"
    now = now_local()
    conv_id = db.insert(
        """
        INSERT INTO ai_conversations
            (title, provider, model, created_at, updated_at, last_message_at, message_count)
        VALUES (%s, %s, %s, %s, %s, %s, 0)
        """,
        (title, PROVIDER, model, now, now, now),
    )
    row = db.fetch_one("SELECT * FROM ai_conversations WHERE id = %s", (conv_id,))
    return row


def _save_message(
    db: Any,
    conversation_id: int,
    role: str,
    content: str,
    *,
    suggestions: dict[str, Any] | None = None,
    suggestion_status: str = "none",
    provider: str | None = None,
    model: str | None = None,
) -> int:
    now = now_local()
    message_id = db.insert(
        """
        INSERT INTO ai_messages
            (conversation_id, role, content, suggestions, suggestion_status,
             provider, model, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            int(conversation_id),
            role,
            content,
            json_dumps(suggestions) if suggestions else None,
            suggestion_status,
            provider,
            model,
            now,
        ),
    )
    db.execute(
        """
        UPDATE ai_conversations
        SET last_message_at = %s, updated_at = %s,
            message_count = (SELECT COUNT(*) FROM ai_messages WHERE conversation_id = %s)
        WHERE id = %s
        """,
        (now, now, int(conversation_id), int(conversation_id)),
    )
    return message_id


def _extract_suggestions(
    db: Any, reply: str
) -> tuple[str, dict[str, Any] | None]:
    match = PARAM_UPDATE_PATTERN.search(reply or "")
    if not match:
        return (reply or "").strip(), None
    raw_json = match.group(1)
    cleaned = PARAM_UPDATE_PATTERN.sub("", reply or "").strip()
    try:
        payload = json.loads(raw_json)
    except ValueError:
        return cleaned, {
            "updates": {},
            "items": [],
            "errors": ["AI 返回的参数 JSON 无法解析"],
            "reason": "",
        }
    updates = payload.get("updates") if isinstance(payload, dict) else None
    if not isinstance(updates, dict) or not updates:
        return cleaned, None
    active = algo.get_active_version(db)
    current = active["params"]
    valid: dict[str, float] = {}
    items = []
    errors = []
    for key, raw_value in updates.items():
        if key not in PARAM_BOUNDS:
            errors.append(f"未知参数：{key}")
            continue
        number = safe_float(raw_value)
        if number is None:
            errors.append(f"{key} 不是有效数字")
            continue
        if key in INT_PARAMS:
            number = int(round(number))
        low, high = PARAM_BOUNDS[key]
        if not low <= number <= high:
            errors.append(f"{key} 超出范围 {low:g}–{high:g}")
            continue
        valid[key] = float(number)
        meta = algo.PARAM_META.get(key, {})
        scale = float(meta.get("display_scale", 1) or 1)
        items.append(
            {
                "key": key,
                "label": meta.get("label", key),
                "old": float(current.get(key, 0)),
                "new": float(number),
                "unit": meta.get("display_unit", ""),
                "display_scale": scale,
            }
        )
    if not valid:
        return cleaned, {
            "updates": {},
            "items": [],
            "errors": errors or ["没有可应用的参数"],
            "reason": str(payload.get("reason") or ""),
        }
    return cleaned, {
        "updates": valid,
        "items": items,
        "errors": errors,
        "reason": str(payload.get("reason") or ""),
    }


def send_message(
    db: Any,
    message: str,
    conversation_id: int | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    text = str(message or "").strip()
    if not text:
        raise ValueError("消息不能为空")
    if len(text) > 4000:
        raise ValueError("单条消息不能超过 4000 字")
    config = merge_connection_config(db, overrides)
    if not config["api_key"] or (config["auth_mode"] == "ak_sk" and not config["secret_key"]):
        raise ValueError("请先在 AI 设置中填写并保存千帆接入参数")
    conversation = _get_or_create_conversation(
        db, conversation_id, text, str(config["model"])
    )
    _save_message(
        db,
        conversation["id"],
        "user",
        text,
        provider=PROVIDER,
        model=config["model"],
    )
    history_rows = db.fetch_all(
        """
        SELECT role, content FROM ai_messages
        WHERE conversation_id = %s AND created_at >= %s
        ORDER BY id DESC LIMIT 12
        """,
        (conversation["id"], now_local() - timedelta(days=RETENTION_DAYS)),
    )
    history_rows.reverse()
    messages = [{"role": "system", "content": _build_system_prompt(db)}]
    budget = 6000
    selected = []
    for row in reversed(history_rows):
        content = str(row.get("content") or "")
        if len(selected) >= 8:
            break
        if content and len(content) > 1500:
            content = content[:1500] + "…"
        if selected and budget - len(content) <= 0:
            continue
        selected.append({"role": row["role"], "content": content})
        budget -= len(content)
    for message in reversed(selected):
        messages.append(message)
    result = ai_client.chat_completion(config, messages)
    content, suggestions = _extract_suggestions(db, result["content"])
    status = "pending" if suggestions and suggestions.get("updates") else "none"
    assistant_id = _save_message(
        db,
        conversation["id"],
        "assistant",
        content,
        suggestions=suggestions,
        suggestion_status=status,
        provider=result["provider"],
        model=result["model"],
    )
    conversation = db.fetch_one(
        "SELECT * FROM ai_conversations WHERE id = %s", (conversation["id"],)
    )
    return {
        "conversation": {
            "id": conversation["id"],
            "title": conversation["title"],
            "model": conversation.get("model"),
            "message_count": conversation.get("message_count") or 0,
            "updated_at": conversation.get("updated_at"),
        },
        "message": {
            "id": assistant_id,
            "conversation_id": conversation["id"],
            "role": "assistant",
            "content": content,
            "suggestions": suggestions,
            "suggestion_status": status,
            "provider": result["provider"],
            "model": result["model"],
            "created_at": now_local(),
        },
        "usage": result.get("usage") or {},
    }


def get_pending_suggestion(
    db: Any, conversation_id: int, message_id: int
) -> dict[str, Any]:
    row = db.fetch_one(
        """
        SELECT * FROM ai_messages
        WHERE id = %s AND conversation_id = %s AND role = 'assistant'
        """,
        (int(message_id), int(conversation_id)),
    )
    if not row:
        raise ValueError("AI 建议消息不存在")
    if row.get("suggestion_status") != "pending":
        raise ValueError("该建议已处理或已失效")
    suggestions = _json_load(row.get("suggestions"), None)
    if not suggestions or not suggestions.get("updates"):
        raise ValueError("该消息没有可应用的参数调整建议")
    return {
        "message": row,
        "suggestions": suggestions,
    }


def mark_suggestion_status(db: Any, message_id: int, status: str) -> None:
    if status not in {"applied", "dismissed", "pending", "none"}:
        raise ValueError("无效的建议状态")
    db.execute(
        "UPDATE ai_messages SET suggestion_status = %s WHERE id = %s",
        (status, int(message_id)),
    )