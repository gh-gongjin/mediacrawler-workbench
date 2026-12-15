# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""ffmpeg 日志的兜底分类（docs/10 §5.1 / §16.4）。

适配器错误由 ``live_sites/errors.py`` 按**异常类型**分派；这里只处理
「ffmpeg 自己失败、拿不到结构化错误」的情况：读 stderr 文本是无奈之举，
所以规则要保守——**分类前先剥离日志里的 URL**（签名参数不能进日志，
虎牙 ``codec=264`` 这类查询串还会把失败误判成解码问题），无证据一律 ``unknown``。

语义（§14-11）：

- ``http_4xx``：**不重连**，让上层 ``refresh_lease()`` 重取签名 URL；
- ``http_5xx`` / ``network``：可以重连；
- 其它：不猜。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Tuple

KIND_HTTP_4XX = "http_4xx"
KIND_HTTP_5XX = "http_5xx"
KIND_NETWORK = "network"
KIND_LOCAL = "local"
KIND_UNKNOWN = "unknown"

_URL_RE = re.compile(r"https?://[^\s'\"<>]+")

_4XX_RE = re.compile(r"\b(?:HTTP error|Server returned)\s*4\d{2}\b|\b4\d{2}\s+(?:Forbidden|Unauthorized|Not Found)")
_5XX_RE = re.compile(r"\b(?:HTTP error|Server returned)\s*5\d{2}\b")
_NETWORK_RE = re.compile(
    r"(Connection reset|Connection refused|timed out|Operation timed out|"
    r"Network is unreachable|Temporary failure in name resolution|"
    r"End of file|Invalid data found|Broken pipe|"
    # 真机踩到：虎牙 CDN 提前关连接，ffmpeg 的原文是下面两句，
    # 旧规则没收录 → 判 unknown → 不重连，一场只录到几秒。
    r"Stream ends prematurely|Error during demuxing|error reading header)",
    re.IGNORECASE,
)
_LOCAL_RE = re.compile(r"(No such file or directory|Permission denied|Cannot open)")


@dataclass(frozen=True)
class FfmpegFailure:
    kind: str
    retryable: bool
    refresh_lease: bool
    evidence: str

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "retryable": self.retryable,
            "refresh_lease": self.refresh_lease,
            "evidence": self.evidence,
        }


def strip_urls(text: str) -> str:
    """把日志里的 URL 全部替换成 ``<url>``，顺带截断过长内容。"""
    return _URL_RE.sub("<url>", text or "")[:2000]


def classify_ffmpeg_failure(log: str) -> Tuple[FfmpegFailure, ...]:
    """返回**可能同时成立**的若干分类，调用方按顺序决定动作。

    真实日志里常常既有 403 又有 EOF，所以不做「先命中哪个算哪个」的偷懒分派：
    4xx 优先（要先换签名），其次 5xx，再次网络，最后本地/未知。
    """
    clean = strip_urls(log)
    findings: list[FfmpegFailure] = []
    match_4xx = _4XX_RE.search(clean)
    if match_4xx:
        findings.append(
            FfmpegFailure(KIND_HTTP_4XX, retryable=False, refresh_lease=True, evidence=match_4xx.group(0))
        )
    match_5xx = _5XX_RE.search(clean)
    if match_5xx:
        findings.append(
            FfmpegFailure(KIND_HTTP_5XX, retryable=True, refresh_lease=False, evidence=match_5xx.group(0))
        )
    match_net = _NETWORK_RE.search(clean)
    if match_net:
        findings.append(
            FfmpegFailure(KIND_NETWORK, retryable=True, refresh_lease=False, evidence=match_net.group(0))
        )
    match_local = _LOCAL_RE.search(clean)
    if match_local:
        findings.append(
            FfmpegFailure(KIND_LOCAL, retryable=False, refresh_lease=False, evidence=match_local.group(0))
        )
    if not findings:
        findings.append(FfmpegFailure(KIND_UNKNOWN, retryable=False, refresh_lease=False, evidence=""))
    return tuple(findings)


def primary(log: str) -> FfmpegFailure:
    """取第一条命中作为动作依据（4xx → 5xx → network → local → unknown）。"""
    return classify_ffmpeg_failure(log)[0]
