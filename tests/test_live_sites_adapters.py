# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""B站 / 快手适配器解析（docs/10 §10 / §14-19）。全程注入假 transport，不联网。"""

from __future__ import annotations

import asyncio

import pytest

from api.services.live_sites.base import (
    PROTOCOL_FLV,
    PROTOCOL_HLS,
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
)
from api.services.live_sites.errors import ApiChanged, StreamUnavailable
from api.services.live_sites.sites import bilibili, kuaishou


class _Response:
    def __init__(self, payload=None, text="", status_code=200):
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.content = text.encode("utf-8")

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class _Transport:
    def __init__(self, routes):
        self._routes = routes
        self.calls: list[str] = []

    async def get(self, url, headers=None, timeout=10.0):
        self.calls.append(url)
        for prefix, response in self._routes.items():
            if url.startswith(prefix):
                return response
        raise AssertionError(f"未预置请求: {url.split('?')[0]}")


# ------------------------------------------------------------------ B站


def test_join_line_keeps_query_already_inside_base_url():
    """base_url 自带 `?`：正确拼法是 host + "/" + base + extra，多补一个 `?` 会 404。"""
    url = bilibili.join_line("https://cdn.example", "live/1.flv?expires=1", "&sign=2")
    assert url == "https://cdn.example/live/1.flv?expires=1&sign=2"


def test_join_line_adds_question_mark_when_extra_has_none():
    url = bilibili.join_line("https://cdn.example/", "live/1.flv", "sign=2")
    assert url == "https://cdn.example/live/1.flv?sign=2"
    assert bilibili.join_line("", "a.flv", "") == ""


def test_parse_room_detail_live_and_offline():
    live = bilibili.parse_room_detail(
        {"code": 0, "data": {"room_id": 7, "live_status": 1, "title": "标题", "uid": 99, "live_time": "2026-11-10 12:00:00"}},
        "7",
    )
    assert live.status == STATUS_LIVE and live.anchor_id == "99" and live.live_started_at > 0
    offline = bilibili.parse_room_detail({"code": 0, "data": {"room_id": 7, "live_status": 0}}, "7")
    assert offline.status != STATUS_LIVE and offline.reason.startswith("live_status=")


def test_parse_room_detail_rejects_api_change():
    with pytest.raises(ApiChanged):
        bilibili.parse_room_detail({"code": -400, "message": "something else"}, "7")


def test_parse_play_info_builds_flv_and_hls_lines_and_reports_real_quality():
    payload = {
        "code": 0,
        "data": {
            "playurl_info": {
                "playurl": {
                    "stream": [
                        {
                            "protocol_name": "http_stream",
                            "format": [
                                {
                                    "format_name": "flv",
                                    "codec": [
                                        {
                                            "codec_name": "avc",
                                            "base_url": "/live/1.flv?expires=1",
                                            "current_qn": 250,
                                            "accept_qn": [10000, 400, 250],
                                            "url_info": [{"host": "https://cdn.example", "extra": "&sign=2"}],
                                        }
                                    ],
                                }
                            ],
                        },
                        {
                            "protocol_name": "http_hls",
                            "format": [
                                {
                                    "format_name": "ts",
                                    "codec": [
                                        {
                                            "codec_name": "avc",
                                            "base_url": "/live/1.m3u8?expires=1",
                                            "current_qn": 250,
                                            "accept_qn": [10000, 250],
                                            "url_info": [{"host": "https://cdn.example", "extra": "&sign=2"}],
                                        }
                                    ],
                                }
                            ],
                        },
                    ]
                }
            }
        },
    }
    info = bilibili.parse_play_info(payload, "7", requested_qn="10000")
    assert {line.protocol for line in info.lines} == {PROTOCOL_FLV, PROTOCOL_HLS}
    assert info.lines[0].url == "https://cdn.example/live/1.flv?expires=1&sign=2"
    assert info.applied_quality_id == "250"
    assert info.quality_unconfirmed is True  # 点原画实给 250，必须如实标
    labels = {item["quality_id"]: item["quality_label"] for item in info.qualities}
    assert labels["10000"] == "原画" and labels["250"] == "超清"


def test_parse_play_info_without_lines_raises_stream_unavailable():
    with pytest.raises(StreamUnavailable):
        bilibili.parse_play_info({"code": 0, "data": {"playurl_info": {"playurl": {"stream": []}}}}, "7")


