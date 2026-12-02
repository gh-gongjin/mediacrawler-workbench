# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布平台注册表（docs/14 v2：YouTube 双通道 + B站 / 抖音 单通道）。

平台/通道两层清单仍全部由后端下发，前端不写死平台码与通道码。每条通道
的就绪状态按 ``credential_source`` 分发到不同凭据来源：

* ``studio``：只读 ``platform_auth`` 的 yt 登录 Cookie（零配置）；
* ``douyin_creator``：只读 ``platform_auth`` 的 dy 扫码登录（零配置）；
* ``api_v3``：读独立的 ``publish_credentials.json`` OAuth 凭据；
* ``bili_studio``：读同一份独立 store 里的 SESSDATA + bili_jct。

``implemented`` 由 ``channels.is_implemented()`` 动态求值，同时取决于
「三条上传实现代码是否存在」与「真实环境端到端验收是否通过」两件事；
规格里不再各写一份 True/False 字面量。M2 代码落地但验收未做时总闸关闭，
``implemented_channels`` 仍是 0，运行页面的按钮状态不会提前变化。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, Optional

from .. import platform_auth
from . import channels, credentials
from .base import (
    ChannelCapabilities,
    ChannelSpec,
    FieldSpec,
    PlatformSpec,
    Visibility,
    auth_snapshot,
    channel_readiness,
)

YOUTUBE = PlatformSpec(
    code="youtube",
    name="YouTube",
    group="foreign",
    default_visibility="private",
    visibilities=(
        Visibility("private", "私密", "仅自己可见"),
        Visibility("unlisted", "不公开", "有链接的人可看"),
        Visibility("public", "公开", "所有人可见"),
    ),
    fields=(
        FieldSpec(
            "category_id",
            "分类",
            kind="select",
            options=(("22", "知识"), ("27", "教育"), ("28", "科技"), ("19", "旅行"), ("24", "娱乐")),
        ),
        FieldSpec("playlist_id", "播放列表", hint="留空表示不加入播放列表"),
        FieldSpec("made_for_kids", "面向儿童", kind="switch"),
    ),
    channels=(
        # 顺序即默认优先级：官方 API 在前（能结构化读回 videoId、可断点续传、
        # 能先私密落地再校验审核结果），Studio 浏览器自动化排后，只作没配 OAuth
        # 时的兜底。一次发布同一平台只走一条通道，禁止自动 failover（docs/14 §12）。
        ChannelSpec(
            code="api_v3",
            name="Data API v3",
            label="官方 API",
            auth_platform="yt",
            implemented=False,
            unavailable_reason="发布功能本次已关闭（MW_PUBLISH_ENABLED=0 / --no-publish）",
            credential_source=credentials.SOURCE_YOUTUBE,
            visibilities=("private", "unlisted", "public"),
            capabilities=ChannelCapabilities(
                cover=True, playlist=True, subtitles=True, resumable=True, progress=True
            ),
        ),
        ChannelSpec(
            code="studio",
            name="Studio 浏览器自动化",
            label="Studio",
            auth_platform="yt",
            implemented=False,
            unavailable_reason="发布功能本次已关闭（MW_PUBLISH_ENABLED=0 / --no-publish）",
            credential_source=credentials.SOURCE_STUDIO,
            # Studio 只有私密/不公开两个单选框；公开必须人工到平台点，所以不下发
            visibilities=("private", "unlisted"),
            capabilities=ChannelCapabilities(progress=True, zero_config=True),
        ),
    ),
)

