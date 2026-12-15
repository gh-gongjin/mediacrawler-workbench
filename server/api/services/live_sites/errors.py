# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""适配器错误分类（docs/10 §16.4）。

**按异常类型分派，不看消息文本**：文案会被平台改版改掉，类型不会。
``detail`` 只在服务端日志里，``public_payload`` 不含它，避免凭证/签名外泄。
"""

from __future__ import annotations

from typing import Any, Dict


class SiteError(Exception):
    code = "unknown"
    export_code = "E_UNKNOWN"
    transient = False
    next_action = "等下一次证据，不编造「未开播」"

    def __init__(
        self,
        message: str = "",
        *,
        detail: str = "",
        cookie_suspect: bool = False,
        retry_after: float | None = None,
        export_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message or self.code
        self.detail = detail
        self.cookie_suspect = cookie_suspect
        self.retry_after = retry_after
        if export_code:
            self.export_code = export_code

    def public_payload(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "export_code": self.export_code,
            "next_action": self.next_action,
        }
        if self.retry_after is not None:
            payload["retry_after"] = self.retry_after
        return payload


class NeedsLogin(SiteError):
    code = "needs_login"
    export_code = "E_NEEDS_LOGIN"
    next_action = "先扫码登录该平台，再重试"


class RateLimited(SiteError):
    code = "rate_limited"
    export_code = "E_RATE_LIMITED"
    transient = True
    next_action = "按平台给的时间退避，不立即重试"


class RiskControl(SiteError):
    code = "risk_control"
    export_code = "E_RISK_CONTROL"
    next_action = "发重登事件，不改存储凭据；仅公开可播房间可临时匿名回退"


class RegionBlocked(SiteError):
    code = "region_blocked"
    export_code = "E_REGION_BLOCKED"
    next_action = "当前地区不可用，不重试"


class StreamUnavailable(SiteError):
    code = "stream_unavailable"
    export_code = "E_STREAM_UNAVAILABLE"
    next_action = "记录原因，等下一次廉价刷新"


class UnsupportedLink(SiteError):
    code = "unsupported_link"
    export_code = "E_UNSUPPORTED_LINK"
    next_action = "提示支持的链接形态，不启动会话"


class ApiChanged(SiteError):
    code = "api_changed"
    export_code = "E_API_CHANGED"
    next_action = "标记该平台接口改版，等适配器修复"


class NetworkFailure(SiteError):
    code = "network_failure"
    export_code = "E_NETWORK_FAILURE"
    transient = True
    next_action = "5xx / 网络才重连；4xx 走租约刷新，不重连"


class UnknownStatus(SiteError):
    code = "unknown"
    export_code = "E_UNKNOWN"
    next_action = "无证据：等下一次证据，不编造「未开播」"


ERROR_TYPES: tuple[type[SiteError], ...] = (
    NeedsLogin,
    RateLimited,
    RiskControl,
    RegionBlocked,
    StreamUnavailable,
    UnsupportedLink,
    ApiChanged,
    NetworkFailure,
    UnknownStatus,
)


def is_transient(error: BaseException) -> bool:
    """只有限流与网络中断算可重试；按类型，不按文本。"""
    return isinstance(error, (RateLimited, NetworkFailure))


def should_reconnect(error: BaseException) -> bool:
    """重连只给网络类；限流走退避、4xx 走 refresh_lease。"""
    return isinstance(error, NetworkFailure)


def public_payload(error: BaseException) -> Dict[str, Any]:
    if isinstance(error, SiteError):
        return error.public_payload()
    return UnknownStatus(str(error)).public_payload()
