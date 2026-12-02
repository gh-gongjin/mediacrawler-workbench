# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布平台与通道的规格。

平台是第一维度：一个平台定义「发到哪、支持哪些可见性、有哪些专属字段」；
通道是第二维度：一个平台下具体怎么发（官方 API / 创作中心）。两层清单都
由后端下发，前端不写死平台，新增平台或通道只改注册表。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple


class PublishError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class Visibility:
    code: str
    label: str
    hint: str = ""

    def as_dict(self) -> Dict[str, str]:
        return {"code": self.code, "label": self.label, "hint": self.hint}


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    kind: str = "text"
    required: bool = False
    options: Tuple[Tuple[str, str], ...] = ()
    hint: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "required": self.required,
            "options": [{"value": value, "label": label} for value, label in self.options],
            "hint": self.hint,
        }


@dataclass(frozen=True)
class ChannelCapabilities:
    scheduled: bool = False
    cover: bool = False
    playlist: bool = False
    subtitles: bool = False
    resumable: bool = False
    progress: bool = False
    # Studio 通道的「零配置」：登录态直接复用采集 Cookie，不需要用户建 Cloud 项目
    zero_config: bool = False

    def as_dict(self) -> Dict[str, bool]:
        return asdict(self)


@dataclass(frozen=True)
class ChannelSpec:
    code: str
    name: str
    # 复用哪个平台的采集登录凭证（platform_auth 的平台码），只用于「去平台配置」落点
    auth_platform: str
    implemented: bool = False
    unavailable_reason: str = ""
    label: str = ""
    # 该通道真正取哪份凭据：platform_auth:yt / publish_credentials:youtube /
    # publish_credentials:bilibili。就绪判定按这个来源分发，不再一律读采集 Cookie。
    credential_source: str = ""
    # 该通道真正支持的可见性码；空元组 = 平台支持的全都支持。
    # Studio 只能靠点选单选框，公开要人工到平台操作，所以必须比平台级少一档。
    visibilities: Tuple[str, ...] = ()
    capabilities: ChannelCapabilities = field(default_factory=ChannelCapabilities)


@dataclass(frozen=True)
class PlatformSpec:
    code: str
    name: str
    group: str
    default_visibility: str
    visibilities: Tuple[Visibility, ...] = ()
    fields: Tuple[FieldSpec, ...] = ()
    channels: Tuple[ChannelSpec, ...] = ()
    planned: bool = False
    plan_note: str = ""


def auth_label(state: str) -> str:
    return {
        "saved": "已登录",
        "expired": "登录已失效",
        "incomplete": "凭证不完整",
    }.get(state, "未登录")


def auth_note(state: str, checked_at: str = "") -> str:
    if state == "saved":
        return f"登录凭证有效 · 校验于 {checked_at}" if checked_at else "登录凭证有效"
    if state == "expired":
        return "登录凭证已失效，请重新扫码或粘贴 Cookie"
    if state == "incomplete":
        return "登录凭证不完整，缺少关键 Cookie"
    return "尚未配置登录凭证"


def authorization_reason(source: str, state: str) -> str:
    """按凭据来源给授权引导；避免把 OAuth / bili_jct 的问题说成「重新扫码 Cookie」。"""
    if source == "platform_auth:yt":
        return "请到平台配置重新登录 YouTube 账号"
    if source == "platform_auth:dy":
        return "请到平台配置扫码登录抖音账号"
    if source == "publish_credentials:youtube":
        if state == "expired":
            return "refresh_token 已失效，请到发布设置重新授权"
        return "尚未完成 OAuth 授权，去发布设置重新授权"
    if source == "publish_credentials:bilibili":
        if state == "incomplete":
            return "投稿凭证不完整：缺少 bili_jct，请重新扫码"
        return "尚未配置投稿凭据，去发布设置扫码或粘贴 Cookie"
    return "尚未授权，去发布设置授权"


def channel_readiness(
    spec: ChannelSpec,
    auth_state: str,
    configured: bool,
    checked_at: str = "",
    authorization: Optional[dict] = None,
    blocked_reason: str = "",
) -> Tuple[bool, str]:
    """通道是否可用：实现 → 授权 → 阻断错误，三层依次判定（docs/14 §3.2）。

    ``authorization`` 由 registry 按 ``credential_source`` 取好传进来；不传时
    回落到旧的采集登录快照，保证单测与旧调用方仍可用。``implemented`` 只表
    「上传代码已落地」，M1 期间三条通道都还是 False，所以授权齐全也不会
    ready —— 不让发布按钮在上传实现存在之前假装可用。
    """
    if not spec.implemented:
        return False, spec.unavailable_reason or "发布通道尚未接入"
    if authorization is None:
        authorized = configured and auth_state == "saved"
        reason = auth_note(auth_state, checked_at)
    else:
        authorized = bool(authorization.get("authorized"))
        reason = str(authorization.get("note") or "")
    if not authorized:
        return False, reason or authorization_reason(spec.credential_source, auth_state)
    if blocked_reason:
        return False, blocked_reason
    return True, ""


def auth_snapshot(entry: Optional[dict]) -> Dict[str, Any]:
    entry = entry or {}
    state = str(entry.get("state") or "missing")
    checked_at = str(entry.get("checked_at") or "")
    return {
        "platform": str(entry.get("platform") or ""),
        "configured": bool(entry.get("configured")),
        "state": state,
        "label": auth_label(state),
        "account_name": str(entry.get("name") or ""),
        "checked_at": checked_at,
        "note": auth_note(state, checked_at),
    }
