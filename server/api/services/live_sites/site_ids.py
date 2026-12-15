# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直播平台清单：id 只定义一处（docs/10 §3.2 / §3.3）。

UI 顺序、patrol 遍历、探针清单全部由 ``PLATFORM_SPECS`` 派生；
新增平台只改这里 + 适配器文件 + 工厂注册 + 探针样本 + 巡检项，主干不动。

**M1 状态**：35 项全部 ``implemented=false``，等 P0 探针跑到媒体首字节后才
逐批置为可用；不允许在 UI 里把未实现的平台显示成「可用」。
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

GROUP_DOMESTIC = "domestic"
GROUP_OVERSEAS = "overseas"
GROUP_IPTV = "iptv"

GROUP_LABELS = {
    GROUP_DOMESTIC: "国内平台",
    GROUP_OVERSEAS: "海外平台",
    GROUP_IPTV: "自定义 & IPTV",
}

# (id, 名称, 分组) —— 顺序即 UI 显示顺序
PLATFORM_SPECS: tuple[tuple[str, str, str], ...] = (
    ("bilibili", "哔哩哔哩", GROUP_DOMESTIC),
    ("douyu", "斗鱼", GROUP_DOMESTIC),
    ("huya", "虎牙", GROUP_DOMESTIC),
    ("douyin", "抖音", GROUP_DOMESTIC),
    ("kuaishou", "快手", GROUP_DOMESTIC),
    ("cc", "网易 CC", GROUP_DOMESTIC),
    ("yy", "YY", GROUP_DOMESTIC),
    ("acfun", "AcFun", GROUP_DOMESTIC),
    ("missevan", "猫耳 FM", GROUP_DOMESTIC),
    ("inke", "映客", GROUP_DOMESTIC),
    ("kilakila", "克拉克拉", GROUP_DOMESTIC),
    ("xiaohongshu", "小红书", GROUP_DOMESTIC),
    ("weibo", "微博", GROUP_DOMESTIC),
    ("jdlive", "京东直播", GROUP_DOMESTIC),
    ("kugoulive", "酷狗直播", GROUP_DOMESTIC),
    ("baidulive", "百度直播", GROUP_DOMESTIC),
    ("sixroom", "六间房", GROUP_DOMESTIC),
    ("looklive", "LOOK 直播", GROUP_DOMESTIC),
    ("twitch", "Twitch", GROUP_OVERSEAS),
    ("soop", "SOOP", GROUP_OVERSEAS),
    ("picarto", "Picarto", GROUP_OVERSEAS),
    ("twitcasting", "TwitCasting", GROUP_OVERSEAS),
    ("niconico", "niconico", GROUP_OVERSEAS),
    ("showroom", "SHOWROOM", GROUP_OVERSEAS),
    ("chzzk", "CHZZK", GROUP_OVERSEAS),
    ("kick", "Kick", GROUP_OVERSEAS),
    ("liveme", "LiveMe", GROUP_OVERSEAS),
    ("tiktok", "TikTok LIVE", GROUP_OVERSEAS),
    ("youtube", "YouTube Live", GROUP_OVERSEAS),
    ("bigo", "Bigo Live", GROUP_OVERSEAS),
    ("pandalive", "PandaTV", GROUP_OVERSEAS),
    ("fc2live", "FC2 Live", GROUP_OVERSEAS),
    ("steambroadcast", "Steam Broadcasting", GROUP_OVERSEAS),
    ("17live", "17LIVE", GROUP_OVERSEAS),
    ("iptv", "自定义 & IPTV", GROUP_IPTV),
)

SUPPORTED_PLATFORMS: tuple[str, ...] = tuple(spec[0] for spec in PLATFORM_SPECS)
PLATFORM_NAMES: dict[str, str] = {spec[0]: spec[1] for spec in PLATFORM_SPECS}
PLATFORM_GROUPS: dict[str, str] = {spec[0]: spec[2] for spec in PLATFORM_SPECS}

