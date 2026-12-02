# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""全局模型设置的单元测试：落盘、校验、本地免密与连通性测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import model_settings as model_router
from api.services import model_settings


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(
        model_settings, "_store_path", lambda: tmp_path / ".runtime" / "model_settings.json"
    )


def test_defaults_when_nothing_saved():
    data = model_settings.get_settings()
    assert data["provider"] == "deepseek"
    assert data["base_url"] == "https://api.deepseek.com/v1"
    assert data["model"] == "deepseek-chat"
    assert data["configured"] is False
    assert [item["id"] for item in data["providers"]] == [
        "deepseek",
        "qwen",
        "zhipu",
        "moonshot",
        "doubao",
        "qianfan",
        "siliconflow",
        "openai",
        "anthropic",
        "gemini",
        "xai",
        "mistral",
        "groq",
        "openrouter",
        "ollama",
        "custom",
    ]
    by_id = {item["id"]: item for item in data["providers"]}
    assert by_id["anthropic"]["protocol"] == "anthropic"
    assert by_id["deepseek"].get("protocol") is None
    assert {item["group"] for item in data["providers"]} == {"cn", "intl", "local"}


def test_save_and_reload(tmp_path):
    saved = model_settings.save_settings(
        {
            "provider": "qwen",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/",
            "model": "qwen-plus",
            "api_key": "sk-test",
        }
    )
    assert saved["base_url"].endswith("/v1")
    assert saved["configured"] is True

    store = tmp_path / ".runtime" / "model_settings.json"
    assert json.loads(store.read_text(encoding="utf-8"))["api_key"] == "sk-test"
    assert model_settings.get_settings()["provider"] == "qwen"


def test_rejects_bad_config():
    with pytest.raises(model_settings.ModelSettingsError):
        model_settings.save_settings({"provider": "deepseek", "base_url": "api.deepseek.com", "model": "x"})
    with pytest.raises(model_settings.ModelSettingsError):
        model_settings.save_settings({"provider": "deepseek", "base_url": "", "model": ""})


def test_unknown_provider_falls_back():
    saved = model_settings.save_settings({"provider": "whatever", "base_url": "http://127.0.0.1:1/v1", "model": "m"})
    assert saved["provider"] == "deepseek"


def test_local_service_needs_no_key():
    assert model_settings.requires_api_key("http://127.0.0.1:11434/v1") is False
    assert model_settings.requires_api_key("http://localhost:8000/v1") is False
    assert model_settings.requires_api_key("https://api.deepseek.com/v1") is True

    config = model_settings.resolve_settings(
        {"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "api_key": ""}
    )
    assert config["model"] == "qwen2.5:7b"


def test_remote_service_requires_key(monkeypatch):
    monkeypatch.setattr(
        model_settings,
        "get_settings",
        lambda: {
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "",
            "configured": False,
            "providers": [],
        },
    )
    with pytest.raises(model_settings.ModelSettingsError) as exc:
        model_settings.resolve_settings()
    assert "API Key" in exc.value.message


class _FakeResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload, ensure_ascii=False)

    def json(self):
        return self._payload


class _FakeClient:
    calls = []
    responses = []

    def __init__(self, timeout=None, **kwargs):
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None):
        # chat 会在重试前原地 pop 掉 response_format，这里必须留一份快照
        _FakeClient.calls.append({"url": url, "json": dict(json or {}), "headers": headers})
        return _FakeClient.responses.pop(0)


def test_chat_retries_without_json_mode(monkeypatch):
    _FakeClient.calls = []
    _FakeClient.responses = [
        _FakeResponse(400, {"error": {"message": "response_format is not supported"}}),
        _FakeResponse(200, {"choices": [{"message": {"content": "{\"overview\":\"ok\"}"}}]}),
    ]
    monkeypatch.setattr(model_settings.httpx, "AsyncClient", _FakeClient)

    text = __import__("asyncio").run(
        model_settings.chat(
            {
                "provider": "custom",
                "base_url": "https://example.com/v1/",
                "model": "m",
                "api_key": "sk-test",
            },
            [{"role": "user", "content": "hi"}],
        )
    )

    assert text == '{"overview":"ok"}'
    assert _FakeClient.calls[0]["url"] == "https://example.com/v1/chat/completions"
    assert _FakeClient.calls[0]["json"]["response_format"] == {"type": "json_object"}
    assert _FakeClient.calls[1]["json"].get("response_format") is None
    assert _FakeClient.calls[1]["headers"]["Authorization"] == "Bearer sk-test"


