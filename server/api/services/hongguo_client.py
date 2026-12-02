# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""红果短剧匿名协议客户端。

匿名设备注册 → 签名请求 → 搜索 / 剧集详情 / 播放模型，全程不登录、
不携带任何账号凭据。设备档案落盘 ``.runtime/hongguo_profile.json``，
一次注册长期复用。加密剧集的内容密钥按官方播放器的方式从模型自带的
包装材料（encrypt_info.spade_a）本地还原，只用于下载自己有权播放的
内容；密钥从不写日志、不落盘。

协议细节参考 beilunyang/openhongguo（Go，2026-10-24 线上验证）。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import struct
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from paths import RUNTIME_DIR

from .hongguo_sign import sign_playback, sign_playback_v5, sign_request

# ---------------------------------------------------------------- 应用常量

API_HOST = "https://api5-normal-sinfonlinea.fqnovel.com"
REGISTER_HOST = "https://log5-applog-lq.fqnovel.com"
PATH_REGISTER = "/service/2/device_register/"
PATH_SEARCH = "/reading/bookapi/search/tab/v"
PATH_SERIES = "/novel/player/video_detail/v1/"
PATH_PLAYBACK = "/novel/player/video_model/v1/"
# V5 播放接口：2026-11-23 起旧接口对匿名设备返回空响应，播放走这条
PATH_PLAYBACK_V5 = "/novel/player/multi_video_model/player/v1"

PACKAGE = "com.phoenix.read"
VERSION_NAME = "7.3.9.32"
VERSION_CODE = "73932"
PLAYBACK_VERSION_NAME = "7.4.3.32"
PLAYBACK_VERSION_CODE = "74332"
AID = "8662"
APP_NAME = "novelread"

SEARCH_TAB_SHORT_PLAY = "11"

# 降级设备自动换新的冷却时间：正常无剧集的搜索也可能命中书籍卡，
# 冷却期避免连续查询各注册一台设备。
SEARCH_RECOVER_COOLDOWN = 600
# 播放两条通道都失败后的换设备冷却：避免一批剧集连续换设备
PLAYBACK_RECOVER_COOLDOWN = 600

PROFILE_PATH = RUNTIME_DIR / "hongguo_profile.json"

# 默认机型：Xiaomi 14（Android 14，小米商店渠道）
DEVICE = {
    "brand": "Xiaomi",
    "model": "23127PN0CC",
    "os_version": "14",
    "os_api": 34,
    "build": "UKQ1.230804.001",
    "resolution": "1200*2670",
    "dpi": 460,
    "channel": "xiaomi_8662_64",
}

_CRONET = "Cronet/TTNetVersion:8d40f833 2026-03-03 QuicVersion:21ac1950 2025-11-18"


def user_agent(device: Dict[str, Any], version_code: str = VERSION_CODE) -> str:
    return (
        f"{PACKAGE}/{version_code} (Linux; U; Android {device['os_version']}; zh_CN; "
        f"{device['model']}; Build/{device['build']}; {_CRONET})"
    )


class HongguoError(Exception):
    """红果接口层错误，message 可直接展示。"""


class _PlaybackRouteUnavailable(HongguoError):
    """播放通道空响应或 404/405：换下一条通道。"""


# ---------------------------------------------------------------- tt-data 信封

_TT_CONSTANT = bytes.fromhex(
    "4dd4c2e6b83162090e52b3c7a6733ba41cb2462b829ab58a196b39db57177524"
    "f49baf7f08e8d68d26a72e37c1a95a2f1f05a51892aef2949732b62a38aadd58"
)
_TT_PREFIX = bytes.fromhex("3176c9b6d71579d7e82179c9e7cbde787b54d541bad3b15f2e8fed92293fa25a")


