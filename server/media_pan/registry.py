# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘适配器注册表：认链接、取适配器、下载前重新签发直链。"""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from .base import PanError, PanLink, PanShare
from .providers.alipan import AlipanProvider
from .providers.baidu import BaiduPanProvider
from .providers.clouddrive import CloudDriveProvider, throttled_sign
from .providers.pan123 import Pan123Provider
from .providers.quark import QuarkProvider
from .providers.uc import UcProvider

PROVIDERS: Dict[str, object] = {
    item.key: item
    for item in (
        QuarkProvider(),
        UcProvider(),
        Pan123Provider(),
        AlipanProvider(),
        BaiduPanProvider(),
    )
}
PROVIDER_LIST: List[object] = list(PROVIDERS.values())

_CODE_PATTERNS = (
    re.compile(r"提\s*取\s*码\s*[:：]?\s*([0-9A-Za-z]{4,8})"),
    re.compile(r"密\s*码\s*[:：]?\s*([0-9A-Za-z]{4,8})"),
    re.compile(r"[?&](?:pwd|password|passcode)=([0-9A-Za-z]{4,8})", re.IGNORECASE),
)


def get_provider(key: str) -> CloudDriveProvider:
    provider = PROVIDERS.get(str(key or ""))
    if provider is None:
        raise PanError("不支持的网盘类型", "unsupported")
    return provider


def extract_passcode(text: str) -> str:
    """从分享文案/链接里抠提取码（``提取码: ab12``、``?pwd=ab12`` 等）。"""
    raw = str(text or "")
    for pattern in _CODE_PATTERNS:
        found = pattern.search(raw)
        if found:
            return found.group(1)
    return ""


def detect(text: str, passcode: str = "") -> PanLink:
    """认出分享链接；认不出来直接报错，不往下猜。"""
    raw = str(text or "").strip()
    for provider in PROVIDER_LIST:
        pwd_id = provider.match(raw)
        if not pwd_id:
            continue
        code = str(passcode or "").strip() or extract_passcode(raw)
        return PanLink(
            provider=provider.key,
            pwd_id=pwd_id,
            passcode=code,
            page_url=provider.page_url(pwd_id),
        )
    raise PanError(
        "未识别为受支持的网盘分享链接（支持夸克、UC、123、阿里云盘、百度网盘）", "unsupported"
    )


async def parse_share(
    text: str, passcode: str, cookies: str, *, lazy: bool = False
) -> PanShare:
    link = detect(text, passcode)
    provider = get_provider(link.provider)
    try:
        share = await provider.resolve(link.pwd_id, link.passcode, cookies, lazy=lazy)
    except TypeError:
        share = await provider.resolve(link.pwd_id, link.passcode, cookies)
    return share


async def sign_file(
    provider_key: str,
    *,
    pwd_id: str,
    stoken: str,
    fid: str,
    share_token: str,
    passcode: str,
    cookies: str,
) -> Tuple[str, str]:
    """签发一个文件的直链，返回 (直链, 实际使用的 stoken)。

    分享凭证会过期：签发失败时重新换一次 stoken 再签，仍失败才把错误抛给上层。
    """
    provider = get_provider(provider_key)
    try:
        url = await throttled_sign(
            provider,
            pwd_id=pwd_id,
            stoken=stoken,
            fid=fid,
            share_token=share_token,
            cookies=cookies,
        )
        return url, stoken
    except PanError as exc:
        if exc.code not in ("pan_error", "share_invalid", "need_code"):
            raise
        fresh = await provider.token(pwd_id, passcode or "", cookies)
        url = await throttled_sign(
            provider,
            pwd_id=pwd_id,
            stoken=fresh,
            fid=fid,
            share_token=share_token,
            cookies=cookies,
        )
        return url, fresh


def provider_public_list() -> List[dict]:
    return [{"key": item.key, "name": item.name, "platform": item.auth_platform} for item in PROVIDER_LIST]
