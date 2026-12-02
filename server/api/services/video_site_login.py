# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频站的浏览器登录态。

视频站不在 ``platform_auth`` 里按账号存 Cookie：它的登录态落在用来嗅探 /
下载的那个 Chromium profile 里（``browser_data/link_download_user_data_dir``），
下载时由 ``link_download`` 把整份 profile 的 Cookie 合并给 yt-dlp。这里只读
Cookies 库判断「有没有登录」，不启动浏览器，也不解密 Cookie 值。

读库失败（浏览器正占用 profile）必须与「库里没有登录 Cookie」分开：前者是
未知，保留上一次结论；只有确认读全了才能把标记消失判成过期，否则下载途中
会误报「登录已失效」。

各站登录 Cookie 名只登记仓库里能查到的：优酷以 ``P_pck_rm`` / ``P_sck`` 为判据
（``ctoken`` 游客 profile 里也有，``P_gck``、``disrd``、``__puus``、``login_index``
游客态就会下发，都不能当登录）；其余站点没有可靠
来源的名字不猜，改为在用户点开登录窗口时记录一份 Cookie 名基线，登录完成后
把新增的名字记为标记。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import paths

from . import notifications

STORE_FILENAME = "video_site_login.json"
# 基线只用于识别「这次登录新写入的 Cookie」，放太久会把日常浏览的 Cookie 也算进去
BASELINE_TTL = 30 * 60
# 浏览器内存里确认登录后，给磁盘快照一个落盘窗口；期内旧快照不许翻回「已失效」
LIVE_LOGIN_TTL = 2 * 60

# 优酷官方 Cookie 政策把 ctoken / P_pck_rm / P_sck 记为「识别登录状态」的账号信息，
# 但实测全新的游客 profile 打开 v.youku.com 也会下发 ctoken，P_gck、disrd、__puus、
# login_index 更是游客就有。只有 P_pck_rm / P_sck 在登录后才出现，用它们当判据，
# 否则会把游客报成已登录。下载侧共用这一份名单。
YOUKU_LOGIN_COOKIES: Tuple[str, ...] = ("P_pck_rm", "P_sck")

VIDEO_SITES: Dict[str, Dict[str, Any]] = {
    "qq": {
        "domain": "v.qq.com",
        "cookie_domain": "qq.com",
        "url": "https://v.qq.com/",
        "login": True,
        "markers": (),
    },
    "youku": {
        "domain": "youku.com",
        "cookie_domain": "youku.com",
        "url": "https://www.youku.com/",
        "login": True,
        "markers": YOUKU_LOGIN_COOKIES,
    },
    "iqiyi": {
        "domain": "iqiyi.com",
        "cookie_domain": "iqiyi.com",
        "url": "https://www.iqiyi.com/",
        "login": True,
        "markers": (),
    },
    "mgtv": {
        "domain": "mgtv.com",
        "cookie_domain": "mgtv.com",
        "url": "https://www.mgtv.com/",
        "login": True,
        "markers": (),
    },
    "migu": {
        "domain": "miguvideo.com",
        "cookie_domain": "miguvideo.com",
        "url": "https://www.miguvideo.com/",
        "login": True,
        "markers": (),
    },
    "sohu": {
        "domain": "sohu.com",
        "cookie_domain": "sohu.com",
        "url": "https://tv.sohu.com/",
        "login": True,
        "markers": (),
    },
    # 红果走匿名协议客户端，没有网页登录这回事
    "hongguo": {
        "domain": "",
        "cookie_domain": "",
        "url": "",
        "login": False,
        "markers": (),
    },
}

_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store_path() -> Path:
    return paths.RUNTIME_DIR / STORE_FILENAME


def _read_store() -> Dict[str, Any]:
    path = _store_path()
    try:
        if path.is_file():
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return payload
    except Exception:
        pass
    return {}


