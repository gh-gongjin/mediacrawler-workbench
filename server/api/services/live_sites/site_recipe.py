# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""平台接入骨架：后续平台一律按参照项目的「一平台五处接线」方式接（docs/10 §26）。

参照 ``wzgrx/PureLive`` 的 ``live_core/lib/src/sites/<id>/`` 组织方式：
一个平台一个目录/文件，站点适配器、接口解析与签名、能力协议、样本证据各自
收敛，主干只按注册表与 Protocol 分派，**不写 ``if platform ==`` 分支**。

新增一个平台 = 以下 5 处，缺一不算接入：

1. ``site_ids.py``：登记 id、分组、房间号大小写规则、分享链接解析；
2. ``sites/<id>.py``：实现 ``LiveSiteAdapter`` 的 ``get_room_detail`` /
   ``get_play_info``，可选能力按 Protocol 挂；
3. ``signing.py``：接口解析 / 签名 / 线路摊平写成可离线断言的纯函数；
4. ``tool/probes/adapters/<id>.py`` + ``tool/probes/samples/<id>.json``：
   真机读到 FLV/HLS/TS 首字节的脱敏样本（接口 200 不算通过）；
5. ``registry.register_defaults()``：注册工厂；只有样本里有首字节证据才注册。

红线：不写空壳适配器、不假装可用、不把「拿到页面/字段」当成「取到流」；
失败按 ``SiteError`` 类型分类，拿不到平台证据时房间状态一律 ``unknown``，
绝不猜 ``offline``（猜错会停掉正在录的会话）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from .base import CAPABILITY_PROTOCOLS


@dataclass(frozen=True)
class SiteRecipe:
    """一个平台的接线清单。``capabilities()`` 由 Protocol 探测派生，不手填。"""

    platform_id: str
    site_module: str
    sample_path: str
    probe_adapter: str
    link_shape: str

    def checklist(self) -> tuple[str, ...]:
        return (
            f"site_ids: {self.platform_id}",
            f"server/api/services/live_sites/{self.site_module}.py",
            "server/api/services/live_sites/signing.py",
            f"tool/probes/adapters/{self.probe_adapter}.py + {self.sample_path}",
            "registry.register_defaults()",
        )

    def capabilities(self, adapter: Any) -> frozenset[str]:
        """能力靠 isinstance 探测，主干不需要知道平台 id。"""
        return frozenset(
            name
            for name, protocol in CAPABILITY_PROTOCOLS.items()
            if isinstance(adapter, protocol)
        )


SITE_RECIPES: Dict[str, SiteRecipe] = {
    "bilibili": SiteRecipe(
        "bilibili", "sites/bilibili", "samples/bilibili.json", "bilibili",
        "getRoomPlayInfo → codec.base_url + url_info[].host/extra",
    ),
    "kuaishou": SiteRecipe(
        "kuaishou", "sites/kuaishou", "samples/kuaishou.json", "kuaishou",
        "房间页 SSR playUrls，还原转义斜杠",
    ),
    "douyu": SiteRecipe(
        "douyu", "sites/douyu", "samples/douyu.json", "douyu",
        "getEncryption 描述符 → 11 字段签名表单 → cdnsWithName 多线路",
    ),
    "huya": SiteRecipe(
        "huya", "sites/huya", "samples/huya.json", "huya",
        "hyPlayerConfig 字段 → fm 模板重签 anticode → multiLine 线路",
    ),
    "douyin": SiteRecipe(
        "douyin", "sites/douyin", "samples/douyin.json", "douyin",
        "匿名 ttwid → a_bogus 签名 → enter 的 stream_url 多档位",
    ),
    "acfun": SiteRecipe(
        "acfun", "sites/acfun", "samples/acfun.json", "acfun",
        "visitor/login 匿名会话 → startPlay → liveAdaptiveManifest 线路",
    ),
    "cc": SiteRecipe(
        "cc", "sites/cc", "samples/cc.json", "cc",
        "activitylives 拿 channel → live/channel 状态 → video_play_url 线路",
    ),
    "kugoulive": SiteRecipe(
        "kugoulive", "sites/kugoulive", "samples/kugoulive.json", "kugoulive",
        "推荐列表 → getEnterRoomInfo 状态 → streamaddr 多线路",
    ),
    "baidulive": SiteRecipe(
        "baidulive", "sites/baidulive", "samples/baidulive.json", "baidulive",
        "签名 feed → 房间命令 371 → video 里的 FLV / HLS 线路",
    ),
    "sixroom": SiteRecipe(
        "sixroom", "sites/sixroom", "samples/sixroom.json", "sixroom",
        "移动列表 → inroom 表单（ruid=主播 uid）→ httpflv 线路",
    ),
    "yy": SiteRecipe(
        "yy", "sites/yy", "samples/yy.json", "yy",
        "liveInfoDetail 状态 → 房间页拿规范频道号 → stream-manager 多 CDN 线路",
    ),
    "missevan": SiteRecipe(
        "missevan", "sites/missevan", "samples/missevan.json", "missevan",
        "live/<id> 一次拿状态与 channel 的 FLV / HLS 拉流地址",
    ),
    "inke": SiteRecipe(
        "inke", "sites/inke", "samples/inke.json", "inke",
        "live_share_pc 状态 → now_publish 的原画（即构）/ 网宿 H.264 线路",
    ),
    "kilakila": SiteRecipe(
        "kilakila", "sites/kilakila", "samples/kilakila.json", "kilakila",
        "personalH5 的 liveCard → getRoomInfo 的 flvPlayUrl / hlsPlayUrl",
    ),
    "xiaohongshu": SiteRecipe(
        "xiaohongshu", "sites/xiaohongshu", "samples/xiaohongshu.json", "xiaohongshu",
        "分享页 hydration 的 liveStream → pullConfig 的 h264/h265 线路",
    ),
    "weibo": SiteRecipe(
        "weibo", "sites/weibo", "samples/weibo.json", "weibo",
        "show_pc_live 的 status / watch_limit / play_switch → 原始流地址",
    ),
    "iptv": SiteRecipe(
        "iptv", "sites/iptv", "samples/iptv.json", "iptv",
        "自定义 HTTP/HLS/FLV 源与 M3U 频道列表导入",
    ),
    "twitch": SiteRecipe(
        "twitch", "sites/twitch", "samples/twitch.json", "twitch",
        "Twitch GQL PlaybackAccessToken → Usher HLS 多清晰度线路",
    ),
    "kick": SiteRecipe(
        "kick", "sites/kick", "samples/kick.json", "kick",
        "Kick v2 channels 接口 → livestream 状态与 HLS playback_url",
    ),
    "youtube": SiteRecipe(
        "youtube", "sites/youtube", "samples/youtube.json", "youtube",
        "YouTube Live 页 ytInitialPlayerResponse → hlsManifestUrl",
    ),
}


def recipe_for(platform_id: str) -> Optional[SiteRecipe]:
    return SITE_RECIPES.get(platform_id)


def all_recipe_ids() -> tuple[str, ...]:
    return tuple(SITE_RECIPES)