BILIBILI = PlatformSpec(
    code="bilibili",
    name="哔哩哔哩",
    group="domestic",
    default_visibility="draft",
    visibilities=(
        Visibility("draft", "草稿", "先存草稿，确认后再公开"),
        Visibility("public", "公开", "过审后公开可见"),
    ),
    fields=(
        FieldSpec(
            "tid",
            "分区",
            kind="select",
            required=True,
            options=(("21", "生活·日常"), ("138", "搞笑"), ("122", "野生技术协会"), ("188", "数码")),
        ),
        FieldSpec("copyright", "类型", kind="select", options=(("1", "自制"), ("2", "转载"))),
        FieldSpec("tags", "标签", hint="逗号分隔，最多 10 个"),
    ),
    channels=(
        ChannelSpec(
            code="bili_studio",
            name="创作中心",
            label="创作中心",
            auth_platform="bili",
            implemented=False,
            unavailable_reason="发布功能本次已关闭（MW_PUBLISH_ENABLED=0 / --no-publish）",
            credential_source=credentials.SOURCE_BILIBILI,
            # 两条路：草稿走 /x/vupre/web/draft/add；公开走正式投稿
            # /x/vu/web/add/v3（提交后进审核，不保证立刻可见）。
            visibilities=("draft", "public"),
            capabilities=ChannelCapabilities(cover=True, progress=True),
        ),
    ),
)

DOUYIN = PlatformSpec(
    code="douyin",
    name="抖音",
    group="domestic",
    # 默认「仅自己可见」：抖音没有草稿箱式的保存入口（存草稿仍在平台上占一条
    # 作品），首次接入先落最保守的可见性，要公开由用户显式勾选。
    default_visibility="private",
    visibilities=(
        Visibility("private", "仅自己可见", "发布后只有自己能看到"),
        Visibility("public", "公开", "发布后所有人可见"),
    ),
    channels=(
        ChannelSpec(
            code="douyin_creator",
            name="创作中心网页上传",
            label="创作中心",
            auth_platform="dy",
            unavailable_reason="发布功能本次已关闭（MW_PUBLISH_ENABLED=0 / --no-publish）",
            # 复用平台配置的扫码登录，登录态只读不写回
            credential_source=credentials.SOURCE_DOUYIN,
            visibilities=("private", "public"),
            capabilities=ChannelCapabilities(progress=True, zero_config=True),
        ),
    ),
)

XIAOHONGSHU = PlatformSpec(
    code="xiaohongshu",
    name="小红书",
    group="domestic",
    default_visibility="",
    planned=True,
    plan_note="发布通道规划中",
)

PLATFORM_SPECS: tuple[PlatformSpec, ...] = (YOUTUBE, BILIBILI, DOUYIN, XIAOHONGSHU)

NOTES = (
    "微信视频号没有 Web 发布入口，不在本期计划内。",
    "YouTube 有 Studio 与 Data API v3 两条通道，一次发布只选一条；Studio 复用采集登录态，API 通道需要自建 Cloud 项目 OAuth。",
    "B站采集只校验 SESSDATA，但投稿接口提交时必须带 bili_jct；发布设置与「平台配置」分开管理。",
    "抖音发布复用「平台配置」的扫码登录，走创作中心网页上传；支持公开与仅自己可见，草稿请到创作中心手动保存。",
    "各平台按自身规则落私密 / 草稿；请求成功不等于发布成功，回执以平台读回的状态为准。",
)


def _auth_index() -> Dict[str, dict]:
    return {
        str(item.get("platform") or ""): item
        for item in platform_auth.list_platforms()
    }


def _authorization_for(spec: ChannelSpec, auth_by_platform: Dict[str, dict]) -> Dict[str, Any]:
    """按凭据来源取授权状态；Studio 直接复用本次已读到的采集登录快照（不重复读盘）。"""
    source = spec.credential_source or f"platform_auth:{spec.auth_platform}"
    entry: Optional[dict] = None
    if source.startswith("platform_auth:"):
        entry = auth_by_platform.get(spec.auth_platform)
    return credentials.authorization_for(source, entry)


