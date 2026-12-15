# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""虎牙 WUP native FLV 凭据（docs/10 §34）离线断言。

请求体 golden 来自 2026-11-12 真机：176 字节 POST ``wup.huya.com`` 回 200。
用它把 Tars 编码钉死——线格式错一个字节，服务端就不会给 token。
"""
from __future__ import annotations

import asyncio
import base64
import json
import struct
import time

import pytest

from api.services.live_sites import signing, wup
from api.services.live_sites.errors import ApiChanged, NetworkFailure, StreamUnavailable
from api.services.live_sites.sites import huya

STREAM_NAME = (
    "333393123-333393123-1431912559996305408-666909702-10057-A-0-1-imgplus"
)
# 真机 WUP 请求体（不含任何凭据，只有流名与 native 身份常量）
GOLDEN_REQUEST_HEX = (
    "000000b010032c3c4c56066c6976657569661167657443646e546f6b656e496e666f45787d000100"
    "820800010604745265711d0000750a060016453333333339333132332d3333333339333132332d31"
    "3433313931323535393939363330353430382d3636363930393730322d31303035372d412d302d31"
    "2d696d67706c75732c3a0c16002600361770635f6578652637303630303030266f6666696369616c"
    "46005c660076000b40420b8c980ca80c"
)


def _token(ws_time: str | None = None) -> str:
    template = base64.b64encode(b"$0|$1|$2|$3").decode("ascii")
    stamp = ws_time or format(int(time.time()), "x")
    return (
        f"wsSecret=placeholder&wsTime={stamp}&fm={template}"
        "&ctype=huya_pc_exe&fs=bgct&t=100"
    )


def _wup_response(code: int = 0, token: str | None = None, expire_time: int = 300) -> bytes:
    """用 Tars writer 拼一份应答（不含真实凭据）。"""
    token = _token() if token is None else token
    rsp = wup._struct(0, wup._str(0, token) + wup._int(1, expire_time))
    params = [
        (wup._str(0, ""), wup._bytes(1, wup._int(0, code))),
        (wup._str(0, "tRsp"), wup._bytes(1, rsp)),
    ]
    buffer = wup._map(0, params)
    body = (
        wup._int(1, 3) + wup._int(2, 0) + wup._int(3, 0) + wup._int(4, 0)
        + wup._str(5, "liveui") + wup._str(6, "getCdnTokenInfoEx")
        + wup._bytes(7, buffer) + wup._int(8, 0)
        + wup._map(9, []) + wup._map(10, [])
    )
    return struct.pack(">i", len(body) + 4) + body


class _Response:
    def __init__(self, payload=None, content=None, status_code=200):
        self.status_code = status_code
        self.text = json.dumps(payload) if payload is not None else ""
        self.content = content if content is not None else self.text.encode("utf-8")
        self.headers = {}


class _Transport:
    def __init__(self, profile, response, *, status_code=200):
        self.profile = profile
        self.response = response
        self.status_code = status_code
        self.posts: list[tuple[str, bytes, dict]] = []

    async def get(self, url, headers=None, timeout=10.0):
        assert url.startswith(signing.HUYA_PROFILE_API), url
        return _Response(payload=self.profile)

    async def post(self, url, headers=None, data=None, timeout=10.0, content=None):
        assert url == signing.HUYA_WUP_API, url
        self.posts.append((url, content, headers or {}))
        if isinstance(self.response, _Response):
            return self.response
        return _Response(content=self.response, status_code=self.status_code)


def _profile(cdns=("AL", "TX")):
    anti = "wsSecret=unitsecret&wsTime=6af5a1cf&ctype=tars_mp&fs=bgct&t=102"
    bases = [
        {
            "sCdnType": cdn,
            "lPresenterUid": 333393123,
            "sStreamName": "unit-stream",
            "sFlvUrl": f"http://{cdn.lower()}.flv.huya.com/src",
            "sFlvAntiCode": anti,
            "sFlvUrlSuffix": "flv",
            "sHlsUrl": f"http://{cdn.lower()}.hls.huya.com/src",
            "sHlsAntiCode": anti,
            "sHlsUrlSuffix": "m3u8",
        }
        for cdn in cdns
    ]
    return {
        "status": 200,
        "data": {
            "liveStatus": "ON",
            "liveData": {"introduction": "测试标题", "startTime": 1700000000},
            "profileInfo": {"nick": "测试主播", "uid": 333393123},
            "stream": {
                "baseSteamInfoList": bases,
                "flv": {"multiLine": [
                    {"url": f"http://{c.lower()}.flv.huya.com/src/x.flv", "cdnType": c}
                    for c in cdns
                ]},
                "hls": {"multiLine": [
                    {"url": f"http://{c.lower()}.hls.huya.com/src/x.m3u8", "cdnType": c}
                    for c in cdns
                ]},
            },
        },
    }


# ------------------------------------------------------------------ 线格式


def test_wup_request_matches_real_machine_golden():
    body = wup.cdn_token_request(STREAM_NAME)
    assert len(body) == 176
    assert body.hex() == GOLDEN_REQUEST_HEX
    assert struct.unpack(">i", body[:4])[0] == len(body)
    # 身份常量不能退化成页面 UA 或页面 vappid
    assert b"pc_exe&7060000&official" in body
    assert b"liveui" in body and b"getCdnTokenInfoEx" in body


def test_signing_wup_helpers_keep_the_same_native_identity():
    body = signing.huya_cdn_token_request(STREAM_NAME)
    assert body == wup.cdn_token_request(STREAM_NAME)
    headers = signing.huya_wup_headers()
    assert headers["content-type"] == "application/x-wup"
    assert headers["user-agent"] == signing.HUYA_MEDIA_UA
    assert headers["referer"] == signing.HUYA_ORIGIN + "/"
    assert signing.HUYA_NATIVE_TARS_UA == "pc_exe&7060000&official"
    assert signing.HUYA_TOKEN_APP_ID == 66
    now = time.time()
    token = _token()
    assert signing.huya_token_invalid_at(token, 300, now) == wup.token_invalid_at(
        token, 300, now
    )
    assert signing.parse_huya_cdn_token(_wup_response()).expire_time == 300


def test_wup_request_rejects_empty_stream_name():
    with pytest.raises(ValueError):
        wup.cdn_token_request("")


def test_parse_cdn_token_response_reads_code_token_and_expiry():
    expected = _token()
    result = wup.parse_cdn_token_response(_wup_response(token=expected))
    assert result.code == 0
    assert result.token == expected
    assert "wsTime=" in result.token and "fm=" in result.token
    assert result.expire_time == 300
    assert set(result.param_keys) == {"", "tRsp"}


def test_parse_cdn_token_response_never_returns_a_successful_empty_credential():
    broken = _wup_response(code=7, token="")
    result = wup.parse_cdn_token_response(broken)
    assert result.code == 7 and result.token == ""


@pytest.mark.parametrize("status", [400, 403, 500, 503])
def test_parse_cdn_token_response_rejects_non_200(status):
    with pytest.raises(ValueError):
        wup.parse_cdn_token_response(_wup_response(), status=status)


def test_parse_cdn_token_response_rejects_broken_packets():
    with pytest.raises(ValueError):
        wup.parse_cdn_token_response(b"\x00\x00")
    good = bytearray(_wup_response())
    good[4] = 0x20  # version 字段改成非 TUP3
    with pytest.raises(ValueError):
        wup.parse_cdn_token_response(bytes(good))
    prefix = bytearray(_wup_response())
    prefix[:4] = struct.pack(">i", 99999)
    with pytest.raises(ValueError):
        wup.parse_cdn_token_response(bytes(prefix))
    with pytest.raises(ValueError):
        wup.parse_cdn_token_response(b"not-a-wup-packet-at-all")


def test_token_invalid_at_takes_the_earlier_bound():
    now = time.time()
    stamp = format(int(now), "x")
    token = _token(stamp)
    # 相对秒数（真机口径）：收到后 300 s，与 wsTime+300 基本一致
    assert wup.token_invalid_at(token, 300, now) == pytest.approx(now + 300, abs=2)
    # 更早的绝对时间戳（秒）要赢
    assert wup.token_invalid_at(token, int(now) + 10, now) == pytest.approx(now + 10, abs=2)
    # 毫秒时间戳也要按毫秒解释，不能当成「从现在起 1.7e12 秒」
    assert wup.token_invalid_at(token, int(now * 1000) + 5000, now) == pytest.approx(now + 5, abs=2)
    # wsTime + 300 是硬上界，iExpireTime 说更久也不能延长
    assert wup.token_invalid_at(token, 9999999999999, now) == pytest.approx(now + 300, abs=2)


def test_token_invalid_at_rejects_missing_or_bogus_wstime():
    with pytest.raises(ValueError):
        wup.token_invalid_at("fm=xx&ctype=huya_pc_exe", 300, time.time())
    with pytest.raises(ValueError):
        wup.token_invalid_at("wsTime=zzzz", 300, time.time())


# ------------------------------------------------------------------ 适配器


def test_native_play_info_signs_every_flv_line_and_leaves_hls_out():
    transport = _Transport(_profile(), _wup_response())
    site = huya.HuyaSite(transport=transport)
    info = asyncio.run(site.get_native_play_info("10188"))
    assert [line.protocol for line in info.lines] == ["flv", "flv"]
    # 两条 CDN 共用一个 streamName，WUP 只发一次；HLS 不参与 native 凭据
    assert len(transport.posts) == 1
    url, body, headers = transport.posts[0]
    assert url == signing.HUYA_WUP_API
    assert body == signing.huya_cdn_token_request("unit-stream")
    assert headers["content-type"] == "application/x-wup"
    for line in info.lines:
        assert "wsSecret=unitsecret" not in line.url  # 不是原串
        assert "seqid=" in line.url and "codec=264" in line.url
        assert "wsSecret=placeholder" not in line.url  # 模板已重签
        assert line.headers["user-agent"] == signing.HUYA_MEDIA_UA


def test_default_path_does_not_touch_wup():
    transport = _Transport(_profile(), _wup_response())
    site = huya.HuyaSite(transport=transport)
    info = asyncio.run(site.get_play_info("10188"))
    assert transport.posts == []
    assert [line.protocol for line in info.lines] == ["flv", "flv", "hls", "hls"]
    assert "wsSecret=unitsecret" in info.lines[0].url


@pytest.mark.parametrize(
    "response,expected",
    [
        (_wup_response(code=7, token=""), StreamUnavailable),
        (_wup_response(token=""), StreamUnavailable),
        (_wup_response(token="fm=abc&wsTime=1"), StreamUnavailable),
    ],
)
def test_native_play_info_never_returns_empty_or_expired_credential(response, expected):
    transport = _Transport(_profile(), response)
    site = huya.HuyaSite(transport=transport)
    with pytest.raises(expected):
        asyncio.run(site.get_native_play_info("10188"))


def test_native_play_info_classifies_wup_failures():
    site = huya.HuyaSite(transport=_Transport(
        _profile(), _Response(content=b"", status_code=503)
    ))
    with pytest.raises(NetworkFailure):
        asyncio.run(site.get_native_play_info("10188"))
    site = huya.HuyaSite(transport=_Transport(
        _profile(), _Response(content=b"", status_code=403)
    ))
    with pytest.raises(ApiChanged):
        asyncio.run(site.get_native_play_info("10188"))
    site = huya.HuyaSite(transport=_Transport(_profile(), b"not-a-wup-packet"))
    with pytest.raises(ApiChanged):
        asyncio.run(site.get_native_play_info("10188"))


def test_native_play_info_without_flv_lines_raises():
    profile = _profile()
    profile["data"]["stream"]["flv"]["multiLine"] = []
    site = huya.HuyaSite(transport=_Transport(profile, _wup_response()))
    with pytest.raises(StreamUnavailable):
        asyncio.run(site.get_native_play_info("10188"))
