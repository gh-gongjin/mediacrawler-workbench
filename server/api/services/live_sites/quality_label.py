# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""清晰度显示标签（docs/10 §5.1 / §16.2-3）。

**纯函数、只做显示**：``quality_id`` 是不透明的请求参数，不许拿来当文案；
显示必须反映服务端**实际给的**档位，而不是用户点选的档位——B 站匿名请求
``qn=10000`` 实测只回 ``current_qn=250``（docs/11 §2），假装点了原画就是骗人。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

# 平台自有的档位码 → 文案。只放已知平台，未登记的平台走分辨率/码率兜底。
_QN_LABELS: Dict[str, Dict[str, str]] = {
    "bilibili": {
        "30000": "杜比",
        "20000": "4K",
        "10000": "原画",
        "401": "蓝光",
        "400": "蓝光",
        "250": "超清",
        "150": "高清",
        "80": "流畅",
        "10000_hls": "原画",
    },
    # 抖音直播 web 接口的档位码：flv_pull_url / hls_pull_url_map 的 key
    # 就是档位本身（FULL_HD1 原文是「原画」），SDK 分支还会用 origin/hd/sd。
    "douyin": {
        "origin": "原画",
        "ORIGIN": "原画",
        "FULL_HD1": "原画",
        "HD1": "高清",
        "SD1": "标清",
        "SD2": "流畅",
        "LD1": "流畅",
    },
}

_RESOLUTION_LABELS = (
    (2160, "4K"),
    (1440, "2K"),
    (1080, "超清"),
    (720, "高清"),
    (480, "标清"),
    (360, "流畅"),
)


def normalize(
    platform: str,
    quality_id: Any = "",
    resolution: Optional[int] = None,
    bitrate: Optional[int] = None,
    raw_label: str = "",
) -> str:
    """把平台档位码 / 分辨率 / 码率统一成一个可显示的中文标签。"""
    if raw_label and str(raw_label).strip():
        return str(raw_label).strip()
    table = _QN_LABELS.get(platform or "", {})
    key = str(quality_id or "").strip()
    if key and key in table:
        return table[key]
    if resolution:
        for threshold, label in _RESOLUTION_LABELS:
            if resolution >= threshold:
                return label
    if bitrate:
        # 比特率兜底：>4Mbps 视为超清，>1.5Mbps 高清，其余流畅
        if bitrate >= 4_000_000:
            return "超清"
        if bitrate >= 1_500_000:
            return "高清"
        return "流畅"
    return "未知"


def known(platform: str, quality_id: Any = "") -> bool:
    """这个档位码是该平台**登记过的画质**吗。

    抖音 ``enter`` 会把 ``lls`` / ``backup`` / ``md`` / ``ao`` 这类非画质键也塞进
    ``flv_pull_url``，它们不是给用户选的档位。档位列表只列登记过的，别摆一排「未知」。
    """
    table = _QN_LABELS.get(str(platform or "").strip(), {})
    return str(quality_id or "").strip() in table


def describe_switch(requested_id: Any, applied_id: Any, platform: str) -> str:
    """把「点了什么 / 实际给了什么」拼成一句可显示的话，不谎报档位。"""
    requested = normalize(platform, requested_id)
    applied = normalize(platform, applied_id)
    if not requested_id:
        return f"默认 {applied}"
    if str(requested_id) == str(applied_id):
        return applied
    return f"点选 {requested} → 实际 {applied}"
