# -*- coding: utf-8 -*-
"""探针适配器：一平台一文件，差异只收敛在这里（docs/10 §3.3 / §28）。"""

from .base import (
    BaseProbeAdapter,
    PlayCandidate,
    ProbeOutcome,
    Transport,
    cdn_host_of,
    is_media_magic,
    redact_report,
)
from .acfun import AcfunProbeAdapter
from .baidulive import BaiduLiveProbeAdapter
from .bilibili import BilibiliProbeAdapter
from .cc import CcProbeAdapter
from .douyin import DouyinProbeAdapter
from .douyu import DouyuProbeAdapter
from .huya import HuyaProbeAdapter
from .inke import InkeProbeAdapter
from .kilakila import KilakilaProbeAdapter
from .kuaishou import KuaishouProbeAdapter
from .missevan import MissevanProbeAdapter
from .sixroom import SixRoomProbeAdapter
from .kugoulive import KugouLiveProbeAdapter
from .weibo import WeiboProbeAdapter
from .xiaohongshu import XiaohongshuProbeAdapter
from .yy import YyProbeAdapter

PROBE_ADAPTERS = {
    "bilibili": BilibiliProbeAdapter,
    "douyu": DouyuProbeAdapter,
    "huya": HuyaProbeAdapter,
    "douyin": DouyinProbeAdapter,
    "kuaishou": KuaishouProbeAdapter,
    "acfun": AcfunProbeAdapter,
    "cc": CcProbeAdapter,
    "kugoulive": KugouLiveProbeAdapter,
    "baidulive": BaiduLiveProbeAdapter,
    "sixroom": SixRoomProbeAdapter,
    "yy": YyProbeAdapter,
    "missevan": MissevanProbeAdapter,
    "inke": InkeProbeAdapter,
    "kilakila": KilakilaProbeAdapter,
    "xiaohongshu": XiaohongshuProbeAdapter,
    "weibo": WeiboProbeAdapter,
}

__all__ = [
    "BaseProbeAdapter",
    "PlayCandidate",
    "ProbeOutcome",
    "Transport",
    "PROBE_ADAPTERS",
    "BilibiliProbeAdapter",
    "DouyuProbeAdapter",
    "HuyaProbeAdapter",
    "DouyinProbeAdapter",
    "KuaishouProbeAdapter",
    "AcfunProbeAdapter",
    "CcProbeAdapter",
    "cdn_host_of",
    "is_media_magic",
    "redact_report",
]