def _write_store(store: Dict[str, Any]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _profile_dirs() -> List[Path]:
    """嗅探浏览器与采集浏览器的 profile 根目录（Cookies 库在 Default/ 下）。"""
    roots: List[Path] = [paths.BROWSER_DATA_DIR / "link_download_user_data_dir"]
    roots.extend(sorted(paths.BROWSER_DATA_DIR.glob("cdp_*_user_data_dir")))
    return [item for item in roots if item.is_dir()]


def _cookie_db_paths(profile: Path) -> List[Path]:
    return [
        profile / "Default" / "Network" / "Cookies",
        profile / "Default" / "Cookies",
        profile / "Network" / "Cookies",
        profile / "Cookies",
    ]


def _now_chrome_us() -> int:
    return int((time.time() + 11644473600) * 1_000_000)


def _domain_matches(host: str, domain: str) -> bool:
    host = host.lstrip(".").lower()
    domain = domain.lower()
    return bool(host) and (host == domain or host.endswith("." + domain))


def _read_cookie_rows(cookie_db: Path) -> Optional[List[Tuple[str, str, int]]]:
    """读一个 Cookies 库；读不开返回 None。

    Windows 上 Chromium 占用 profile 时不共享 Cookies 库的读句柄，只读打开
    直接报 ``unable to open database file``（连原始文件读取都是 Permission
    denied），拷贝也拷贝不出来。这表示「读不到」，不是「没有 Cookie」。
    """
    try:
        conn = sqlite3.connect(f"file:{cookie_db}?mode=ro", uri=True, timeout=0.5)
        try:
            return conn.execute(
                "SELECT host_key, name, expires_utc FROM cookies"
            ).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - 库被占用/损坏都按「这次读不到」处理
        return None


def _site_cookie_names(domain: str) -> Tuple[Set[str], bool]:
    """读所有 profile 的 Cookies 库，返回（未过期名字集合, 是否读全）。

    ``complete`` 为 False 表示至少有一个库存在但读不开（浏览器正使用该
    profile），此时名字集合可能缺项，不能据此判定登录失效。
    """
    names: Set[str] = set()
    complete = True
    if not domain:
        return names, complete
    cutoff = _now_chrome_us()
    for profile in _profile_dirs():
        for cookie_db in _cookie_db_paths(profile):
            if not cookie_db.is_file() or cookie_db.stat().st_size == 0:
                continue
            rows = _read_cookie_rows(cookie_db)
            if rows is None:
                complete = False
                continue
            for host, name, expires in rows:
                if not _domain_matches(str(host or ""), domain):
                    continue
                if expires and int(expires) <= cutoff:
                    continue
                if name:
                    names.add(str(name))
    return names, complete


def _all_site_cookie_names(platform: str) -> Tuple[Set[str], bool]:
    meta = VIDEO_SITES.get(platform) or {}
    return _site_cookie_names(str(meta.get("cookie_domain") or ""))


def site_url(platform: str) -> str:
    return str((VIDEO_SITES.get(platform) or {}).get("url") or "")


def supports_browser_login(platform: str) -> bool:
    return bool((VIDEO_SITES.get(platform) or {}).get("login"))


def platform_for_url(url: str) -> str:
    """按登录页域名认视频站；认不出返回空串。"""
    target = (url or "").strip().lower()
    if not target:
        return ""
    for platform, meta in VIDEO_SITES.items():
        domain = str(meta.get("domain") or "")
        if domain and domain in target:
            return platform
    return ""


def mark_opened(platform: str) -> None:
    """打开登录窗口前记下当前 Cookie 名，登录完成后用来识别新增的登录 Cookie。"""
    if platform not in VIDEO_SITES or not supports_browser_login(platform):
        return
    names, complete = _all_site_cookie_names(platform)
    with _LOCK:
        store = _read_store()
        record = store.get(platform) if isinstance(store.get(platform), dict) else {}
        # 读不全时留空基线：宁可这次不学习，也不能把已有 Cookie 全记成登录标记
        record["baseline"] = sorted(names) if complete else None
        record["opened_at"] = _now()
        store[platform] = record
        _write_store(store)


def record_live_login(platform: str, marker: str) -> None:
    """登录窗口还占着 Cookies 库时，用浏览器内存里的 Cookie 先确认登录。

    桌面浏览器运行期间会独占 Cookies 库（连只读打开都报 Permission denied），
    磁盘校验只能等下一条；这一步让「刚扫码成功」立即生效，不必关窗口。
    """
    meta = VIDEO_SITES.get(platform) or {}
    markers = set(meta.get("markers") or ())
    if marker not in markers:
        return
    now = _now()
    with _LOCK:
        store = _read_store()
        record = store.get(platform) if isinstance(store.get(platform), dict) else {}
        record.update(
            {
                "state": "saved",
                "ever_logged_in": True,
                "last_marker": marker,
                "criteria": sorted(markers),
                "checked_at": now,
                "source": "browser",
                "live_at": time.time(),
            }
        )
        record.pop("baseline", None)
        record.pop("opened_at", None)
        store[platform] = record
        _write_store(store)


def _baseline_age_seconds(record: Dict[str, Any]) -> float:
    raw = str(record.get("opened_at") or "").strip()
    if not raw:
        return float("inf")
    try:
        opened = datetime.fromisoformat(raw)
    except ValueError:
        return float("inf")
    if opened.tzinfo is None:
        opened = opened.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - opened).total_seconds())


