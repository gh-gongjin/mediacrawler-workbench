# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""全局模型服务设置：所有要走大模型的本地功能共用一份连接配置。

配置随数据目录落盘（``.runtime/model_settings.json``），不写进前端本地存储：
换机器、换数据目录都跟着走。绝大多数服务商按 OpenAI 兼容的
``/chat/completions`` 接入；Claude 原生接口是另一套 Messages 协议，单独分流。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import httpx

from tools import utils
from tools.httpx_util import make_async_client

STORE_FILENAME = "model_settings.json"
TEST_TIMEOUT_SECONDS = 30
CHAT_TIMEOUT_SECONDS = 240
# Claude Messages 协议要求显式给出输出上限，且没有 response_format
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_MAX_TOKENS = 8192

# group 只用于前端把服务商分行展示；protocol 缺省即 OpenAI 兼容
PROVIDERS: Dict[str, Dict[str, str]] = {
    "deepseek": {
        "label": "DeepSeek",
        "group": "cn",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
    },
    "qwen": {
        "label": "通义千问",
        "group": "cn",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
    },
    "zhipu": {
        "label": "智谱",
        "group": "cn",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
    },
    "moonshot": {
        "label": "Kimi",
        "group": "cn",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "kimi-k3.1-pro",
    },
    "doubao": {
        "label": "豆包",
        "group": "cn",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-seed-2-0-pro-260215",
    },
    "qianfan": {
        "label": "百度文心",
        "group": "cn",
        "base_url": "https://qianfan.baidubce.com/v2",
        "model": "ernie-5.0",
    },
    "siliconflow": {
        "label": "硅基流动",
        "group": "cn",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "deepseek-ai/DeepSeek-V3.2",
    },
    "openai": {
        "label": "OpenAI",
        "group": "intl",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-5-mini",
    },
    "anthropic": {
        "label": "Claude",
        "group": "intl",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-6",
        "protocol": "anthropic",
    },
    "gemini": {
        "label": "Gemini",
        "group": "intl",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.5-flash",
    },
    "xai": {
        "label": "Grok",
        "group": "intl",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-4.7",
    },
    "mistral": {
        "label": "Mistral",
        "group": "intl",
        "base_url": "https://api.mistral.ai/v1",
        "model": "mistral-large-latest",
    },
    "groq": {
        "label": "Groq",
        "group": "intl",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
    },
    "openrouter": {
        "label": "OpenRouter",
        "group": "intl",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-5-mini",
    },
    "ollama": {
        "label": "本地 Ollama",
        "group": "local",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
    },
    "custom": {"label": "自定义", "group": "local", "base_url": "", "model": ""},
}

DEFAULT_PROVIDER = "deepseek"
DEFAULTS: Dict[str, str] = {
    "provider": DEFAULT_PROVIDER,
    "base_url": PROVIDERS[DEFAULT_PROVIDER]["base_url"],
    "model": PROVIDERS[DEFAULT_PROVIDER]["model"],
    "api_key": "",
}

_LOCK = threading.RLock()
_MODEL_ID_RE = re.compile(r"[^0-9A-Za-z._-]+")


def _saved_model_id(provider: str, model: str) -> str:
    safe_p = _MODEL_ID_RE.sub("_", str(provider or "custom").strip().lower()).strip("._") or "custom"
    safe_m = _MODEL_ID_RE.sub("_", str(model or "model").strip().lower()).strip("._") or "model"
    return f"{safe_p}__{safe_m}"[:100]


def _default_label(provider: str, model: str) -> str:
    p_label = PROVIDERS.get(provider, {}).get("label") or provider
    return f"{p_label} · {model}" if model else p_label