def tt_encrypt(data: bytes) -> bytes:
    """注册请求体的 tt-data 信封：sha512 校验头 + AES-128-CBC。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    prefix_hash = hashlib.sha512(_TT_PREFIX).digest()
    key_iv = hashlib.sha512(prefix_hash + _TT_CONSTANT).digest()
    digest = hashlib.sha512(data).digest()
    plain = digest + data
    padding = 16 - len(plain) % 16
    plain += bytes([padding]) * padding
    encryptor = Cipher(algorithms.AES(key_iv[:16]), modes.CBC(key_iv[16:32])).encryptor()
    encrypted = encryptor.update(plain) + encryptor.finalize()
    return b"\x74\x63\x05\x10\x00\x00" + _TT_PREFIX + encrypted


def _gzip_envelope(data: bytes, mtime: int) -> bytes:
    """Go compress/gzip(DefaultCompression, OS=255, XFL=0) 的字节级等价。"""
    compressor = zlib.compressobj(6, zlib.DEFLATED, -15)
    body = compressor.compress(data) + compressor.flush()
    crc = zlib.crc32(data) & 0xFFFFFFFF
    return (
        b"\x1f\x8b\x08\x00"
        + struct.pack("<I", mtime & 0xFFFFFFFF)
        + b"\x00\xff"
        + body
        + struct.pack("<II", crc, len(data) & 0xFFFFFFFF)
    )


# ---------------------------------------------------------------- 注册请求体

_HEADER_ORDER = [
    "display_name", "update_version_code", "manifest_version_code", "app_version_minor",
    "aid", "channel", "package", "app_version", "version_code", "os", "os_version", "os_api",
    "device_model", "device_brand", "device_manufacturer", "cpu_abi", "language", "timezone",
    "access", "region", "tz_name", "tz_offset", "cdid", "openudid", "clientudid", "ipv6_list",
    "sim_serial_number", "oaid", "oaid_may_support", "req_id", "device_platform", "guest_mode",
    "is_system_app", "sdk_flavor", "device_id", "install_id",
]


def _bootstrap_oaid(oaid_id: str, issued_at_ms: int) -> Dict[str, Any]:
    # Go json.Marshal(map) 按键字母序输出，这里保持一致
    return {
        "hw_id_version_code": "0",
        "id": oaid_id,
        "is_track_limited": "false",
        "query_times": "1",
        "req_id": oaid_id,
        "take_ms": "6",
        "time": str(issued_at_ms),
    }


def _register_header(identity: Dict[str, str], now_ms: int) -> Dict[str, Any]:
    from collections import OrderedDict

    d = DEVICE
    header = OrderedDict()
    ordered = {
        "display_name": "红果免费短剧",
        "update_version_code": 73932,
        "manifest_version_code": 73932,
        "app_version_minor": VERSION_NAME,
        "aid": 8662,
        "channel": d["channel"],
        "package": PACKAGE,
        "app_version": VERSION_NAME,
        "version_code": 73932,
        "os": "Android",
        "os_version": d["os_version"],
        "os_api": d["os_api"],
        "device_model": d["model"],
        "device_brand": d["brand"],
        "device_manufacturer": d["brand"],
        "cpu_abi": "arm64-v8a",
        "language": "zh",
        "timezone": 8,
        "access": "wifi",
        "region": "CN",
        "tz_name": "Asia/Shanghai",
        "tz_offset": 28800,
        "cdid": identity["cdid"],
        "openudid": identity["openudid"],
        "clientudid": identity["clientudid"],
        "ipv6_list": [],
        "sim_serial_number": [],
        "oaid": _bootstrap_oaid(identity["oaid"], now_ms - 200),
        "oaid_may_support": True,
        "req_id": identity["req_id"],
        "device_platform": "android",
        "guest_mode": 0,
        "is_system_app": 0,
        "sdk_flavor": "china",
        "device_id": "0",
        "install_id": "0",
    }
    for key in _HEADER_ORDER:
        header[key] = ordered[key]
    return header


def build_register_body(identity: Dict[str, str], now_ms: int) -> bytes:
    """gzip 压缩后的 ss_app_log 信封，再套 tt-data。"""
    header_json = json.dumps(
        _register_header(identity, now_ms),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    payload = (
        '{"magic_tag":"ss_app_log","header":' + header_json
        + ',"_gen_time":' + str(now_ms) + "}"
    ).encode("utf-8")
    gz = _gzip_envelope(payload, now_ms // 1000)
    return tt_encrypt(gz)


# ---------------------------------------------------------------- 设备档案


def _new_identity() -> Dict[str, str]:
    return {
        "cdid": str(uuid.uuid4()),
        "openudid": uuid.uuid4().hex[:16],
        "clientudid": str(uuid.uuid4()),
        "oaid": str(uuid.uuid4()),
        "req_id": str(uuid.uuid4()),
    }


def _device_query_pairs(identity: Dict[str, Any]) -> List[Tuple[str, str]]:
    """签名的设备参数，顺序是签名的一部分。"""
    return [
        ("iid", identity["install_id_str"]),
        ("device_id", identity["device_id_str"]),
        ("ac", "wifi"),
        ("channel", DEVICE["channel"]),
        ("aid", AID),
        ("app_name", APP_NAME),
        ("cdid", identity["cdid"]),
        ("version_code", VERSION_CODE),
        ("version_name", VERSION_NAME),
        ("device_platform", "android"),
        ("os", "android"),
        ("ssmix", "a"),
        ("device_type", DEVICE["model"]),
        ("device_brand", DEVICE["brand"]),
        ("language", "zh"),
        ("os_api", str(DEVICE["os_api"])),
        ("os_version", DEVICE["os_version"]),
        ("manifest_version_code", VERSION_CODE),
        ("resolution", DEVICE["resolution"]),
        ("dpi", str(DEVICE["dpi"])),
        ("update_version_code", VERSION_CODE),
        ("host_abi", "arm64-v8a"),
        ("dragon_device_type", "phone"),
        ("pv_player", VERSION_CODE),
        ("compliance_status", "0"),
        ("need_personal_recommend", "1"),
        ("player_so_load", "1"),
        ("is_android_pad_screen", "0"),
        ("openudid", identity["openudid"]),
    ]


def _search_pairs(identity: Dict[str, Any], keyword: str, count: int, offset: int) -> List[Tuple[str, str]]:
    return _device_query_pairs(identity) + [
        ("query", keyword),
        ("tab_type", SEARCH_TAB_SHORT_PLAY),
        ("count", str(count)),
        ("offset", str(offset)),
        ("use_correct", "true"),
        ("bookshelf_search_plan", "4"),
        ("search_source", "1"),
        ("tab_name", "feed"),
        ("bookstore_tab", "16"),
        ("user_is_login", "0"),
    ]


def _series_body(series_id: str, from_video_id: str = "") -> bytes:
    return json.dumps(
        {
            "biz_param": {
                "caller_scene": "single_col",
                "detail_page_version": 0,
                "from_video_id": from_video_id,
                "need_all_video_definition": False,
                "need_mp4_align": False,
                "source": 4,
                "video_id_type": 0 if (from_video_id and not series_id) else 1,
            },
            "series_id": series_id,
        },
        separators=(",", ":"),
    ).encode("utf-8")


def _playback_body(episode_id: str) -> bytes:
    return json.dumps(
        {
            "biz_param": {
                "need_all_video_definition": True,
                "video_id_type": 0,
                "video_platform": 3,
            },
            "video_id": episode_id,
        },
        separators=(",", ":"),
    ).encode("utf-8")


def _playback_v5_pairs(identity: Dict[str, Any]) -> List[Tuple[str, str]]:
    """V5 播放 query，顺序与 7.4.3.32 客户端抓包一致（顺序是签名的一部分）。"""
    return [
        ("device_platform", "android"),
        ("os", "android"),
        ("ssmix", "a"),
        ("_rticket", ""),
        ("cdid", identity["cdid"]),
        ("channel", DEVICE["channel"]),
        ("aid", AID),
        ("app_name", APP_NAME),
        ("version_code", PLAYBACK_VERSION_CODE),
        ("version_name", PLAYBACK_VERSION_NAME),
        ("manifest_version_code", PLAYBACK_VERSION_CODE),
        ("update_version_code", PLAYBACK_VERSION_CODE),
        ("resolution", DEVICE["resolution"]),
        ("dpi", str(DEVICE["dpi"])),
        ("device_type", DEVICE["model"]),
        ("device_brand", DEVICE["brand"]),
        ("language", "zh"),
        ("os_api", str(DEVICE["os_api"])),
        ("os_version", DEVICE["os_version"]),
        ("ac", "wifi"),
        ("host_abi", "arm64-v8a"),
        ("dragon_device_type", "phone"),
        ("pv_player", PLAYBACK_VERSION_CODE),
        ("compliance_status", "0"),
        ("need_personal_recommend", "1"),
        ("player_so_load", "1"),
        ("is_android_pad_screen", "0"),
        ("iid", identity["install_id_str"]),
        ("device_id", identity["device_id_str"]),
    ]


def _playback_v5_body(episode_id: str) -> bytes:
    """V5 播放请求体（gzip）。签名与发送必须用同一份压缩后的字节。

    device_level 固定 1：App 传 3 会让服务端把 1080p 以下换成 ffmpeg 解不了的
    bytevc2 码流（2026-11-18 上游实测）。
    """
    payload = {
        "biz_param": {
            "detail_page_version": 0,
            "device_level": 1,
            "disable_digg_stat": False,
            "disable_video_relate_book": False,
            "need_all_video_definition": True,
            "need_mp4_align": False,
            "use_os_player": False,
            "use_server_dns": False,
            "video_platform": 1024,
        },
        "mixed_video_id_map": {"1004": [episode_id]},
        "dr_scene": "player",
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return _gzip_envelope(raw, 0)


# ---------------------------------------------------------------- 响应解析


def _flex_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _parse_search(raw: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], bool]:
    """返回 (items, has_more)。item: {id,title,description,cover,episode_count}"""
    code = _flex_str(raw.get("code"))
    if code not in ("", "0"):
        raise HongguoError(f"搜索失败（code {code}）")
    items: List[Dict[str, Any]] = []
    has_more = False
    # 实测（2026-10-31）：search_tabs 在响应顶层，不在 data 下
    for tab in raw.get("search_tabs") or []:
        if str(tab.get("tab_type")) != SEARCH_TAB_SHORT_PLAY:
            continue
        has_more = bool(tab.get("has_more"))
        for row in tab.get("data") or []:
            video_rows = row.get("video_data") or []
            if isinstance(video_rows, dict):
                video_rows = [video_rows]
            for v in video_rows:
                detail = v.get("video_detail") or {}
                item_id = _flex_str(v.get("series_id"))
                title = (detail.get("series_title") or "").strip()
                if item_id and title:
                    items.append(
                        {
                            "id": item_id,
                            "title": title,
                            "description": (detail.get("series_intro") or "").strip(),
                            "cover": (detail.get("series_cover") or "").strip(),
                            "episode_count": int(detail.get("episode_cnt") or 0),
                        }
                    )
                    continue
                for card in detail.get("video_detail_list") or []:
                    cid = _flex_str(card.get("series_id_str")) or _flex_str(card.get("series_id"))
                    ctitle = (card.get("series_title") or "").strip()
                    if cid and ctitle:
                        items.append(
                            {
                                "id": cid,
                                "title": ctitle,
                                "description": (card.get("series_intro") or "").strip(),
                                "cover": (card.get("series_cover") or "").strip(),
                                "episode_count": int(card.get("episode_cnt") or 0),
                            }
                        )
    return items, has_more


_TITLE_NOISE = " \t\r\n：:·•—-_《》（）()【】[]"


def _normalize_title(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch not in _TITLE_NOISE)


def _as_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return []


def _search_degraded(raw: Dict[str, Any], keyword: str) -> bool:
    """识别被红果降级的匿名设备：搜索标题时只回同名书籍卡 + 推荐流，
    没有任何剧集标题包含关键词（正常设备会直接返回剧集卡片）。"""
    key = _normalize_title(keyword)
    if len(key) < 2:
        return False
    tab = next(
        (
            t
            for t in raw.get("search_tabs") or []
            if str(t.get("tab_type")) == SEARCH_TAB_SHORT_PLAY
        ),
        None,
    )
    if tab is None:
        return False
    book_hit = False
    for row in tab.get("data") or []:
        for book in _as_list(row.get("book_data")):
            name = _normalize_title(_flex_str(book.get("book_name")))
            if name and (key in name or name in key):
                book_hit = True
        for video in _as_list(row.get("video_data")):
            detail = video.get("video_detail") or {}
            titles = [detail.get("series_title")]
            for card in detail.get("video_detail_list") or []:
                titles.append(card.get("series_title"))
            for title in titles:
                if key in _normalize_title(_flex_str(title)):
                    return False
    return book_hit


def _parse_series(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    code = _flex_str(raw.get("code"))
    if code not in ("", "0"):
        raise HongguoError(f"剧集详情失败（code {code}）")
    payload = raw.get("data") or {}
    v = payload.get("video_data") or {}
    series_id = _flex_str(v.get("series_id_str")) or _flex_str(v.get("series_id"))
    title = (v.get("series_title") or "").strip()
    if not series_id or not title:
        raise HongguoError("剧集详情缺少 id 或标题")
    intro = (v.get("series_intro") or "").strip()
    episodes: List[Dict[str, Any]] = []
    rows = v.get("video_list") or []
    shift = 1 if rows and int(rows[0].get("vid_index") or 0) == 0 else 0
    titles = [(e.get("title") or "").strip() for e in rows]
    shared_title = len(rows) > 1 and all(t == titles[0] for t in titles[1:])
    for e in rows:
        eid = _flex_str(e.get("vid"))
        if not eid:
            raise HongguoError("剧集里有一集缺少 vid")
        number = int(e.get("vid_index") or 0) + shift
        raw_title = (e.get("title") or "").strip()
        if not raw_title or raw_title == intro or (shared_title and raw_title == titles[0]):
            raw_title = f"第{number}集"
        cover = (e.get("episode_cover") or e.get("cover") or "").strip()
        episodes.append(
            {
                "id": eid,
                "number": number,
                "title": raw_title,
                "duration": int(e.get("duration") or 0),
                "cover": cover,
                "playable": not bool(e.get("disable_play")),
            }
        )
    series = {
        "id": series_id,
        "title": title,
        "description": intro,
        "cover": (v.get("series_cover") or "").strip(),
        "episode_count": int(v.get("episode_cnt") or 0) or len(episodes),
        # 无季后缀的主条目也靠这个判断要不要继续找后面的季
        "is_multi_season": _truthy(v.get("is_multi_season")),
    }
    return series, episodes


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip() not in ("", "0", "false", "null")
    return False


def _item_protected(item: Dict[str, Any]) -> Tuple[bool, str]:
    method = (item.get("encryption_method") or "").strip()
    info = item.get("encrypt_info")
    if isinstance(info, dict):
        if not method:
            method = (info.get("encryption_method") or "").strip()
        if info.get("encrypt") or method or info.get("kid") or info.get("spade_a"):
            return True, method
    elif isinstance(info, str) and info.strip():
        return True, method
    if item.get("gear_des_key") or item.get("spade_a") or item.get("kid") or method:
        return True, method
    if _truthy(item.get("encrypt")):
        return True, method
    check = item.get("check_info")
    if check not in (None, "", {}, []):
        return True, method
    return False, method


def _wrapped_key(item: Dict[str, Any]) -> str:
    info = item.get("encrypt_info")
    if isinstance(info, dict):
        key = (info.get("spade_a") or "").strip()
        if key:
            return key
    return (item.get("spade_a") or "").strip()


def _meta(item: Dict[str, Any], key: str, cast=int) -> Any:
    value = (item.get("video_meta") or {}).get(key)
    if value in (None, ""):
        value = item.get(key)
    if value in (None, ""):
        return None if cast is not int else 0
    try:
        return cast(value) if cast is not str else str(value)
    except (TypeError, ValueError):
        return None if cast is not int else 0


def _playback_entry(data: Dict[str, Any], episode_id: str) -> Dict[str, Any]:
    """V5 把模型按 1004 分组、再按剧集 id 嵌套；旧接口直接给 data.video_model。"""
    entry = data
    group = data.get("1004")
    if isinstance(group, dict):
        entry = group
    if "video_model" not in entry:
        row = entry.get(episode_id)
        entry = row if isinstance(row, dict) else {}
    return entry


def _parse_playback(raw: Dict[str, Any], episode_id: str) -> Dict[str, Any]:
    code = _flex_str(raw.get("code"))
    if code not in ("", "0"):
        raise HongguoError(f"播放模型失败（code {code}）")
    data = raw.get("data") or {}
    model_raw = _playback_entry(data, episode_id).get("video_model")
    if isinstance(model_raw, str):
        model_raw = json.loads(model_raw) if model_raw.strip() else None
    if not isinstance(model_raw, dict):
        raise HongguoError("播放模型缺失")
    items: List[Dict[str, Any]] = []
    video_list = model_raw.get("video_list")
    if isinstance(video_list, dict):
        entries = [video_list[k] for k in sorted(video_list.keys())]
    elif isinstance(video_list, list):
        entries = video_list
    else:
        entries = []
    audio_url = ""
    if entries:
        items = [e for e in entries if isinstance(e, dict)]
    else:
        dynamic = model_raw.get("dynamic_video") or {}
        for e in dynamic.get("dynamic_video_list") or []:
            if isinstance(e, dict):
                items.append(e)
        tracks = dynamic.get("dynamic_audio_list") or []
        if tracks and isinstance(tracks[0], dict):
            audio_url = (tracks[0].get("main_url") or "").strip()
    streams: List[Dict[str, Any]] = []
    key_material = ""
    protected_count = 0
    for item in items:
        url = (item.get("main_url") or "").strip()
        if not url:
            continue
        is_protected, method = _item_protected(item)
        if is_protected:
            protected_count += 1
        if not key_material:
            key_material = _wrapped_key(item)
        streams.append(
            {
                "definition": _meta(item, "definition", str) or "",
                "quality": _meta(item, "quality", str) or "",
                "codec": _meta(item, "codec", str) or "",
                "width": _meta(item, "vwidth", int) or 0,
                "height": _meta(item, "vheight", int) or 0,
                "bitrate": _meta(item, "bitrate", int) or 0,
                "size": _meta(item, "size", int) or 0,
                "url": url,
                "backup_url": ((item.get("backup_url") or item.get("backup_url_1")) or "").strip(),
                "hls": _truthy(item.get("hls")) or bool((item.get("m3u8") or "").strip()),
                "dash": (item.get("vtype") or (item.get("video_meta") or {}).get("vtype") or "").strip().lower() == "dash",
                "protected": is_protected,
                "encryption": method,
            }
        )
    if not streams:
        raise HongguoError("没有可用的播放地址")
    return {
        "episode_id": episode_id,
        "video_id": _flex_str(model_raw.get("video_id")),
        "media_type": (model_raw.get("media_type") or "").strip(),
        "duration_seconds": int(float(model_raw.get("video_duration") or 0) + 0.5),
        "expires_at": int(model_raw.get("url_expire") or 0),
        "audio_url": audio_url,
        "key_material": key_material,
        "protected": protected_count == len(streams),
        "streams": streams,
    }


# ---------------------------------------------------------------- 内容密钥还原


def _hex_digit(c: int) -> int:
    if 48 <= c <= 57:
        return c - 48
    if 97 <= c <= 102:
        return c - 87 + 10
    if 65 <= c <= 70:
        return c - 55 + 10
    return -1


def _popcount32(v: int) -> int:
    return bin(v & 0xFFFFFFFF).count("1")


def _scramble(buf: bytearray, v2: bool) -> None:
    if v2:
        last = len(buf) - 1
        for i in range(0, len(buf) - 1, 2):
            buf[i], buf[i + 1] = buf[i + 1], buf[i]
            if i == last - 2:
                break
    prev, cur = 0x55, 0xFA
    for i in range(len(buf)):
        b = buf[i]
        term = -(0x15 + _popcount32(i))
        if i % 2 == 0:
            if v2:
                buf[i] = ((cur ^ b) - prev + term) & 255
            else:
                buf[i] = (term + (cur ^ b)) & 255
            cur = b
        else:
            if v2:
                buf[i] = ((prev ^ b) - prev + term) & 255
            else:
                buf[i] = (term + (prev ^ b)) & 255
            prev = b


def derive_content_key(spade_a: str) -> Dict[str, str]:
    """从包装材料还原 CENC 内容密钥（ffmpeg -decryption_key 可用形式）。

    返回 {hex, version}；材料不可识别时抛 HongguoError。
    """
    try:
        raw = base64.b64decode(spade_a.strip())
    except Exception as exc:  # noqa: BLE001
        raise HongguoError("密钥材料不是合法的 base64") from exc
    if len(raw) < 4:
        raise HongguoError("密钥材料过短")
    marker = raw[0] ^ raw[1] ^ raw[2]
    prefix_len = marker - 0x30
    if prefix_len < 1 or prefix_len > len(raw):
        raise HongguoError("无法识别的密钥材料")
    out_len = len(raw) - marker + 0x2F
    if out_len < 2 or 1 + out_len > len(raw):
        raise HongguoError("无法识别的密钥材料")
    buf = bytearray(raw[1:1 + out_len])
    tail = len(raw) - prefix_len
    if tail - 2 < 0 or tail > len(raw):
        raise HongguoError("无法识别的密钥材料")
    b16, b14 = raw[tail - 2], raw[tail - 1]
    tag = bytearray(prefix_len)
    for i in range(prefix_len):
        if i + tail >= len(raw):
            raise HongguoError("无法识别的密钥材料")
        tag[i] = b14 ^ b16 ^ raw[i + tail]
    tag_text = tag.decode("latin-1")
    _scramble(buf, tag_text.startswith("app_v2") or tag_text.startswith("web_v2"))
    version_len = _hex_digit(buf[0])
    if version_len < 1 or version_len >= out_len:
        raise HongguoError("无法识别的密钥材料")
    key_len = out_len - version_len
    hex_key = bytes(buf[1:key_len]).decode("latin-1")
    if not hex_key or len(hex_key) % 2 != 0:
        raise HongguoError("无法识别的密钥材料")
    for ch in hex_key:
        if _hex_digit(ord(ch)) < 0:
            raise HongguoError("无法识别的密钥材料")
    return {"hex": hex_key.lower(), "version": bytes(buf[key_len:]).decode("latin-1")}


# ---------------------------------------------------------------- HTTP 客户端


class HongguoClient:
    """进程级单例：加载/注册匿名设备，然后发起签名请求。"""

    def __init__(self, profile_path: Path = PROFILE_PATH) -> None:
        self._profile_path = profile_path
        self._profile: Optional[Dict[str, Any]] = None
        self._lock = asyncio.Lock()
        self._reg_lock = threading.Lock()
        self._recover_lock = asyncio.Lock()
        self._playback_lock = asyncio.Lock()
        self._last_rotate_at = 0.0

    # -------------------------------------------------------------- 档案

    def _load_profile(self) -> Optional[Dict[str, Any]]:
        if self._profile is not None:
            return self._profile
        try:
            data = json.loads(self._profile_path.read_text("utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not data.get("device_id_str"):
            return None
        self._profile = data
        return self._profile

    def _save_profile(self) -> None:
        if self._profile is None:
            return
        self._profile_path.parent.mkdir(parents=True, exist_ok=True)
        self._profile_path.write_text(
            json.dumps(self._profile, ensure_ascii=False, indent=2), "utf-8"
        )

    def _register(self) -> Dict[str, Any]:
        with self._reg_lock:
            profile = self._load_profile()
            if profile and profile.get("device_id_str") and profile.get("ttreq"):
                return profile
            identity = _new_identity()
            now_ms = int(time.time() * 1000)
            body = build_register_body(identity, now_ms)
            query = f"req_id={identity['req_id']}&tt_data=a"
            headers = {
                "User-Agent": user_agent(DEVICE),
                "Content-Type": "application/octet-stream;tt-data=a",
                "log-encode-type": "gzip",
                "sdk-version": "2",
                "passport-sdk-version": "5051452",
                "x-vc-bdturing-sdk-version": "4.0.3.cn",
                "x-ss-dp": AID,
                "X-SS-STUB": hashlib.md5(body).hexdigest().upper(),
            }
            resp = requests.post(
                REGISTER_HOST + PATH_REGISTER + "?" + query,
                headers=headers,
                data=body,
                timeout=15,
            )
            if resp.status_code != 200:
                raise HongguoError(f"设备注册失败（HTTP {resp.status_code}）")
            env = resp.json()
            device_id = _flex_str(env.get("device_id_str"))
            install_id = _flex_str(env.get("install_id_str"))
            if not device_id or device_id == "0" or not install_id or install_id == "0":
                raise HongguoError("设备注册没有返回游客身份")
            cookies = resp.cookies.get_dict()
            profile = {
                **identity,
                "device_id_str": device_id,
                "install_id_str": install_id,
                "ttreq": cookies.get("ttreq", ""),
                "store_region": cookies.get("store-region", ""),
                "store_region_src": cookies.get("store-region-src", ""),
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "device": dict(DEVICE),
            }
            self._profile = profile
            self._save_profile()
            return profile

    async def ensure_profile(self) -> Dict[str, Any]:
        async with self._lock:
            profile = self._load_profile()
            if profile and profile.get("device_id_str") and profile.get("ttreq"):
                return profile
            return await asyncio.to_thread(self._register)

    # -------------------------------------------------------------- 请求

    def _guest_cookie(self, profile: Dict[str, Any]) -> str:
        return (
            "passport_csrf_token=; passport_csrf_token_default=; "
            f"store-region={profile.get('store_region', '')}; "
            f"store-region-src={profile.get('store_region_src', '')}; "
            f"install_id={profile['install_id_str']}; ttreq={profile.get('ttreq', '')}"
        )

    def _signed_headers(
        self, profile: Dict[str, Any], ticket_ms: int, sign_headers: Dict[str, str]
    ) -> Dict[str, str]:
        headers = dict(sign_headers)
        headers["User-Agent"] = user_agent(DEVICE)
        headers["x-ss-dp"] = AID
        headers["lc"] = "101"
        rand = int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF
        headers["x-reading-request"] = f"{ticket_ms}-{rand}"
        if profile.get("ttreq"):
            headers["Cookie"] = self._guest_cookie(profile)
        return headers

    def _check_payload(self, raw: Dict[str, Any], what: str) -> None:
        code = _flex_str(raw.get("code"))
        if code not in ("", "0"):
            raise HongguoError(f"{what}失败（code {code}）")

    async def _raw_request(
        self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes]
    ) -> bytes:
        def _run() -> bytes:
            resp = requests.request(method, url, headers=headers, data=body, timeout=20)
            if resp.status_code == 429:
                raise HongguoError("请求过于频繁，稍后再试")
            if resp.status_code in (401, 403):
                raise HongguoError("匿名访问被拒绝，请稍后重试")
            if resp.status_code != 200:
                raise HongguoError(f"红果接口返回 HTTP {resp.status_code}")
            return resp.content

        return await asyncio.to_thread(_run)

    async def _request(
        self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes]
    ) -> Dict[str, Any]:
        content = await self._raw_request(method, url, headers, body)
        try:
            return json.loads(content)
        except ValueError as exc:
            raise HongguoError("红果接口返回了无法解析的内容（HTTP 200，响应体不是 JSON）") from exc

    # -------------------------------------------------------------- 业务接口

    async def search(self, keyword: str, count: int = 20, offset: int = 0) -> Tuple[List[Dict[str, Any]], bool]:
        if not keyword.strip():
            raise HongguoError("搜索词不能为空")
        keyword = keyword.strip()
        count = max(1, count)
        offset = max(0, offset)
        profile = await self.ensure_profile()
        raw = await self._search_once(profile, keyword, count, offset)
        items, has_more = _parse_search(raw)
        if offset or not _search_degraded(raw, keyword):
            return items, has_more
        # 设备被降级成推荐流：换一台匿名设备重试一次（冷却期内不重复换）
        if not await self._recover_device():
            return items, has_more
        try:
            profile = await self.ensure_profile()
            raw = await self._search_once(profile, keyword, count, offset)
        except HongguoError:
            return items, has_more
        return _parse_search(raw)

    async def _search_once(
        self, profile: Dict[str, Any], keyword: str, count: int, offset: int
    ) -> Dict[str, Any]:
        ticket = int(time.time() * 1000)
        query, sign_headers = sign_request(
            PATH_SEARCH,
            _search_pairs(profile, keyword, count, offset),
            ticket,
            profile["device_id_str"],
            VERSION_NAME,
            None,
            None,
        )
        headers = self._signed_headers(profile, ticket, sign_headers)
        return await self._request("GET", API_HOST + PATH_SEARCH + "?" + query, headers, None)

    async def _recover_device(self) -> bool:
        async with self._recover_lock:
            if time.time() - self._last_rotate_at < SEARCH_RECOVER_COOLDOWN:
                return False
            self.rotate_device()
            return True

    async def series(self, series_id: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        if not series_id.strip().isdigit():
            raise HongguoError("作品 id 不合法")
        profile = await self.ensure_profile()
        ticket = int(time.time() * 1000)
        body = _series_body(series_id.strip())
        query, sign_headers = sign_request(
            PATH_SERIES,
            _device_query_pairs(profile),
            ticket,
            profile["device_id_str"],
            VERSION_NAME,
            body,
            None,
        )
        headers = self._signed_headers(profile, ticket, sign_headers)
        raw = await self._request("POST", API_HOST + PATH_SERIES + "?" + query, headers, body)
        return _parse_series(raw)

    async def series_by_video_id(self, video_id: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        if not video_id.strip().isdigit():
            raise HongguoError("视频 id 不合法")
        profile = await self.ensure_profile()
        ticket = int(time.time() * 1000)
        body = _series_body("", from_video_id=video_id.strip())
        query, sign_headers = sign_request(
            PATH_SERIES,
            _device_query_pairs(profile),
            ticket,
            profile["device_id_str"],
            VERSION_NAME,
            body,
            None,
        )
        headers = self._signed_headers(profile, ticket, sign_headers)
        raw = await self._request("POST", API_HOST + PATH_SERIES + "?" + query, headers, body)
        return _parse_series(raw)

    async def playback(self, episode_id: str) -> Dict[str, Any]:
        if not episode_id.strip().isdigit():
            raise HongguoError("剧集 id 不合法")
        try:
            return await self._playback_once(episode_id)
        except HongguoError as exc:
            if not _playback_limited(exc):
                raise
            limited = exc
        # 两条通道都拿不到模型：换一台设备再试一次，冷却期内直接报错。
        # 以前每集空响应都换设备，一批 18 集会留下十几份 retired 档案。
        async with self._playback_lock:
            if time.time() - self._last_rotate_at < PLAYBACK_RECOVER_COOLDOWN:
                raise HongguoError("红果播放接口暂不可用，请稍后再试") from limited
            await asyncio.to_thread(self.rotate_device)
        await self.ensure_profile()
        return await self._playback_once(episode_id)

    async def _playback_once(self, episode_id: str) -> Dict[str, Any]:
        profile = await self.ensure_profile()
        try:
            return await self._playback_legacy(profile, episode_id.strip())
        except _PlaybackRouteUnavailable:
            pass
        return await self._playback_v5(profile, episode_id.strip())

    async def _playback_v5(self, profile: Dict[str, Any], episode_id: str) -> Dict[str, Any]:
        body = _playback_v5_body(episode_id)
        last_error: Optional[HongguoError] = None
        for attempt in range(2):
            ticket = int(time.time() * 1000)
            query, sign_headers = sign_playback_v5(
                _playback_v5_pairs(profile), ticket, body, None
            )
            headers = self._signed_headers(profile, ticket, sign_headers)
            headers["User-Agent"] = user_agent(DEVICE, PLAYBACK_VERSION_CODE)
            headers["Accept"] = "application/json; charset=utf-8,application/x-protobuf"
            headers["x-xs-from-web"] = "0"
            headers["Content-Encoding"] = "gzip"
            try:
                content = await self._raw_request(
                    "POST", API_HOST + PATH_PLAYBACK_V5 + "?" + query, headers, body
                )
            except HongguoError as exc:
                if "HTTP 404" in str(exc) or "HTTP 405" in str(exc):
                    raise _PlaybackRouteUnavailable(str(exc)) from exc
                raise
            if content.strip():
                try:
                    raw = json.loads(content)
                except ValueError as exc:
                    raise HongguoError("红果播放接口返回了无法解析的内容") from exc
                return _parse_playback(raw, episode_id)
            last_error = _PlaybackRouteUnavailable("红果播放接口返回空响应")
            if attempt == 0:
                await asyncio.sleep(0.3)
        raise last_error or _PlaybackRouteUnavailable("红果播放接口返回空响应")

    async def _playback_legacy(self, profile: Dict[str, Any], episode_id: str) -> Dict[str, Any]:
        ticket = int(time.time() * 1000)
        body = _playback_body(episode_id)
        query, sign_headers = sign_playback(
            PATH_PLAYBACK,
            _device_query_pairs(profile),
            ticket,
            profile["device_id_str"],
            VERSION_NAME,
            body,
            None,
        )
        headers = self._signed_headers(profile, ticket, sign_headers)
        try:
            content = await self._raw_request(
                "POST", API_HOST + PATH_PLAYBACK + "?" + query, headers, body
            )
        except HongguoError as exc:
            if "HTTP 404" in str(exc) or "HTTP 405" in str(exc):
                raise _PlaybackRouteUnavailable(str(exc)) from exc
            raise
        if not content.strip():
            raise _PlaybackRouteUnavailable("红果播放接口返回空响应")
        try:
            raw = json.loads(content)
        except ValueError as exc:
            raise HongguoError("红果播放接口返回了无法解析的内容") from exc
        return _parse_playback(raw, episode_id)

    def rotate_device(self) -> None:
        """当前设备的 playback 配额已耗尽：档案改名留存，重注册一台新设备。"""
        with self._reg_lock:
            self._profile = None
            self._last_rotate_at = time.time()
            if self._profile_path.exists():
                backup = self._profile_path.with_name(
                    f"{self._profile_path.stem}_retired_{int(time.time())}.json"
                )
                with contextlib.suppress(OSError):
                    self._profile_path.rename(backup)


def _playback_limited(exc: HongguoError) -> bool:
    text = str(exc)
    return "无法解析" in text or "播放模型缺失" in text or "空响应" in text


hongguo_client = HongguoClient()
