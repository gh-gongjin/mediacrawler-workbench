# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""适配器注册表：工厂表 + 懒加载实例缓存 + 能力探测（docs/10 §3.3 / §16.2）。

- 契约与协议在 ``base.py``，这里只做注册与能力探测，主干不写平台分支。
- **懒加载并缓存实例**：同一 id 两次取到同一对象，会话 Cookie 不丢（§14-8）。
- **只注册真实可用的适配器**：``P0_PASSED`` 里只有真跑到媒体首字节的平台，
  其余平台 ``get()`` 返回 ``None``，``implemented=false``，不伪造可用状态。
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

from .base import (  # noqa: F401  （对外转出，历史 import 路径不变）
    CAPABILITY_PROTOCOLS,
    LiveLine,
    LivePlayInfo,
    LiveRoomDetail,
    LiveSiteAdapter,
    PROTOCOL_FLV,
    PROTOCOL_HLS,
    RoomSearch,
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
    pick_headers,
)
from .site_ids import SUPPORTED_PLATFORMS


class SiteRegistry:
    def __init__(self) -> None:
        self._factories: Dict[str, Callable[[], Any]] = {}
        self._sites: Dict[str, Any] = {}

    def register(self, platform_id: str, factory: Callable[[], Any]) -> None:
        if platform_id not in SUPPORTED_PLATFORMS:
            raise ValueError(f"未登记的直播平台: {platform_id}")
        self._factories[platform_id] = factory
        self._sites.pop(platform_id, None)

    def get(self, platform_id: str) -> Any | None:
        if platform_id in self._sites:
            return self._sites[platform_id]
        factory = self._factories.get(platform_id)
        if factory is None:
            return None
        adapter = factory()
        # 为默认适配器注入带平台 Cookie 感知的 HttpxAsyncTransport，以解锁原画/蓝光档位
        from .transport import HttpxAsyncTransport

        if hasattr(adapter, "_transport") and isinstance(
            getattr(adapter, "_transport", None), HttpxAsyncTransport
        ):
            adapter._transport._platform_id = platform_id
        elif hasattr(adapter, "transport") and isinstance(
            getattr(adapter, "transport", None), HttpxAsyncTransport
        ):
            adapter.transport._platform_id = platform_id
        self._sites[platform_id] = adapter
        return adapter

    def implemented_ids(self) -> Tuple[str, ...]:
        """按清单顺序返回已注册适配器的 id（顺序由单一定义处决定）。"""
        return tuple(pid for pid in SUPPORTED_PLATFORMS if pid in self._factories)

    def is_implemented(self, platform_id: str) -> bool:
        return platform_id in self._factories

    def available_ids(self, saved: list[str] | None = None) -> Tuple[str, ...]:
        """与已实现适配器取交集、去重、保序。"""
        implemented = set(self.implemented_ids())
        candidates = saved if saved is not None else list(SUPPORTED_PLATFORMS)
        seen: set[str] = set()
        result: list[str] = []
        for pid in candidates:
            if pid in implemented and pid not in seen:
                seen.add(pid)
                result.append(pid)
        return tuple(result)

    def capabilities(self, platform_id: str) -> frozenset[str]:
        adapter = self.get(platform_id)
        if adapter is None:
            return frozenset()
        return frozenset(
            name
            for name, protocol in CAPABILITY_PROTOCOLS.items()
            if isinstance(adapter, protocol)
        )

    def reset(self) -> None:
        """仅供测试隔离；生产启动后不应调用。"""
        self._factories.clear()
        self._sites.clear()


registry = SiteRegistry()


def register_defaults() -> Tuple[str, ...]:
    """注册真实适配器；在 ``live_sites/__init__`` 里调用一次（幂等）。

    只导入本文件所在包的子模块，避免与 ``live_sites/__init__`` 形成循环：
    调用点位于包 ``__init__`` 末尾，此时 ``sites`` 子包已可导入。
    """
    from .sites.acfun import AcfunSite
    from .sites.baidulive import BaiduLiveSite
    from .sites.bilibili import BilibiliSite
    from .sites.cc import CcSite
    from .sites.douyin import DouyinSite
    from .sites.douyu import DouyuSite
    from .sites.huya import HuyaSite
    from .sites.inke import InkeSite
    from .sites.iptv import IptvSite
    from .sites.kick import KickSite
    from .sites.kilakila import KilakilaSite
    from .sites.kuaishou import KuaishouSite
    from .sites.kugoulive import KugouLiveSite
    from .sites.missevan import MissevanSite
    from .sites.sixroom import SixRoomSite
    from .sites.twitch import TwitchSite
    from .sites.weibo import WeiboLiveSite
    from .sites.xiaohongshu import XiaohongshuLiveSite
    from .sites.youtube import YouTubeLiveSite
    from .sites.yy import YySite

    registry.register("bilibili", BilibiliSite)
    registry.register("kuaishou", KuaishouSite)
    registry.register("douyu", DouyuSite)
    registry.register("huya", HuyaSite)
    registry.register("douyin", DouyinSite)
    registry.register("acfun", AcfunSite)
    registry.register("cc", CcSite)
    registry.register("kugoulive", KugouLiveSite)
    registry.register("baidulive", BaiduLiveSite)
    registry.register("sixroom", SixRoomSite)
    registry.register("yy", YySite)
    registry.register("missevan", MissevanSite)
    registry.register("inke", InkeSite)
    registry.register("kilakila", KilakilaSite)
    registry.register("xiaohongshu", XiaohongshuLiveSite)
    registry.register("weibo", WeiboLiveSite)
    registry.register("iptv", IptvSite)
    registry.register("twitch", TwitchSite)
    registry.register("kick", KickSite)
    registry.register("youtube", YouTubeLiveSite)
    return registry.implemented_ids()