# 已下线平台：历史房间与分享链接仍要能识别并显示「已停用」
RETIRED_PLATFORMS: frozenset[str] = frozenset(
    {
        "huajiao",
        "openrec",
        "ttinglive",
        "popkontv",
        "shopeelive",
        "vkvideolive",
        "nimotv",
        "dailymotion",
        "rumble",
        "goodgame",
        "taobaolive",
    }
)

# 按已停用 id 片段匹配 host；真实域名表待 P3 巡检按实测补齐，不在此凭空穷举
RETIRED_HOSTS: tuple[str, ...] = tuple(sorted(RETIRED_PLATFORMS))

# 房间号大小写不敏感的平台（docs/10 §3.3 的 10 项，P0 探针后按实测校正）
CASE_INSENSITIVE_ROOM_IDS: frozenset[str] = frozenset(
    {
        "twitch",
        "soop",
        "tiktok",
        "douyu",
        "kuaishou",
        "bilibili",
        "huya",
        "youtube",
        "kick",
        "17live",
    }
)

# 语音平台：视频轨是占位图，播放器显示封面而不是当视频渲染
VOICE_ONLY_PLATFORMS: frozenset[str] = frozenset({"missevan", "kilakila"})

# A 批：P0 探针的 5 个平台，覆盖 HLS + HTTP-FLV 两种形态
PROBE_BATCH_A: tuple[str, ...] = ("bilibili", "douyu", "huya", "douyin", "kuaishou")
# B 批：国内其余平台，按参照项目逐家接（§28 起）。只有真跑到媒体首字节的
# 才从 PENDING 升到 P0_MEDIA_FIRST_BYTE 并注册适配器。
PROBE_BATCH_B: tuple[str, ...] = (
    "acfun", "cc", "yy", "missevan", "inke", "kilakila", "xiaohongshu",
    "weibo", "jdlive", "kugoulive", "baidulive", "sixroom", "looklive",
)

# P0 真跑到媒体首字节的平台（证据见 docs/11；2026-11-11 A 批 5/5 全绿）。
# **顺序必须与 PLATFORM_SPECS 一致**（registry.implemented_ids 按清单顺序返回，
# 单测会断言两者相等）；新增平台插到清单对应的位置，别追加到末尾。
# 只有这里列出的才注册适配器，其余平台在 /api/live/platforms 里如实标
# implemented=false，不伪造可用状态。
P0_MEDIA_FIRST_BYTE: tuple[str, ...] = (
    "bilibili", "douyu", "huya", "douyin", "kuaishou",
    "cc",  # 2026-11-11：video_play_url 真机读到 FLV 首字节（§28）
    "yy",  # 2026-11-11：stream-manager 真机读到 FLV 首字节（§29）
    "acfun",  # 2026-11-11：visitor/login + startPlay 真机读到 FLV 首字节（§28）
    "missevan",  # 2026-11-11：live/<id> 真机读到 FLV 首字节（§29）
    "inke",  # 2026-11-11：now_publish 真机读到 FLV 首字节（§29）
    "kilakila",  # 2026-11-11：getRoomInfo 真机读到 FLV 首字节（§29）
    "xiaohongshu",  # 2026-11-11：分享页 pullConfig 真机读到 FLV 首字节（§30）
    "weibo",  # 2026-11-11：show_pc_live 真机读到 FLV 首字节（§29）
    "kugoulive",  # 2026-11-11：getEnterRoomInfo + streamaddr 真机读到 FLV 首字节（§28）
    "baidulive",  # 2026-11-11：签名 feed + 命令 371 真机读到 FLV 首字节（§28）
    "sixroom",  # 2026-11-11：inroom 表单 + httpflv 真机读到 FLV 首字节（§28）
    "twitch",  # Twitch GQL + Usher HLS
    "kick",  # Kick v2 API + HLS
    "youtube",  # YouTube Live ytInitialPlayerResponse HLS
    "iptv",  # 自定义 & IPTV HTTP/HLS/FLV 源
)

# 探针状态：给 /api/live/platforms 的 probe_status 用，一处定义、UI 不硬编码
PROBE_STATUS_VERIFIED = "media_first_byte_verified"
PROBE_STATUS_PENDING = "p0_pending"
PROBE_STATUS_BLOCKED = "p0_blocked"
PROBE_STATUS_NOT_IMPLEMENTED = "not_implemented"

