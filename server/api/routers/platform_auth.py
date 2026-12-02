# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Platform login state endpoints.

One place to keep each platform's login state; crawls fall back to it when
the crawl page has no cookie of its own.
"""

from fastapi import APIRouter, HTTPException

from ..schemas.platform_auth import (
    PlatformAuthAccountCreate,
    PlatformAuthAccountUpdate,
    PlatformAuthCookieSave,
    PlatformAuthDeleteResponse,
    PlatformAuthEntry,
    PlatformAuthListResponse,
    ScanLoginSession,
)
from ..services import platform_auth, scan_login
from ..services.cdp_browser_detector import check_chrome_available_for_platform

router = APIRouter(prefix="/platform-auth", tags=["platform-auth"])


@router.post("/{platform}/scan-login", response_model=ScanLoginSession)
async def start_scan_login(platform: str, account_id: str = ""):
    """Open the platform's login page and wait for the user to scan the code."""
    browser_check = check_chrome_available_for_platform(platform)
    if not browser_check["ok"]:
        raise HTTPException(status_code=428, detail=browser_check)
    try:
        session = scan_login.start(platform, account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return session.public()


@router.get("/scan-login/{session_id}", response_model=ScanLoginSession)
async def scan_login_status(session_id: str):
    """Current state of a scan-login attempt, including the code to show."""
    session = scan_login.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="扫码登录会话不存在或已过期")
    return session.public()


@router.post("/scan-login/{session_id}/confirm", response_model=ScanLoginSession)
async def confirm_scan_login(session_id: str):
    """The user says the code was scanned: check the login state right away."""
    session = await scan_login.confirm(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="扫码登录会话不存在或已过期")
    return session.public()


@router.delete("/scan-login/{session_id}", response_model=ScanLoginSession)
async def cancel_scan_login(session_id: str):
    """Cancel a scan-login attempt and close its browser window."""
    session = await scan_login.cancel(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="扫码登录会话不存在或已过期")
    return session.public()


@router.get("", response_model=PlatformAuthListResponse)
async def list_platform_auth():
    """Login state of every platform plus what each one supports."""
    return {"platforms": platform_auth.list_platforms()}


@router.post("/{platform}/cookies", response_model=PlatformAuthEntry)
async def save_platform_cookies(platform: str, payload: PlatformAuthCookieSave):
    """Save one platform's cookie string; overwriting keeps the account note."""
    try:
        return platform_auth.save_cookies(
            platform,
            payload.cookies,
            payload.account,
            account_id=payload.account_id,
            name=payload.name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{platform}/accounts", response_model=PlatformAuthEntry)
async def create_platform_account(platform: str, payload: PlatformAuthAccountCreate):
    """Add one credential slot to a platform (cookie optional)."""
    try:
        return platform_auth.create_account(
            platform,
            name=payload.name,
            account=payload.account,
            cookies=payload.cookies,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/{platform}/accounts/{account_id}", response_model=PlatformAuthEntry)
async def update_platform_account(
    platform: str, account_id: str, payload: PlatformAuthAccountUpdate
):
    """Rename an account or replace its cookie."""
    try:
        return platform_auth.update_account(
            platform,
            account_id,
            name=payload.name,
            account=payload.account,
            cookies=payload.cookies,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{platform}/accounts/{account_id}", response_model=PlatformAuthDeleteResponse)
async def delete_platform_account(platform: str, account_id: str):
    """Remove one credential slot, leaving the platform's other accounts alone."""
    removed = platform_auth.delete_account(platform, account_id)
    return {"status": "ok", "platform": platform, "removed": removed}


@router.post("/{platform}/accounts/{account_id}/default", response_model=PlatformAuthEntry)
async def set_default_platform_account(platform: str, account_id: str):
    """Mark one account as the platform default for crawls without a choice."""
    try:
        return platform_auth.set_default_account(platform, account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{platform}/accounts/{account_id}/check", response_model=PlatformAuthEntry)
async def check_platform_account(platform: str, account_id: str):
    """Check one account's login state."""
    try:
        return await platform_auth.check_platform(platform, account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{platform}", response_model=PlatformAuthDeleteResponse)
async def delete_platform_auth(platform: str):
    """Forget one platform's saved login state."""
    removed = platform_auth.delete(platform)
    return {"status": "ok", "platform": platform, "removed": removed}


@router.post("/{platform}/check", response_model=PlatformAuthEntry)
async def check_platform_auth(platform: str):
    """Check one platform: cookie contents and the browser profile's login state."""
    try:
        return await platform_auth.check_platform(platform)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/check-all", response_model=PlatformAuthListResponse)
async def check_all_platform_auth():
    """Check every platform, one after another."""
    return {"platforms": await platform_auth.check_all()}


@router.post("/sniff", response_model=PlatformAuthListResponse)
async def sniff_platform_auth():
    """Lightweight startup / periodic sniff of configured platform credentials without launching a browser."""
    return {"platforms": await platform_auth.sniff_platforms()}