def test_bilibili_adapter_uses_injected_transport_and_fills_anchor_name():
    transport = _Transport(
        {
            bilibili.API_ROOM: _Response(
                {"code": 0, "data": {"room_id": 7, "live_status": 1, "title": "T", "uid": 99}}
            ),
            bilibili.API_MASTER: _Response({"code": 0, "data": {"info": {"uid": 99, "uname": "主播"}}}),
        }
    )
    site = bilibili.BilibiliSite(transport=transport)
    detail = asyncio.run(site.get_room_detail("7"))
    assert detail.anchor_name == "主播" and detail.status == STATUS_LIVE
    assert all("api.live.bilibili.com" in url for url in transport.calls)


# ------------------------------------------------- B站批量开播态（§24）


def _batch_payload(items):
    return {"code": 0, "data": {"by_room_ids": items}}


def test_parse_room_status_batch_real_world_sample():
    """2026-11-11 真机样本：短号 1 返回长号 5440，不存在的房间压根不返回。"""
    payload = _batch_payload(
        {
            "5440": {"room_id": 5440, "short_id": 1, "live_status": 2},
            "21452505": {"room_id": 21452505, "short_id": 0, "live_status": 0},
            "1867552930": {"room_id": 1867552930, "short_id": 0, "live_status": 1},
        }
    )
    result = bilibili.parse_room_status_batch(
        payload, ["1867552930", "21452505", "1", "999999999999"]
    )
    assert result == {
        "1867552930": STATUS_LIVE,
        "21452505": STATUS_OFFLINE,
        # 轮播与逐个查询路径一致，都算 offline
        "1": STATUS_OFFLINE,
    }
    # 平台没给信息 → 不能出现在结果里，由巡检填 unknown；
    # 猜成 offline 会停掉正在录的会话。
    assert "999999999999" not in result


def test_parse_room_status_batch_unknown_and_api_change():
    payload = _batch_payload(
        {
            "7": {"room_id": 7, "short_id": 0, "live_status": 7},
            "8": {"room_id": 8, "short_id": 0, "live_status": 1},
        }
    )
    assert bilibili.parse_room_status_batch(payload, ["7", "8"]) == {
        "7": STATUS_UNKNOWN,
        "8": STATUS_LIVE,
    }
    with pytest.raises(ApiChanged):
        bilibili.parse_room_status_batch({"code": -400, "message": "bad"}, ["7"])
    with pytest.raises(ApiChanged):
        bilibili.parse_room_status_batch({"code": 0, "data": {"by_room_ids": []}}, ["7"])


def test_parse_room_status_batch_accepts_string_live_status():
    """B站部分接口会把数字以字符串返回；按数字严格比较会把在播判成 unknown。"""
    payload = _batch_payload(
        {
            "7": {"room_id": 7, "live_status": "1"},
            "8": {"room_id": 8, "live_status": "0"},
            "9": {"room_id": 9, "live_status": "2"},
        }
    )
    assert bilibili.parse_room_status_batch(payload, ["7", "8", "9"]) == {
        "7": STATUS_LIVE,
        "8": STATUS_OFFLINE,
        "9": STATUS_OFFLINE,
    }


def test_parse_room_status_batch_prefers_direct_long_id_over_short_id():
    """短号恰好也是另一个房间的长号键时，直接键优先，不许串房间。"""
    payload = _batch_payload(
        {
            "100": {"room_id": 100, "short_id": 200, "live_status": 1},
            "200": {"room_id": 200, "short_id": 0, "live_status": 0},
        }
    )
    result = bilibili.parse_room_status_batch(payload, ["100", "200"])
    assert result == {"100": STATUS_LIVE, "200": STATUS_OFFLINE}


def test_bilibili_batch_request_uses_repeated_room_ids_and_dedupes():
    transport = _Transport(
        {
            bilibili.API_ROOM_BASE: _Response(_batch_payload({"7": {"room_id": 7, "live_status": 1}})),
        }
    )
    site = bilibili.BilibiliSite(transport=transport)
    result = asyncio.run(site.get_room_status_batch(["7", "7", "", "  ", None]))
    assert result == {"7": STATUS_LIVE}
    assert len(transport.calls) == 1
    url = transport.calls[0]
    assert "req_biz=web_room_componet" in url
    assert "room_ids=7" in url and url.count("room_ids=") == 1, "重复 id 要去掉"


