# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布凭据：与采集登录物理分开的独立 store。

``.runtime/platform_auth.json`` 存的是**采集用** Cookie / 扫码 profile；
本模块管的是**发布用**凭据：

* ``youtube``：用户自建 Google Cloud 项目的 OAuth 客户端与令牌，只给
  ``api_v3`` 通道用；
* ``bilibili``：投稿所需的 SESSDATA + bili_jct，只给 B站投稿通道用。

YouTube ``studio`` 通道**不在这里存任何字段**：它只读 platform_auth 的
``yt`` 登录态（零配置的来源），由 ``studio_status()`` 以只读方式回显。
这条边界是 docs/14 §3.1 的硬约束 —— 不允许把 OAuth token 塞回
platform_auth.json 的 cookies 字段，也不允许 Studio 往这里写东西。

store 与同目录其它运行时状态一样是明文 JSON，不擅自引入新加密方案；
因此 ``client_secret`` / ``refresh_token`` / Cookie 值一律不进日志、不回显
到前端（对外只给掩码与状态）。跟随 ``paths.RUNTIME_DIR``，用户改数据目录时
凭据一起搬走；运行时取 ``paths.RUNTIME_DIR`` 而不是 import 时缓存。
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import httpx
import paths
from tools.proxy import resolve_proxy
from .. import platform_auth
from ..download_settings import download_settings
from .base import PublishError

STORE_FILENAME = "publish_credentials.json"
STORE_VERSION = 1

# 2026-06 起 videos.insert 属独立 Video Uploads 桶：100 次/天、1 unit/次，
# 与通用 10,000 units 配额池无关。M1 只维护计数容器，M2 上传成功后累加。
YOUTUBE_UPLOAD_QUOTA_LIMIT = 100
# 只读播放分析所需的最小权限；发布 token 重新授权时一起申请，避免两次同意屏。
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"

TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"

# 三种凭据来源，写进 ChannelSpec.credential_source，注册表据此分发。
SOURCE_STUDIO = "platform_auth:yt"
SOURCE_YOUTUBE = "publish_credentials:youtube"
SOURCE_BILIBILI = "publish_credentials:bilibili"
# 抖音发布同样只读采集登录（platform_auth 的 dy 扫码结果），不进本 store。
SOURCE_DOUYIN = "platform_auth:dy"

_LOCK = threading.RLock()

_BLANK_STORE: Dict[str, Any] = {
    "version": STORE_VERSION,
    "youtube": {
        "client_id": "",
        "client_secret": "",
        "refresh_token": "",
        "access_token": "",
        "expiry": "",
        "token_state": "",
        "scope": "",
        "account_name": "",
        "channel_id": "",
        "quota_used": 0,
        "quota_reset_at": "",
        "checked_at": "",
    },
    "bilibili": {
        "sessdata": "",
        "bili_jct": "",
        "dede_user_id": "",
        "checked_at": "",
    },
}


def store_path() -> Path:
    """运行时求值，跟随 set_data_home() 之后的新目录。"""
    return Path(paths.RUNTIME_DIR) / STORE_FILENAME


def _normalize(data: Any) -> Dict[str, Any]:
    """缺字段、老版本、脏类型都补成当前结构，读侧永远拿到完整 dict。"""
    store = {key: dict(value) for key, value in _BLANK_STORE.items() if isinstance(value, dict)}
    store["version"] = STORE_VERSION
    if not isinstance(data, dict):
        return store
    for section in ("youtube", "bilibili"):
        raw = data.get(section)
        if not isinstance(raw, dict):
            continue
        for key in store[section]:
            value = raw.get(key)
            default = _BLANK_STORE[section][key]
            if isinstance(default, int):
                try:
                    store[section][key] = int(value or 0)
                except (TypeError, ValueError):
                    store[section][key] = 0
            elif isinstance(default, str):
                store[section][key] = str(value or "")
    return store


