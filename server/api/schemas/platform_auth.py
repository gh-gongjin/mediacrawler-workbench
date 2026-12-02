# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from typing import Literal, Optional

from pydantic import BaseModel, Field


class PlatformAuthCookieSave(BaseModel):
    """Save one platform's cookie string"""
    cookies: str = Field(min_length=1)
    account: str = ""
    account_id: str = ""
    name: str = ""


class PlatformAuthAccountCreate(BaseModel):
    """Create a credential slot, optionally with its cookie already filled in"""
    name: str = ""
    account: str = ""
    cookies: str = ""


class PlatformAuthAccountUpdate(BaseModel):
    """Patch one credential slot; missing fields stay untouched"""
    name: Optional[str] = None
    account: Optional[str] = None
    cookies: Optional[str] = None


class PlatformAuthEntry(BaseModel):
    """Login state of one platform (its default account) or one account"""
    platform: str
    group: Literal["domestic", "foreign", "video_site", "pan"]
    domain: str = ""
    supports_cookie: bool = False
    supports_scan: bool = False
    # 扫码方式：qrcode 出二维码让用户扫；browser 由用户在窗口里手动登录（YouTube / X 等）
    scan_mode: Literal["qrcode", "browser"] = "qrcode"
    # 视频站：登录在浏览器里完成，不按账号存 Cookie
    login_method: Literal["cookie", "browser", "none"] = "cookie"
    supports_browser_login: bool = False
    login_url: str = ""
    configured: bool = False
    state: Literal["missing", "saved", "incomplete", "expired", "not_required"] = "missing"
    source: str = ""
    account_id: str = ""
    name: str = ""
    is_default: bool = False
    account: str = ""
    updated_at: str = ""
    checked_at: str = ""
    cookie_check: Literal["", "ok", "incomplete", "missing", "unknown", "expired"] = ""
    profile_logged_in: Optional[bool] = None
    # 读接口的真实可用性：cookie 有效也可能被平台静默拒绝（抖音 200 + 空 body）
    api_check: Literal["", "ok", "blocked", "unknown"] = ""
    api_checked_at: str = ""
    api_reason: str = ""
    expired_reason: str = ""
    cookie_names: list[str] = Field(default_factory=list)
    cookie_length: int = 0
    cookie_preview: str = ""
    # 平台级字段：默认账号与账号清单
    default_account_id: str = ""
    account_count: int = 0
    accounts: list["PlatformAuthEntry"] = Field(default_factory=list)


class PlatformAuthListResponse(BaseModel):
    """Login state of every platform"""
    platforms: list[PlatformAuthEntry] = Field(default_factory=list)


class PlatformAuthDeleteResponse(BaseModel):
    status: str
    platform: str
    removed: bool


class ScanLoginSession(BaseModel):
    """One scan-login attempt and its current state"""
    session_id: str
    platform: str
    account_id: str = ""
    status: Literal["starting", "waiting", "saved", "failed", "cancelled"] = "starting"
    qr_image: str = ""
    message: str = ""
    created_at: str = ""
