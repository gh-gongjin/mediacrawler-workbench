# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from typing import Optional

from httpx import RequestError


class DataFetchError(RequestError):
    """something error when fetch"""


class DouYinEmptyResponseError(DataFetchError):
    """抖音接口连续多次返回空响应体。

    抖音风控惯用「200 + 空 body」应答，所以空响应大多是风控信号；但网关抖动、
    代理断开、签名头失效同样会返回空 body。**不能直接把空响应断言成「账号被封」**
    —— 那会让用户拿着完好的登录态反复重新扫码，也会把平台状态误标成「登录已失效」。
    调用方拿这个类型去做「风控提示 + 重新登录引导」，文案里必须保留不确定性。
    """

    def __init__(self, url: str = "", attempts: int = 0, status: Optional[int] = None):
        self.url = url
        self.attempts = attempts
        self.status = status
        detail = f"抖音接口连续 {attempts} 次返回空响应" if attempts else "抖音接口返回空响应"
        if status is not None:
            detail = f"{detail}（HTTP {status}）"
        super().__init__(
            f"{detail}，多为风控拦截，也可能是网络或网关临时异常，请稍后重试或更新登录态"
        )


class DouYinAwemeUnavailable(DataFetchError):
    """Douyin refuses to serve an aweme, e.g. deleted or only visible to its author."""

    def __init__(self, aweme_id: str, detail_msg: str, filter_reason: str = ""):
        self.aweme_id = aweme_id
        self.detail_msg = detail_msg
        self.filter_reason = filter_reason
        super().__init__(detail_msg or f"aweme {aweme_id} is unavailable")


class IPBlockError(RequestError):
    """fetch so fast that the server block us ip"""


class DouYinSearchBlocked(RuntimeError):
    """Douyin user search requires verification or is temporarily rate-limited."""


class DouYinHumanVerificationRequired(DataFetchError):
    """抖音要求人机验证（滑块/验证码中间页），而当前无法让真人完成。

    这是「需要用户介入」的信号，不是登录失效：账号往往已经登录，只是这一次
    会话被要求过验证。调用方应把原因落成 ``human_verification`` 并引导用户
    在弹出的采集窗口里拖滑块，别让人去重新扫码。
    """