def _normalize_saved_models(raw_list: Any, active: Dict[str, Any]) -> list[Dict[str, Any]]:
    result: list[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    if isinstance(raw_list, list):
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            try:
                clean = _sanitize(entry)
            except ModelSettingsError:
                continue
            mid = str(entry.get("id") or _saved_model_id(clean["provider"], clean["model"])).strip()
            if not mid or mid in seen_ids:
                continue
            seen_ids.add(mid)
            label = str(entry.get("label") or _default_label(clean["provider"], clean["model"])).strip()[:120]
            result.append(
                {
                    "id": mid,
                    "label": label,
                    **clean,
                    "has_api_key": bool(clean["api_key"]),
                    "is_active": (
                        clean["provider"] == active["provider"]
                        and clean["base_url"] == active["base_url"]
                        and clean["model"] == active["model"]
                    ),
                }
            )
    # 兼容旧配置：若用户尚未维护多模型池但当前全局配置已可用，自动投影 1 条展示
    if not result and active.get("configured"):
        mid = _saved_model_id(active["provider"], active["model"])
        result.append(
            {
                "id": mid,
                "label": _default_label(active["provider"], active["model"]),
                "provider": active["provider"],
                "base_url": active["base_url"],
                "model": active["model"],
                "api_key": active["api_key"],
                "has_api_key": bool(active["api_key"]),
                "is_active": True,
            }
        )
    return result


class ModelSettingsError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def _store_path() -> Path:
    import paths

    return paths.RUNTIME_DIR / STORE_FILENAME


def _read() -> Dict[str, Any]:
    try:
        with open(_store_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(items: Dict[str, Any]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(items, handle, ensure_ascii=False, indent=2)
    os.replace(temp_path, path)


def _sanitize(raw: Dict[str, Any]) -> Dict[str, str]:
    provider = str(raw.get("provider") or DEFAULT_PROVIDER).strip().lower()
    if provider not in PROVIDERS:
        provider = DEFAULT_PROVIDER
    base_url = str(raw.get("base_url") or "").strip().rstrip("/")
    model = str(raw.get("model") or "").strip()
    api_key = str(raw.get("api_key") or "").strip()
    if len(base_url) > 500 or len(model) > 200 or len(api_key) > 500:
        raise ModelSettingsError("模型服务配置过长", status_code=400)
    if base_url and not base_url.startswith(("http://", "https://")):
        raise ModelSettingsError("接口地址必须以 http:// 或 https:// 开头", status_code=400)
    if not model:
        raise ModelSettingsError("请填写模型名称", status_code=400)
    return {
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
    }


def requires_api_key(base_url: str) -> bool:
    """本地推理服务（Ollama 等）允许不填密钥，其余按需鉴权。"""
    host = (urlparse(base_url).hostname or "").lower()
    return host not in ("localhost", "127.0.0.1", "::1")


def get_settings() -> Dict[str, Any]:
    with _LOCK:
        stored = _read()
    data = dict(DEFAULTS)
    data.update({key: stored[key] for key in DEFAULTS if key in stored})
    data["configured"] = bool(data["base_url"] and data["model"]) and (
        bool(data["api_key"]) or not requires_api_key(data["base_url"])
    )
    data["providers"] = [
        {"id": key, **value} for key, value in PROVIDERS.items()
    ]
    data["saved_models"] = _normalize_saved_models(stored.get("saved_models"), data)
    return data


def _raw_saved_list(stored: Dict[str, Any]) -> list[Dict[str, Any]]:
    raw = stored.get("saved_models")
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def save_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    clean = _sanitize(payload)
    with _LOCK:
        stored = _read()
        saved_list = _raw_saved_list(stored)
        mid = _saved_model_id(clean["provider"], clean["model"])
        updated_entry = {
            "id": mid,
            "label": _default_label(clean["provider"], clean["model"]),
            **clean,
        }
        replaced = False
        for idx, item in enumerate(saved_list):
            if item.get("id") == mid:
                updated_entry["label"] = str(item.get("label") or updated_entry["label"]).strip()
                saved_list[idx] = updated_entry
                replaced = True
                break
        if not replaced:
            saved_list.append(updated_entry)
        to_write: Dict[str, Any] = {**clean, "saved_models": saved_list}
        _write(to_write)
    return get_settings()


def upsert_saved_model(payload: Dict[str, Any]) -> Dict[str, Any]:
    clean = _sanitize(payload)
    mid = str(payload.get("id") or _saved_model_id(clean["provider"], clean["model"])).strip()[:100]
    label = str(payload.get("label") or _default_label(clean["provider"], clean["model"])).strip()[:120]
    activate = bool(payload.get("activate", False))
    with _LOCK:
        stored = _read()
        saved_list = _raw_saved_list(stored)
        entry = {"id": mid, "label": label, **clean}
        replaced = False
        for idx, item in enumerate(saved_list):
            if item.get("id") == mid:
                saved_list[idx] = entry
                replaced = True
                break
        if not replaced:
            saved_list.append(entry)
        if activate:
            to_write: Dict[str, Any] = {**clean, "saved_models": saved_list}
        else:
            active_base = {key: stored.get(key, DEFAULTS[key]) for key in DEFAULTS}
            to_write = {**active_base, "saved_models": saved_list}
        _write(to_write)
    return get_settings()


def delete_saved_model(model_id: str) -> Dict[str, Any]:
    with _LOCK:
        stored = _read()
        saved_list = [item for item in _raw_saved_list(stored) if item.get("id") != model_id]
        active_base = {key: stored.get(key, DEFAULTS[key]) for key in DEFAULTS}
        _write({**active_base, "saved_models": saved_list})
    return get_settings()


def activate_saved_model(model_id: str) -> Dict[str, Any]:
    with _LOCK:
        stored = _read()
        saved_list = _raw_saved_list(stored)
        target = next((item for item in saved_list if item.get("id") == model_id), None)
        if target is None:
            raise ModelSettingsError("指定的模型配置不存在", status_code=404)
        clean = _sanitize(target)
        _write({**clean, "saved_models": saved_list})
    return get_settings()


def resolve_model_by_id(model_id: str = "") -> Dict[str, str]:
    """按多模型池 ID 解析配置；为空或为 default 时返回当前全局默认模型。"""
    mid = str(model_id or "").strip()
    if not mid or mid == "default":
        return resolve_settings()
    settings = get_settings()
    target = next((m for m in settings.get("saved_models") or [] if m.get("id") == mid), None)
    if target is None:
        return resolve_settings()
    return resolve_settings(
        {
            "provider": target["provider"],
            "base_url": target["base_url"],
            "model": target["model"],
            "api_key": target["api_key"],
        }
    )


def resolve_settings(override: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """取一份可直接发请求的配置；摘要任务与「测试连接」共用。"""
    base = get_settings()
    data = {
        "provider": base["provider"],
        "base_url": base["base_url"],
        "model": base["model"],
        "api_key": base["api_key"],
    }
    if override:
        data.update(_sanitize({**data, **override}))
    if not data["base_url"]:
        raise ModelSettingsError("请先在「模型设置」里填写接口地址", status_code=409)
    if not data["model"]:
        raise ModelSettingsError("请先在「模型设置」里填写模型名称", status_code=409)
    if requires_api_key(data["base_url"]) and not data["api_key"]:
        raise ModelSettingsError("请先在「模型设置」里填写 API Key", status_code=409)
    return data


def chat_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def provider_protocol(provider: str) -> str:
    return PROVIDERS.get(provider, {}).get("protocol", "openai")


def _messages_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/messages"):
        return base
    return f"{base}/messages"


def _headers(config: Dict[str, str]) -> Dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if config.get("api_key"):
        headers["Authorization"] = f"Bearer {config['api_key']}"
    return headers


def _error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    message = ""
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            message = str(error.get("message") or "")
        elif isinstance(error, str):
            message = error
        if not message:
            message = str(payload.get("message") or "")
    if not message:
        message = (response.text or "").strip()[:200]
    if response.status_code == 401:
        return "鉴权失败（401），请检查 API Key"
    if response.status_code == 404:
        return f"接口地址不可用（404）：{message or '请检查 Base URL'}"
    if response.status_code == 429:
        return "请求过于频繁（429），请稍后再试"
    return f"模型服务返回 {response.status_code}：{message or '未知错误'}"


async def _chat_anthropic(
    config: Dict[str, str],
    messages: list[Dict[str, str]],
    *,
    temperature: float,
    timeout: int,
) -> str:
    """Claude Messages 协议：system 单独传，输出上限必填，也没有 response_format。"""
    system_parts = [str(m.get("content") or "") for m in messages if m.get("role") == "system"]
    turns = [
        {"role": m.get("role"), "content": m.get("content") or ""}
        for m in messages
        if m.get("role") in ("user", "assistant")
    ]
    payload: Dict[str, Any] = {
        "model": config["model"],
        "messages": turns,
        "max_tokens": ANTHROPIC_MAX_TOKENS,
        "temperature": temperature,
    }
    system = "\n\n".join(part for part in system_parts if part)
    if system:
        payload["system"] = system
    headers = {"Content-Type": "application/json", "anthropic-version": ANTHROPIC_VERSION}
    if config.get("api_key"):
        headers["x-api-key"] = config["api_key"]

    async with make_async_client(timeout=timeout) as client:
        response = await client.post(
            _messages_url(config["base_url"]),
            headers=headers,
            json=payload,
        )
        if response.status_code >= 400:
            raise ModelSettingsError(_error_message(response), status_code=502)
        try:
            data = response.json()
        except ValueError as exc:
            raise ModelSettingsError("模型服务返回的不是 JSON", status_code=502) from exc
        blocks = data.get("content") if isinstance(data, dict) else None
        if not isinstance(blocks, list):
            raise ModelSettingsError("模型服务没有返回内容", status_code=502)
        text = "".join(
            str(block.get("text") or "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
        if not text:
            raise ModelSettingsError("模型返回了空内容", status_code=502)
        return text


async def chat(
    config: Dict[str, str],
    messages: list[Dict[str, str]],
    *,
    temperature: float = 0.3,
    json_mode: bool = True,
    timeout: int = CHAT_TIMEOUT_SECONDS,
) -> str:
    """调用模型服务，返回第一条回复文本。"""
    if provider_protocol(str(config.get("provider") or "")) == "anthropic":
        # 摘要提示词本身已要求输出 JSON，Claude 这侧不传 response_format
        return await _chat_anthropic(
            config, messages, temperature=temperature, timeout=timeout
        )

    payload: Dict[str, Any] = {
        "model": config["model"],
        "messages": messages,
        "temperature": temperature,
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    # 统一走 make_async_client：它会先摘掉 NO_PROXY 里 httpx 解析不了的 [::1]，
    # 否则建客户端就抛 InvalidURL("Invalid port: ':1]'")，任何模型请求都发不出去
    async with make_async_client(timeout=timeout) as client:
        response = await client.post(
            chat_url(config["base_url"]),
            headers=_headers(config),
            json=payload,
        )
        # 部分兼容实现不支持 response_format，去掉后重试一次
        if response.status_code == 400 and json_mode:
            payload.pop("response_format", None)
            response = await client.post(
                chat_url(config["base_url"]),
                headers=_headers(config),
                json=payload,
            )
        if response.status_code >= 400:
            raise ModelSettingsError(_error_message(response), status_code=502)
        try:
            data = response.json()
        except ValueError as exc:
            raise ModelSettingsError("模型服务返回的不是 JSON", status_code=502) from exc
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ModelSettingsError("模型服务没有返回内容", status_code=502)
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict)
            )
        text = str(content or "").strip()
        if not text:
            raise ModelSettingsError("模型返回了空内容", status_code=502)
        return text


async def test_connection(override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    started = time.perf_counter()
    try:
        config = resolve_settings(override)
        text = await chat(
            config,
            [
                {"role": "system", "content": "你是连通性检查助手。"},
                {"role": "user", "content": "只回复两个字：可用"},
            ],
            temperature=0,
            json_mode=False,
            timeout=TEST_TIMEOUT_SECONDS,
        )
    except ModelSettingsError as exc:
        return {
            "ok": False,
            "message": exc.message,
            "detail": exc.detail,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "model": "",
        }
    except httpx.HTTPError as exc:
        utils.logger.warning(f"[ModelSettings] 连接测试失败: {exc}")
        return {
            "ok": False,
            "message": f"连接失败：{type(exc).__name__}",
            "detail": str(exc)[:300],
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "model": "",
        }
    return {
        "ok": True,
        "message": f"连接成功，模型回复：{text[:40]}",
        "detail": "",
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "model": config["model"],
    }
