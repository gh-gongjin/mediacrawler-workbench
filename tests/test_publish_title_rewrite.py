# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布页标题美化：AI 候选清洗、模型不可用时的本地兜底。"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from api.schemas.publish import PublishTitleSuggestRequest
from api.services.publish import title_rewrite


@pytest.mark.asyncio
async def test_ai_candidates_are_deduped_and_limited(monkeypatch):
    monkeypatch.setattr(title_rewrite.model_settings, "resolve_settings", lambda: {
        "provider": "test",
        "base_url": "http://127.0.0.1",
        "model": "test-model",
        "api_key": "k",
    })

    async def fake_chat(config, messages, **kwargs):  # noqa: ARG001
        payload = {
            "items": [
                {"style": "悬念型", "title": "《燕然》第二集｜万灵大会背后藏着谁？", "reason": "留钩子"},
                {"style": "系列型", "title": "《燕然》第二集｜仙侠电影", "reason": "系列感"},
                {"style": "搜索型", "title": "燕然 第二集 完整版", "reason": "好搜索"},
                {"style": "重复", "title": "《燕然》第二集｜仙侠电影", "reason": "重复项"},
                {"style": "超长", "title": "长" * 140, "reason": "截断"},
            ]
        }
        return json.dumps(payload, ensure_ascii=False)

    monkeypatch.setattr(title_rewrite.model_settings, "chat", fake_chat)

    result = await title_rewrite.suggest_titles("原标题", "描述", "youtube")

    assert result["used_ai"] is True
    assert len(result["items"]) == 4
    assert result["items"][1]["title"] == "《燕然》第二集｜仙侠电影"
    assert all(len(item["title"]) <= 100 for item in result["items"])
    assert all(item["title"] != "原标题" for item in result["items"])


@pytest.mark.asyncio
async def test_model_failure_falls_back_to_local_templates(monkeypatch):
    monkeypatch.setattr(title_rewrite.model_settings, "resolve_settings", lambda: {})

    async def broken_chat(config, messages, **kwargs):  # noqa: ARG001
        raise RuntimeError("model down")

    monkeypatch.setattr(title_rewrite.model_settings, "chat", broken_chat)

    result = await title_rewrite.suggest_titles(
        "大型传统仙侠电影《燕然》第二集 大唐安西元年，西域燕然城召开万灵大会。片尾依旧有彩蛋！"
    )

    assert result["used_ai"] is False
    assert result["items"]
    assert any(item["style"] == "系列型" for item in result["items"])
    assert "本地模板" in result["note"]
    assert all(len(item["title"]) <= 100 for item in result["items"])


@pytest.mark.asyncio
async def test_local_templates_recognize_numeric_episode_without_di(monkeypatch):
    monkeypatch.setattr(title_rewrite.model_settings, "resolve_settings", lambda: {})

    async def broken_chat(config, messages, **kwargs):  # noqa: ARG001
        raise RuntimeError("model down")

    monkeypatch.setattr(title_rewrite.model_settings, "chat", broken_chat)

    result = await title_rewrite.suggest_titles(
        "原创末日题材故事《困兽之战》01集 这是一场横跨亿万年的遴选。"
    )

    assert result["used_ai"] is False
    assert result["items"]
    series = next(item for item in result["items"] if item["style"] == "系列型")
    assert "困兽之战" in series["title"]
    assert "01集" in series["title"]
    assert all(len(item["title"]) <= 100 for item in result["items"])


@pytest.mark.asyncio
async def test_empty_title_returns_empty_without_calling_model(monkeypatch):
    called = {"chat": False}

    async def fake_chat(config, messages, **kwargs):  # noqa: ARG001
        called["chat"] = True
        return "{}"

    monkeypatch.setattr(title_rewrite.model_settings, "chat", fake_chat)

    result = await title_rewrite.suggest_titles("   ")

    assert result["items"] == []
    assert called["chat"] is False


def test_request_accepts_long_source_title_but_rejects_over_limit():
    # 采集来的原始标题常带话题标签、超过旧的 100 字上限；美化输入应放行，候选输出仍由 service 截断
    long_title = "《困兽之战》01集 " + "话题标签 " * 30
    req = PublishTitleSuggestRequest(title=long_title)
    assert len(req.title) > 100

    with pytest.raises(ValidationError):
        PublishTitleSuggestRequest(title="超" * 301)
