# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Platform login state kept in one place.

Every platform can hold several accounts (credential slots). Each slot owns
its own cookie string and its own browser profile directory, so two accounts
of the same platform can crawl side by side without fighting over the same
login.

The store is a single JSON file next to the other runtime state, so it
follows MW_DATA_HOME when the user moves the data directory. Version 1 files
(one record per platform) are read transparently and rewritten as version 2
on the next write.
"""

import asyncio
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import paths
from .login_probe import (
    ALL_REQUIRED_COOKIE_PLATFORMS,
    LOGIN_COOKIE_NAMES,
    has_expired_profile_cookies,
    has_local_profile_login_marker,
    has_valid_login,
    probe_login_state,
)
from . import video_site_login

STORE_FILENAME = "platform_auth.json"
STORE_VERSION = 2

# 登录能力按各平台现有的登录实现分档（media_platform/*/login.py）
# cookie: 能不能粘一段 Cookie 登录；scan: 能不能在本页扫码登录
PLATFORM_CATALOG: Dict[str, Dict[str, Any]] = {
    "dy": {"group": "domestic", "domain": "douyin.com", "cookie": True, "scan": True},
    "tt": {"group": "domestic", "domain": "toutiao.com", "cookie": True, "scan": False},
    "ks": {"group": "domestic", "domain": "kuaishou.com", "cookie": True, "scan": True},
    "bili": {"group": "domestic", "domain": "bilibili.com", "cookie": True, "scan": True},
    "xhs": {"group": "domestic", "domain": "xiaohongshu.com", "cookie": True, "scan": True},
    "wb": {"group": "domestic", "domain": "weibo.com", "cookie": True, "scan": True},
    "tieba": {"group": "domestic", "domain": "tieba.baidu.com", "cookie": True, "scan": True},
    "zhihu": {"group": "domestic", "domain": "zhihu.com", "cookie": True, "scan": True},
    # YouTube 没有二维码，走「开登录窗口 → 用户自己输账号密码 → 抓 Cookie」；
    # scan_mode 只影响前端文案（不显示二维码框），流程与 X / TikTok 的手动登录同一条。
    "yt": {
        "group": "foreign",
        "domain": "youtube.com",
        "cookie": True,
        "scan": True,
        "scan_mode": "browser",
    },
    "ig": {"group": "foreign", "domain": "instagram.com", "cookie": True, "scan": False},
    "x": {"group": "foreign", "domain": "x.com", "cookie": True, "scan": True, "scan_mode": "browser"},
    "tk": {"group": "foreign", "domain": "tiktok.com", "cookie": True, "scan": True, "scan_mode": "browser"},
    "fb": {"group": "foreign", "domain": "facebook.com", "cookie": True, "scan": True, "scan_mode": "browser"},
    # 网盘：公开分享匿名也能解析，登录只为「分享需要登录」或触发风控时备用。
    # 不做扫码二维码，登录窗口里由用户自己输账号。
    "pan_quark": {
        "group": "pan",
        "domain": "pan.quark.cn",
        "cookie": True,
        "scan": True,
        "scan_mode": "browser",
    },
    "pan_uc": {
        "group": "pan",
        "domain": "drive.uc.cn",
        "cookie": True,
        "scan": True,
        "scan_mode": "browser",
    },
    "pan_123": {
        "group": "pan",
        "domain": "www.123pan.com",
        "cookie": True,
        "scan": True,
        "scan_mode": "browser",
    },
    "pan_alipan": {
        "group": "pan",
        "domain": "www.alipan.com",
        "cookie": True,
        "scan": True,
        "scan_mode": "browser",
    },
    "pan_baidu": {
        "group": "pan",
        "domain": "pan.baidu.com",
        "cookie": True,
        "scan": True,
        "scan_mode": "browser",
    },
    "qq": {"group": "video_site", "domain": "v.qq.com", "cookie": False, "scan": False},
    "youku": {"group": "video_site", "domain": "youku.com", "cookie": False, "scan": False},
    "iqiyi": {"group": "video_site", "domain": "iqiyi.com", "cookie": False, "scan": False},
    "mgtv": {"group": "video_site", "domain": "mgtv.com", "cookie": False, "scan": False},
}

# 视频站其余站点（咪咕 / 搜狐 / 红果）的域名与登录页只在 video_site_login 维护；
# 已有条目（如 B 站）不覆盖，它继续留在自媒体分组里复用同一份 SESSDATA。
for _video_platform, _video_meta in video_site_login.VIDEO_SITES.items():
    PLATFORM_CATALOG.setdefault(
        _video_platform,
        {
            "group": "video_site",
            "domain": _video_meta.get("domain", ""),
            "cookie": False,
            "scan": False,
        },
    )
del _video_platform, _video_meta

GROUP_ORDER = ("domestic", "foreign", "video_site", "pan")

# 用户侧不用打开浏览器登录的平台只吃 Cookie 串，登录方式对它们没有意义
NO_BROWSER_PLATFORMS = ("yt", "rdt", "bsy", "dvt", "mst", "feed", "ig", "x", "tk", "fb")

# 掩码预览里最多列出几个 Cookie 名
PREVIEW_LIMIT = 6

DEFAULT_ACCOUNT_NAME = "默认账号"
SCAN_ACCOUNT_NAME = "扫码登录自动保存"
MAX_ACCOUNT_NAME = 60
MAX_ACCOUNTS = 20

_ACCOUNT_ID_RE = re.compile(r"^[0-9a-f]{8}$")

_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _epoch(value: Any) -> Optional[float]:
    """把记录里的时间戳统一折算成秒。

    ``updated_at`` 是 UTC 带偏移的 ISO 串，而整理进度里的 ``started_at`` 是本机
    时区的裸时间（没有偏移）。裸时间必须按本机时区解释，否则两者一比就会差出
    整个时区，时序判断直接失效。
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment.timestamp()


def _store_path() -> Path:
    return paths.RUNTIME_DIR / STORE_FILENAME


def _new_account_id() -> str:
    return secrets.token_hex(4)


def is_account_id(value: Any) -> bool:
    return bool(_ACCOUNT_ID_RE.match(str(value or "").strip()))


def _clean_name(value: Any) -> str:
    return str(value or "").strip()[:MAX_ACCOUNT_NAME]


def _account_name(record: Optional[dict]) -> str:
    record = record or {}
    return _clean_name(record.get("name")) or _clean_name(record.get("account"))


def _normalize_record(platform: str, raw: dict, account_id: str = "") -> dict:
    record = dict(raw or {})
    record["platform"] = platform
    record["account_id"] = str(account_id or record.get("account_id") or "").strip()
    if not is_account_id(record["account_id"]):
        record["account_id"] = _new_account_id()
    record["source"] = str(record.get("source") or "cookie")
    record["cookies"] = str(record.get("cookies") or "")
    record["account"] = str(record.get("account") or "")
    record["name"] = _account_name(record) or (
        SCAN_ACCOUNT_NAME if record["source"] == "scan" else DEFAULT_ACCOUNT_NAME
    )
    record["updated_at"] = str(record.get("updated_at") or "")
    record["checked_at"] = str(record.get("checked_at") or "")
    record["cookie_check"] = str(record.get("cookie_check") or "")
    if "profile_logged_in" not in record:
        record["profile_logged_in"] = None
    record["expired"] = bool(record.get("expired"))
    record["expired_reason"] = str(record.get("expired_reason") or "")
    record["api_check"] = str(record.get("api_check") or "")
    record["api_checked_at"] = str(record.get("api_checked_at") or "")
    record["api_reason"] = str(record.get("api_reason") or "")
    return record


