# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""ffmpeg 失败分类（docs/10 §10 / §14-11）：4xx 不重连、5xx/网络才重连、无证据 unknown。"""

from __future__ import annotations

from api.services.live_errors import (
    KIND_HTTP_4XX,
    KIND_HTTP_5XX,
    KIND_LOCAL,
    KIND_NETWORK,
    KIND_UNKNOWN,
    classify_ffmpeg_failure,
    primary,
    strip_urls,
)


def test_4xx_does_not_reconnect_but_refreshes_lease():
    failure = primary("https://cdn.example/a.flv?sign=abc: HTTP error 403 Forbidden")
    assert failure.kind == KIND_HTTP_4XX
    assert failure.retryable is False
    assert failure.refresh_lease is True


def test_5xx_reconnects():
    failure = primary("Server returned 503 Service Unavailable")
    assert failure.kind == KIND_HTTP_5XX
    assert failure.retryable is True
    assert failure.refresh_lease is False


def test_network_break_reconnects():
    failure = primary("av_interleaved_write_frame(): Connection reset by peer")
    assert failure.kind == KIND_NETWORK
    assert failure.retryable is True


def test_cdn_closing_flv_is_network_retryable():
    """虎牙真机就是这两句：CDN 提前关连接，旧规则判 unknown 不重连，一场只录几秒。"""
    log = (
        "[flv @ 000001] Stream ends prematurely at 2871311, should be 18446744073709551615\n"
        "[in#0/flv @ 000001] Error during demuxing: I/O error"
    )
    failure = primary(log)
    assert failure.kind == KIND_NETWORK
    assert failure.retryable is True
    assert failure.refresh_lease is False


def test_local_error_is_not_retryable():
    failure = primary("concat.txt: No such file or directory")
    assert failure.kind == KIND_LOCAL
    assert failure.retryable is False


def test_url_is_stripped_so_signature_never_lands_in_evidence():
    log = "HTTP error 403 Forbidden https://cdn.example/live.flv?wsecret=SECRET&sign=1"
    clean = strip_urls(log)
    assert "SECRET" not in clean and "https://" not in clean
    for failure in classify_ffmpeg_failure(log):
        assert "http" not in failure.evidence


def test_no_evidence_yields_unknown():
    failure = primary("Conversion failed!")
    assert failure.kind == KIND_UNKNOWN
    assert failure.retryable is False
    assert failure.evidence == ""


def test_mixed_log_keeps_all_findings_in_order():
    """真实日志常同时有 403 和 EOF：4xx 必须排在最前面，先换签名再谈重连。"""
    log = "HTTP error 403 Forbidden\nEnd of file"
    kinds = [failure.kind for failure in classify_ffmpeg_failure(log)]
    assert kinds[0] == KIND_HTTP_4XX
    assert KIND_NETWORK in kinds