def test_bilibili_batch_splits_into_chunks_and_merges(monkeypatch):
    monkeypatch.setattr(bilibili, "ROOM_BATCH_SIZE", 2)
    payload = _batch_payload(
        {
            "1": {"room_id": 1, "live_status": 1},
            "2": {"room_id": 2, "live_status": 0},
            "3": {"room_id": 3, "live_status": 1},
        }
    )
    transport = _Transport({bilibili.API_ROOM_BASE: _Response(payload)})
    site = bilibili.BilibiliSite(transport=transport)
    result = asyncio.run(site.get_room_status_batch(["1", "2", "3"]))
    assert result == {"1": STATUS_LIVE, "2": STATUS_OFFLINE, "3": STATUS_LIVE}
    assert len(transport.calls) == 2
    assert "room_ids=1&room_ids=2" in transport.calls[0], "必须重复参数，不能用逗号"
    assert "room_ids=3" in transport.calls[1]


def test_bilibili_batch_empty_list_does_not_hit_network():
    transport = _Transport({})
    site = bilibili.BilibiliSite(transport=transport)
    assert asyncio.run(site.get_room_status_batch([])) == {}
    assert transport.calls == []


def test_bilibili_batch_failure_is_raised_not_swallowed():
    """批量失败要抛出去，patrol 才会退回逐个；静默成功会伪装成「查过了」。"""
    transport = _Transport(
        {bilibili.API_ROOM_BASE: _Response({"code": -400, "message": "bad"})}
    )
    site = bilibili.BilibiliSite(transport=transport)
    with pytest.raises(ApiChanged):
        asyncio.run(site.get_room_status_batch(["7"]))


# ------------------------------------------------------------------ 快手


def test_kuaishou_unescapes_slashes_before_parsing():
    page = r'"playUrls":[{"url":"https:\u002F\u002Ftx-origin.pull.yximgs.com\u002Fa\u002Fb.flv"}]'
    urls = kuaishou.parse_play_urls(page)
    assert urls == ["https://tx-origin.pull.yximgs.com/a/b.flv"]


def test_kuaishou_dedupes_and_ignores_non_media():
    page = (
        '"playUrls":['
        '{"url":"https://cdn.example/a/b.flv"},'
        '{"url":"https://cdn.example/a/b.flv"},'
        '{"url":"https://cdn.example/a/b.jpg"}'
        "]"
    )
    assert kuaishou.parse_play_urls(page) == ["https://cdn.example/a/b.flv"]


def test_kuaishou_without_play_urls_raises_instead_of_claiming_offline():
    with pytest.raises(StreamUnavailable):
        kuaishou.build_play_info("<html>no stream</html>", "room")


def test_kuaishou_room_detail_is_unknown_when_no_stream_evidence():
    transport = _Transport({kuaishou.PAGE_URL.format(room_id="abc"): _Response(text="<html></html>")})
    site = kuaishou.KuaishouSite(transport=transport)
    detail = asyncio.run(site.get_room_detail("abc"))
    assert detail.status == STATUS_UNKNOWN
    assert "证据不足" in detail.reason


def test_kuaishou_room_detail_reads_author_from_playlist():
    page = (
        '<script>{"liveroom":{"noticeList":[{"userName":"快手平台帐号"}],'
        '"playList":[{"liveStream":{"id":"s1"},'
        '"author":{"id":"3xabc","name":"主播甲"}}],"'
        '"playUrls":[{"url":"https:\\u002F\\u002Fcdn.example\\u002Fb.flv"}]}}</script>'
    )
    transport = _Transport({kuaishou.PAGE_URL.format(room_id="abc"): _Response(text=page)})
    site = kuaishou.KuaishouSite(transport=transport)
    detail = asyncio.run(site.get_room_detail("abc"))
    assert detail.status == STATUS_LIVE
    assert detail.anchor_name == "主播甲" and detail.anchor_id == "3xabc"


def test_kuaishou_system_notice_is_never_used_as_anchor_name():
    """``liveroom.noticeList[].userName`` 是系统公告（值恒为「快手平台帐号」）。

    实测房间页把它放在 ``playList`` 之前，取「第一个 userName」就会把公告当主播，
    素材作者因此写错，且与 ``creator_hash`` 指向的真实主播对不上。
    """
    page = (
        '<script>{"liveroom":{"noticeList":[{"userName":"快手平台帐号"}],'
        '"playList":[{"liveStream":{"id":"s1"}}],"'
        '"playUrls":[{"url":"https:\\u002F\\u002Fcdn.example\\u002Fb.flv"}]}}</script>'
    )
    meta = kuaishou.parse_room_meta(page, "abc")
    assert meta["anchor_name"] == ""
    assert meta["anchor_name"] != "快手平台帐号"
