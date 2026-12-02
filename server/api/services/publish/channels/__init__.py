# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""上传通道实现注册表与总闸（docs/14 v2 §9 M2）。

``IMPLEMENTATIONS`` 是「代码有没有」；``PUBLISH_ENABLED`` 是「这次运行允不允许
真的往平台发」。总闸**默认开启**：用户配好授权、重启服务就能用，不需要记任何
启动参数。只有在需要临时禁掉、避免误发时才关（``MW_PUBLISH_ENABLED=0`` 或
``run.py --no-publish``）。判定口径统一在 ``publish_gate.gate_enabled()``。

历史包袱说明：M2 阶段为了不把「离线断言全绿」误当成「真的传过一条视频」，默认
是关闭的、要额外加参数才开。那条纪律解决的是开发者的验收问题，代价却转嫁给了
用户（启动服务发现按钮全是灰的，还看不出原因），已在 2026-11-13 撤掉。
"""

from __future__ import annotations

from typing import Any, Dict, List

from publish_gate import gate_enabled

from ..base import PublishError
from .base import UploadRequest, UploadResult
from . import bilibili_studio
from .bilibili_studio import BilibiliStudioProvider
from .douyin_creator import DouyinCreatorProvider
from .youtube_api import YoutubeApiProvider
from .youtube_studio import YoutubeStudioProvider

PUBLISH_ENABLED = gate_enabled()


# M3 已落地：POST /publish/tasks 与任务队列都在，闸门清空。
M3_GATE_REASON = ""

IMPLEMENTATIONS: Dict[str, Any] = {
    "studio": YoutubeStudioProvider(),
    "api_v3": YoutubeApiProvider(),
    "bili_studio": BilibiliStudioProvider(),
    "douyin_creator": DouyinCreatorProvider(),
}

# 草稿不进平台的视频管理列表，任务视图用这里的固定入口给「查看」按钮落点
DRAFT_BOX_URLS: Dict[str, str] = {"bilibili": bilibili_studio.DRAFT_BOX_URL}


def draft_box_url(platform: str) -> str:
    return DRAFT_BOX_URLS.get(str(platform or ""), "")


def is_implemented(code: str) -> bool:
    """registry 用它算 ``ChannelSpec.implemented``，不手改三份字面量。"""
    return bool(PUBLISH_ENABLED and code in IMPLEMENTATIONS)


def implemented_codes() -> List[str]:
    return [code for code in IMPLEMENTATIONS if is_implemented(code)]


def get_provider(code: str):
    provider = IMPLEMENTATIONS.get(code)
    if provider is None:
        raise PublishError(
            "未知的发布通道", f"通道码 {code!r} 不在实现注册表里。", status_code=404
        )
    return provider


def run(request: UploadRequest) -> UploadResult:
    """M3 的任务管理器从这里进入；总闸关闭时拒绝，避免绕过平台清单直接发。"""
    if not PUBLISH_ENABLED:
        raise PublishError(
            "发布功能已被关闭",
            "本次启动带了 MW_PUBLISH_ENABLED=0（或 --no-publish）。"
            "去掉该设置、按平时的方式重启服务即可恢复发布。",
        )
    return get_provider(request.channel).run(request)


def smoke(channel: str, account_id: str = "") -> Dict[str, Any]:
    """不产生任何平台作品的自检：验证凭据、登录态、上传页可达与关键选择器。

    只做只读探测，用于真实验收前排掉「浏览器起不来 / Cookie 没注入 /
    Studio 改版找不到上传入口」这三类最容易翻车的问题。不传文件、不点发布。
    """
    provider = get_provider(channel)
    checker = getattr(provider, "smoke", None)
    if checker is None:
        return {"channel": channel, "ok": False, "reason": "该通道没有自检实现"}
    return checker(account_id)


__all__ = [
    "DRAFT_BOX_URLS",
    "IMPLEMENTATIONS",
    "M3_GATE_REASON",
    "PUBLISH_ENABLED",
    "draft_box_url",
    "get_provider",
    "implemented_codes",
    "is_implemented",
    "run",
    "smoke",
]
