"""百度千帆（Baidu Qianfan）AI 接入。

支持两种常见鉴权：
1. 千帆 v2 OpenAI 兼容接口：API Key + Bearer Token（推荐）；
2. 传统 AK/SK：先从 aip.baidubce.com 换取 access_token，再调用模型端点。

任何情况下都不会把密钥写入日志或返回前端。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

import requests

QIANFAN_V2_BASE = "https://qianfan.baidubce.com/v2"
QIANFAN_V2_DEFAULT_MODEL = "ernie-4.5-8k-preview"
QIANFAN_TOKEN_PLAN_BASE = "https://qianfan.baidubce.com/v2/tokenplan/personal"
QIANFAN_TOKEN_PLAN_DEFAULT_MODEL = "qianfan-code-latest"
QIANFAN_AKSK_BASE = (
    "https://aip.baidubce.com/rpc/2.0/ai_custom/v1/wenxinworkshop/chat"
)
QIANFAN_AKSK_DEFAULT_MODEL = "ernie-4.0-8k"
QIANFAN_TOKEN_URL = "https://aip.baidubce.com/oauth/2.0/token"

_TOKEN_CACHE: dict[str, tuple[str, float]] = {}

TOKEN_PLAN_MODEL_ALIASES = {
    "deepseek-v4.1-flash": "deepseek-v4.1-flash-1017",
    "deepseek-v4.1-flash-1017": "deepseek-v4.1-flash-1017",
    "deepseek-v4-pro": "deepseek-v4-pro-0813",
    "deepseek-v4-pro-0813": "deepseek-v4-pro-0813",
    "ernie-5.5-flash-preview": "ernie-5.5-flash-preview",
    "ernie-light-dt-1.0": "ernie-light-dt-1.0",
    "glm-5.3": "glm-5.3",
    "glm-5.3-flash": "glm-5.3-flash",
    "qianfan-code-latest": "qianfan-code-latest",
}


def normalize_model_name(auth_mode: str, model: str) -> str:
    text = str(model or "").strip()
    if auth_mode != "token_plan":
        return text
    key = re.sub(r"\s+", "-", text).lower()
    return TOKEN_PLAN_MODEL_ALIASES.get(key, text)


class AIClientError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _chat_url(base_url: str) -> str:
    base = (base_url or QIANFAN_V2_BASE).strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _legacy_chat_url(base_url: str, model: str) -> str:
    base = (base_url or QIANFAN_AKSK_BASE).strip().rstrip("/")
    if base.endswith("/" + model) or ("/" + model + "?") in base:
        return base
    return base + "/" + model


def _error_message(response: requests.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if message:
                return str(message)
        for key in ("message", "error_msg", "msg", "detail"):
            if data.get(key):
                return str(data[key])
    text = (response.text or "").strip()
    return text[:400] if text else f"HTTP {response.status_code}"


def _extract_content(data: dict[str, Any]) -> str:
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("text"):
                    parts.append(str(part["text"]))
                elif isinstance(part, str):
                    parts.append(part)
            if parts:
                return "".join(parts).strip()
    result = data.get("result")
    if isinstance(result, str):
        return result.strip()
    raise AIClientError("千帆返回中没有可识别的回复内容")


def _get_access_token(config: dict[str, Any], timeout: int = 20) -> str:
    api_key = str(config.get("api_key") or "").strip()
    secret_key = str(config.get("secret_key") or "").strip()
    if not api_key or not secret_key:
        raise AIClientError("AK/SK 模式需要同时填写 API Key 和 Secret Key")
    cache_key = hashlib.sha256(f"{api_key}:{secret_key}".encode("utf-8")).hexdigest()
    cached = _TOKEN_CACHE.get(cache_key)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    try:
        response = requests.post(
            QIANFAN_TOKEN_URL,
            params={
                "grant_type": "client_credentials",
                "client_id": api_key,
                "client_secret": secret_key,
            },
            timeout=timeout,
            headers={"User-Agent": "MingGold/1.0"},
        )
    except requests.RequestException as exc:
        raise AIClientError("无法连接百度千帆鉴权服务，请检查网络") from None
    if not response.ok:
        raise AIClientError(f"千帆鉴权失败：{_error_message(response)}", response.status_code)
    try:
        data = response.json()
    except ValueError:
        raise AIClientError("千帆鉴权返回格式异常") from None
    token = str(data.get("access_token") or "").strip()
    if not token:
        raise AIClientError("千帆鉴权未返回 access_token")
    expires_in = int(data.get("expires_in") or 2592000)
    _TOKEN_CACHE[cache_key] = (token, time.time() + expires_in)
    return token


def chat_completion(
    config: dict[str, Any],
    messages: list[dict[str, str]],
    *,
    max_tokens: int = 1800,
    timeout: int = 70,
) -> dict[str, Any]:
    auth_mode = str(config.get("auth_mode") or "token_plan")
    model = normalize_model_name(auth_mode, str(config.get("model") or "").strip())
    if not model:
        raise AIClientError("请先配置千帆模型名称")
    temperature = max(0.0, min(1.0, float(config.get("temperature") or 0.3)))
    if auth_mode == "ak_sk":
        token = _get_access_token(config, timeout=min(timeout, 30))
        url = _legacy_chat_url(str(config.get("base_url") or QIANFAN_AKSK_BASE), model)
        system_messages = [message for message in messages if message.get("role") == "system"]
        chat_messages = [message for message in messages if message.get("role") != "system"]
        body: dict[str, Any] = {
            "messages": chat_messages,
            "temperature": temperature,
            "max_output_tokens": max_tokens,
        }
        if system_messages:
            body["system"] = "\n".join(message.get("content", "") for message in system_messages)
        try:
            response = requests.post(
                url,
                params={"access_token": token},
                json=body,
                timeout=timeout,
                headers={"User-Agent": "MingGold/1.0"},
            )
        except requests.RequestException:
            raise AIClientError("无法连接千帆对话端点，请检查网络或服务地址") from None
        provider = "qianfan_aksk"
    else:
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            raise AIClientError("请先配置千帆 API Key")
        default_base = QIANFAN_TOKEN_PLAN_BASE if auth_mode == "token_plan" else QIANFAN_V2_BASE
        url = _chat_url(str(config.get("base_url") or default_base))
        body = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
            "max_tokens": max_tokens,
        }
        try:
            response = requests.post(
                url,
                json=body,
                timeout=timeout,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "MingGold/1.0",
                },
            )
        except requests.RequestException:
            raise AIClientError("无法连接千帆对话端点，请检查网络或服务地址") from None
        provider = "qianfan_tokenplan" if auth_mode == "token_plan" else "qianfan_v2"

    if not response.ok:
        error_text = _error_message(response)
        if (
            auth_mode != "token_plan"
            and "Token Plan Person API key" in error_text
            and "non-Token Plan Person" in error_text
        ):
            error_text += (
                "。该 Key 是 Token Plan 个人版专属 Key，请在鉴权方式中选择"
                "「Token Plan 个人版」，Base URL 使用 "
                f"{QIANFAN_TOKEN_PLAN_BASE}，模型参数建议 qianfan-code-latest 或订阅页展示的模型参数"
            )
        raise AIClientError(f"千帆调用失败：{error_text}", response.status_code)
    try:
        data = response.json()
    except ValueError:
        raise AIClientError("千帆返回格式异常（不是 JSON）") from None
    try:
        content = _extract_content(data)
    except AIClientError:
        choices = data.get("choices") if isinstance(data, dict) else None
        finish_reason = None
        if isinstance(choices, list) and choices:
            finish_reason = choices[0].get("finish_reason")
        if finish_reason == "length":
            raise AIClientError("模型输出达到长度上限，请提高 max_tokens 后重试") from None
        raise
    if not content:
        raise AIClientError("千帆返回了空回复")
    return {
        "content": content,
        "provider": provider,
        "model": model,
        "usage": data.get("usage") or {},
    }


def test_connection(config: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    result = chat_completion(
        config,
        [
            {
                "role": "system",
                "content": "你是百度千帆连接测试助手。",
            },
            {
                "role": "user",
                "content": "请只回复四个字：连接成功",
            },
        ],
        max_tokens=256,
        timeout=45,
    )
    elapsed = round((time.perf_counter() - started) * 1000, 1)
    return {
        "latency_ms": elapsed,
        "reply": result["content"][:200],
        "model": result["model"],
        "provider": result["provider"],
    }