def _read() -> Dict[str, Any]:
    with _LOCK:
        try:
            with open(store_path(), "r", encoding="utf-8") as handle:
                return _normalize(json.load(handle))
        except (OSError, json.JSONDecodeError, ValueError):
            return _normalize(None)


def _write(store: Dict[str, Any]) -> None:
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = _normalize(store)
    temp_path = path.with_name(path.name + ".tmp")
    with _LOCK:
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)


def mask_secret(value: str) -> str:
    """只用于对外展示；绝不返回原值。"""
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 8:
        return text[:2] + "***"
    return f"{text[:4]}***{text[-4:]}"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _quota(store: Dict[str, Any]) -> Dict[str, Any]:
    youtube = store["youtube"]
    return {
        "used": int(youtube.get("quota_used") or 0),
        "limit": YOUTUBE_UPLOAD_QUOTA_LIMIT,
        "reset_at": str(youtube.get("quota_reset_at") or ""),
    }


def _status(
    *,
    platform: str,
    source: str,
    configured: bool,
    state: str,
    label: str,
    note: str,
    authorized: bool,
    account_name: str = "",
    checked_at: str = "",
    masked_client_id: str = "",
    client_id: str = "",
    scope: str = "",
    token_state: str = "",
    quota: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """通道授权状态的统一形状，registry 与 /auth/status 共用同一份口径。

    ``client_id`` 不是秘密（它本身就写在 OAuth 授权链接里），回原值是为了让
    发布设置能回填输入框，用户不会再看到空框以为「上次保存的凭据丢了」。
    """
    return {
        "platform": platform,
        "source": source,
        "configured": configured,
        "state": state,
        "label": label,
        "note": note,
        "authorized": authorized,
        "account_name": account_name,
        "checked_at": checked_at,
        "masked_client_id": masked_client_id,
        "client_id": client_id,
        "scope": scope,
        "token_state": token_state,
        "quota": quota or {"used": 0, "limit": 0, "reset_at": ""},
    }


def youtube_status() -> Dict[str, Any]:
    """``api_v3`` 通道授权状态。只回掩码，不回 client_secret / token。"""
    store = _read()
    youtube = store["youtube"]
    client_id = str(youtube.get("client_id") or "")
    client_secret = str(youtube.get("client_secret") or "")
    refresh_token = str(youtube.get("refresh_token") or "")
    token_state = str(youtube.get("token_state") or "")
    checked_at = str(youtube.get("checked_at") or "")
    masked = mask_secret(client_id)

    if not client_id or not client_secret:
        state, label, note = (
            "missing",
            "未配置",
            "尚未配置 Cloud 项目凭据，去发布设置填写 Client ID 与 Client secret",
        )
    elif token_state == "expired":
        state, label, note = (
            "expired",
            "授权已失效",
            "refresh_token 已失效，请重新授权",
        )
    elif not refresh_token:
        state, label, note = (
            "incomplete",
            "待授权",
            "尚未完成 OAuth 授权，去发布设置点击「重新授权」",
        )
    else:
        state, label, note = (
            "saved",
            "已授权",
            f"OAuth 授权有效 · 校验于 {checked_at}" if checked_at else "OAuth 授权有效",
        )

    status = _status(
        platform="youtube",
        source=SOURCE_YOUTUBE,
        configured=bool(client_id and client_secret),
        state=state,
        label=label,
        note=note,
        authorized=state == "saved",
        account_name=str(youtube.get("account_name") or ""),
        checked_at=checked_at,
        masked_client_id=masked,
        client_id=client_id,
        scope=str(youtube.get("scope") or ""),
        token_state=token_state,
        quota=_quota(store),
    )
    status["analytics_ready"] = ANALYTICS_SCOPE in str(youtube.get("scope") or "").split()
    status["channel_id"] = str(youtube.get("channel_id") or "")
    return status


def youtube_access_token() -> str:
    """取可用的 access_token：过期或缺失时用 refresh_token 换一次。"""
    store = _read()
    youtube = store["youtube"]
    token = str(youtube.get("access_token") or "")
    expiry_text = str(youtube.get("expiry") or "")
    if token and expiry_text:
        try:
            expiry = datetime.fromisoformat(expiry_text)
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry > datetime.now(timezone.utc) + timedelta(seconds=60):
                return token
        except (TypeError, ValueError):
            pass
    if str(youtube.get("refresh_token") or "") and str(youtube.get("client_id") or ""):
        return refresh_access_token()
    raise PublishError(
        "YouTube 尚未完成 OAuth 授权",
        "请先在「发布设置」完成 Cloud 项目配置与授权。",
    )


def bilibili_status() -> Dict[str, Any]:
    """B站投稿凭据状态。SESSDATA 与 bili_jct 必须同时存在。

    优先用手动保存的那份；没有就复用平台配置的扫码登录态——扫码一次，发布
    页直接已就绪，不需要用户再从浏览器里复制 Cookie。
    """
    store = _read()
    bili = store["bilibili"]
    saved_sessdata = str(bili.get("sessdata") or "")
    saved_jct = str(bili.get("bili_jct") or "")
    checked_at = str(bili.get("checked_at") or "")
    from_platform = False
    sessdata, bili_jct, dede = saved_sessdata, saved_jct, str(bili.get("dede_user_id") or "")
    if not (saved_sessdata and saved_jct):
        platform_cookies = _platform_bilibili_cookies()
        if platform_cookies:
            sessdata = sessdata or platform_cookies.get("SESSDATA", "")
            bili_jct = bili_jct or platform_cookies.get("bili_jct", "")
            dede = dede or platform_cookies.get("DedeUserID", "")
            from_platform = True

    if not sessdata and not bili_jct:
        state, label, note = (
            "missing",
            "未配置",
            "去平台配置扫码登录 B站，扫码完成后这里会自动就绪，不用粘 Cookie",
        )
    elif not bili_jct:
        state, label, note = (
            "incomplete",
            "凭证不完整",
            "扫码登录没拿到 bili_jct：到平台配置重新扫码",
        )
    elif not sessdata:
        state, label, note = (
            "incomplete",
            "凭证不完整",
            "扫码登录没拿到 SESSDATA：到平台配置重新扫码",
        )
    else:
        state, label = "saved", "已配置"
        note = "已复用平台配置的 B站 登录" if from_platform else "投稿凭证有效"

    if from_platform and not checked_at:
        # 复用扫码登录态时，校验时间取平台配置那次校验的时间，别留一个空「—」
        try:
            entry = next(
                (item for item in platform_auth.list_platforms() if item.get("platform") == "bili"),
                {},
            )
            checked_at = str(entry.get("checked_at") or "")
        except Exception:
            checked_at = ""

    return _status(
        platform="bilibili",
        source=SOURCE_BILIBILI,
        configured=bool(sessdata or bili_jct),
        state=state,
        label=label,
        note=note,
        authorized=state == "saved",
        account_name=dede,
        checked_at=checked_at,
        masked_client_id=mask_secret(sessdata),
        token_state="",
    )


def studio_status(auth_entry: Optional[dict] = None) -> Dict[str, Any]:
    """``studio`` 通道登录态：只读采集登录，不新增也不写回任何凭据。

    判据不另写一份：直接复用 platform_auth 的 ``state``，它内部按
    ``login_probe.LOGIN_COOKIE_NAMES['yt']``（SAPISID / __Secure-3PAPISID /
    LOGIN_INFO）与扫码 profile 标记得出。只读 ``list_platforms()``，不调用
    会写账号轮换游标的 ``pick_account_for_run()``。
    """
    entry = auth_entry
    if entry is None:
        entry = next(
            (
                item
                for item in platform_auth.list_platforms()
                if str(item.get("platform")) == "yt"
            ),
            {},
        )
    entry = entry or {}
    state = str(entry.get("state") or "missing")
    configured = bool(entry.get("configured"))
    checked_at = str(entry.get("checked_at") or "")
    label_map = {
        "saved": "已登录",
        "expired": "登录已失效",
        "incomplete": "凭证不完整",
    }
    note_map = {
        "saved": "采集登录态有效，Studio 通道无需额外配置",
        "expired": "登录已失效，请到平台配置重新粘贴 Cookie",
        "incomplete": "登录凭证不完整，请到平台配置重新粘贴 Cookie",
        "missing": "请到平台配置重新登录 YouTube 账号",
    }
    return _status(
        platform="youtube",
        source=SOURCE_STUDIO,
        configured=configured,
        state=state,
        label=label_map.get(state, "未登录"),
        note=note_map.get(state, "请到平台配置重新登录 YouTube 账号"),
        authorized=configured and state == "saved",
        account_name=str(entry.get("name") or ""),
        checked_at=checked_at,
        token_state="",
    )


def douyin_status(auth_entry: Optional[dict] = None) -> Dict[str, Any]:
    """抖音发布通道登录态：与 Studio 同理，只读 platform_auth 的 dy 扫码结果。

    创作中心与主站同属 douyin.com，扫码登录拿到的 sessionid 等 Cookie 直接
    可用；这里不新增发布凭据 store，也不写回采集账号的轮换游标。
    """
    entry = auth_entry
    if entry is None:
        entry = next(
            (
                item
                for item in platform_auth.list_platforms()
                if str(item.get("platform")) == "dy"
            ),
            {},
        )
    entry = entry or {}
    state = str(entry.get("state") or "missing")
    configured = bool(entry.get("configured"))
    checked_at = str(entry.get("checked_at") or "")
    label_map = {
        "saved": "已登录",
        "expired": "登录已失效",
        "incomplete": "凭证不完整",
    }
    note_map = {
        "saved": "采集登录态有效，抖音发布无需额外配置",
        "expired": "登录已失效，请到平台配置重新扫码登录抖音",
        "incomplete": "登录凭证不完整，请到平台配置重新扫码登录抖音",
        "missing": "请到平台配置扫码登录抖音",
    }
    return _status(
        platform="douyin",
        source=SOURCE_DOUYIN,
        configured=configured,
        state=state,
        label=label_map.get(state, "未登录"),
        note=note_map.get(state, "请到平台配置扫码登录抖音"),
        authorized=configured and state == "saved",
        account_name=str(entry.get("name") or ""),
        checked_at=checked_at,
        token_state="",
    )


def authorization_for(source: str, auth_entry: Optional[dict] = None) -> Dict[str, Any]:
    """按 ChannelSpec.credential_source 分发。未知来源一律判未授权。"""
    if source == SOURCE_STUDIO:
        return studio_status(auth_entry)
    if source == SOURCE_YOUTUBE:
        return youtube_status()
    if source == SOURCE_BILIBILI:
        return bilibili_status()
    if source == SOURCE_DOUYIN:
        return douyin_status(auth_entry)
    return _status(
        platform="",
        source=source,
        configured=False,
        state="missing",
        label="未配置",
        note="未知的凭据来源，请检查发布注册表",
        authorized=False,
    )


def _looks_masked(value: str) -> bool:
    """输入框里回显的掩码/占位不是真凭据。

    页面把已保存的 secret 以圆点回显，用户直接点「保存」会把 ``••••••``
    当成新值写进 store；下一次换令牌就变成 invalid_client，还会连带清掉
    refresh_token。这类值一律按「未填写」处理，沿用已存值。
    """
    text = str(value or "").strip()
    if not text:
        return True
    if any(ch in text for ch in "•·*…"):
        return True
    return len(set(text)) == 1


def save_youtube_client(client_id: str, client_secret: str) -> Dict[str, Any]:
    """保存用户自建 Cloud 项目的 OAuth 客户端（桌面应用类型）。

    两条保护：留空/掩码回显不覆盖已存值；只有 Client ID 变了才算换项目，
    才需要备份并清掉旧 token。仅换 secret 不清 refresh_token——清掉就再也
    拿不回来，必须重新走一遍 Google 同意屏。
    """
    clean_id = str(client_id or "").strip()
    clean_secret = str(client_secret or "").strip()
    store = _read()
    saved_id = str(store["youtube"].get("client_id") or "")
    saved_secret = str(store["youtube"].get("client_secret") or "")
    if not clean_id:
        clean_id = saved_id
    if _looks_masked(clean_secret):
        clean_secret = saved_secret
    if not clean_id or not clean_secret:
        raise PublishError("Client ID 与 Client secret 不能为空", "请在发布设置里填完整。")
    if "@" in clean_id:
        raise PublishError(
            "Client ID 不是邮箱",
            "形如 123456789012-abc123.apps.googleusercontent.com，"
            "在 Cloud Console 的「凭据 → OAuth 2.0 客户端 ID（桌面应用）」里复制。",
        )
    changed_project = saved_id != clean_id
    if changed_project and str(store["youtube"].get("refresh_token") or ""):
        # 换项目确实会让旧 token 失效，但先把整份凭据留一份备份再清
        backup_path(store)
    store["youtube"]["client_id"] = clean_id
    store["youtube"]["client_secret"] = clean_secret
    # 换了 Cloud 项目，旧项目的 refresh_token 必然不可用，清掉避免误判为已授权
    if changed_project:
        for key in ("refresh_token", "access_token", "expiry", "token_state",
                    "scope", "account_name", "channel_id"):
            store["youtube"][key] = ""
    _write(store)
    return {"ok": True, "masked_client_id": mask_secret(clean_id)}


def backup_path(store: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    """在覆盖/清空凭据前把当前内容备份到 ``publish_credentials.bak.json``。"""
    try:
        payload = store if store is not None else _read()
        target = store_path().with_name(STORE_FILENAME.replace(".json", ".bak.json"))
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return target
    except Exception:
        return None


def youtube_client() -> Dict[str, str]:
    """读取已保存的 OAuth 客户端原值；供 oauth.py 与发布设置页「眼睛」按钮使用。

    只在 127.0.0.1 本机接口返回，绝不写日志。
    """
    store = _read()
    return {
        "client_id": str(store["youtube"].get("client_id") or ""),
        "client_secret": str(store["youtube"].get("client_secret") or ""),
    }


def save_youtube_tokens(payload: Dict[str, Any]) -> Dict[str, Any]:
    """授权回调成功后落盘。expires_in 是秒数，换算成 UTC 时刻存。"""
    refresh_token = str(payload.get("refresh_token") or "").strip()
    access_token = str(payload.get("access_token") or "").strip()
    if not refresh_token:
        raise PublishError(
            "Google 未返回 refresh_token",
            "请确认授权时带 access_type=offline 且同意屏已发布到 Production。",
        )
    store = _read()
    youtube = store["youtube"]
    youtube["refresh_token"] = refresh_token
    youtube["access_token"] = access_token
    try:
        seconds = int(payload.get("expires_in") or 0)
    except (TypeError, ValueError):
        seconds = 0
    expiry = datetime.now(timezone.utc) + timedelta(seconds=max(seconds, 0))
    youtube["expiry"] = expiry.isoformat(timespec="seconds")
    youtube["token_state"] = "valid"
    youtube["scope"] = str(payload.get("scope") or "")
    youtube["account_name"] = str(payload.get("account_name") or "")
    youtube["channel_id"] = str(payload.get("channel_id") or "")
    youtube["checked_at"] = _now()
    _write(store)
    return youtube_status()


def revoke_youtube() -> Dict[str, Any]:
    """撤销只删本机令牌，保留 Cloud 项目客户端凭据，且不影响 studio 通道。

    docs/14 §7：不调 Google revoke 也能达到「本机不再能发」的效果；
    已上传的视频不受影响。Studio 通道根本不读这个 store，所以撤销后仍可用。
    """
    store = _read()
    for key in ("refresh_token", "access_token", "expiry", "token_state",
                "scope", "account_name", "channel_id", "checked_at"):
        store["youtube"][key] = ""
    _write(store)
    return {"ok": True, "authorization": youtube_status()}


def _platform_bilibili_cookies() -> Dict[str, str]:
    """平台配置里扫码登录拿到的 B站 Cookie（SESSDATA / bili_jct / DedeUserID）。

    发布页不该再让人从浏览器里复制粘贴一遍：扫码登录本来就会把这些 Cookie
    收进平台配置，这里直接读同一份。
    """
    try:
        raw = platform_auth.get_cookies("bili")
    except Exception:  # 平台配置读不到不能把发布页带崩
        return {}
    if not raw:
        return {}
    parsed = platform_auth.parse_cookie_string(raw)
    wanted = ("SESSDATA", "bili_jct", "DedeUserID")
    return {name: str(parsed.get(name) or "") for name in wanted}


def bilibili_credentials() -> Dict[str, str]:
    """给投稿通道用的原值读取；只在服务端内部使用，绝不进响应或日志。

    M2 的 ``channels/bilibili_studio.py`` 需要把 SESSDATA / bili_jct 放进
    Cookie 头与 csrf 参数；对外仍只走 ``bilibili_status()`` 的掩码状态。

    发布设置里手动粘的那份优先；没有就复用平台配置的扫码登录态。
    """
    store = _read()
    bili = store["bilibili"]
    values = {
        "sessdata": str(bili.get("sessdata") or ""),
        "bili_jct": str(bili.get("bili_jct") or ""),
        "dede_user_id": str(bili.get("dede_user_id") or ""),
    }
    if values["sessdata"] and values["bili_jct"]:
        return values
    platform_cookies = _platform_bilibili_cookies()
    if not platform_cookies:
        return values
    return {
        "sessdata": values["sessdata"] or platform_cookies.get("SESSDATA", ""),
        "bili_jct": values["bili_jct"] or platform_cookies.get("bili_jct", ""),
        "dede_user_id": values["dede_user_id"] or platform_cookies.get("DedeUserID", ""),
    }


def save_bilibili_cookies(cookies: str) -> Dict[str, Any]:
    """解析并保存投稿 Cookie；缺 bili_jct 时保存为 incomplete 而不是抛错。

    B站采集只判 SESSDATA，投稿接口提交时还必须带 bili_jct（docs/14 §8.3）。
    保存不完整值是为了让发布设置页能如实显示「凭证不完整」并引导重新扫码，
    而不是让用户以为配好了。
    """
    parsed = platform_auth.parse_cookie_string(str(cookies or ""))
    store = _read()
    bili = store["bilibili"]
    bili["sessdata"] = str(parsed.get("SESSDATA") or "")
    bili["bili_jct"] = str(parsed.get("bili_jct") or "")
    bili["dede_user_id"] = str(parsed.get("DedeUserID") or "")
    bili["checked_at"] = _now()
    _write(store)
    return bilibili_status()


def proxy_for(url: str) -> Optional[str]:
    """发布到 Google 的请求复用下载设置里的代理；回环地址直连，便于离线测试。

    httpx 默认只认环境变量代理、不读 Windows 系统代理；本机到 googleapis.com /
    oauth2.googleapis.com 必须走本地代理，否则刷新令牌、分块上传都会 ConnectTimeout。
    代理口径与下载链路一致：下载设置显式配置 > 环境变量 > Windows 系统代理。
    """
    host = (urlsplit(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        return None
    explicit = str(download_settings.get().get("proxy") or "")
    return resolve_proxy(explicit) or None


def refresh_access_token() -> str:
    """上传前用 refresh_token 换 access_token；刷新失败绝不覆盖已存 refresh_token。"""
    store = _read()
    youtube = store["youtube"]
    refresh_token = str(youtube.get("refresh_token") or "")
    client_id = str(youtube.get("client_id") or "")
    client_secret = str(youtube.get("client_secret") or "")
    if not (refresh_token and client_id and client_secret):
        raise PublishError(
            "YouTube 尚未完成 OAuth 授权",
            "请先到「发布设置」完成 Cloud 项目配置与授权。",
        )
    try:
        response = httpx.post(
            TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            proxy=proxy_for(TOKEN_URL),
            timeout=20.0,
        )
        data = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise PublishError("刷新 YouTube 访问令牌失败", str(exc)) from exc

    if response.status_code != 200 or not isinstance(data, dict) or not data.get("access_token"):
        error = str((data or {}).get("error") or "") if isinstance(data, dict) else ""
        if error == "invalid_grant":
            # 令牌确实作废了：只标状态，保留 refresh_token 让页面能显示「需重新授权」
            # 且用户撤销 / 重新授权时仍有迹可循；绝不静默清空。
            store = _read()
            store["youtube"]["token_state"] = "expired"
            _write(store)
            raise PublishError(
                "refresh_token 已失效，请重新授权",
                "Testing 状态的同意屏会让令牌 7 天后过期，把应用发布到 Production 可避免。",
            )
        raise PublishError(
            "刷新 YouTube 访问令牌失败",
            f"HTTP {response.status_code} {error}".strip(),
        )

    store = _read()
    youtube = store["youtube"]
    youtube["access_token"] = str(data["access_token"])
    # 只有 Google 明确下发新的 refresh_token 才覆盖，否则保留原值
    if data.get("refresh_token"):
        youtube["refresh_token"] = str(data["refresh_token"])
    try:
        seconds = int(data.get("expires_in") or 0)
    except (TypeError, ValueError):
        seconds = 0
    youtube["expiry"] = (
        datetime.now(timezone.utc) + timedelta(seconds=max(seconds, 0))
    ).isoformat(timespec="seconds")
    youtube["token_state"] = "valid"
    youtube["checked_at"] = _now()
    _write(store)
    return str(data["access_token"])


def bump_upload_quota() -> Dict[str, Any]:
    """M2 上传成功后累加；跨太平洋午夜自动归零（简化口径，不处理夏令时）。"""
    store = _read()
    youtube = store["youtube"]
    reset_at = str(youtube.get("quota_reset_at") or "")
    now_utc = datetime.now(timezone.utc)
    if reset_at:
        try:
            if now_utc >= datetime.fromisoformat(reset_at):
                youtube["quota_used"] = 0
        except ValueError:
            youtube["quota_used"] = 0
    youtube["quota_used"] = int(youtube.get("quota_used") or 0) + 1
    # 下一个太平洋时间午夜按 UTC-8 估算，DST 偏差最多 1 小时，UI 只作参考
    next_reset = (now_utc + timedelta(hours=8)).date() + timedelta(days=1)
    youtube["quota_reset_at"] = (
        datetime(next_reset.year, next_reset.month, next_reset.day, 8, 0, tzinfo=timezone.utc)
    ).isoformat(timespec="seconds")
    _write(store)
    return _quota(store)


__all__ = [
    "SOURCE_STUDIO",
    "SOURCE_YOUTUBE",
    "SOURCE_BILIBILI",
    "SOURCE_DOUYIN",
    "ANALYTICS_SCOPE",
    "YOUTUBE_UPLOAD_QUOTA_LIMIT",
    "authorization_for",
    "bilibili_credentials",
    "bilibili_status",
    "bump_upload_quota",
    "douyin_status",
    "mask_secret",
    "refresh_access_token",
    "revoke_youtube",
    "save_bilibili_cookies",
    "save_youtube_client",
    "save_youtube_tokens",
    "store_path",
    "studio_status",
    "youtube_client",
    "youtube_access_token",
    "youtube_status",
]
