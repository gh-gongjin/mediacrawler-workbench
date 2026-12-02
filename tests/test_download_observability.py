# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载过程可观测（P0-1）：错误归类、测速 / ETA、分轨信息与自适应并发。"""

from __future__ import annotations

import pytest

from api.services import link_download


@pytest.fixture(autouse=True)
def _clear_site_strikes():
    link_download._SITE_STRIKES.clear()
    yield
    link_download._SITE_STRIKES.clear()


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture()
def clock(monkeypatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(link_download.time, "monotonic", fake)
    return fake


class TestErrorCode:
    def test_should_map_login_when_text_mentions_sign_in(self):
        assert link_download._error_code("ERROR: Sign in to confirm your age") == "login_required"

    def test_should_map_login_when_chinese_text(self):
        assert link_download._error_code("该视频需要登录后才能观看") == "login_required"

    def test_should_map_rate_limited_when_429(self):
        assert link_download._error_code("HTTP Error 429: Too Many Requests") == "rate_limited"

    def test_should_map_network_when_timeout(self):
        assert link_download._error_code("The read operation timed out") == "network"

    def test_should_map_forbidden_when_http_403(self):
        # 实跑直链返回「媒体地址返回 HTTP 403」，旧规则不命中会退化成原文
        assert link_download._error_code("媒体地址返回 HTTP 403") == "forbidden"
        assert link_download._error_code("HTTP Error 403: Forbidden") == "forbidden"

    def test_should_map_geo_blocked(self):
        assert link_download._error_code("This video is not available in your country") == "geo_blocked"

    def test_should_map_disk_full(self):
        assert link_download._error_code("OSError: [Errno 28] No space left on device") == "disk_full"

    def test_should_map_unsupported(self):
        assert link_download._error_code("Unsupported URL: https://example.com/x") == "unsupported"

    def test_should_return_none_when_text_is_empty_or_unknown(self):
        assert link_download._error_code("") is None
        assert link_download._error_code("something odd happened") is None

    def test_should_prefer_first_matching_rule(self):
        # 「不支持」排在登录之前：同时命中时以更具体的 unsupported 为准
        assert link_download._error_code("不支持的登录地址") == "unsupported"


class TestRejectCode:
    def test_should_label_queue_closed(self):
        assert link_download._reject_code(link_download.QUEUE_CLOSED) == "queue_closed"

    def test_should_label_queue_full(self):
        assert link_download._reject_code("队列已满（20）") == "queue_full"

    def test_should_label_capacity_reduced(self):
        assert link_download._reject_code("排队上限已调小") == "capacity_reduced"

    def test_should_fallback_to_rejected(self):
        assert link_download._reject_code("未知原因") == "rejected"


class TestProgressMeter:
    def test_should_report_zero_speed_and_no_eta_on_first_sample(self, clock):
        meter = link_download._ProgressMeter()
        assert meter.update("v", 0, 1000) == (0, None)

    def test_should_measure_speed_and_eta_from_window(self, clock):
        meter = link_download._ProgressMeter()
        meter.update("v", 0, 1000)
        clock.now = 1.0
        speed, eta = meter.update("v", 100, 1000)
        assert speed == 100
        assert eta == 9

    def test_should_smooth_with_ema(self, clock):
        meter = link_download._ProgressMeter()
        meter.update("v", 0, 1000)
        clock.now = 1.0
        meter.update("v", 100, 1000)
        clock.now = 2.0
        speed, eta = meter.update("v", 300, 1000)
        # 瞬时 150，EMA = 100*0.6 + 150*0.4 = 120
        assert speed == 120
        assert eta == int(700 / 120)

    def test_should_reset_window_when_track_switches(self, clock):
        meter = link_download._ProgressMeter()
        meter.update("video", 0, 1000)
        clock.now = 1.0
        meter.update("video", 500, 1000)
        clock.now = 2.0
        assert meter.update("audio", 0, 100) == (0, None)
        clock.now = 3.0
        speed, eta = meter.update("audio", 10, 100)
        assert speed == 10
        assert eta == 9

    def test_should_return_no_eta_when_total_unknown(self, clock):
        meter = link_download._ProgressMeter()
        meter.update("v", 0, None)
        clock.now = 1.0
        speed, eta = meter.update("v", 100, None)
        assert speed == 100
        assert eta is None

    def test_should_return_no_eta_when_already_downloaded(self, clock):
        meter = link_download._ProgressMeter()
        meter.update("v", 0, 100)
        clock.now = 1.0
        speed, eta = meter.update("v", 100, 100)
        assert speed == 100
        assert eta is None

    def test_should_ignore_backwards_progress(self, clock):
        meter = link_download._ProgressMeter()
        meter.update("v", 500, 1000)
        clock.now = 1.0
        speed, _ = meter.update("v", 400, 1000)
        assert speed == 0


class TestAdaptiveConcurrency:
    def test_should_keep_four_when_adaptive_is_off(self, monkeypatch):
        monkeypatch.setattr(
            link_download.download_settings, "get", lambda: {"adaptive_concurrency": False}
        )
        for _ in range(3):
            link_download._note_site_result("bilibili.com", ok=False)
        assert link_download._fragment_concurrency("bilibili.com") == 4

    def test_should_drop_concurrency_after_repeated_failures(self, monkeypatch):
        monkeypatch.setattr(
            link_download.download_settings, "get", lambda: {"adaptive_concurrency": True}
        )
        link_download._note_site_result("bilibili.com", ok=False)
        assert link_download._fragment_concurrency("bilibili.com") == 3
        link_download._note_site_result("bilibili.com", ok=False)
        assert link_download._fragment_concurrency("bilibili.com") == 2
        link_download._note_site_result("bilibili.com", ok=False)
        link_download._note_site_result("bilibili.com", ok=False)
        assert link_download._fragment_concurrency("bilibili.com") == 1

    def test_should_recover_one_step_on_success(self, monkeypatch):
        monkeypatch.setattr(
            link_download.download_settings, "get", lambda: {"adaptive_concurrency": True}
        )
        for _ in range(3):
            link_download._note_site_result("x.com", ok=False)
        link_download._note_site_result("x.com", ok=True)
        assert link_download._fragment_concurrency("x.com") == 2

    def test_should_isolate_sites(self, monkeypatch):
        monkeypatch.setattr(
            link_download.download_settings, "get", lambda: {"adaptive_concurrency": True}
        )
        link_download._note_site_result("a.com", ok=False)
        assert link_download._fragment_concurrency("a.com") == 3
        assert link_download._fragment_concurrency("b.com") == 4

    def test_should_ignore_empty_site(self):
        link_download._note_site_result("", ok=False)
        assert link_download._SITE_STRIKES == {}


class TestTrackMeta:
    def test_should_label_audio_only(self):
        assert link_download._track_meta({"vcodec": "none", "acodec": "aac"}) == (
            "音频轨",
            None,
            None,
        )

    def test_should_label_video_only(self):
        assert link_download._track_meta({"vcodec": "avc1", "acodec": "none"}) == (
            "视频轨",
            None,
            None,
        )

    def test_should_leave_label_empty_for_muxed(self):
        assert link_download._track_meta({"vcodec": "avc1", "acodec": "aac"}) == ("", None, None)

    def test_should_index_requested_formats(self):
        info = {
            "vcodec": "none",
            "acodec": "aac",
            "format_id": "140",
            "requested_formats": [{"format_id": "137"}, {"format_id": "140"}],
        }
        assert link_download._track_meta(info) == ("音频轨", 2, 2)

    def test_should_keep_total_when_current_format_unknown(self):
        info = {
            "vcodec": "none",
            "acodec": "aac",
            "format_id": "999",
            "requested_formats": [{"format_id": "137"}, {"format_id": "140"}],
        }
        assert link_download._track_meta(info) == ("音频轨", None, 2)