def _channel_public(
    spec: ChannelSpec,
    auth: dict,
    authorization: Dict[str, Any],
    platform_visibilities: tuple = (),
) -> Dict[str, Any]:
    # implemented 是动态的：代码注册了 + 真实 E2E 验收过了才算落地。
    # 验收通过后还有 M3 任务接口闸门，避免前端出现「按钮可点却没反应」。
    implemented = channels.is_implemented(spec.code)
    effective = replace(
        spec,
        implemented=implemented,
        unavailable_reason="" if implemented else spec.unavailable_reason,
    )
    ready, reason = channel_readiness(
        effective,
        str(auth.get("state") or "missing"),
        bool(auth.get("configured")),
        str(auth.get("checked_at") or ""),
        authorization=authorization,
        blocked_reason=channels.M3_GATE_REASON if implemented else "",
    )
    # 通道级可见性：空元组表示与平台同级；否则只下发这一份，前端据此禁用按钮。
    supported = list(spec.visibilities) or [
        str(item.code) for item in platform_visibilities
    ]
    return {
        "code": spec.code,
        "name": spec.name,
        "label": spec.label,
        "implemented": implemented,
        "ready": ready,
        "reason": reason,
        # 兼容字段：平台级「去平台配置」的落点仍是采集登录快照，语义不变。
        "auth": auth,
        "capabilities": spec.capabilities.as_dict(),
        "visibilities": supported,
        "credential_source": spec.credential_source,
        "authorized": bool(authorization.get("authorized")),
        "authorization": authorization,
        "quota": authorization.get("quota") or {"used": 0, "limit": 0, "reset_at": ""},
        "default": False,
    }


def _platform_public(spec: PlatformSpec, auth_by_platform: Dict[str, dict]) -> Dict[str, Any]:
    if spec.planned:
        return {
            "code": spec.code,
            "name": spec.name,
            "group": spec.group,
            "planned": True,
            "available": False,
            "default_visibility": spec.default_visibility,
            "visibilities": [],
            "fields": [],
            "channels": [],
            "auth": None,
            "publish_ready": False,
            "unavailable_reason": spec.plan_note or "发布通道规划中",
        }

    channel_items: List[Dict[str, Any]] = []
    for channel in spec.channels:
        # 没有登录记录时也带上平台代码，页面「去平台配置」才有落点
        entry = {"platform": channel.auth_platform, **auth_by_platform.get(channel.auth_platform, {})}
        channel_items.append(
            _channel_public(
                channel,
                auth_snapshot(entry),
                _authorization_for(channel, auth_by_platform),
                spec.visibilities,
            )
        )

    ready_channel = next((item for item in channel_items if item["ready"]), None)
    first = channel_items[0] if channel_items else None
    # 默认选第一条 ready；都未就绪时仍高亮第一条（官方 API 优先），前端不会允许提交。
    default_channel = ready_channel or first
    for item in channel_items:
        item["default"] = bool(default_channel and item["code"] == default_channel["code"])

    if ready_channel:
        reason = ""
    else:
        # 已落地但未授权的通道，其引导比「尚未接入」更有用，优先回给用户
        actionable = next(
            (item for item in channel_items if item["implemented"] and not item["authorized"]),
            None,
        )
        reason = (actionable or first)["reason"] if (actionable or first) else "发布通道尚未接入"
    return {
        "code": spec.code,
        "name": spec.name,
        "group": spec.group,
        "planned": False,
        "available": bool(channel_items),
        "default_visibility": spec.default_visibility,
        "visibilities": [item.as_dict() for item in spec.visibilities],
        "fields": [item.as_dict() for item in spec.fields],
        "channels": channel_items,
        "auth": first["auth"] if first else None,
        "publish_ready": bool(ready_channel),
        "unavailable_reason": reason,
    }


def list_platforms() -> Dict[str, Any]:
    """平台清单与逐通道就绪状态，页面不用逐个查登录态。"""
    auth_by_platform = _auth_index()
    platforms = [_platform_public(spec, auth_by_platform) for spec in PLATFORM_SPECS]
    implemented = sum(
        1
        for platform in platforms
        for channel in platform["channels"]
        if channel["implemented"]
    )
    ready_count = sum(
        1
        for platform in platforms
        for channel in platform["channels"]
        if channel["ready"]
    )
    if not implemented:
        notice = "发布功能已被关闭（本次启动带了 MW_PUBLISH_ENABLED=0 / --no-publish），去掉该设置重启即可恢复。"
    elif ready_count:
        notice = ""
    else:
        any_authorized = any(
            channel["authorized"]
            for platform in platforms
            for channel in platform["channels"]
        )
        notice = (
            channels.M3_GATE_REASON
            if any_authorized
            else "发布通道尚未完成授权，请先到「发布设置」配置凭据。"
        )
    return {
        "platforms": platforms,
        "notes": list(NOTES),
        "implemented_channels": implemented,
        "notice": notice,
    }