def test_chat_uses_anthropic_messages_protocol(monkeypatch):
    _FakeClient.calls = []
    _FakeClient.responses = [
        _FakeResponse(200, {"content": [{"type": "text", "text": "{\"overview\":\"ok\"}"}]})
    ]
    monkeypatch.setattr(model_settings.httpx, "AsyncClient", _FakeClient)

    text = __import__("asyncio").run(
        model_settings.chat(
            {
                "provider": "anthropic",
                "base_url": "https://api.anthropic.com/v1/",
                "model": "claude-sonnet-4-6",
                "api_key": "sk-ant",
            },
            [
                {"role": "system", "content": "只输出 JSON"},
                {"role": "user", "content": "总结一下"},
            ],
        )
    )

    assert text == '{"overview":"ok"}'
    call = _FakeClient.calls[0]
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["headers"]["x-api-key"] == "sk-ant"
    assert call["headers"]["anthropic-version"] == model_settings.ANTHROPIC_VERSION
    assert "Authorization" not in call["headers"]
    assert call["json"]["system"] == "只输出 JSON"
    assert call["json"]["messages"] == [{"role": "user", "content": "总结一下"}]
    assert call["json"]["max_tokens"] == model_settings.ANTHROPIC_MAX_TOKENS
    assert "response_format" not in call["json"]


def test_chat_survives_ipv6_no_proxy(monkeypatch):
    """NO_PROXY 带 [::1] 时，模型请求也必须在建客户端这一步就活下来。"""
    import asyncio

    import httpx

    from tools import httpx_util

    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,[::1],::1")
    # [::1] 只有在同时配了代理时才会被展开成挂载规则（真实机器上就是这样）
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")

    def handler(_request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "可用"}}]})

    # 变异对照：绕开包装直接建客户端，就是这个环境下摘要任务报的那条错
    with pytest.raises(httpx.InvalidURL):
        httpx.AsyncClient()

    real = httpx_util.make_async_client
    monkeypatch.setattr(
        model_settings,
        "make_async_client",
        lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
    )

    text = asyncio.run(
        model_settings.chat(
            {
                "provider": "custom",
                "base_url": "https://example.com/v1/",
                "model": "m",
                "api_key": "",
            },
            [{"role": "user", "content": "hi"}],
        )
    )

    assert text == "可用"


def test_chat_maps_auth_error(monkeypatch):
    _FakeClient.calls = []
    _FakeClient.responses = [_FakeResponse(401, {"message": "bad key"})]
    monkeypatch.setattr(model_settings.httpx, "AsyncClient", _FakeClient)

    with pytest.raises(model_settings.ModelSettingsError) as exc:
        __import__("asyncio").run(
            model_settings.chat(
                {"provider": "x", "base_url": "https://example.com/v1", "model": "m", "api_key": "k"},
                [{"role": "user", "content": "hi"}],
                json_mode=False,
            )
        )
    assert "401" in exc.value.message


def test_connection_test_success(monkeypatch):
    async def fake_chat(config, messages, **kwargs):
        return "可用"

    monkeypatch.setattr(model_settings, "chat", fake_chat)
    result = __import__("asyncio").run(
        model_settings.test_connection(
            {
                "provider": "ollama",
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "qwen2.5:7b",
                "api_key": "",
            }
        )
    )
    assert result["ok"] is True
    assert "可用" in result["message"]
    assert result["model"] == "qwen2.5:7b"


def test_router_maps_error_to_detail(monkeypatch):
    app = FastAPI()
    app.include_router(model_router.router, prefix="/api")

    def boom(payload):
        raise model_settings.ModelSettingsError("请填写模型名称", status_code=400)

    monkeypatch.setattr(model_router.model_settings, "save_settings", boom)
    client = TestClient(app)
    response = client.put(
        "/api/model-settings",
        json={"provider": "deepseek", "base_url": "https://api.deepseek.com/v1", "model": "", "api_key": ""},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["message"] == "请填写模型名称"