def _finish_bucket(default_id: Any, records: List[dict], source_bucket: Optional[dict] = None) -> dict:
    unique: List[dict] = []
    seen = set()
    for record in records:
        account_id = str(record.get("account_id") or "")
        while not account_id or account_id in seen:
            account_id = _new_account_id()
        record["account_id"] = account_id
        seen.add(account_id)
        unique.append(record)
    ids = [item["account_id"] for item in unique]
    default = str(default_id or "")
    if default not in ids:
        default = ids[0] if ids else ""
    result = {"default_account_id": default, "accounts": unique}
    # 轮换游标是 bucket 级状态，随 bucket 一起在读写中保留
    cursor = str((source_bucket or {}).get("rotation_cursor") or "")
    if cursor:
        result["rotation_cursor"] = cursor
    return result


def _normalize_store(data: Any) -> Dict[str, dict]:
    """把 v1（platform → 单条记录）与 v2（platforms → 账号列表）统一成 v2。"""
    if not isinstance(data, dict):
        return {}

    buckets: Dict[str, dict] = {}
    raw_platforms = data.get("platforms")
    if isinstance(raw_platforms, dict):
        for platform, bucket in raw_platforms.items():
            if not isinstance(bucket, dict):
                continue
            records = [
                _normalize_record(str(platform), raw)
                for raw in bucket.get("accounts") or []
                if isinstance(raw, dict)
            ]
            if records:
                buckets[str(platform)] = _finish_bucket(
                    bucket.get("default_account_id"), records, source_bucket=bucket
                )
        return buckets

    for platform, raw in data.items():
        if platform in ("version", "platforms") or not isinstance(raw, dict):
            continue
        record = _normalize_record(str(platform), raw)
        buckets[str(platform)] = _finish_bucket("", [record])
    return buckets