def check(platform: str) -> Dict[str, Any]:
    """返回视频站的浏览器登录态（saved / expired / missing / not_required）。"""
    meta = VIDEO_SITES.get(platform)
    if meta is None:
        raise ValueError(f"不是视频站平台：{platform}")
    if not meta.get("login"):
        return {
            "state": "not_required",
            "checked_at": _now(),
            "reason": "",
            "source": "",
            "profile_logged_in": None,
            "ever_logged_in": False,
        }

    names, complete = _all_site_cookie_names(platform)
    now = _now()
    state = "missing"
    reason = ""
    source = ""
    profile_logged_in: Optional[bool] = None

    expired_transition = False
    with _LOCK:
        store = _read_store()
        record = store.get(platform) if isinstance(store.get(platform), dict) else {}
        previous_state = str(record.get("state") or "")
        explicit = set(meta.get("markers") or ())
        stored = set(record.get("markers") or ())
        ever = bool(record.get("ever_logged_in"))
        if explicit:
            last_marker = str(record.get("last_marker") or "")
            if ever and last_marker not in explicit:
                # 「登录过」必须能追到当前判据下的某个具体 Cookie；旧版本按
                # 游客 Cookie 写下的记录没有这个凭据，一律作废，否则游客态
                # 会被报成「登录已过期」。
                record["ever_logged_in"] = ever = False
                record.pop("last_marker", None)
            record["criteria"] = sorted(explicit)
            # 已知站点以登记名为准；历史版本按游客 Cookie 学到的标记要作废，
            # 否则改了判据仍会被旧标记判成已登录。
            if stored - explicit:
                stored &= explicit
                record["markers"] = sorted(stored)
            markers = explicit
        else:
            markers = stored

        # 打开过登录窗口：把基线之后新出现的 Cookie 记成登录标记。
        # 已知站点已有权威判据，不再学习，免得把游客 Cookie 记进去。
        baseline = record.get("baseline")
        if baseline is not None:
            if _baseline_age_seconds(record) > BASELINE_TTL:
                record.pop("baseline", None)
                record.pop("opened_at", None)
            elif complete and not explicit:
                learned = names - {str(item) for item in baseline}
                if learned:
                    markers.update(learned)
                    record["markers"] = sorted(markers)
                    record["ever_logged_in"] = ever = True
                    record.pop("baseline", None)
                    record.pop("opened_at", None)
            elif complete:
                record.pop("baseline", None)
                record.pop("opened_at", None)
            # 读不全时基线留到下次；现在学出来的「新增」可能只是没读到
        elif "opened_at" in record:
            record.pop("opened_at", None)

        if markers:
            present = bool(names & markers)
            profile_logged_in = present
            live_at = float(record.get("live_at") or 0)
            live_recent = bool(live_at) and time.time() - live_at <= LIVE_LOGIN_TTL
            if present:
                state = "saved"
                source = "browser"
                ever = record["ever_logged_in"] = True
                record["last_marker"] = sorted(names & markers)[0]
                record.pop("live_at", None)
            elif not complete:
                # 库被正在运行的浏览器占着，读到的名字不完整。保留上次结论，
                # 不能把「读不到」当成「登录失效」，否则下载途中会误报过期。
                # 但「上次结论」只在当前判据下确实登录过时才可信：旧版本按
                # 游客 Cookie 写下的 expired 没有这个凭据，不能一直沿用。
                state = previous_state if ever and previous_state in ("saved", "expired") else "missing"
                source = "browser" if state != "missing" else ""
                profile_logged_in = None
            elif live_recent:
                # 浏览器内存里刚确认过登录，磁盘可能还没落盘（或落在另一个
                # 上下文），短窗口内别用旧快照把它翻回「已失效」。
                state = "saved"
                source = "browser"
                profile_logged_in = None
            elif ever:
                state = "expired"
                source = "browser"
                record.pop("live_at", None)
            # 从未登录过（没有任何标记命中历史）时保持 missing
        else:
            # 没有已知标记、也没有可学习的基线：只能确认没有一次被记录过的登录
            profile_logged_in = False if complete and names else None

        record["checked_at"] = now
        record["state"] = state
        record["ever_logged_in"] = ever
        store[platform] = record
        _write_store(store)
        expired_transition = state == "expired" and previous_state == "saved"

    if expired_transition:
        notifications.emit(
            type="platform.login_expired",
            category="account",
            level="warn",
            title_key="notification.platformLoginExpired.title",
            title_params={"platform": platform},
            body_key="notification.platformLoginExpired.body",
            body_params={"platform": platform},
            dedupe_key=f"platform:{platform}:login_expired:{now}",
            action={"kind": "platform_login", "ref": platform},
            origin="system",
            toast=True,
        )

    return {
        "state": state,
        "checked_at": now,
        "reason": reason,
        "source": source,
        "profile_logged_in": profile_logged_in,
        "ever_logged_in": ever,
    }


def public(platform: str) -> Dict[str, Any]:
    """给平台配置列表 / 单平台接口用的字段。"""
    meta = VIDEO_SITES.get(platform) or {}
    result = check(platform)
    return {
        "state": result["state"],
        "checked_at": result["checked_at"],
        "expired_reason": result["reason"],
        "source": result["source"],
        "profile_logged_in": result["profile_logged_in"],
        "login_method": "browser" if meta.get("login") else "none",
        "supports_browser_login": bool(meta.get("login")),
        "login_url": str(meta.get("url") or ""),
    }