# P0 里如实受阻的平台及原因（docs/11 §2），页面上直说，不由前端猜。
# 2026-11-11：A 批三家按参照项目的签名链路重接后均已跑到媒体首字节，
# 这里清空；当时记录的「权限拒绝 / 需登录态 / 签名未取得」是错误归因。
P0_BLOCKED_REASONS: dict[str, str] = {}


def probe_status(platform_id: str) -> str:
    """按证据给平台一个探针状态，不猜。"""
    if platform_id in P0_MEDIA_FIRST_BYTE:
        return PROBE_STATUS_VERIFIED
    if platform_id in P0_BLOCKED_REASONS:
        return PROBE_STATUS_BLOCKED
    if platform_id in PROBE_BATCH_A or platform_id in PROBE_BATCH_B:
        return PROBE_STATUS_PENDING
    return PROBE_STATUS_NOT_IMPLEMENTED

# 明确可离线解析的公开房间链接；短链不在此表，返回 needs_resolving
_ROOM_HOSTS: dict[str, str] = {
    "live.bilibili.com": "bilibili",
    "www.douyu.com": "douyu",
    "douyu.com": "douyu",
    "www.huya.com": "huya",
    "huya.com": "huya",
    "live.douyin.com": "douyin",
    "live.kuaishou.com": "kuaishou",
}
_SHORT_HOSTS: frozenset[str] = frozenset({"v.douyin.com", "dwz.cn", "t.cn", "b23.tv"})
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"'{}|\\^`\[\]]+", re.I)


def extract_share_url(raw: str) -> str:
    """从整段分享口令中提取首个 http(s) 链接；本身就是链接时原样返回。"""
    text = (raw or "").strip()
    if not text:
        return ""
    match = _URL_IN_TEXT_RE.search(text)
    if not match:
        return ""
    return match.group(0).rstrip(".,;!?，。；！？")


def ignores_room_id_case(platform: str) -> bool:
    return platform in CASE_INSENSITIVE_ROOM_IDS


def normalize_room_key(platform: str, room_id: str) -> str:
    """房间去重 key：平台 + 归一化房间号，避免跨平台/大小写重复。"""
    value = (room_id or "").strip()
    if ignores_room_id_case(platform):
        value = value.lower()
    return f"{platform}:{value}"


def is_retired_link(url: str) -> bool:
    """分享链接命中已下线平台时给明确原因，不报「未知平台」。"""
    host = (urlparse(url or "").hostname or "").lower()
    if not host:
        return False
    return any(token in host for token in RETIRED_HOSTS)


def is_retired_platform(platform: str) -> bool:
    return platform in RETIRED_PLATFORMS


def parse_share_link(url: str) -> dict[str, object]:
    """纯字符串解析，不联网、不跳转。

    返回 ``{platform, room_id}`` / ``{needs_resolving: True}`` / ``{}``（无法识别）。
    """
    target = extract_share_url(url) or (url or "").strip()
    parsed = urlparse(target)
    host = (parsed.hostname or "").lower()
    if not host:
        return {}
    if host == "webcast.amemv.com" and "/douyin/webcast/reflow/" in parsed.path:
        reflow_id = parsed.path.split("/douyin/webcast/reflow/", 1)[1].strip("/").split("/")[0]
        if reflow_id.isdigit():
            return {
                "needs_resolving": True,
                "reason": "douyin_reflow",
                "reflow_room_id": reflow_id,
                "resolved_url": target,
            }
    if host in _SHORT_HOSTS or is_retired_link(target):
        return {
            "needs_resolving": True,
            "reason": "retired" if is_retired_link(target) else "short_link",
            "resolved_url": target,
        }
    platform = _ROOM_HOSTS.get(host)
    if not platform:
        if parsed.path.lower().endswith((".m3u8", ".m3u")):
            return {"platform": GROUP_IPTV, "room_id": target}
        return {}
    room_id = parsed.path.strip("/").split("/")[0]
    if not room_id:
        return {}
    return {"platform": platform, "room_id": room_id}