def _read_store() -> Dict[str, dict]:
    with _LOCK:
        try:
            with open(_store_path(), "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return {}
        store = _normalize_store(data)
        # v1 文件没有账号 ID，每次读都会生成新 ID，后续按 ID 修改就找不到人；
        # 读到时立刻迁移成 v2，让账号 ID 从这一刻起保持稳定
        if isinstance(data, dict) and not isinstance(data.get("platforms"), dict):
            try:
                _write_store(store)
            except OSError:
                pass
        return store


def _write_store(store: Dict[str, dict]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": STORE_VERSION, "platforms": store}
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(temp_path, path)


def _read_all() -> Dict[str, dict]:
    """旧视图：platform → 默认账号记录，保留给仍按 v1 思路读取的调用方。"""
    view: Dict[str, dict] = {}
    for platform, bucket in _read_store().items():
        record = _resolve_account(bucket)
        if record is not None:
            view[platform] = record
    return view


def _write_all(items: Dict[str, dict]) -> None:
    """旧写法：platform → 单条记录，写成该平台唯一的默认账号。"""
    store: Dict[str, dict] = {}
    for platform, record in items.items():
        if isinstance(record, dict):
            store[str(platform)] = _finish_bucket(
                "", [_normalize_record(str(platform), record)]
            )
    _write_store(store)


def _resolve_account(bucket: Optional[dict], account_id: str = "") -> Optional[dict]:
    """账号解析：空 account_id 表示默认账号；指定了但找不到时返回 None。"""
    if not bucket:
        return None
    accounts = bucket.get("accounts") or []
    target = str(account_id or "").strip()
    if target:
        for record in accounts:
            if record.get("account_id") == target:
                return record
        return None
    default_id = str(bucket.get("default_account_id") or "")
    for record in accounts:
        if record.get("account_id") == default_id:
            return record
    return accounts[0] if accounts else None


def _bucket(store: Dict[str, dict], platform: str) -> dict:
    bucket = store.get(platform)
    if bucket is None:
        bucket = {"default_account_id": "", "accounts": []}
        store[platform] = bucket
    return bucket


def _save_bucket(store: Dict[str, dict], platform: str, bucket: dict) -> None:
    accounts = [item for item in bucket.get("accounts") or [] if isinstance(item, dict)]
    if not accounts:
        store.pop(platform, None)
        return
    store[platform] = _finish_bucket(
        bucket.get("default_account_id"), accounts, source_bucket=bucket
    )


def list_accounts(platform: str) -> List[dict]:
    """某个平台的全部账号，默认账号排在最前。"""
    store = _read_store()
    bucket = store.get(platform)
    if not bucket:
        return []
    default_id = bucket.get("default_account_id", "")
    ordered = sorted(
        bucket.get("accounts") or [],
        key=lambda item: 0 if item.get("account_id") == default_id else 1,
    )
    return [_public_record(platform, record, default_id) for record in ordered]


def get_account(platform: str, account_id: str) -> Optional[dict]:
    store = _read_store()
    bucket = store.get(platform)
    record = _resolve_account(bucket, account_id)
    if bucket is None or record is None:
        return None
    return _public_record(platform, record, bucket.get("default_account_id", ""))


def parse_cookie_string(value: str) -> Dict[str, str]:
    """把一段 Cookie 串解析成字典；值里的 '=' 不拆开。"""
    cookies: Dict[str, str] = {}
    for part in str(value or "").split(";"):
        item = part.strip()
        if not item:
            continue
        name, sep, cookie_value = item.partition("=")
        name = name.strip()
        if not sep or not name:
            continue
        cookies[name] = cookie_value.strip()
    return cookies


def dedupe_cookie_string(value: str) -> str:
    """同名 Cookie 只留一份（按出现顺序，后者覆盖前者）。

    Google 的会话 Cookie 会在 ``.google.com`` 与 ``.youtube.com`` 各存一份
    （``__Secure-1PSIDTS`` 之类的轮换标记两边数值还不同）。浏览器按域名分别
    取用，但把它拼成一条 Cookie 头发出去时就变成同名冲突，Google 直接回
    ``302 → accounts.google.com/CookieMismatch``，看着像「刚刚登录就失效」。
    """
    order: List[str] = []
    latest: Dict[str, str] = {}
    for part in str(value or "").split(";"):
        item = part.strip()
        if not item or "=" not in item:
            continue
        name = item.partition("=")[0].strip()
        if not name:
            continue
        if name not in latest:
            order.append(name)
        latest[name] = item
    return "; ".join(latest[name] for name in order)


def _cookie_names(platform: str, cookies: Dict[str, str]) -> List[str]:
    """按平台挑出关键 Cookie 名；平台没有判据时返回空列表。"""
    wanted = LOGIN_COOKIE_NAMES.get(platform)
    if not wanted:
        return []
    return [name for name in wanted if name in cookies]


def _check_cookie(platform: str, cookies: Dict[str, str]) -> str:
    """静态判据：Cookie 里有没有该平台的登录凭据。

    粘进来的 Cookie 不带过期时间，所以这里只能判"有没有"，判不了"还有效"。
    """
    if not cookies:
        return "missing"
    wanted = LOGIN_COOKIE_NAMES.get(platform)
    if not wanted:
        return "unknown"
    if platform in ALL_REQUIRED_COOKIE_PLATFORMS:
        return "ok" if all(name in cookies for name in wanted) else "incomplete"
    pseudo = [{"name": name, "value": value, "expires": None} for name, value in cookies.items()]
    return "ok" if has_valid_login(platform, pseudo) else "incomplete"


def _mask(cookies: Dict[str, str]) -> str:
    names = list(cookies)[:PREVIEW_LIMIT]
    preview = "; ".join(f"{name}=***" for name in names)
    if len(cookies) > PREVIEW_LIMIT:
        preview += f"; …共 {len(cookies)} 项"
    return preview


def _record_state(record: Optional[dict], platform: str) -> str:
    """missing / saved / incomplete / expired"""
    if not record:
        return "missing"
    if record.get("expired") or record.get("cookie_check") == "expired":
        return "expired"
    cookies = parse_cookie_string(record.get("cookies", ""))
    if cookies:
        if _check_cookie(platform, cookies) == "incomplete":
            return "incomplete"
        # profile_logged_in 是保存时/校验时的快照，会被陈旧的失效标记写成 False；
        # 有「接口刚读成功」这条实时证据时以实时为准，不让旧快照把状态压成失效。
        if (
            record.get("profile_logged_in") is False
            and record.get("source") == "scan"
            and record.get("api_check") != "ok"
        ):
            return "expired"
        return "saved"
    if record.get("source") == "scan":
        if record.get("profile_logged_in") is True:
            return "saved"
        if record.get("profile_logged_in") is False:
            return "expired"
    return "missing"


def _public_record(platform: str, record: Optional[dict], default_id: str = "") -> dict:
    meta = PLATFORM_CATALOG.get(platform, {})
    cookies = parse_cookie_string((record or {}).get("cookies", ""))
    state = _record_state(record, platform)
    has_scan_profile = bool(
        record and record.get("source") == "scan" and record.get("profile_logged_in") is True
    )
    configured = bool(cookies) or has_scan_profile or state in ("expired", "incomplete")
    account_id = str((record or {}).get("account_id") or "")
    return {
        "platform": platform,
        "group": meta.get("group", "domestic"),
        "domain": meta.get("domain", ""),
        "supports_cookie": bool(meta.get("cookie")),
        "supports_scan": bool(meta.get("scan")),
        # qrcode：窗口里出二维码让用户扫；browser：窗口里由用户自己输账号登录
        "scan_mode": str(meta.get("scan_mode") or "qrcode"),
        "configured": configured,
        "state": state,
        "source": (record or {}).get("source", ""),
        "account_id": account_id,
        "name": _account_name(record),
        "is_default": bool(account_id and account_id == str(default_id or "")),
        "account": (record or {}).get("account", ""),
        "updated_at": (record or {}).get("updated_at", ""),
        "checked_at": (record or {}).get("checked_at", ""),
        "cookie_check": (record or {}).get("cookie_check", ""),
        "profile_logged_in": (record or {}).get("profile_logged_in"),
        # 读接口的真实可用性：cookie 没过期也可能被平台静默拒绝（抖音 200 + 空 body），
        # 所以「已登录」不能只凭保存时的快照。
        "api_check": (record or {}).get("api_check", ""),
        "api_checked_at": (record or {}).get("api_checked_at", ""),
        "api_reason": (record or {}).get("api_reason", ""),
        "expired_reason": (record or {}).get("expired_reason", ""),
        "cookie_names": list(cookies)[:PREVIEW_LIMIT] if cookies else (["浏览器登录会话"] if has_scan_profile else []),
        "cookie_length": len((record or {}).get("cookies", "")),
        "cookie_preview": _mask(cookies) if cookies else (
            "扫码登录凭证已自动保存（浏览器会话有效，整理时自动免扫码复用）" if has_scan_profile else ""
        ),
    }


def _apply_video_login(entry: dict, platform: str) -> dict:
    """视频站不按账号存 Cookie，登录态从本机浏览器 profile 读出来覆盖到条目上。"""
    state = video_site_login.public(platform)
    state_value = state["state"]
    entry.update(
        {
            "login_method": state["login_method"],
            "supports_browser_login": state["supports_browser_login"],
            "login_url": state["login_url"],
            "state": state_value,
            "configured": state_value == "saved",
            "source": state["source"],
            "checked_at": state["checked_at"],
            "cookie_check": (
                "ok"
                if state_value == "saved"
                else "expired"
                if state_value == "expired"
                else "missing"
            ),
            "profile_logged_in": state["profile_logged_in"],
            "expired_reason": state["expired_reason"],
            "cookie_names": [],
            "cookie_length": 0,
            "cookie_preview": "",
            "account_count": 0,
            "accounts": [],
        }
    )
    return entry


def create_account(
    platform: str,
    name: str = "",
    account: str = "",
    cookies: str = "",
    source: str = "cookie",
) -> dict:
    """新增一个空的账号槽；带上 cookies 时同时完成一次保存。"""
    meta = PLATFORM_CATALOG.get(platform)
    if meta is None:
        raise ValueError(f"不支持的平台：{platform}")

    value = str(cookies or "").strip()
    parsed: Dict[str, str] = {}
    if value:
        if not meta.get("cookie"):
            raise ValueError(f"{platform} 不支持粘贴 Cookie")
        if "***" in value:
            raise ValueError("请粘贴完整的 Cookie，框里显示的是上次保存的掩码预览")
        parsed = parse_cookie_string(value)
        if not parsed:
            raise ValueError("Cookie 格式无法解析，请粘贴浏览器请求头里的整条 Cookie")

    clean_name = _clean_name(name)
    with _LOCK:
        store = _read_store()
        bucket = _bucket(store, platform)
        if len(bucket.get("accounts") or []) >= MAX_ACCOUNTS:
            raise ValueError(f"每个平台最多保存 {MAX_ACCOUNTS} 个账号")
        account_id = _new_account_id()
        while _resolve_account(bucket, account_id) is not None:
            account_id = _new_account_id()
        record = _normalize_record(
            platform,
            {
                "account_id": account_id,
                "source": source or "cookie",
                "cookies": value,
                "account": str(account or "").strip(),
                "name": clean_name or str(account or "").strip() or DEFAULT_ACCOUNT_NAME,
                "updated_at": _now(),
                "checked_at": _now() if value else "",
                "cookie_check": _check_cookie(platform, parsed) if parsed else "missing",
                "profile_logged_in": None,
            },
            account_id,
        )
        bucket["accounts"].append(record)
        if not bucket.get("default_account_id"):
            bucket["default_account_id"] = account_id
        _save_bucket(store, platform, bucket)
        _write_store(store)
        default_id = (store.get(platform) or {}).get("default_account_id", "")
    return _public_record(platform, record, default_id)


def update_account(
    platform: str,
    account_id: str,
    name: Optional[str] = None,
    account: Optional[str] = None,
    cookies: Optional[str] = None,
) -> dict:
    """修改账号备注或替换 Cookie；None 表示该字段不动。"""
    meta = PLATFORM_CATALOG.get(platform)
    if meta is None:
        raise ValueError(f"不支持的平台：{platform}")

    parsed: Optional[Dict[str, str]] = None
    value: Optional[str] = None
    if cookies is not None:
        value = str(cookies or "").strip()
        if not value:
            raise ValueError("Cookie 不能为空")
        if not meta.get("cookie"):
            raise ValueError(f"{platform} 不支持粘贴 Cookie")
        if "***" in value:
            raise ValueError("请粘贴完整的 Cookie，框里显示的是上次保存的掩码预览")
        parsed = parse_cookie_string(value)
        if not parsed:
            raise ValueError("Cookie 格式无法解析，请粘贴浏览器请求头里的整条 Cookie")

    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        record = _resolve_account(bucket, account_id)
        if bucket is None or record is None:
            raise ValueError("指定的账号不存在或已被删除")
        if name is not None and _clean_name(name):
            record["name"] = _clean_name(name)
        if account is not None:
            record["account"] = str(account).strip()
        if value is not None and parsed is not None:
            record["cookies"] = dedupe_cookie_string(value)
            record["source"] = "cookie"
            record["cookie_check"] = _check_cookie(platform, parsed)
            record["updated_at"] = _now()
            record["checked_at"] = _now()
            record["expired"] = False
            record["expired_reason"] = ""
        _save_bucket(store, platform, bucket)
        _write_store(store)
        default_id = (store.get(platform) or {}).get("default_account_id", "")
    return _public_record(platform, record, default_id)


def delete_account(platform: str, account_id: str) -> bool:
    """删除一个账号；删掉默认账号时由剩下的第一个账号接管。"""
    target = str(account_id or "").strip()
    if not target:
        return False
    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        record = _resolve_account(bucket, target)
        if bucket is None or record is None:
            return False
        bucket["accounts"] = [
            item for item in bucket.get("accounts") or []
            if item.get("account_id") != record.get("account_id")
        ]
        if bucket.get("default_account_id") == record.get("account_id"):
            remaining = bucket.get("accounts") or []
            bucket["default_account_id"] = remaining[0]["account_id"] if remaining else ""
        _save_bucket(store, platform, bucket)
        _write_store(store)
    return True


def set_default_account(platform: str, account_id: str) -> dict:
    """把某个账号设为该平台的默认账号（没有健康账号可轮换时采集退回它）。"""
    target = str(account_id or "").strip()
    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        record = _resolve_account(bucket, target)
        if bucket is None or record is None or not target:
            raise ValueError("指定的账号不存在或已被删除")
        bucket["default_account_id"] = record["account_id"]
        _save_bucket(store, platform, bucket)
        _write_store(store)
    return _public_record(platform, record, record["account_id"])


def sync_scan_credentials(
    platform: str,
    cookies: str = "",
    account: str = "",
    profile_logged_in: bool = True,
    account_id: str = "",
) -> dict:
    """整理过程中扫码或配置页扫码成功后，自动将登录凭证持久化到平台配置。"""
    meta = PLATFORM_CATALOG.get(platform)
    if meta is None:
        raise ValueError(f"不支持的平台：{platform}")
    value = str(cookies or "").strip()
    parsed = parse_cookie_string(value) if value and "***" not in value else {}
    # 若传入的 Cookie 不包含该平台的关键登录凭据（仅匿名 Cookie），拒绝用匿名 Cookie 覆盖或伪造已登录状态
    if parsed and _check_cookie(platform, parsed) == "incomplete":
        parsed = {}
        value = ""
    with _LOCK:
        store = _read_store()
        bucket = _bucket(store, platform)
        previous = _resolve_account(bucket, account_id)
        if str(account_id or "").strip() and previous is None and not is_account_id(account_id):
            raise ValueError("账号标识不合法")
        previous = previous or {}
        prev_cookies = str(previous.get("cookies") or "")
        prev_parsed = parse_cookie_string(prev_cookies)
        if prev_parsed and _check_cookie(platform, prev_parsed) == "incomplete":
            prev_cookies = ""
            prev_parsed = {}
        final_cookies = value if parsed else prev_cookies
        final_parsed = parse_cookie_string(final_cookies)
        if not final_parsed and not profile_logged_in:
            return _public_record(
                platform,
                previous or None,
                bucket.get("default_account_id", ""),
            )
        cookie_check = (
            _check_cookie(platform, final_parsed)
            if final_parsed
            else ("ok" if profile_logged_in else "missing")
        )
        target_id = str(previous.get("account_id") or account_id or "").strip()
        if not is_account_id(target_id) or _resolve_account(bucket, target_id) is None:
            target_id = _new_account_id()
        record = _normalize_record(
            platform,
            {
                "account_id": target_id,
                "platform": platform,
                "source": "scan",
                "cookies": final_cookies,
                "account": str(account or "").strip() or previous.get("account") or "",
                "name": previous.get("name") or _clean_name(account) or SCAN_ACCOUNT_NAME,
                "updated_at": _now(),
                "checked_at": _now(),
                "cookie_check": cookie_check,
                "profile_logged_in": profile_logged_in,
                "expired": False,
                "expired_reason": "",
                "api_check": previous.get("api_check", ""),
                "api_checked_at": previous.get("api_checked_at", ""),
                "api_reason": previous.get("api_reason", ""),
            },
            target_id,
        )
        if previous:
            bucket["accounts"] = [
                record if item.get("account_id") == target_id else item
                for item in bucket.get("accounts") or []
            ]
        else:
            bucket["accounts"].append(record)
        if not bucket.get("default_account_id"):
            bucket["default_account_id"] = target_id
        _save_bucket(store, platform, bucket)
        _write_store(store)
        default_id = (store.get(platform) or {}).get("default_account_id", "")
    return _public_record(platform, record, default_id)


def mark_login_expired(
    platform: str,
    reason: str = "",
    run_started_at: Any = None,
    account_id: str = "",
) -> Optional[dict]:
    """当整理或校验发现已配置的登录态失效时，将其标记为 expired 并提醒用户更新。

    ``run_started_at`` 是判定「失效」的那次整理的启动时间。它比记录里的
    ``updated_at`` 还早，说明登录态在这次运行开始之后被重新保存过，这次运行的
    失效结论针对的是旧凭据，不能拿来覆盖新凭据——否则「刚扫码登录完，几秒前就
    启动的老进程一退出，又把它标回失效」，用户看到的就是无解的假失效。
    """
    meta = PLATFORM_CATALOG.get(platform)
    if meta is None:
        return None
    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        record = _resolve_account(bucket, account_id)
        if bucket is None or record is None:
            return None
        saved_at = _epoch(record.get("updated_at"))
        failed_at = _epoch(run_started_at)
        if saved_at is not None and failed_at is not None and saved_at > failed_at:
            return _public_record(platform, record, bucket.get("default_account_id", ""))
        record["checked_at"] = _now()
        record["cookie_check"] = "expired"
        record["profile_logged_in"] = False
        record["expired"] = True
        record["expired_reason"] = str(reason or "登录态已过期或失效，请重新登录").strip()
        _save_bucket(store, platform, bucket)
        _write_store(store)
        return _public_record(platform, record, bucket.get("default_account_id", ""))


def list_platforms() -> List[dict]:
    """全部平台的登录态与能力，一次返回，页面不用逐个查。"""
    with _LOCK:
        store = _read_store()
        # 在真实运行目录下自动识别已在采集时扫码登录过的浏览器 profile 并回填凭证记录，
        # 同时清理仅含匿名 Cookie 的伪登录记录
        if paths.RUNTIME_DIR == paths.DATA_HOME / ".runtime":
            dirty = False
            for platform, bucket in store.items():
                default_id = bucket.get("default_account_id")
                for record in bucket.get("accounts") or []:
                    if record.get("source") != "scan" or record.get("cookie_check") != "incomplete":
                        continue
                    marker_id = "" if record.get("account_id") == default_id else record.get("account_id", "")
                    if not has_local_profile_login_marker(platform, marker_id):
                        record["profile_logged_in"] = False
                        record["cookies"] = ""
                        dirty = True
            for platform, meta in PLATFORM_CATALOG.items():
                if (store.get(platform) or {}).get("accounts"):
                    continue
                if (meta.get("scan") or platform in LOGIN_COOKIE_NAMES) and has_local_profile_login_marker(platform):
                    record = _normalize_record(
                        platform,
                        {
                            "platform": platform,
                            "source": "scan",
                            "cookies": "",
                            "account": SCAN_ACCOUNT_NAME,
                            "updated_at": _now(),
                            "checked_at": _now(),
                            "cookie_check": "ok",
                            "profile_logged_in": True,
                        },
                    )
                    store[platform] = _finish_bucket("", [record])
                    dirty = True
            if dirty:
                _write_store(store)

        items: List[dict] = []
        for platform in PLATFORM_CATALOG:
            bucket = store.get(platform) or {"default_account_id": "", "accounts": []}
            default_id = bucket.get("default_account_id", "")
            record = _resolve_account(bucket)
            entry = _public_record(platform, record, default_id)
            entry["default_account_id"] = default_id
            entry["account_count"] = len(bucket.get("accounts") or [])
            entry["accounts"] = [
                _public_record(platform, item, default_id)
                for item in bucket.get("accounts") or []
            ]
            if entry.get("group") == "video_site":
                _apply_video_login(entry, platform)
            items.append(entry)
        return items


def get_record(platform: str, account_id: str = "") -> Optional[dict]:
    store = _read_store()
    return _resolve_account(store.get(platform), account_id)


def get_cookies(platform: str, account_id: str = "") -> str:
    """采集时复用：取该平台保存的有效 Cookie 串，未配置、不完整或已失效时返回空串。"""
    record = get_record(platform, account_id)
    if not record:
        return ""
    if _record_state(record, platform) in ("incomplete", "expired", "missing"):
        return ""
    return str(record.get("cookies") or "").strip()


def default_account_id(platform: str) -> str:
    """该平台该用哪个账号的浏览器 profile：默认账号优先，它不可用时退到第一个健康账号。

    给「不属于某次采集任务」的取数路径用（按昵称解析、读作品列表、读详情）。
    这些路径没有账号参数可传，只能跟随默认账号；不跟随就会永远打开**没有账号的旧
    profile** —— 扫码登录写的是账号目录（`cdp_<platform>__<id>_user_data_dir`），
    旧目录里一个人都没登录过，于是老老实实登录了也报「请先扫码登录」。

    只读：不改存储、不动 pick_account_for_run 的轮换游标（那是采集用的语义）。
    """
    store = _read_store()
    bucket = store.get(platform)
    records = [
        item for item in (bucket or {}).get("accounts") or [] if isinstance(item, dict)
    ]
    if not records:
        return ""
    default_id = str((bucket or {}).get("default_account_id") or "")
    if default_id and _record_state(_resolve_account(bucket, default_id), platform) == "saved":
        return default_id
    for record in records:
        account_id = str(record.get("account_id") or "")
        if account_id and _record_state(record, platform) == "saved":
            return account_id
    return default_id or str(records[0].get("account_id") or "")


def pick_account_for_run(platform: str) -> str:
    """采集未指定账号时自动挑一个：在健康账号间轮换。

    轮换游标（上次采集实际用的账号）按平台记在存储里，健康账号按存储顺序
    排列、取游标的下一个，多次采集之间均匀分摊。账号是否健康看实时状态
    （_record_state），失效/不完整的账号自动跳过。没有任何健康账号时退回
    默认账号——这里不做硬拦截，登录态真的不可用时由采集自身的 api 判据
    与失效标记兜底，和单账号时代的行为一致。
    """
    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        records = [item for item in (bucket or {}).get("accounts") or [] if isinstance(item, dict)]
        if not records:
            return ""
        healthy = [
            str(item["account_id"])
            for item in records
            if item.get("account_id") and _record_state(item, platform) == "saved"
        ]
        if not healthy:
            return str((bucket or {}).get("default_account_id") or records[0].get("account_id") or "")
        cursor = str((bucket or {}).get("rotation_cursor") or "")
        if cursor in healthy:
            chosen = healthy[(healthy.index(cursor) + 1) % len(healthy)]
        else:
            chosen = healthy[0]
        if bucket is not None and bucket.get("rotation_cursor") != chosen:
            bucket["rotation_cursor"] = chosen
            _write_store(store)
        return chosen


def save_cookies(
    platform: str,
    cookies: str,
    account: str = "",
    source: str = "cookie",
    account_id: str = "",
    name: str = "",
) -> dict:
    """保存某个平台（某个账号）的 Cookie；未给 account_id 时写默认账号。

    source 记下这份登录态的来路：cookie 是手工粘的，scan 是扫码登录存下来的。
    """
    meta = PLATFORM_CATALOG.get(platform)
    if meta is None:
        raise ValueError(f"不支持的平台：{platform}")
    if not meta.get("cookie"):
        raise ValueError(f"{platform} 不支持粘贴 Cookie")
    value = str(cookies or "").strip()
    if not value:
        raise ValueError("Cookie 不能为空")
    if "***" in value:
        raise ValueError("请粘贴完整的 Cookie，框里显示的是上次保存的掩码预览")

    parsed = parse_cookie_string(value)
    if not parsed:
        raise ValueError("Cookie 格式无法解析，请粘贴浏览器请求头里的整条 Cookie")

    check_res = _check_cookie(platform, parsed)
    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        record = _resolve_account(bucket, account_id)
        if str(account_id or "").strip() and record is None:
            raise ValueError("指定的账号不存在或已被删除")
        if record is None:
            if bucket is not None and len(bucket.get("accounts") or []) >= MAX_ACCOUNTS:
                raise ValueError(f"每个平台最多保存 {MAX_ACCOUNTS} 个账号")
            bucket = _bucket(store, platform)
            record = _normalize_record(
                platform,
                {"account_id": _new_account_id(), "source": source or "cookie"},
            )
            bucket["accounts"].append(record)
        record["source"] = source or "cookie"
        record["cookies"] = dedupe_cookie_string(value)
        record["account"] = str(account or "").strip() or record.get("account", "")
        if _clean_name(name):
            record["name"] = _clean_name(name)
        elif not record.get("name") or record.get("name") in (DEFAULT_ACCOUNT_NAME, SCAN_ACCOUNT_NAME):
            record["name"] = str(account or "").strip() or record.get("name") or DEFAULT_ACCOUNT_NAME
        record["updated_at"] = _now()
        record["checked_at"] = _now() if source == "scan" else record.get("checked_at", "")
        record["cookie_check"] = check_res
        record["profile_logged_in"] = (
            True if (source == "scan" and check_res == "ok") else record.get("profile_logged_in")
        )
        record["expired"] = False
        record["expired_reason"] = ""
        if not bucket.get("default_account_id"):
            bucket["default_account_id"] = record["account_id"]
        _save_bucket(store, platform, bucket)
        _write_store(store)
        default_id = (store.get(platform) or {}).get("default_account_id", "")
    return _public_record(platform, record, default_id)


def delete(platform: str) -> bool:
    """删除某个平台保存的全部登录态（全部账号）。"""
    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        if not bucket or not bucket.get("accounts"):
            return False
        store.pop(platform, None)
        _write_store(store)
    return True


def resolve_crawl_login(
    platform: str, cookies: str, login_type: str, account_id: str = ""
) -> Tuple[str, str, str, str]:
    """采集时决定用哪份登录态，返回 (cookies, login_type, source, account_id)。

    整理页手填的 Cookie 优先；没填时自动读取平台配置里保存的有效登录态
    （包括粘贴的 Cookie 与扫码登录保存的 Cookie），无需重复扫码。
    没指定账号时在保存的账号间自动轮换（pick_account_for_run），这是多账号
    的默认语义；显式指定了账号则钉住该账号，找不到时直接报错，不能悄悄
    退回默认账号跑别人的号。返回的 account_id 是本次实际采用的账号，采集
    进程用它隔离浏览器 profile。
    """
    manual = str(cookies or "").strip()
    target = str(account_id or "").strip()
    if target and get_record(platform, target) is None:
        raise ValueError("指定的账号不存在或已被删除")
    if manual:
        return manual, "cookie" if platform not in NO_BROWSER_PLATFORMS else login_type, "manual", target
    if not target:
        target = pick_account_for_run(platform)
    stored = get_cookies(platform, target)
    if stored:
        return stored, "cookie" if platform not in NO_BROWSER_PLATFORMS else login_type, "platform_config", target
    record = get_record(platform, target)
    if record and _record_state(record, platform) == "saved":
        return "", login_type, "platform_config_profile", target
    return "", login_type, "none", target


# ---- 读接口可用性 ----------------------------------------------------------
# cookie 有且没过期，不代表平台肯给数据：抖音会用 200 + 空 body 静默拒绝，
# 只看保存时的登录态快照就会得出「已登录」的错误结论。这里记录最近一次真实
# 读接口的成败：业务调用失败时被动记 blocked，主动检测时真打一次接口。
# 列表接口只读这个结果，不额外发请求，免得轮询把风控喂饱。


def mark_api_result(platform: str, ok: bool, reason: str = "", account_id: str = "") -> None:
    """记录一次真实读接口的成败，供平台列表展示实际可用性。

    读接口真能拿到数据，是比任何静态判据都新鲜的证据。所以成功时要顺带把
    「已失效」这条陈旧结论撤掉——否则会出现「接口明明通、列表却写着已失效」
    的自相矛盾，而且那个失效标记多半来自某次拿旧凭据跑挂的运行。
    """
    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        record = _resolve_account(bucket, account_id)
        if bucket is None or record is None:
            return
        stale_expired = bool(record.get("expired")) or record.get("cookie_check") == "expired"
        # 已经是 ok、且没有残留的失效结论，就不必每次成功都重写一遍记录文件
        if ok and record.get("api_check") == "ok" and not record.get("api_reason") and not stale_expired:
            return
        record["api_check"] = "ok" if ok else "blocked"
        record["api_checked_at"] = _now()
        record["api_reason"] = "" if ok else str(reason or "").strip()[:200]
        if ok and stale_expired:
            record["expired"] = False
            record["expired_reason"] = ""
            # "expired" 只是失效标记，不是 cookie 判据；按现存的 cookie 重新算一次
            saved = parse_cookie_string(record.get("cookies", ""))
            record["cookie_check"] = _check_cookie(platform, saved) if saved else ""
        _save_bucket(store, platform, bucket)
        _write_store(store)


def _probe_creator_sec_uid() -> str:
    """拿已收藏的抖音创作者当探针；一个都没有就无从探测。"""
    try:
        from . import creator_favorites

        for item in creator_favorites.load_favorites("dy"):
            creator_id = str(item.get("creator_id") or "").strip()
            if creator_id:
                return creator_id
    except Exception:
        pass
    return ""


async def _probe_douyin_api() -> Tuple[str, str]:
    """真打一次抖音读接口，返回 (api_check, reason)。"""
    sec_uid = _probe_creator_sec_uid()
    if not sec_uid:
        return "unknown", "还没有可用的创作者，先读取一次作品再检测"
    from . import douyin_resolver  # 延迟导入：resolver 会反向调用本模块记录成败

    try:
        async with douyin_resolver.open_douyin_client() as client:
            await douyin_resolver._page_aweme_json(
                client.playwright_page,
                "/aweme/v1/web/aweme/post/",
                {"sec_user_id": sec_uid, "count": 1, "max_cursor": "0"},
            )
        return "ok", ""
    except Exception as exc:  # noqa: BLE001 - 任何失败都说明「现在读不到」
        message = str(exc).strip() or exc.__class__.__name__
        return "blocked", message[:200]


async def check_platform(platform: str, account_id: str = "") -> dict:
    """校验一个平台的登录态。

    同时执行：
    1. 静态字段名与内嵌过期时间戳检查（如 sid_guard）；
    2. 真实轻量 HTTP 接口身份嗅探（_lightweight_http_sniff）；
    3. 本地 Chromium 浏览器 Profile 登录态探测（probe_login_state）；
    4. 抖音额外探测业务读接口（_probe_douyin_api）。
    """
    meta = PLATFORM_CATALOG.get(platform)
    if meta is None:
        raise ValueError(f"不支持的平台：{platform}")

    if meta.get("group") == "video_site":
        entry = _public_record(platform, None)
        entry["accounts"] = []
        entry["account_count"] = 0
        return _apply_video_login(entry, platform)

    store = _read_store()
    bucket = store.get(platform)
    record = _resolve_account(bucket, account_id)
    if str(account_id or "").strip() and record is None:
        raise ValueError("指定的账号不存在或已被删除")
    default_id = (bucket or {}).get("default_account_id", "")
    is_default = not str(account_id or "").strip() or (record or {}).get("account_id") == default_id

    cookie_str = str((record or {}).get("cookies") or "").strip()
    parsed = parse_cookie_string((record or {}).get("cookies", ""))
    cookie_check = _check_cookie(platform, parsed) if parsed else "missing"

    sid_expired, sid_reason = _is_sid_guard_expired(parsed)
    sniff_ok, sniff_reason = (
        await _lightweight_http_sniff(platform, cookie_str) if cookie_str else (None, "")
    )

    profile_logged_in: Optional[bool] = None
    if meta.get("scan") or platform in LOGIN_COOKIE_NAMES:
        try:
            profile_logged_in = await probe_login_state(
                platform, str(account_id or "").strip(), ignore_saved_cookie_text=True
            )
        except Exception:
            profile_logged_in = None

    api_check = ""
    api_reason = ""
    if platform == "dy" and record is not None and cookie_check != "missing" and is_default:
        try:
            api_check, api_reason = await asyncio.wait_for(
                _probe_douyin_api(), timeout=90
            )
        except Exception as exc:  # noqa: BLE001 - 超时/异常都算「现在读不到」
            api_check, api_reason = "blocked", f"检测超时或失败：{exc}"[:200]

    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        record = _resolve_account(bucket, account_id)
        if str(account_id or "").strip() and record is None:
            raise ValueError("指定的账号不存在或已被删除")
        if record is not None:
            record["checked_at"] = _now()
            if api_check:
                record["api_check"] = api_check
                record["api_checked_at"] = _now()
                record["api_reason"] = api_reason

            # 判定是否已失效：内嵌时间戳过期 / HTTP 嗅探明确返回未登录 / 本地无 Cookie 且浏览器 Profile 已失效
            is_definitely_expired = (
                sid_expired
                or (sniff_ok is False)
                or (not parsed and profile_logged_in is False)
                or (sniff_ok is None and has_expired_profile_cookies(platform, account_id))
            )

            if is_definitely_expired:
                exp_reason = (
                    sid_reason
                    or sniff_reason
                    or api_reason
                    or "登录凭证已过期或失效，请重新扫码或更新 Cookie"
                )
                record["cookie_check"] = "expired"
                record["profile_logged_in"] = False
                record["expired"] = True
                record["expired_reason"] = exp_reason
            else:
                effective_profile = (
                    True if sniff_ok is True else profile_logged_in
                )
                record["cookie_check"] = (
                    cookie_check if parsed else ("ok" if effective_profile else "missing")
                )
                record["profile_logged_in"] = effective_profile
                if sniff_ok is True or api_check == "ok" or effective_profile is True:
                    record["expired"] = False
                    record["expired_reason"] = ""
            _save_bucket(store, platform, bucket)
            _write_store(store)
        elif profile_logged_in is True:
            bucket = _bucket(store, platform)
            record = _normalize_record(
                platform,
                {
                    "platform": platform,
                    "source": "scan",
                    "cookies": "",
                    "account": SCAN_ACCOUNT_NAME,
                    "updated_at": _now(),
                    "checked_at": _now(),
                    "cookie_check": "ok",
                    "profile_logged_in": True,
                },
            )
            bucket["accounts"].append(record)
            if not bucket.get("default_account_id"):
                bucket["default_account_id"] = record["account_id"]
            _save_bucket(store, platform, bucket)
            _write_store(store)
        default_id = (store.get(platform) or {}).get("default_account_id", "")

    return _public_record(platform, record, default_id)


async def check_all() -> List[dict]:
    """逐个平台校验，顺序执行，避免同时开多个浏览器。"""
    results: List[dict] = []
    for platform in PLATFORM_CATALOG:
        if not (PLATFORM_CATALOG[platform].get("scan") or platform in LOGIN_COOKIE_NAMES):
            store = _read_store()
            bucket = store.get(platform) or {}
            entry = _public_record(
                platform,
                _resolve_account(bucket),
                bucket.get("default_account_id", ""),
            )
            if entry.get("group") == "video_site":
                entry = _apply_video_login(entry, platform)
            results.append(entry)
            continue
        results.append(await check_platform(platform))
    return results


def sid_guard_expired(cookies: Dict[str, str]) -> Tuple[bool, str]:
    """公开口径：这组 cookie 里的 `sid_guard` 是否已过有效期。

    给取数路径用 —— 搜索被验证拦住时，先看登录凭证是不是过期了，
    过期就把「重新扫码」作为第一条建议（实测：过期的会话比匿名更容易被拦）。
    """
    return _is_sid_guard_expired(cookies)


def _is_sid_guard_expired(cookies: Dict[str, str]) -> Tuple[bool, str]:
    """解析抖音/头条/TikTok 的 sid_guard Cookie 中内嵌的签发时间戳与有效期。"""
    raw = str(cookies.get("sid_guard") or "").strip()
    if not raw:
        return False, ""
    decoded = urllib.parse.unquote(raw)
    parts = decoded.split("|")
    if len(parts) < 3:
        return False, ""
    try:
        issued_at = int(parts[1])
        ttl = int(parts[2])
        if issued_at > 0 and ttl > 0 and (issued_at + ttl) <= int(time.time()):
            return True, "登录凭证 (sid_guard) 已超过有效期，请重新登录更新"
    except (TypeError, ValueError):
        pass
    return False, ""


_X_PUBLIC_BEARER = (
    "Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs"
    "%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)

SNIFFABLE_PLATFORMS = (
    "dy",
    "tt",
    "ks",
    "bili",
    "xhs",
    "wb",
    "tieba",
    "zhihu",
    "x",
    "ig",
    "tk",
    "yt",
    "fb",
)


async def _lightweight_http_sniff(platform: str, cookie_str: str) -> Tuple[Optional[bool], str]:
    """不启动浏览器的低风控轻量身份嗅探（覆盖全平台）。

    仅当远端明确返回未登录状态码/标识时才返回 (False, reason)；
    明确返回当前登录用户信息时返回 (True, '')；
    网络超时或非确定性响应一律返回 (None, '')，绝不误判正常凭证。
    """
    if not cookie_str.strip():
        return None, ""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Cookie": dedupe_cookie_string(cookie_str),
        "Accept": "application/json, text/plain, */*",
    }
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=False) as client:
            if platform == "dy":
                resp = await client.get(
                    "https://www.douyin.com/aweme/v1/web/user/profile/self/?aid=6383",
                    headers={**headers, "Referer": "https://www.douyin.com/"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    status_code = payload.get("status_code")
                    status_msg = str(payload.get("status_msg") or "")
                    if status_code == 8 or "未登录" in status_msg:
                        return False, "抖音登录凭证已过期或失效（用户未登录）"
                    if status_code == 0 and isinstance(payload.get("user"), dict):
                        return True, ""
            elif platform == "tt":
                resp = await client.get(
                    "https://mp.toutiao.com/mp/agw/media/get_media_info",
                    headers={**headers, "Referer": "https://www.toutiao.com/"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    err_no = payload.get("err_no", payload.get("code"))
                    msg = str(payload.get("message") or "").lower()
                    if err_no == 100004 or "not login" in msg or "未登录" in msg:
                        return False, "今日头条登录凭证已过期或失效"
                    if err_no == 0 and payload.get("data"):
                        return True, ""
            elif platform == "ks":
                ks_body = {
                    "operationName": "userInfoQuery",
                    "variables": {},
                    "query": "query userInfoQuery { visionOwnerInfo { id name } }",
                }
                resp = await client.post(
                    "https://www.kuaishou.com/graphql",
                    json=ks_body,
                    headers={**headers, "Referer": "https://www.kuaishou.com/"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    errors = payload.get("errors")
                    if isinstance(errors, list) and errors:
                        for err in errors:
                            if not isinstance(err, dict):
                                continue
                            ext_code = str((err.get("extensions") or {}).get("code") or "")
                            err_msg = str(err.get("message") or "")
                            if "UNAUTHENTICATED" in ext_code or "No Login" in err_msg or "Expired" in err_msg:
                                return False, "快手登录凭证已过期或失效"
                    owner = (payload.get("data") or {}).get("visionOwnerInfo")
                    if isinstance(owner, dict) and owner.get("id"):
                        return True, ""
            elif platform == "xhs":
                resp = await client.get(
                    "https://creator.xiaohongshu.com/api/galaxy/user/info",
                    headers={**headers, "Referer": "https://creator.xiaohongshu.com/"},
                )
                if resp.status_code == 401:
                    return False, "小红书登录凭证已过期或失效 (401)"
                if resp.status_code == 200:
                    payload = resp.json()
                    msg = str(payload.get("msg") or "")
                    if (
                        payload.get("result") == -100
                        or payload.get("code") == -100
                        or "过期" in msg
                        or "未登录" in msg
                    ):
                        return False, "小红书登录凭证已过期或失效"
                    if payload.get("success") is True and payload.get("data"):
                        return True, ""
            elif platform == "bili":
                resp = await client.get(
                    "https://api.bilibili.com/x/web-interface/nav",
                    headers={**headers, "Referer": "https://www.bilibili.com/"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload.get("code") == -101 or (payload.get("data") or {}).get("isLogin") is False:
                        return False, "B站登录凭证已过期或已退出登录"
                    if (payload.get("data") or {}).get("isLogin") is True:
                        return True, ""
            elif platform == "zhihu":
                resp = await client.get(
                    "https://www.zhihu.com/api/v4/me",
                    headers={**headers, "Referer": "https://www.zhihu.com/"},
                )
                if resp.status_code == 401:
                    return False, "知乎登录凭证已失效或过期 (401)"
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload.get("id") and payload.get("user_type"):
                        return True, ""
                    if payload.get("error"):
                        return False, "知乎登录凭证已失效或过期"
            elif platform == "wb":
                resp = await client.get(
                    "https://m.weibo.cn/api/config",
                    headers={**headers, "Referer": "https://m.weibo.cn/"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    data = payload.get("data")
                    if isinstance(data, dict):
                        if data.get("login") is False:
                            return False, "微博登录凭证已失效或过期"
                        if data.get("login") is True:
                            return True, ""
            elif platform == "tieba":
                resp = await client.get(
                    "https://tieba.baidu.com/f/user/json_userinfo",
                    headers={**headers, "Referer": "https://tieba.baidu.com/"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    data = payload.get("data")
                    if isinstance(data, dict) and data.get("is_login") == 0:
                        return False, "百度贴吧登录凭证已失效或过期"
                    if isinstance(data, dict) and data.get("is_login") == 1:
                        return True, ""
            elif platform == "x":
                parsed_c = parse_cookie_string(cookie_str)
                ct0 = parsed_c.get("ct0", "")
                resp = await client.get(
                    "https://x.com/i/api/1.1/account/multi/list.json",
                    headers={
                        **headers,
                        "Authorization": _X_PUBLIC_BEARER,
                        "x-csrf-token": ct0,
                        "x-twitter-active-user": "yes",
                        "x-twitter-auth-type": "OAuth2Session",
                        "Referer": "https://x.com/",
                    },
                )
                if resp.status_code == 401:
                    return False, "X (Twitter) 登录凭证已失效或过期 (401)"
                if resp.status_code == 200:
                    return True, ""
            elif platform == "ig":
                resp = await client.get(
                    "https://www.instagram.com/accounts/edit/",
                    headers={**headers, "Referer": "https://www.instagram.com/"},
                )
                if resp.status_code in (301, 302):
                    return False, "Instagram 登录凭证已失效或过期"
                if resp.status_code == 200:
                    return True, ""
            elif platform == "tk":
                resp = await client.get(
                    "https://www.tiktok.com/passport/web/account/info/?aid=1459",
                    headers={**headers, "Referer": "https://www.tiktok.com/"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                    err_code = data.get("error_code")
                    desc = str(data.get("description") or "").lower()
                    if payload.get("message") == "error" and (
                        err_code in (7, 13, 14) or "expired" in desc or "login" in desc
                    ):
                        return False, "TikTok 登录凭证已失效或过期"
                    if payload.get("message") == "success":
                        return True, ""
            elif platform == "yt":
                resp = await client.get(
                    "https://www.youtube.com/account",
                    headers={**headers, "Referer": "https://www.youtube.com/"},
                )
                loc = str(resp.headers.get("location") or "")
                if resp.status_code in (301, 302, 303) and ("ServiceLogin" in loc or "accounts.google.com" in loc):
                    return False, "YouTube 登录凭证已失效或过期"
                if resp.status_code == 200:
                    return True, ""
            elif platform == "fb":
                resp = await client.get(
                    "https://www.facebook.com/settings",
                    headers={**headers, "Referer": "https://www.facebook.com/"},
                )
                loc = str(resp.headers.get("location") or "")
                if resp.status_code in (301, 302) and "/login" in loc:
                    return False, "Facebook 登录凭证已失效或过期"
                if resp.status_code == 200:
                    return True, ""
    except Exception:
        return None, ""
    return None, ""


def _touch_checked_timestamp(platform: str, sniff_ok: Optional[bool] = None) -> None:
    """更新某个平台的最近嗅探检测时间戳。"""
    with _LOCK:
        store = _read_store()
        bucket = store.get(platform)
        rec = _resolve_account(bucket)
        if not rec:
            return
        now_str = _now()
        rec["checked_at"] = now_str
        if sniff_ok is True:
            rec["cookie_check"] = "ok"
            rec["expired"] = False
            rec["expired_reason"] = ""
            if platform == "dy":
                rec["api_check"] = "ok"
                rec["api_checked_at"] = now_str
                rec["api_reason"] = ""
        _save_bucket(store, platform, bucket)
        _write_store(store)


_SNIFF_ASYNC_LOCK: Optional[asyncio.Lock] = None


def _get_sniff_async_lock() -> asyncio.Lock:
    global _SNIFF_ASYNC_LOCK
    if _SNIFF_ASYNC_LOCK is None:
        _SNIFF_ASYNC_LOCK = asyncio.Lock()
    return _SNIFF_ASYNC_LOCK


async def sniff_platforms() -> List[dict]:
    """轻量级批量嗅探已配置平台的登录凭证状态（不启动浏览器，适合冷启动立即首检与每 10 分钟定时巡检）。"""
    async with _get_sniff_async_lock():
        return await _sniff_platforms_locked()


async def _sniff_platforms_locked() -> List[dict]:
    initial_list = list_platforms()
    running_platforms: set[str] = set()
    try:
        from .crawler_manager import crawler_manager

        for plat in PLATFORM_CATALOG:
            if crawler_manager.is_running(plat):
                running_platforms.add(plat)
    except Exception:
        pass

    records = _read_all()
    http_candidates: List[Tuple[str, str]] = []

    for item in initial_list:
        plat = item["platform"]
        if not item.get("configured") or plat in running_platforms:
            continue
        if item.get("state") in ("expired", "incomplete"):
            continue
        rec = records.get(plat) or {}
        cookie_str = str(rec.get("cookies") or "").strip()
        parsed = parse_cookie_string(cookie_str)

        # 1. 接口被拦 ≠ 凭证过期：sid_guard 还在有效期里时，blocked 只是风控/验证
        #    拦截，保留 saved、只留 api_check=blocked 供展示；真到期才标失效。
        sid_expired, sid_reason = _is_sid_guard_expired(parsed)
        if rec.get("api_check") == "blocked":
            if sid_expired or "sid_guard" not in parsed:
                mark_login_expired(
                    plat,
                    sid_reason
                    or str(rec.get("api_reason") or "平台读接口访问被拒绝，登录凭证可能已失效"),
                )
            continue

        # 2. 检查 sid_guard 内嵌过期时间
        if sid_expired:
            mark_login_expired(plat, sid_reason)
            continue

        # 3. 检查本地浏览器 Profile SQLite 中的登录 Cookie 是否已全部过期
        if has_expired_profile_cookies(plat):
            if not cookie_str:
                mark_login_expired(plat, "本地浏览器登录会话已超过有效期，请重新扫码登录")
                continue

        # 4. 若无 Cookie 字符串但属于扫码 Profile 模式，检查本地 Profile 标记是否仍在
        if not cookie_str and rec.get("source") == "scan":
            if not has_local_profile_login_marker(plat):
                mark_login_expired(plat, "本地浏览器登录凭证已失效或被清理，请重新扫码登录")
            else:
                _touch_checked_timestamp(plat, sniff_ok=True)
            continue

        # 5. 收集需要做轻量 HTTP 探针的平台
        if cookie_str and plat in SNIFFABLE_PLATFORMS:
            http_candidates.append((plat, cookie_str))
        elif cookie_str:
            _touch_checked_timestamp(plat)

    if http_candidates:
        probe_results = await asyncio.gather(
            *(_lightweight_http_sniff(plat, c_str) for plat, c_str in http_candidates),
            return_exceptions=True,
        )
        for (plat, _), res in zip(http_candidates, probe_results):
            if isinstance(res, tuple):
                ok, reason = res
                if ok is False:
                    mark_login_expired(plat, reason)
                elif ok is True:
                    _touch_checked_timestamp(plat, sniff_ok=True)
                else:
                    if has_expired_profile_cookies(plat):
                        mark_login_expired(plat, "本地浏览器登录会话已超过有效期，请重新扫码登录")
                    else:
                        _touch_checked_timestamp(plat)

    return list_platforms()


_PERIODIC_SNIFF_TASK: Optional[asyncio.Task] = None
SNIFF_INTERVAL_SECONDS = 600  # 每 10 分钟（600 秒）自动嗅探一次


async def _periodic_sniff_loop(interval_seconds: int = SNIFF_INTERVAL_SECONDS) -> None:
    """冷启动时立即执行一次平台登录 Token 嗅探，随后后台每 10 分钟自动巡检一次。"""
    try:
        await asyncio.sleep(0.1)
        while True:
            try:
                await sniff_platforms()
            except Exception:
                pass
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        return


def start_periodic_sniff_scheduler(interval_seconds: int = SNIFF_INTERVAL_SECONDS) -> None:
    """启动后端每 10 分钟一次的平台登录凭证定时嗅探协程。"""
    global _PERIODIC_SNIFF_TASK
    if _PERIODIC_SNIFF_TASK is not None and not _PERIODIC_SNIFF_TASK.done():
        return
    try:
        loop = asyncio.get_running_loop()
        _PERIODIC_SNIFF_TASK = loop.create_task(_periodic_sniff_loop(interval_seconds))
    except RuntimeError:
        pass


async def stop_periodic_sniff_scheduler() -> None:
    """停止后端平台登录凭证定时嗅探协程。"""
    global _PERIODIC_SNIFF_TASK
    task = _PERIODIC_SNIFF_TASK
    _PERIODIC_SNIFF_TASK = None
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
