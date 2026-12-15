# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""按参照项目口径接入的三家正式适配器 + 共享签名层（docs/10 §26）。

全程注入假 async transport，单测不联网。覆盖三件事：

1. 签名/解析纯函数可离线断言（确定性、对入参敏感、坏输入要抛）；
2. 运行时适配器真产出 ``LiveLine``，失败按 ``SiteError`` 分类、
   拿不到证据时状态是 ``unknown`` 而不是猜 ``offline``；
3. 注册表、接入骨架与「不伪造可用状态」的边界（空线路要抛、清晰度不冒充实给档位）。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import random
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from api.services.live_sites import signing
from api.services.live_sites.base import (
    PROTOCOL_FLV,
    PROTOCOL_HLS,
    STATUS_LIVE,
    STATUS_OFFLINE,
    STATUS_UNKNOWN,
)
from api.services.live_sites.errors import ApiChanged, NetworkFailure, StreamUnavailable
from api.services.live_sites.site_recipe import all_recipe_ids, recipe_for
from api.services.live_sites.sites import (
    acfun,
    baidulive,
    cc,
    douyin,
    douyu,
    huya,
    inke,
    kilakila,
    kugoulive,
    missevan,
    sixroom,
    weibo,
    xiaohongshu,
    yy,
)
from api.services.live_sites import registry


class _Headers(dict):
    """httpx.Headers 的最小替身：保留重复的 set-cookie。"""

    def get_list(self, key):
        value = self.get(key, "")
        return value.split("\n") if value else []


class _Response:
    def __init__(self, payload=None, text=None, status_code=200, headers=None):
        self.status_code = status_code
        self.headers = _Headers(headers or {})
        if text is None:
            text = json.dumps(payload) if payload is not None else ""
        self.text = text
        self.content = text.encode("utf-8")


class _Transport:
    """按 URL 前缀分发；响应可以是对象，也可以是 (url, data) -> 响应 的工厂。"""

    def __init__(self, routes):
        self._routes = routes
        self.gets: list[tuple[str, dict | None]] = []
        self.posts: list[tuple[str, dict | None, dict | None]] = []

    def _pick(self, url, data=None):
        for prefix, response in self._routes.items():
            if url.startswith(prefix):
                return response(url, data) if callable(response) else response
        raise AssertionError(f"未预置请求: {url.split('?')[0]}")

    async def get(self, url, headers=None, timeout=10.0):
        self.gets.append((url, headers))
        return self._pick(url)

    async def post(self, url, headers=None, data=None, timeout=10.0, content=None):
        # content 是 YY stream-manager 的 JSON 原始正文通道（表单通道是 data）
        self.posts.append((url, data if data is not None else content, headers))
        return self._pick(url, data)


# ------------------------------------------------------------- 共享签名层


def _descriptor():
    return {
        "error": 0,
        "data": {
            "key": "unit-key", "rand_str": "unit-rand", "enc_data": "unit-enc",
            "enc_time": 2, "expire_at": 9999999999, "is_special": 0,
        },
    }


def test_douyu_signed_form_is_deterministic_with_11_fields():
    descriptor = signing.parse_descriptor(_descriptor())
    first = signing.signed_form(descriptor, room_id="7", tt=1700000000, did="d" * 32)
    second = signing.signed_form(descriptor, room_id="7", tt=1700000000, did="d" * 32)
    assert first == second
    assert len(first) == 11
    assert set(first) == {
        "enc_data", "tt", "did", "auth", "cdn", "rate", "hevc", "fa",
        "ive", "ver", "iar",
    }
    assert first["auth"] == signing.build_auth(descriptor, "7", 1700000000)
    assert first["ver"] == "Douyu_new"
    # 房间号 / 时间戳进盐，换一个就换签名（除非 is_special=1）
    assert signing.build_auth(descriptor, "8", 1700000000) != first["auth"]


def test_douyu_descriptor_rejects_changed_shape():
    with pytest.raises(ValueError):
        signing.parse_descriptor({"data": None})
    with pytest.raises(ValueError):
        signing.parse_descriptor({"data": {"key": "k"}})
    bad = _descriptor()
    bad["data"]["enc_time"] = 99999
    with pytest.raises(ValueError):
        signing.parse_descriptor(bad)


def test_douyu_cdn_choices_dedupes_and_play_lines_need_both_parts():
    payload = {
        "error": 0,
        "data": {
            "rtmp_url": "https://cdn.example/live/",
            "rtmp_live": "/stream.flv",
            "cdnsWithName": [{"cdn": "a"}, {"cdn": "a"}, {"cdn": "b"}, {}],
        },
    }
    assert signing.cdn_choices(payload) == ["a", "b"]
    assert signing.douyu_play_lines(payload)[0]["url"] == "https://cdn.example/live/stream.flv"
    assert signing.douyu_play_lines({"error": -9, "data": payload["data"]}) == []


def test_huya_rotate_uid_and_anticode_are_resigned():
    uid = 1234567890
    ws_hex = "69000000"
    fm = base64.b64encode(b"seed=$0|$1|$2|$3").decode("ascii")
    anti = urlencode({
        "fm": fm, "wsTime": ws_hex, "ctype": "huya_webh5", "t": "100",
        "seqid": "0", "wsSecret": "stale", "u": "0",
    })
    query = signing.sign_anti_code(
        anti, stream_name="unit-stream", uid=uid, now_ms=int(ws_hex, 16) * 1000
    )
    pairs = parse_qs(query)
    assert "fm" not in pairs and "wsSecret" in pairs
    assert pairs["wsSecret"][0] != "stale"
    assert pairs["seqid"][0] == str(uid + int(ws_hex, 16) * 1000)
    # 精确到签名值：只断言「不是旧值」会让「用未旋转 uid / 空模板重签」蒙混过关
    now_ms = int(ws_hex, 16) * 1000
    inner = hashlib.md5(f"{uid + now_ms}|huya_webh5|100".encode("utf-8")).hexdigest()
    expected = hashlib.md5(
        f"seed={signing.rotate_uid(uid)}|unit-stream|{inner}|{ws_hex}".encode("utf-8")
    ).hexdigest()
    assert pairs["wsSecret"][0] == expected
    assert signing.rotate_uid(uid) != uid
    assert signing.huya_secure_base("http://al.flv.huya.com/x") == "https://al.flv.huya.com/x"


def test_huya_page_title_and_nick_are_read_without_fabricating():
    fields = signing.parse_stream_fields(_huya_page())
    assert fields["title"] == "测试主播-CS2"
    assert fields["nick"] == "测试主播"
    # 页面什么都不给时留空，由上层回落「平台 · 房间号」，不编主播名
    empty = signing.parse_stream_fields("<html><body>关播</body></html>")
    assert empty["title"] == "" and empty["nick"] == ""


def test_huya_sign_anti_code_rejects_expired_or_broken_template():
    stale = urlencode({"fm": base64.b64encode(b"$0$1$2$3").decode(), "wsTime": "100"})
    with pytest.raises(ValueError, match="过期"):
        signing.sign_anti_code(stale, stream_name="s", uid=1, now_ms=1000000000000)
    with pytest.raises(ValueError, match="占位符"):
        signing.sign_anti_code(
            urlencode({"fm": base64.b64encode(b"no placeholders").decode(), "wsTime": "ffffffff"}),
            stream_name="s", uid=1, now_ms=0,
        )


def test_douyin_anonymous_cookie_needs_ttwid_and_first_web_rid():
    headers = {
        "set-cookie": (
            "ttwid=unit_ttwid; Path=/; Domain=.douyin.com\n"
            "UIFID_TEMP=unit_uifid; Path=/\n"
            "other=ignored; Path=/"
        )
    }
    cookie = signing.anonymous_cookie(headers)
    assert "ttwid=unit_ttwid" in cookie and "UIFID_TEMP=unit_uifid" in cookie
    assert "other=" not in cookie
    assert signing.anonymous_cookie({"set-cookie": "other=1; Path=/"}) == ""
    # 只有 UIFID_TEMP 也不算拿到匿名身份；否则「删掉 ttwid 校验」会变成等价变异
    assert signing.anonymous_cookie({"set-cookie": "UIFID_TEMP=only_uifid; Path=/"}) == ""
    assert signing.first_web_rid({"data": [{"room": {"web_rid": "313415256138"}}]}) == "313415256138"
    assert signing.first_web_rid({"data": []}) == ""


def test_douyin_signed_url_is_deterministic_and_sensitive_to_query_and_ua():
    base = signing.DOUYIN_ENTER_API
    params = {"web_rid": "1", "app_name": "douyin_web"}
    url1 = signing.signed_url(base, params, user_agent=signing.DOUYIN_UA,
                              rng=random.Random(7), now_ms=1700000000000)
    url2 = signing.signed_url(base, params, user_agent=signing.DOUYIN_UA,
                              rng=random.Random(7), now_ms=1700000000000)
    assert url1 == url2 and "a_bogus=" in url1
    url3 = signing.signed_url(base, {**params, "web_rid": "2"},
                              user_agent=signing.DOUYIN_UA,
                              rng=random.Random(7), now_ms=1700000000000)
    url4 = signing.signed_url(base, params, user_agent="another-UA",
                              rng=random.Random(7), now_ms=1700000000000)
    # 必须比签名参数本身：整条 URL 本来就因 query 不同而不同，比 URL 会假绿
    sig = lambda url: parse_qs(urlsplit(url).query)["a_bogus"][0]
    assert sig(url3) != sig(url1), "签名必须对最终 query 计算"
    assert sig(url4) != sig(url1), "签名必须对 UA 计算"


def _douyin_payload(status=0, with_stream=True):
    stream = {
        "flv_pull_url": {
            "FULL_HD1": "https://cdn.example/hd.flv",
            "SD1": "https://cdn.example/sd.flv",
        },
        "hls_pull_url_map": {"FULL_HD1": "https://cdn.example/hd.m3u8"},
        "live_core_sdk_data": {"pull_data": {"stream_data": "{}"}},
    }
    return {
        "data": {
            "room_status": status,
            "data": [{
                "title": "单元测试直播间",
                "owner": {"nickname": "主播甲"},
                "stream_url": stream if with_stream else {},
            }],
        }
    }


def test_douyin_play_lines_flatten_flv_and_hls():
    lines = signing.douyin_play_lines(_douyin_payload())
    assert {item["protocol"] for item in lines} == {PROTOCOL_FLV, PROTOCOL_HLS}
    assert len(lines) == 3
    assert signing.douyin_play_lines(_douyin_payload(with_stream=False)) == []


# ------------------------------------------------------------- 斗鱼运行时适配器


def _douyu_play_response(url, data):
    cdn = (data or {}).get("cdn", "")
    if cdn == "cdn-a":
        # 真机常见：单条 CDN 控制面请求握手失败，不该作废旧线路
        raise NetworkFailure("SSLV3_ALERT_HANDSHAKE_FAILURE")
    host = "cdn-b.example" if cdn == "cdn-b" else "default.example"
    return _Response({
        "error": 0,
        "data": {
            "rtmp_url": f"https://{host}/live",
            "rtmp_live": f"/{cdn or 'default'}.flv",
            "cdnsWithName": [{"cdn": "cdn-a"}, {"cdn": "cdn-b"}],
        },
    })


def _douyu_transport(play=_douyu_play_response, descriptor=None, detail=None):
    return _Transport({
        "https://www.douyu.com/betard/": detail or _Response(
            {"room": {"show_status": 1, "room_name": "测试房", "nickname": "主播乙"}}
        ),
        signing.DOUYU_ENCRYPTION_API: descriptor or _Response(_descriptor()),
        signing.DOUYU_PLAY_API.format(room_id="7"): play,
    })


def test_douyu_adapter_signs_form_and_keeps_other_lines_when_one_cdn_fails():
    transport = _douyu_transport()
    site = douyu.DouyuSite(transport=transport, rng=random.Random(3))
    info = asyncio.run(site.get_play_info("7", quality_id="10000"))
    assert [line.url for line in info.lines] == [
        "https://default.example/live/default.flv",
        "https://cdn-b.example/live/cdn-b.flv",
    ]
    assert all(line.protocol == PROTOCOL_FLV for line in info.lines)
    assert len(transport.posts) == 3  # 默认线路 + 两条 cdnsWithName
    forms = [item[1] for item in transport.posts]
    assert all(len(form) == 11 for form in forms)
    assert forms[0]["auth"] == forms[1]["auth"] == forms[2]["auth"]  # 同一 tt 同一签名
    assert [form["cdn"] for form in forms] == ["", "cdn-a", "cdn-b"]
    assert info.applied_quality_id == "" and info.quality_unconfirmed is True


def test_douyu_adapter_room_status_is_unknown_without_platform_evidence():
    transport = _douyu_transport(detail=_Response({"room": {"show_status": 9}}))
    site = douyu.DouyuSite(transport=transport, rng=random.Random(3))
    detail = asyncio.run(site.get_room_detail("7"))
    assert detail.status == STATUS_UNKNOWN and detail.reason
    offline = asyncio.run(douyu.DouyuSite(
        transport=_douyu_transport(detail=_Response({"room": {"show_status": 2}})),
        rng=random.Random(3),
    ).get_room_detail("7"))
    assert offline.status == STATUS_OFFLINE


def test_douyu_adapter_raises_instead_of_returning_empty_play_info():
    empty = lambda url, data: _Response({"error": 0, "data": {}})
    site = douyu.DouyuSite(transport=_douyu_transport(play=empty), rng=random.Random(3))
    with pytest.raises(StreamUnavailable):
        asyncio.run(site.get_play_info("7"))


# ------------------------------------------------------------- 虎牙运行时适配器


def _huya_page(ws_hex=None):
    # 适配器用真实时钟重签，页面样本的 wsTime 必须跟着当下走，否则会被判过期
    ws_hex = ws_hex or format(int(time.time()), "x")
    fm = base64.b64encode(b"seed=$0|$1|$2|$3").decode("ascii")
    anti = urlencode({
        "fm": fm, "wsTime": ws_hex, "ctype": "huya_webh5", "t": "100",
        "wsSecret": "stale", "seqid": "0",
    })
    return (
        '<html><head><title>测试主播-CS2-虎牙直播</title></head><body>'
        '<script>var TT_PROFILE_INFO = {"nick":"测试主播"};'
        'var hyPlayerConfig = {"lPresenterUid":1234567890,'
        '"sFlvUrl":"https://al.flv.huya.com",'
        '"sStreamName":"unit-stream",'
        f'"sFlvAntiCode":"{anti}"' "};</script></body></html>"
    )


def _huya_profile_payload(status="ON", cdns=("AL", "TX"), with_hls=True, **overrides):
    """profileRoom 的最小真实形态：baseSteamInfoList 自带两种 anticode。"""
    anti = (
        "wsSecret=unitsecret&wsTime=6af5a1cf&fm=RFdxOEJjSjNoNkRKdDZUWV8kMF8kMV8kMl8kMw%3D%3D"
        "&ctype=tars_mp&fs=bgct&t=102"
    )
    bases = [
        {
            "sCdnType": cdn,
            "lPresenterUid": 333393123,
            "sStreamName": f"unit-{cdn}-stream",
            "sFlvUrl": f"http://{cdn.lower()}.flv.huya.com/src",
            "sFlvUrlSuffix": "flv",
            "sFlvAntiCode": anti,
            "sHlsUrl": f"http://{cdn.lower()}.hls.huya.com/src",
            "sHlsUrlSuffix": "m3u8",
            "sHlsAntiCode": anti,
        }
        for cdn in cdns
    ]
    stream = {
        "baseSteamInfoList": bases,
        "flv": {"multiLine": [
            {"url": f"http://{c.lower()}.flv.huya.com/src/x.flv?wsSecret=unitsecret", "cdnType": c}
            for c in cdns
        ]},
    }
    if with_hls:
        stream["hls"] = {"multiLine": [
            {"url": f"http://{c.lower()}.hls.huya.com/src/x.m3u8?ratio=2000", "cdnType": c}
            for c in cdns
        ]}
    payload = {
        "status": 200,
        "message": "",
        "data": {
            "liveStatus": status,
            "liveData": {"introduction": "测试标题", "startTime": 1700000000},
            "profileInfo": {"nick": "测试主播", "uid": 333393123},
            "stream": stream,
        },
    }
    payload["data"].update(overrides)
    return payload


def _huya_transport(payload=None, status_code=200):
    return _Transport({
        signing.HUYA_PROFILE_API: _Response(payload or _huya_profile_payload(), status_code=status_code),
    })


def test_huya_media_query_adds_codec_and_never_inherits_captured_ratio():
    # 接口下发的 HLS 地址带 ratio=2000：源画质（0）必须把它去掉
    query = signing.huya_media_query("wsTime=6af5a1cf&ratio=2000&t=102")
    assert "codec=264" in query and "ratio" not in query
    # 有码率档时按档位写，且只留一个 ratio
    assert signing.huya_media_query("a=1&ratio=2000&ratio=900", bit_rate=900) == "a=1&ratio=900&codec=264"
    # 已经带 codec 的不再加一个
    assert signing.huya_media_query("a=1&codec=265").count("codec=") == 1


def test_huya_media_headers_are_hysdk_ua_and_room_page_referer():
    headers = signing.huya_media_headers("10188")
    assert headers["user-agent"].startswith("HYSDK(")
    # 站点根 Referer 会被 CDN 拒；必须是房间页
    assert headers["referer"] == "https://www.huya.com/10188"
    assert headers["origin"] == "https://www.huya.com"


def test_huya_profile_parses_status_title_and_one_line_per_cdn_and_format():
    parsed = signing.parse_huya_profile(_huya_profile_payload())
    assert parsed["status"] == STATUS_LIVE
    assert parsed["title"] == "测试标题" and parsed["anchor_name"] == "测试主播"
    assert parsed["live_started_at"] == 1700000000
    # 两家 CDN × 两种封装 = 4 条；FLV 在前
    assert [(l["format"], l["cdn"]) for l in parsed["lines"]] == [
        ("flv", "AL"), ("flv", "TX"), ("hls", "AL"), ("hls", "TX"),
    ]
    # 每条线路拿的是自己那一份 anticode（FLV 与 HLS 不通用）
    assert parsed["lines"][0]["anti_code"].endswith("t=102")


def test_huya_profile_status_other_than_five_known_values_is_not_offline():
    for raw in ("", "WEIRD", None):
        payload = _huya_profile_payload()
        payload["data"]["liveStatus"] = raw
        parsed = signing.parse_huya_profile(payload)
        assert parsed["status"] == "", f"liveStatus={raw!r} 不该下结论"
        assert parsed["lines"] == []
    # 平台明确说的三种「不在播」才认；不在播就不该把线路交出去
    for raw, expected in (("OFF", "offline"), ("CLOSED", "offline"), ("REPLAY", "replay")):
        payload = _huya_profile_payload()
        payload["data"]["liveStatus"] = raw
        parsed = signing.parse_huya_profile(payload)
        assert parsed["status"] == expected
        assert parsed["lines"] == [], f"{raw} 不该带出可拉线路"


def test_huya_profile_rejects_missing_room_and_broken_envelope():
    assert signing.parse_huya_profile({"status": 422, "message": "not found"})["status"] == ""
    assert "422" in signing.parse_huya_profile({"status": 422})["reason"]
    assert signing.parse_huya_profile({"status": "oops"})["status"] == ""
    assert signing.parse_huya_profile({"status": 200})["status"] == ""


def test_huya_adapter_returns_every_line_and_keeps_the_issued_credential():
    site = huya.HuyaSite(transport=_huya_transport())
    detail = asyncio.run(site.get_room_detail("7"))
    assert detail.status == STATUS_LIVE
    assert detail.title == "测试标题" and detail.anchor_name == "测试主播"
    assert detail.anchor_id == "333393123"

    info = asyncio.run(site.get_play_info("7", quality_id="10000"))
    assert [line.protocol for line in info.lines] == ["flv", "flv", "hls", "hls"]
    first = info.lines[0]
    # 原样保留接口签好的 wsSecret：重签会换成另一个身份，真机立刻掉线
    assert "wsSecret=unitsecret" in first.url
    assert first.url.startswith("https://al.flv.huya.com/src/unit-AL-stream.flv?")
    assert "codec=264" in first.url
    # HLS 那条不能被写成 .flv，也不能继承接口带的 ratio=2000
    assert info.lines[2].url.endswith(".m3u8?wsSecret=unitsecret&wsTime=6af5a1cf"
                                     "&fm=RFdxOEJjSjNoNkRKdDZUWV8kMF8kMV8kMl8kMw%3D%3D"
                                     "&ctype=tars_mp&fs=bgct&t=102&codec=264")
    assert info.lines[2].headers["referer"] == "https://www.huya.com/7"
    assert info.applied_quality_id == "" and info.quality_unconfirmed is True


def test_huya_adapter_unknown_when_not_live_and_raises_on_empty_lines():
    site = huya.HuyaSite(transport=_huya_transport(_huya_profile_payload(status="OFF")))
    assert asyncio.run(site.get_room_detail("7")).status == STATUS_OFFLINE
    with pytest.raises(StreamUnavailable):
        asyncio.run(site.get_play_info("7"))

    # 在播但一条 multiLine 都没对上：抛 StreamUnavailable，不返回空线路
    payload = _huya_profile_payload(cdns=())
    site = huya.HuyaSite(transport=_huya_transport(payload))
    assert asyncio.run(site.get_room_detail("7")).status == STATUS_LIVE
    with pytest.raises(StreamUnavailable):
        asyncio.run(site.get_play_info("7"))


def test_huya_adapter_http_error_is_classified():
    site = huya.HuyaSite(transport=_huya_transport(status_code=404))
    with pytest.raises(ApiChanged):
        asyncio.run(site.get_play_info("7"))
    site = huya.HuyaSite(transport=_huya_transport(status_code=503))
    with pytest.raises(NetworkFailure):
        asyncio.run(site.get_play_info("7"))


# ------------------------------------------------------------- 抖音运行时适配器


def _douyin_transport(payload=None):
    return _Transport({
        signing.DOUYIN_HOME_PAGE: _Response(
            text="<html></html>",
            headers={"set-cookie": "ttwid=unit_ttwid; Path=/\nUIFID_TEMP=u; Path=/"},
        ),
        signing.DOUYIN_PARTITION_API: _Response(
            {"data": [{"web_rid": "313415256138"}]}
        ),
        signing.DOUYIN_ENTER_API: _Response(payload or _douyin_payload()),
    })


def test_douyin_adapter_uses_anonymous_cookie_and_signed_enter():
    transport = _douyin_transport()
    site = douyin.DouyinSite(transport=transport, rng=random.Random(11))
    assert asyncio.run(site.discover_room()) == "313415256138"
    detail = asyncio.run(site.get_room_detail("313415256138"))
    assert detail.status == STATUS_LIVE and detail.anchor_name == "主播甲"
    info = asyncio.run(site.get_play_info("313415256138", quality_id="10000"))
    assert {line.protocol for line in info.lines} == {PROTOCOL_FLV, PROTOCOL_HLS}
    # 请求了平台没给的档位（10000）：回落到默认档位，且必须如实标「未确认」
    assert info.applied_quality_id == "FULL_HD1" and info.quality_unconfirmed is True
    # 档位表来自 flv_pull_url / hls_pull_url_map 的 key，拍平丢了就没得选
    assert {item["id"] for item in info.qualities} == {"FULL_HD1", "SD1"}
    assert {item["id"]: item["label"] for item in info.qualities}["SD1"] == "标清"
    enter_urls = [url for url, _ in transport.gets if url.startswith(signing.DOUYIN_ENTER_API)]
    assert enter_urls and all("a_bogus=" in url for url in enter_urls)
    # 首页只取一次匿名 cookie，之后的请求都带上它
    home_gets = [headers for url, headers in transport.gets if url.startswith(signing.DOUYIN_HOME_PAGE)]
    assert len(home_gets) == 1
    assert all((headers or {}).get("Cookie", "").startswith("ttwid=")
               for url, headers in transport.gets if not url.startswith(signing.DOUYIN_HOME_PAGE))


def test_douyin_picks_requested_quality_and_never_mixes_tiers():
    """选低档就只给低档的线路：重连换线不能从原画跳到标清（concat 会花）。"""
    site = douyin.DouyinSite(transport=_douyin_transport(), rng=random.Random(11))
    info = asyncio.run(site.get_play_info("313415256138", quality_id="SD1"))
    assert info.applied_quality_id == "SD1" and info.quality_unconfirmed is False
    assert [line.quality_id for line in info.lines] == ["SD1"]
    assert [line.protocol for line in info.lines] == [PROTOCOL_FLV]


def test_douyin_qualities_skip_non_tier_keys():
    """``lls`` / ``backup`` / ``md`` / ``ao`` 不是画质，别在 UI 上摆一排「未知」。

    抖音 enter 的 ``flv_pull_url`` 会把这些内部键和真档位混在一起下发；照抄 key
    的结果就是四个点不动的「未知」按钮（2026-12-03 实测线上返回里就有）。
    """
    payload = _douyin_payload()
    stream = payload["data"]["data"][0]["stream_url"]
    stream["flv_pull_url"]["lls"] = "https://cdn.example/lls.flv"
    stream["flv_pull_url"]["backup"] = "https://cdn.example/backup.flv"
    stream["flv_pull_url"]["md"] = "https://cdn.example/md.flv"
    site = douyin.DouyinSite(transport=_douyin_transport(payload), rng=random.Random(11))
    info = asyncio.run(site.get_play_info("313415256138"))
    assert {item["id"] for item in info.qualities} == {"FULL_HD1", "SD1"}
    assert all(item["label"] != "未知" for item in info.qualities)


def test_douyin_adapter_offline_and_empty_stream_are_not_claimed_as_live():
    offline = douyin.DouyinSite(
        transport=_douyin_transport(_douyin_payload(status=4, with_stream=False)),
        rng=random.Random(11),
    )
    assert asyncio.run(offline.get_room_detail("7")).status == STATUS_OFFLINE
    with pytest.raises(StreamUnavailable):
        asyncio.run(offline.get_play_info("7"))


def test_douyin_adapter_missing_ttwid_still_sends_requests_without_fake_cookie():
    transport = _Transport({
        signing.DOUYIN_HOME_PAGE: _Response(text="", headers={"set-cookie": "other=1; Path=/"}),
        signing.DOUYIN_ENTER_API: _Response(_douyin_payload()),
    })
    site = douyin.DouyinSite(transport=transport, rng=random.Random(11))
    info = asyncio.run(site.get_play_info("7"))
    assert info.lines
    for _, headers in transport.gets[1:]:
        assert "Cookie" not in (headers or {})


# ------------------------------------------------------------- 注册表 / 骨架


def test_every_registered_platform_has_a_recipe_and_minimal_contract():
    ids = registry.implemented_ids()
    assert set(ids) == set(all_recipe_ids()) == {
        "bilibili", "douyu", "huya", "douyin", "kuaishou", "acfun", "cc",
        "kugoulive", "baidulive", "sixroom",
        "yy", "missevan", "inke", "kilakila", "xiaohongshu", "weibo",
        "iptv", "twitch", "kick", "youtube",
    }
    from api.services.live_sites.base import LiveSiteAdapter

    for platform_id in ids:
        recipe = recipe_for(platform_id)
        assert recipe is not None
        assert len(recipe.checklist()) == 5
        adapter = registry.get(platform_id)
        assert isinstance(adapter, LiveSiteAdapter)
        assert "play_info" in recipe.capabilities(adapter)
        assert "play_info" in registry.capabilities(platform_id)


def test_new_adapters_do_not_claim_quality_when_none_was_negotiated():
    """请求值不能冒充服务端实给档位；没请求清晰度也不该标「未确认」。"""
    transport = _douyu_transport()
    douyu_info = asyncio.run(douyu.DouyuSite(
        transport=transport, rng=random.Random(3)
    ).get_play_info("7"))
    assert douyu_info.applied_quality_id == "" and douyu_info.quality_unconfirmed is False
    huya_info = asyncio.run(huya.HuyaSite(transport=_huya_transport()).get_play_info("7"))
    assert huya_info.applied_quality_id == "" and huya_info.quality_unconfirmed is False


# ------------------------------------------------------------------ AcFun（B 批）


def _acfun_start_payload() -> dict:
    return {
        "result": 1,
        "data": {
            "videoPlayRes": {
                "liveAdaptiveManifest": [
                    {"adaptationSet": {"representation": [
                        {"url": "https://cdn.example/flv/high.flv", "qualityType": "HIGH"},
                        {"url": "https://cdn.example/hls/super.m3u8", "qualityType": "SUPER"},
                        {"url": "https://cdn.example/hidden.flv", "hidden": True},
                        {"url": "ftp://cdn.example/bad.flv", "qualityType": "STANDARD"},
                    ]}}
                ]
            }
        },
    }


def _acfun_transport(start_payload=None) -> _Transport:
    return _Transport({
        signing.ACFUN_VISITOR_API: _Response(
            {"result": 0, "userId": 1001, "acfun.api.visitor_st": "visitor-token"}
        ),
        signing.ACFUN_START_PLAY_API: _Response(start_payload or _acfun_start_payload()),
        signing.ACFUN_ROOM_INFO_API: _Response({
            "result": 0, "liveId": "m1yGiX356Mg", "authorId": "42", "title": "测试直播",
            "createTime": 1700000000000, "user": {"id": 42, "name": "测试主播"},
        }),
    })


def test_acfun_adapter_opens_anonymous_session_and_flattens_manifest():
    transport = _acfun_transport()
    site = acfun.AcfunSite(transport=transport)

    detail = asyncio.run(site.get_room_detail("42"))
    assert detail.status == STATUS_LIVE
    assert detail.title == "测试直播" and detail.anchor_name == "测试主播"

    info = asyncio.run(site.get_play_info("42", quality_id="SUPER"))
    # hidden=true 与非法 scheme 的 representation 都要丢掉
    assert [line.protocol for line in info.lines] == [PROTOCOL_FLV, PROTOCOL_HLS]
    assert info.applied_quality_id == "SUPER"
    assert info.quality_unconfirmed is False
    logins = [u for u, _, _ in transport.posts if u.startswith(signing.ACFUN_VISITOR_API)]
    assert len(logins) == 1, "匿名会话要复用，不能每条请求都重登"
    # visitor/login 必须带 _did=web_<16 位> 的 Cookie，且后续请求复用同一个设备号
    login_headers = [h for u, _, h in transport.posts if u.startswith(signing.ACFUN_VISITOR_API)]
    cookies = (login_headers[0] or {}).get("Cookie", "")
    assert cookies.startswith("_did=web_") and len(cookies) == len("_did=web_") + 16


def test_acfun_play_answer_without_representations_raises():
    """result=1 但一条 representation 都没有：抛错，不返回「成功的空线路」。"""
    transport = _Transport({
        signing.ACFUN_VISITOR_API: _Response(
            {"result": 0, "userId": 1, "acfun.api.visitor_st": "t"}
        ),
        signing.ACFUN_START_PLAY_API: _Response(
            {"result": 1, "data": {"videoPlayRes": {"liveAdaptiveManifest": []}}}
        ),
    })
    with pytest.raises(StreamUnavailable):
        asyncio.run(acfun.AcfunSite(transport=transport).get_play_info("42"))


def test_acfun_adapter_unknown_without_author_and_raises_on_empty_lines():
    transport = _Transport({
        signing.ACFUN_ROOM_INFO_API: _Response({"result": 0, "liveId": "", "user": {}}),
        signing.ACFUN_VISITOR_API: _Response(
            {"result": 0, "userId": 1, "acfun.api.visitor_st": "t"}
        ),
        signing.ACFUN_START_PLAY_API: _Response({"result": -1, "error_msg": "直播已关播"}),
    })
    site = acfun.AcfunSite(transport=transport)

    detail = asyncio.run(site.get_room_detail("42"))
    # 拿不到作者名是证据不足：unknown（猜 offline 会停掉正在录的会话）
    assert detail.status == STATUS_UNKNOWN
    assert "证据不足" in detail.reason
    with pytest.raises(StreamUnavailable):
        asyncio.run(site.get_play_info("42"))


def test_acfun_rejected_visitor_session_is_renewed_once():
    calls = {"start": 0}

    def start_play(_url, _data):
        calls["start"] += 1
        # 第一次会话被拒（result 11 是平台对「没有有效匿名会话」的回复）
        if calls["start"] == 1:
            return _Response({"result": 11, "error_msg": "网络错误，请稍后再试"})
        return _Response(_acfun_start_payload())

    transport = _Transport({
        signing.ACFUN_VISITOR_API: _Response(
            {"result": 0, "userId": 1001, "acfun.api.visitor_st": "fresh-token"}
        ),
        signing.ACFUN_START_PLAY_API: start_play,
    })
    site = acfun.AcfunSite(transport=transport)
    info = asyncio.run(site.get_play_info("42"))

    assert len(info.lines) == 2
    assert calls["start"] == 2, "被拒后要重登一次再试"
    assert len([u for u, _, _ in transport.posts if "visitor/login" in u]) == 2


def test_acfun_pure_functions_reject_broken_answers():
    with pytest.raises(ValueError, match="result"):
        signing.parse_acfun_visitor({"result": 11})
    with pytest.raises(ValueError, match="visitor_st"):
        signing.parse_acfun_visitor({"result": 0, "userId": 1})
    assert signing.parse_acfun_room({"result": 11})["status"] == ""
    assert signing.acfun_play_lines({"result": 0}) == []
    assert signing.acfun_room_from_channel({"channelListData": {"liveList": []}}) == ""
    assert signing.acfun_device_id(random.Random(1)).startswith("web_")
    assert len(signing.acfun_device_id(random.Random(1))) == 20


# ------------------------------------------------------------- 网易 CC（B 批）


def _cc_transport(status=1) -> _Transport:
    return _Transport({
        signing.CC_ANCHOR_LIVES_API: _Response({
            "code": 0,
            "data": {"42": {"channel_id": 1001, "nickname": "CC 主播", "ccid": 42}},
        }),
        signing.CC_CHANNEL_API: _Response({
            "data": [{
                "status": status, "title": "CC 测试直播", "nickname": "CC 主播",
                "ccid": 42, "startat": "2026-03-17 18:19:01",
            }],
        }),
        signing.CC_PLAY_API: _Response({
            "videourl": "https://cdn.example/cc/main.flv",
            "bakvideourl": "https://cdn.example/cc/main.flv",
            "vbrname_sel": "original",
        }),
    })


def test_cc_adapter_reads_channel_status_and_dedups_lines():
    site = cc.CcSite(transport=_cc_transport())

    detail = asyncio.run(site.get_room_detail("42"))
    assert detail.status == STATUS_LIVE
    assert detail.title == "CC 测试直播" and detail.anchor_name == "CC 主播"
    assert detail.live_started_at > 0

    info = asyncio.run(site.get_play_info("42", quality_id="blueray"))
    # 两条地址相同：去重后只留一条，避免对同一 CDN 重复拉流
    assert len(info.lines) == 1 and info.lines[0].protocol == PROTOCOL_FLV
    # 服务端实给 original，请求的是 blueray：标记未确认，不冒充
    assert info.applied_quality_id == "original"
    assert info.quality_unconfirmed is True


def test_cc_adapter_offline_and_unknown_states_are_distinguished():
    offline = cc.CcSite(transport=_cc_transport(status=0))
    assert asyncio.run(offline.get_room_detail("42")).status == STATUS_OFFLINE

    # status 缺失（结构变了）不是 offline，是证据不足
    transport = _cc_transport()
    transport._routes[signing.CC_CHANNEL_API] = _Response({"data": [{"title": "x"}]})
    unknown = cc.CcSite(transport=transport)
    detail = asyncio.run(unknown.get_room_detail("42"))
    assert detail.status == STATUS_UNKNOWN
    assert "证据不足" in detail.reason

    # 拿不到 channel：直接 unknown，不去猜关播
    no_channel = _Transport({
        signing.CC_ANCHOR_LIVES_API: _Response({"code": 4, "data": {}}),
    })
    assert asyncio.run(cc.CcSite(transport=no_channel).get_room_detail("42")).status == STATUS_UNKNOWN


def test_cc_adapter_raises_when_play_answer_has_no_lines():
    transport = _Transport({
        signing.CC_PLAY_API: _Response({"videourl": "", "bakvideourl": ""}),
    })
    with pytest.raises(StreamUnavailable):
        asyncio.run(cc.CcSite(transport=transport).get_play_info("42"))


def test_cc_pure_functions_are_defensive():
    assert signing.cc_play_lines({}) == []
    assert signing.cc_room_from_catalog({"lives": []}) == ""
    assert signing.parse_cc_anchor({"code": "FAIL", "data": {}}, "42") == {}
    assert signing.parse_cc_channel({"data": []}, "42")["status"] == ""


# ------------------------------------------------------------------ 酷狗直播


def _kugou_transport(*, live_type=1, session="sess-1", status=1) -> _Transport:
    return _Transport({
        f"https://{signing.KUGOU_ROOM_HOST}{signing.KUGOU_ROOM_INFO_PATH}": _Response({
            "code": 0,
            "data": {
                "liveType": live_type,
                "liveSessionId": session,
                "kugouId": 1844247064,
                "normalRoomInfo": {
                    "nickName": "酷狗主播",
                    "userId": 1844247064,
                    "publicMesg": "房间公告当标题",
                },
            },
        }),
        f"https://{signing.KUGOU_API_HOST}{signing.KUGOU_STREAM_PATH}": _Response({
            "code": 0,
            "data": {
                "status": status,
                "lines": [
                    {"sid": 5, "streamProfiles": [
                        {"rate": 4, "httpsFlv": ["https://cdn.example/kg/a.flv"],
                         "httpsHls": ["https://cdn.example/kg/a.m3u8"]},
                    ]},
                    {"sid": 40, "streamProfiles": [
                        # 同一 URL 出现两次：只留一条，避免对同一 CDN 重复拉流
                        {"rate": 4, "httpsFlv": ["https://cdn.example/kg/a.flv"],
                         "httpsHls": []},
                        {"rate": 2, "httpsFlv": ["https://cdn.example/kg/b.flv"],
                         "httpsHls": []},
                    ]},
                ],
            },
        }),
    })


def test_kugoulive_adapter_maps_states_and_dedups_lines():
    site = kugoulive.KugouLiveSite(transport=_kugou_transport())

    detail = asyncio.run(site.get_room_detail("7415328"))
    assert detail.status == STATUS_LIVE
    # 没有独立标题字段：取主播自己填的房间公告；主播名取 nickName
    assert detail.title == "房间公告当标题"
    assert detail.anchor_name == "酷狗主播"
    assert detail.anchor_id == "1844247064"

    info = asyncio.run(site.get_play_info("7415328", quality_id="2"))
    # 先 FLV 后 HLS（录制优先 FLV），重复 URL 去掉：a.flv / b.flv / a.m3u8
    assert [line.protocol for line in info.lines] == [
        PROTOCOL_FLV, PROTOCOL_FLV, PROTOCOL_HLS,
    ]
    assert len(info.lines) == 3
    # 服务端实给 rate=4，请求的是 2：标未确认，不拿请求值冒充实给档位
    assert info.applied_quality_id == "4"
    assert info.quality_unconfirmed is True


def test_kugoulive_adapter_keeps_unclear_states_unknown():
    # liveType=-1 是唯一能判关播的硬证据
    offline = kugoulive.KugouLiveSite(
        transport=_kugou_transport(live_type=-1, session="")
    )
    assert asyncio.run(offline.get_room_detail("1")).status == STATUS_OFFLINE

    # liveType 缺失、也没有 liveSessionId：证据不足 -> unknown，不猜关播
    unclear = kugoulive.KugouLiveSite(
        transport=_kugou_transport(live_type=None, session="")
    )
    detail = asyncio.run(unclear.get_room_detail("1"))
    assert detail.status == STATUS_UNKNOWN
    assert "证据不足" in detail.reason

    # 房间不存在（code 非 0）也是 unknown，不是 offline
    missing = kugoulive.KugouLiveSite(transport=_Transport({
        f"https://{signing.KUGOU_ROOM_HOST}{signing.KUGOU_ROOM_INFO_PATH}":
            _Response({"code": 20001, "data": None}),
    }))
    assert asyncio.run(missing.get_room_detail("1")).status == STATUS_UNKNOWN


def test_kugoulive_stream_status_not_one_raises_instead_of_empty_success():
    transport = _kugou_transport(status=0)
    with pytest.raises(StreamUnavailable):
        asyncio.run(kugoulive.KugouLiveSite(transport=transport).get_play_info("1"))


# ------------------------------------------------------------ 六间房（B 批）


def _sixroom_transport(*, live_id="222518796", flv="v113942219-222518796") -> _Transport:
    return _Transport({
        f"{signing.SIXROOM_ORIGIN}{signing.SIXROOM_INROOM_PATH}": _Response({
            "flag": "001",
            "content": {
                "roominfo": {"rid": "13896", "id": "113942219", "alias": "六间房主播"},
                "liveinfo": {
                    "id": live_id,
                    "uid": "113942219",
                    "title": "六间房测试直播",
                    "starttime": 1794304399,
                    "flvtitle": flv,
                    "content": {"1": {"uid": "113942219", "flvtitle": flv,
                                      "streamInfo": {flv: {"videoCodec": "AVC"}}}},
                },
            },
        }),
    })


def test_sixroom_adapter_maps_state_and_builds_media_url():
    site = sixroom.SixRoomSite(transport=_sixroom_transport(), user_id="113942219")

    detail = asyncio.run(site.get_room_detail("13896"))
    assert detail.status == STATUS_LIVE
    assert detail.title == "六间房测试直播" and detail.anchor_name == "六间房主播"
    assert detail.live_started_at == 1794304399.0

    info = asyncio.run(site.get_play_info("13896"))
    assert [line.url for line in info.lines] == [
        "https://wlive.6rooms.com/httpflv/v113942219-222518796.flv"
    ]
    assert info.lines[0].protocol == PROTOCOL_FLV


def test_sixroom_state_without_live_info_is_unknown_not_offline():
    # liveinfo.id 与 flvtitle 都缺：结构改版，证据不足
    transport = _Transport({
        f"{signing.SIXROOM_ORIGIN}{signing.SIXROOM_INROOM_PATH}": _Response({
            "flag": "001",
            "content": {"roominfo": {"rid": "13896", "id": "1"}, "liveinfo": {"title": "x"}},
        }),
    })
    detail = asyncio.run(sixroom.SixRoomSite(transport=transport, user_id="1").get_room_detail("13896"))
    assert detail.status == STATUS_UNKNOWN
    assert "证据不足" in detail.reason

    # flag 不是 001（平台说这个房间拿不到）也是 unknown
    denied = _Transport({
        f"{signing.SIXROOM_ORIGIN}{signing.SIXROOM_INROOM_PATH}": _Response({"flag": "402", "content": "no such room"}),
    })
    assert asyncio.run(
        sixroom.SixRoomSite(transport=denied, user_id="1").get_room_detail("13896")
    ).status == STATUS_UNKNOWN


def test_sixroom_private_room_is_unknown_even_when_live():
    transport = _Transport({
        f"{signing.SIXROOM_ORIGIN}{signing.SIXROOM_INROOM_PATH}": _Response({
            "flag": "001",
            "content": {
                "roominfo": {"rid": "13896", "id": "1", "alias": "主播"},
                "liveinfo": {"id": "222", "title": "私密房", "flvtitle": "v1-222"},
                "isPriveRoom": 1,
            },
        }),
    })
    detail = asyncio.run(sixroom.SixRoomSite(transport=transport, user_id="1").get_room_detail("13896"))
    assert detail.status == STATUS_UNKNOWN
    assert "私密" in detail.reason


def test_sixroom_answer_without_lines_raises():
    # flvTitle 形态对不上（liveId 是别的场次）必须丢掉，不能拼出错的地址
    transport = _sixroom_transport(flv="v113942219-999999")
    with pytest.raises(StreamUnavailable):
        asyncio.run(
            sixroom.SixRoomSite(transport=transport, user_id="113942219").get_play_info("13896")
        )


def test_sixroom_pure_functions_are_defensive():
    assert signing.sixroom_play_lines({}) == []
    assert signing.parse_sixroom_cards({}) == []
    assert signing.parse_sixroom_room({"flag": "001", "content": {}}, "1")["status"] == ""
    # 房间号对不上就不认（防止拿了别人的房去录）
    mismatch = signing.parse_sixroom_room(
        {"flag": "001", "content": {"roominfo": {"rid": "9"}, "liveinfo": {"id": "1", "flvtitle": "v1-1"}}},
        "13896",
    )
    assert mismatch["status"] == "" and "不符" in mismatch["reason"]


# ------------------------------------------------------------ 百度直播（B 批）


def _baidu_transport(*, status=0, forbidden=0) -> _Transport:
    return _Transport({
        f"https://{signing.BAIDU_ROOM_HOST}{signing.BAIDU_ROOM_PATH}": _Response({
            "errno": "0",
            "data": {"371": {
                "status": status,
                "is_forbidden_url": forbidden,
                "ban_status": 0,
                "create_time": 1794300000000,
                "host": {"nick_name": "百度主播", "uk": "uk-1"},
                "video": {
                    "title": "百度测试直播",
                    "live_flv_url": "https://hls-live.bdstatic.com/live/a.flv",
                    "live_flv_url_origin": "https://flv-live.bdstatic.com/live/a.flv",
                    "live_hls_url": "https://hls-live.bdstatic.com/live/a.m3u8",
                    "live_hls_url_origin": "https://hls-live.bdstatic.com/live/a.m3u8",
                },
            }},
        }),
    })


def test_baidulive_adapter_maps_states_and_orders_lines():
    site = baidulive.BaiduLiveSite(transport=_baidu_transport(), device_id="dev-1")

    detail = asyncio.run(site.get_room_detail("11648712651"))
    assert detail.status == STATUS_LIVE
    assert detail.title == "百度测试直播" and detail.anchor_name == "百度主播"
    assert detail.live_started_at == 1794300000.0

    info = asyncio.run(site.get_play_info("11648712651", quality_id="720"))
    # 先 FLV 后 HLS，重复 URL 去掉：a.flv(hls-live) / a.flv(flv-live) / a.m3u8
    assert [line.protocol for line in info.lines] == [PROTOCOL_FLV, PROTOCOL_FLV, PROTOCOL_HLS]
    # 百度没有档位协商：请求过档位就诚实标未确认
    assert info.applied_quality_id == ""
    assert info.quality_unconfirmed is True


def test_baidulive_status_map_and_unknown_states():
    offline = baidulive.BaiduLiveSite(transport=_baidu_transport(status=2), device_id="d")
    assert asyncio.run(offline.get_room_detail("1")).status == STATUS_OFFLINE
    ended = baidulive.BaiduLiveSite(transport=_baidu_transport(status=3), device_id="d")
    assert asyncio.run(ended.get_room_detail("1")).status == STATUS_OFFLINE
    # -1/1 是预告：不是在播，但也不是关播，按证据不足
    preview = baidulive.BaiduLiveSite(transport=_baidu_transport(status=1), device_id="d")
    assert asyncio.run(preview.get_room_detail("1")).status == STATUS_UNKNOWN
    # 结构改版（没有 371）也是 unknown，不猜关播
    missing = baidulive.BaiduLiveSite(transport=_Transport({
        f"https://{signing.BAIDU_ROOM_HOST}{signing.BAIDU_ROOM_PATH}": _Response({"data": {}}),
    }), device_id="d")
    detail = asyncio.run(missing.get_room_detail("1"))
    assert detail.status == STATUS_UNKNOWN and "371" in detail.reason


def test_baidulive_forbidden_room_is_not_treated_as_live():
    site = baidulive.BaiduLiveSite(transport=_baidu_transport(status=0, forbidden=1), device_id="d")
    detail = asyncio.run(site.get_room_detail("1"))
    assert detail.status == STATUS_UNKNOWN
    assert "禁播" in detail.reason


def test_baidulive_answer_without_lines_raises():
    transport = _Transport({
        f"https://{signing.BAIDU_ROOM_HOST}{signing.BAIDU_ROOM_PATH}": _Response({
            "data": {"371": {"status": 0, "video": {"title": "空直播"}}},
        }),
    })
    with pytest.raises(StreamUnavailable):
        asyncio.run(baidulive.BaiduLiveSite(transport=transport, device_id="d").get_play_info("1"))


def test_baidu_pure_functions_are_defensive():
    assert signing.baidu_play_lines({}) == []
    assert signing.parse_baidu_feed({}) == []
    assert signing.parse_baidu_room({"data": {}}, "1")["status"] == ""
    assert len(signing.baidu_device_id(random.Random(3))) == 16
    # 签名是纯函数：同字段同结果，改字段就变
    form = signing.baidu_feed_form("dev", 1794380000000)
    assert form["sign"] == signing.baidu_feed_sign(form)
    changed = dict(form, tab="other")
    assert signing.baidu_feed_sign(changed) != form["sign"]
    # 房间 query 的 data 必须是 JSON 字符串（不是 dict）
    query = signing.baidu_room_query("11648712651", "dev", 1794380000000)
    assert isinstance(query["data"], str) and json.loads(query["data"])["data"]["room_id"] == "11648712651"


def test_kugou_pure_functions_are_defensive():
    assert signing.kugou_play_lines({}) == []
    assert signing.kugou_play_lines({"data": {"status": 0, "lines": [{}]}}) == []
    assert signing.parse_kugou_rooms({}) == []
    assert signing.kugou_room_from_list({"data": {"list": []}}) == ""
    assert signing.parse_kugou_room({"code": 1}, "1")["status"] == ""
    # 参数是纯函数，时间戳由调用方注入（可断言、不依赖真实时钟）
    params = signing.kugou_stream_params("7415328", 1794379136774)
    assert params["std_rid"] == "7415328" and params["_"] == "1794379136774"


# ------------------------------------------------------- 猫耳 FM（B 批）


def _missevan_transport(*, open_flag=1, flv=True, hls=True, code=0) -> _Transport:
    channel = {}
    if flv:
        channel["flv_pull_url"] = "https://d1-missevan04.bilivideo.com/live/a.flv?expires=1794900000&sign=x"
    if hls:
        channel["hls_pull_url"] = "https://d1-missevan104.bilivideo.com/live/a.m3u8?expires=1794900000&sign=x"
    return _Transport({
        f"{signing.MISSEVAN_ORIGIN}{signing.MISSEVAN_LIVE_PATH}": _Response({
            "code": code,
            "info": {
                "room": {
                    "room_id": 869230572,
                    "name": "猫耳测试直播",
                    "creator_username": "猫耳主播",
                    "creator_id": 1234567,
                    "status": {"open": open_flag, "open_time": 1794300000000},
                    "channel": channel,
                },
            },
        }),
    })


def test_missevan_adapter_reads_state_and_builds_lines():
    site = missevan.MissevanSite(transport=_missevan_transport())

    detail = asyncio.run(site.get_room_detail("869230572"))
    assert detail.status == STATUS_LIVE
    assert detail.title == "猫耳测试直播" and detail.anchor_name == "猫耳主播"
    assert detail.anchor_id == "1234567"
    assert detail.live_started_at == 1794300000.0

    info = asyncio.run(site.get_play_info("869230572"))
    # 先 FLV（连接比 HLS 播放列表活得久）后 HLS
    assert [line.protocol for line in info.lines] == [PROTOCOL_FLV, PROTOCOL_HLS]
    assert info.applied_quality_id == "10000" and info.quality_unconfirmed is False


def test_missevan_offline_and_unclear_states_are_kept_apart():
    assert asyncio.run(
        missevan.MissevanSite(transport=_missevan_transport(open_flag=0)).get_room_detail("869230572")
    ).status == STATUS_OFFLINE

    # 未知错误码不猜关播：结构改版 → unknown
    unclear = missevan.MissevanSite(transport=_missevan_transport(code=500000))
    detail = asyncio.run(unclear.get_room_detail("869230572"))
    assert detail.status == STATUS_UNKNOWN and "code=500000" in detail.reason

    # 房间号形态不对直接拒，不发请求
    bad = missevan.MissevanSite(transport=_Transport({}))
    assert asyncio.run(bad.get_room_detail("abc")).status == STATUS_UNKNOWN


def test_missevan_answer_without_lines_raises():
    transport = _missevan_transport(flv=False, hls=False)
    with pytest.raises(StreamUnavailable):
        asyncio.run(missevan.MissevanSite(transport=transport).get_play_info("869230572"))


def test_missevan_pure_functions_are_defensive():
    assert signing.missevan_play_lines({}) == []
    assert signing.parse_missevan_room({}, "1")["status"] == ""
    # 不是 *.bilivideo.com 或不匹配后缀的地址不算线路
    assert signing.missevan_media_url("https://evil.example.com/a.flv", "flv") == ""
    assert signing.missevan_media_url("https://d1.bilivideo.com/a.m3u8", "flv") == ""
    assert signing.missevan_id("0869") == "" and signing.missevan_id("869230572") == "869230572"


# --------------------------------------------------------- 微博直播（B 批）


def _weibo_transport(*, status=1, switch=1, limit=0, flv=True) -> _Transport:
    item = {
        "liveId": "1022:2321325364091731968033",
        "status": status,
        "watch_limit": limit,
        "play_switch": switch,
        "title": "微博测试直播 &amp; 专场",
        "startTime": 1794300000000,
        "user": {"uid": 5566, "screenName": "微博主播"},
    }
    if flv:
        item["live_origin_flv_url"] = "https://plwb01.live.weibo.com/live/a.flv"
    return _Transport({
        f"{signing.WEIBO_ORIGIN}{signing.WEIBO_DETAIL_PATH}": _Response({
            "code": 100000, "error_code": 0, "data": item,
        }),
    })


LIVE_ID = "1022:2321325364091731968033"


def test_weibo_adapter_maps_state_and_builds_lines():
    site = weibo.WeiboLiveSite(transport=_weibo_transport())

    detail = asyncio.run(site.get_room_detail(LIVE_ID))
    assert detail.status == STATUS_LIVE
    # HTML 实体要还原，不然标题里会显示 &amp;
    assert detail.title == "微博测试直播 & 专场" and detail.anchor_name == "微博主播"
    assert detail.live_started_at == 1794300000.0

    info = asyncio.run(site.get_play_info(LIVE_ID))
    assert [line.url for line in info.lines] == ["https://plwb01.live.weibo.com/live/a.flv"]
    assert info.lines[0].protocol == PROTOCOL_FLV
    # 媒体 CDN 不需要请求头
    assert info.lines[0].headers == {}


def test_weibo_ended_and_replay_are_offline_not_live():
    assert asyncio.run(
        weibo.WeiboLiveSite(transport=_weibo_transport(status=5)).get_room_detail(LIVE_ID)
    ).status == STATUS_OFFLINE
    replay = asyncio.run(
        weibo.WeiboLiveSite(transport=_weibo_transport(status=3)).get_room_detail(LIVE_ID)
    )
    assert replay.status == STATUS_OFFLINE and "回放" in replay.reason


def test_weibo_restricted_and_disabled_explain_why_they_cannot_play():
    disabled = asyncio.run(
        weibo.WeiboLiveSite(transport=_weibo_transport(switch=0)).get_room_detail(LIVE_ID)
    )
    assert disabled.status == STATUS_LIVE and "play_switch=0" in disabled.reason
    with pytest.raises(StreamUnavailable):
        asyncio.run(weibo.WeiboLiveSite(transport=_weibo_transport(switch=0)).get_play_info(LIVE_ID))

    limited = asyncio.run(
        weibo.WeiboLiveSite(transport=_weibo_transport(limit=10)).get_room_detail(LIVE_ID)
    )
    assert limited.status == STATUS_LIVE and "watch_limit=10" in limited.reason
    with pytest.raises(StreamUnavailable):
        asyncio.run(weibo.WeiboLiveSite(transport=_weibo_transport(limit=10)).get_play_info(LIVE_ID))


def test_weibo_live_without_media_url_raises_instead_of_empty_success():
    transport = _weibo_transport(flv=False)
    detail = asyncio.run(weibo.WeiboLiveSite(transport=transport).get_room_detail(LIVE_ID))
    assert detail.status == STATUS_LIVE and "没有媒体地址" in detail.reason
    with pytest.raises(StreamUnavailable):
        asyncio.run(weibo.WeiboLiveSite(transport=transport).get_play_info(LIVE_ID))


def test_weibo_pure_functions_are_defensive():
    # 主播 uid 不是房间号：形态不对直接判 unknown，不发请求
    assert asyncio.run(weibo.WeiboLiveSite(transport=_Transport({})).get_room_detail("5566")).status == STATUS_UNKNOWN
    assert signing.weibo_live_id("1022:2321325364091731968033") == LIVE_ID
    assert signing.weibo_live_id("1022:短") == ""
    assert signing.parse_weibo_room({"code": 100000, "error_code": 27401}, LIVE_ID)["status"] == ""
    assert signing.weibo_play_lines({}) == []
    assert signing.weibo_media_url(" https://a.example.com/x.flv") == ""
    assert signing.weibo_media_url("https://a.example.com/x.flv#frag") == ""


# ------------------------------------------------------------- 映客（B 批）


def _inke_transport(*, error_code=0, dm_error=0, live_id="1794300000000000") -> _Transport:
    return _Transport({
        f"{signing.INKE_WEB_API}/live_share_pc": _Response({
            "error_code": error_code,
            "data": {
                "live_uid": "772864597",
                "liveid": live_id,
                "live_name": "映客测试直播",
                "status": 1,
                "media_info": {"inke_id": "772864597", "nick": "映客主播", "portrait": "https://x/a.jpg"},
            },
        }),
        f"{signing.INKE_APP_API}/now_publish": _Response({
            "dm_error": dm_error,
            "live": {
                "creator": "772864597",
                "id": live_id,
                "status": 1,
                "stream_addr": f"https://live-pull-ws.ikstatic.cn/live/{live_id}_t.flv?wsABStime=6b0a9400",
                "stream_multi_addr": f"https://live-pull-zego.ikstatic.cn/inkemain/{live_id}_0_en.flv?wsABStime=6b0a9400&codecInfo=8192",
            },
        }),
    })


def test_inke_adapter_maps_state_and_puts_origin_line_first():
    site = inke.InkeSite(transport=_inke_transport())

    detail = asyncio.run(site.get_room_detail("772864597"))
    assert detail.status == STATUS_LIVE
    assert detail.title == "映客测试直播" and detail.anchor_name == "映客主播"

    info = asyncio.run(site.get_play_info("772864597"))
    # 原画（即构）在前，网宿 H.264 在后
    assert [line.url.split("/")[2] for line in info.lines] == [
        "live-pull-zego.ikstatic.cn", "live-pull-ws.ikstatic.cn",
    ]


def test_inke_only_the_no_live_code_means_offline():
    assert asyncio.run(
        inke.InkeSite(transport=_inke_transport(error_code=signing.INKE_NO_LIVE_CODE)).get_room_detail("772864597")
    ).status == STATUS_OFFLINE
    unclear = asyncio.run(
        inke.InkeSite(transport=_inke_transport(error_code=100000)).get_room_detail("772864597")
    )
    assert unclear.status == STATUS_UNKNOWN and "error_code=100000" in unclear.reason


def test_inke_line_of_another_broadcast_is_dropped():
    # 地址里的 liveid 与本场不一致：只留网宿那条（即构的被丢）
    transport = _Transport({
        f"{signing.INKE_APP_API}/now_publish": _Response({
            "dm_error": 0,
            "live": {
                "creator": "772864597",
                "id": "1794300000000000",
                "status": 1,
                "stream_addr": "https://live-pull-ws.ikstatic.cn/live/1794300000000000_t.flv?wsABStime=1",
                "stream_multi_addr": "https://live-pull-zego.ikstatic.cn/inkemain/999_0_en.flv?wsABStime=1",
            },
        }),
    })
    info = asyncio.run(inke.InkeSite(transport=transport).get_play_info("772864597"))
    assert len(info.lines) == 1 and "live-pull-ws" in info.lines[0].url


def test_inke_app_error_raises_instead_of_empty_success():
    with pytest.raises(StreamUnavailable):
        asyncio.run(inke.InkeSite(transport=_inke_transport(dm_error=1001)).get_play_info("772864597"))


# --------------------------------------------------------- 克拉克拉（B 批）


def _kilakila_transport(*, card_status=4, price=0, auth="1794469230-0-0-abc") -> _Transport:
    card = {
        "uid": "4329268613160",
        "roomIdStr": "2285003892586446930",
        "title": "克拉克拉测试直播",
        "status": card_status,
        "goldPrice": price,
        "actualTime": 1794300000000,
    }
    return _Transport({
        f"https://{signing.KILAKILA_OWNER_HOST}{signing.KILAKILA_PROFILE_PATH}": _Response({
            "code": 200,
            "data": {
                "userResp": {"id": 4329268613160, "nickname": "克拉克拉主播"},
                "liveCard": card,
            },
        }),
        f"{signing.KILAKILA_ORIGIN}{signing.KILAKILA_ROOM_INFO_PATH}": _Response({
            "h": {"code": 200, "success": True},
            "b": {
                "roomIdStr": "2285003892586446930",
                "flvPlayUrl": f"https://pull.live.hongrenshuo.com.cn/hrs/2285003892586446930.flv?auth_key={auth}",
                "hlsPlayUrl": f"https://pull.live.hongrenshuo.com.cn/hrs/2285003892586446930.m3u8?auth_key={auth}",
            },
        }),
    })


def test_kilakila_adapter_uses_live_card_then_room_info():
    site = kilakila.KilakilaSite(transport=_kilakila_transport())

    detail = asyncio.run(site.get_room_detail("4329268613160"))
    assert detail.status == STATUS_LIVE
    assert detail.title == "克拉克拉测试直播" and detail.anchor_name == "克拉克拉主播"
    assert detail.live_started_at == 1794300000.0

    info = asyncio.run(site.get_play_info("4329268613160"))
    assert [line.protocol for line in info.lines] == [PROTOCOL_FLV, PROTOCOL_HLS]


def test_kilakila_live_card_with_only_routing_keys_means_offline():
    transport = _Transport({
        f"https://{signing.KILAKILA_OWNER_HOST}{signing.KILAKILA_PROFILE_PATH}": _Response({
            "code": 200,
            "data": {
                "userResp": {"id": 4329268613160, "nickname": "克拉克拉主播"},
                "liveCard": {"roomSourceType": 0, "recommendSource": 0},
            },
        }),
    })
    detail = asyncio.run(kilakila.KilakilaSite(transport=transport).get_room_detail("4329268613160"))
    assert detail.status == STATUS_OFFLINE and detail.anchor_name == "克拉克拉主播"
    with pytest.raises(StreamUnavailable):
        asyncio.run(kilakila.KilakilaSite(transport=transport).get_play_info("4329268613160"))


def test_kilakila_ended_and_unknown_states_are_kept_apart():
    assert asyncio.run(
        kilakila.KilakilaSite(transport=_kilakila_transport(card_status=10)).get_room_detail("4329268613160")
    ).status == STATUS_OFFLINE
    unclear = asyncio.run(
        kilakila.KilakilaSite(transport=_kilakila_transport(card_status=7)).get_room_detail("4329268613160")
    )
    assert unclear.status == STATUS_UNKNOWN and "status=7" in unclear.reason


def test_kilakila_paid_broadcast_is_not_played():
    site = kilakila.KilakilaSite(transport=_kilakila_transport(price=990))
    detail = asyncio.run(site.get_room_detail("4329268613160"))
    assert detail.status == STATUS_LIVE and "付费" in detail.reason
    with pytest.raises(StreamUnavailable):
        asyncio.run(site.get_play_info("4329268613160"))


def test_kilakila_line_without_auth_key_or_of_another_broadcast_is_dropped():
    assert signing.kilakila_media_url(
        "https://pull.live.hongrenshuo.com.cn/hrs/2285003892586446930.flv", "2285003892586446930", "flv"
    ) == ""
    assert signing.kilakila_media_url(
        "https://pull.live.hongrenshuo.com.cn/hrs/1.flv?auth_key=1", "2285003892586446930", "flv"
    ) == ""
    # 推流地址不是播放线路
    assert signing.kilakila_media_url(
        "https://push.live.hongrenshuo.com.cn/hrs/2285003892586446930.flv?auth_key=1",
        "2285003892586446930",
        "flv",
    ) == ""
    assert signing.parse_kilakila_room_info({}, "1")["lines"] == []
    assert signing.parse_kilakila_profile({}, "1")["status"] == ""


# ------------------------------------------------------------- YY 直播（B 批）

YY_ROOM = "1414786472"


def _yy_stream_payload(url="https://tx-flv-web.yy.com/live/a.flv?t=1794300600&tk=x", gear="2") -> dict:
    return {
        "channel_stream_info": {
            "streams": [{"stream_key": "0_0_0", "json": json.dumps({"gear_info": {"gear": gear, "name": "蓝光"}})}],
        },
        "avp_info_res": {"stream_line_addr": {"0_0_0": {"line_seq": 10, "cdn_info": {"url": url}}}},
    }


def _yy_transport(*, live=True, page="page", stream=None) -> _Transport:
    detail = {"resultCode": 0, "data": None}
    if live:
        detail["data"] = {
            "sid": YY_ROOM,
            "ssid": YY_ROOM,
            "name": "YY主播",
            "desc": "YY测试直播",
            "startTime": 1794300000,
        }
    html = {
        "page": '<script>var pageInfo = {"sid":"' + YY_ROOM + '","ssid":"' + YY_ROOM + '",'
                '"uid":"5566","nick":"YY主播","roomName":"YY测试直播"};</script>',
        "404": "<html>yycom_404</html>",
        "none": "<html>没有脚本</html>",
    }[page]
    routes = {
        f"{signing.YY_ORIGIN}/api/liveInfoDetail/": _Response(detail),
        f"{signing.YY_ORIGIN}/{YY_ROOM}": _Response(text=html),
        f"{signing.YY_STREAM_MANAGER}": _Response(stream if stream is not None else _yy_stream_payload()),
        f"{signing.YY_MOBILE_HLS}": _Response(text='({"code":0,"hls":"https://hls.yy.com/a.m3u8","width":720,"height":1280})'),
    }
    return _Transport(routes)


def test_yy_adapter_reads_live_detail_and_posts_stream_manager():
    transport = _yy_transport()
    site = yy.YySite(transport=transport, now_ms=lambda: 1794300000000)

    detail = asyncio.run(site.get_room_detail(YY_ROOM))
    assert detail.status == STATUS_LIVE
    assert detail.title == "YY测试直播" and detail.anchor_name == "YY主播"
    assert detail.live_started_at == 1794300000.0

    info = asyncio.run(site.get_play_info(YY_ROOM, quality_id="2"))
    assert [line.protocol for line in info.lines] == [PROTOCOL_FLV]
    # 服务端实给 gear=2 与请求一致：不算未确认
    assert info.applied_quality_id == "2" and info.quality_unconfirmed is False
    # 正文必须是 JSON 原文（表单编码会被回 500），且带 sequence 与 gear
    _, body, headers = transport.posts[0]
    assert isinstance(body, bytes) and json.loads(body)["avp_parameter"]["gear"] == 2
    assert headers["Content-Type"].startswith("text/plain")


def test_yy_requested_gear_differs_from_applied_is_marked_unconfirmed():
    transport = _yy_transport(stream=_yy_stream_payload(gear="1"))
    info = asyncio.run(
        yy.YySite(transport=transport, now_ms=lambda: 1794300000000).get_play_info(YY_ROOM, quality_id="2")
    )
    assert info.applied_quality_id == "1" and info.quality_unconfirmed is True


def test_yy_offline_comes_from_the_room_page_not_from_null_data():
    # data:null + 正常房间页 → 关播（并能拿到主播名与房间名）
    offline = asyncio.run(
        yy.YySite(transport=_yy_transport(live=False)).get_room_detail(YY_ROOM)
    )
    assert offline.status == STATUS_OFFLINE and offline.anchor_name == "YY主播"

    # data:null + 404 页 → 证据不足，不猜关播
    missing = asyncio.run(
        yy.YySite(transport=_yy_transport(live=False, page="404")).get_room_detail(YY_ROOM)
    )
    assert missing.status == STATUS_UNKNOWN and "404" in missing.reason

    # data:null + 页面没有 pageInfo（结构改版）→ unknown
    broken = asyncio.run(
        yy.YySite(transport=_yy_transport(live=False, page="none")).get_room_detail(YY_ROOM)
    )
    assert broken.status == STATUS_UNKNOWN and "pageInfo" in broken.reason


def test_yy_stream_manager_empty_falls_back_to_mobile_hls():
    transport = _yy_transport(stream={"avp_info_res": {}})
    info = asyncio.run(
        yy.YySite(transport=transport, now_ms=lambda: 1794300000000).get_play_info(YY_ROOM)
    )
    assert [line.protocol for line in info.lines] == [PROTOCOL_HLS]
    # 回落来的 HLS 不是 gear：如实标未确认，不伪造实给档位
    assert info.applied_quality_id == "" and info.quality_unconfirmed is True


def test_yy_no_line_anywhere_raises():
    transport = _yy_transport(stream={"avp_info_res": {}})
    transport._routes[f"{signing.YY_MOBILE_HLS}"] = _Response(text='({"code":1001})')
    with pytest.raises(StreamUnavailable):
        asyncio.run(yy.YySite(transport=transport).get_play_info(YY_ROOM))


def test_yy_pure_functions_are_defensive():
    assert signing.yy_stream_lines({})["lines"] == []
    assert signing.parse_yy_live_detail({}, "1")["status"] == ""
    assert signing.parse_yy_live_detail({"resultCode": 0, "data": None}, "1") is None
    # 「<昵称> 正在直播」这个兜底标题要还原成昵称
    assert signing.yy_title("阿泽 正在直播") == "阿泽"
    assert signing.yy_title("自己的标题") == "自己的标题"
    # YY 的占位主播名不是名字
    assert signing._yy_name("YY用户") == ""
    # 协议相对地址补 https
    body = {"avp_info_res": {"stream_line_addr": {"k": {"cdn_info": {"url": "//tx-flv-web.yy.com/a.flv"}}}}}
    assert signing.yy_stream_lines(body)["lines"][0]["url"].startswith("https://")
    assert signing.yy_stream_body("1", "1", 2, 1794300000000)["avp_parameter"]["send_time"] == 1794300000
    assert signing.parse_yy_mobile_hls("not-json")["url"] == ""


# -------------------------------------------------------- 小红书（B 批）


XHS_ROOM = "570536649694488112"


def _xhs_page(*, page="success", live="success", status=2, room_id=XHS_ROOM,
              monetize=0, limits=(0,), pull=True, title="小红书测试直播",
              nick="小红书主播", extra_undefined=False) -> str:
    info = {
        "roomTitle": title,
        "status": status,
        "monetizeType": monetize,
        "joinLimitTypes": list(limits),
    }
    if room_id:
        info["roomId"] = room_id
    if pull:
        rows = []
        for url in (
            f"http://live-source-play.xhscdn.com/live/{XHS_ROOM}.m3u8",
            f"http://live-source-play.xhscdn.com/live/{XHS_ROOM}.flv",
            f"http://live-source-play-hw.xhscdn.com/live/{XHS_ROOM}.flv",
        ):
            rows.append({"master_url": url, "quality_type": "HD", "quality_type_name": "原画"})
        info["pullConfig"] = json.dumps({"h264": rows, "h265": []}, ensure_ascii=False)
    else:
        info["pullConfig"] = json.dumps({"h264": [], "h265": []})
    stream = {
        "pageStatus": page,
        "liveStatus": live,
        "errorMessage": "" if page == "success" else "未找到直播间，请稍后再试",
        "roomData": {"roomInfo": info, "hostInfo": {"nickName": nick, "userId": 4242}},
        "nextRoomInfo": {},
    }
    state = json.dumps({"global": {}, "liveStream": stream}, ensure_ascii=False)
    if extra_undefined:
        state = state.replace('"nextRoomInfo": {}', '"nextRoomInfo": undefined', 1)
    return f"<html><script>window.__INITIAL_STATE__={state};</script></html>"


def _xhs_transport(**kwargs) -> _Transport:
    html = _xhs_page(**kwargs)
    return _Transport({
        f"{signing.XHS_ORIGIN}{signing.XHS_ROOM_PATH}{XHS_ROOM}": _Response(text=html),
    })


def test_xiaohongshu_orders_lines_flv_first_and_keeps_quality():
    site = xiaohongshu.XiaohongshuLiveSite(transport=_xhs_transport())

    detail = asyncio.run(site.get_room_detail(XHS_ROOM))
    assert detail.status == STATUS_LIVE
    assert detail.title == "小红书测试直播" and detail.anchor_name == "小红书主播"
    assert detail.anchor_id == "4242" and detail.reason == ""

    info = asyncio.run(site.get_play_info(XHS_ROOM))
    # 同一档两条 FLV 在 HLS 之前：先拿到的是能立刻出画面的流
    assert [line.protocol for line in info.lines] == [PROTOCOL_FLV, PROTOCOL_FLV, PROTOCOL_HLS]
    assert info.qualities == [{"id": "HD", "label": "原画"}]
    assert info.applied_quality_id == "HD" and info.quality_unconfirmed is False
    # 拉流要带页面 Referer（没有它会 403）
    assert info.lines[0].headers == signing.XHS_MEDIA_HEADERS


def test_xiaohongshu_ended_and_missing_room_are_not_guessed():
    ended = asyncio.run(
        xiaohongshu.XiaohongshuLiveSite(transport=_xhs_transport(status=3, live="end")).get_room_detail(XHS_ROOM)
    )
    assert ended.status == STATUS_OFFLINE
    with pytest.raises(StreamUnavailable):
        asyncio.run(
            xiaohongshu.XiaohongshuLiveSite(transport=_xhs_transport(status=3, live="end")).get_play_info(XHS_ROOM)
        )

    missing = asyncio.run(
        xiaohongshu.XiaohongshuLiveSite(
            transport=_xhs_transport(page="error", status=0)
        ).get_room_detail(XHS_ROOM)
    )
    # 「未找到直播间」是证据不足，不是关播
    assert missing.status == STATUS_UNKNOWN and "未找到直播间" in missing.reason

    # 在播却没给 roomId：页面自相矛盾，按结构改版处理
    nameless = asyncio.run(
        xiaohongshu.XiaohongshuLiveSite(transport=_xhs_transport(room_id="")).get_room_detail(XHS_ROOM)
    )
    assert nameless.status == STATUS_UNKNOWN and "没有 roomId" in nameless.reason

    # status 与 liveStatus 不自洽
    conflict = asyncio.run(
        xiaohongshu.XiaohongshuLiveSite(transport=_xhs_transport(live="end")).get_room_detail(XHS_ROOM)
    )
    assert conflict.status == STATUS_UNKNOWN and "liveStatus=end" in conflict.reason


def test_xiaohongshu_restricted_rooms_explain_why_they_cannot_play():
    cases = {
        "付费直播": dict(monetize=1),
        "群聊 / 家族": dict(limits=(1,)),
        "限定地区": dict(limits=(4,)),
        "观看条件": dict(limits=(8,)),
    }
    for expected, kwargs in cases.items():
        transport = _xhs_transport(**kwargs)
        detail = asyncio.run(
            xiaohongshu.XiaohongshuLiveSite(transport=transport).get_room_detail(XHS_ROOM)
        )
        assert detail.status == STATUS_LIVE and expected in detail.reason
        with pytest.raises(StreamUnavailable):
            asyncio.run(
                xiaohongshu.XiaohongshuLiveSite(transport=transport).get_play_info(XHS_ROOM)
            )

    # 两个字段缺一个就说不清「公开」，也不给线路
    html = _xhs_page().replace('"monetizeType": 0, ', "")
    transport = _Transport({
        f"{signing.XHS_ORIGIN}{signing.XHS_ROOM_PATH}{XHS_ROOM}": _Response(text=html),
    })
    detail = asyncio.run(
        xiaohongshu.XiaohongshuLiveSite(transport=transport).get_room_detail(XHS_ROOM)
    )
    assert detail.status == STATUS_LIVE and "观看条件" in detail.reason
    with pytest.raises(StreamUnavailable):
        asyncio.run(
            xiaohongshu.XiaohongshuLiveSite(transport=transport).get_play_info(XHS_ROOM)
        )


def test_xiaohongshu_live_without_pull_config_raises_instead_of_empty_success():
    transport = _xhs_transport(pull=False)
    detail = asyncio.run(
        xiaohongshu.XiaohongshuLiveSite(transport=transport).get_room_detail(XHS_ROOM)
    )
    assert detail.status == STATUS_LIVE
    with pytest.raises(StreamUnavailable):
        asyncio.run(
            xiaohongshu.XiaohongshuLiveSite(transport=transport).get_play_info(XHS_ROOM)
        )


def test_xiaohongshu_unknown_quality_is_refused_not_silently_downgraded():
    site = xiaohongshu.XiaohongshuLiveSite(transport=_xhs_transport())
    with pytest.raises(StreamUnavailable):
        asyncio.run(site.get_play_info(XHS_ROOM, quality_id="4K"))


def test_xiaohongshu_pure_functions_are_defensive():
    # 房间号是「这一场」的号：形态不对直接判 unknown，不发请求
    assert signing.xhs_room_id(XHS_ROOM) == XHS_ROOM
    assert signing.xhs_room_id("0570") == "" and signing.xhs_room_id("abc") == ""
    assert asyncio.run(
        xiaohongshu.XiaohongshuLiveSite(transport=_Transport({})).get_room_detail("0570")
    ).status == STATUS_UNKNOWN

    # hydration 里的裸 undefined 要写成 null；字符串里的同名词不能被改
    html = _xhs_page(extra_undefined=True).replace("小红书测试直播", "undefined 主题")
    assert signing.xhs_live_stream(html)["pageStatus"] == "success"
    assert "undefined 主题" in html

    # 没有 hydration 脚本 → 空
    assert signing.xhs_live_stream("<html></html>") == {}
    assert signing.parse_xhs_room("<html></html>", XHS_ROOM)["status"] == ""

    # 分享了另一场：不算数
    other = signing.parse_xhs_room(_xhs_page(room_id="570536649694488999"), XHS_ROOM)
    assert other["status"] == "" and "与请求不符" in other["reason"]

    # 线路只认 *.xhscdn.com 上本场的那条
    # 外域主机 + **本场路径**：这条只有域名白名单能拦住，路径校验拦不住
    assert signing._xhs_media_url(f"http://evil.example.com/live/{XHS_ROOM}.flv", XHS_ROOM) == ""
    assert signing._xhs_media_url(f"http://a.xhscdn.com/live/other.flv", XHS_ROOM) == ""
    assert signing._xhs_media_url(f"http://a.xhscdn.com/live/{XHS_ROOM}.flv", XHS_ROOM)
    assert signing.xhs_play_lines({"pull_config": "not json", "room_id": XHS_ROOM}) == []
    assert signing.xhs_qualities([]) == []

    # 坏行只丢自己，不整体失败
    rows = {
        "h264": [
            {"master_url": f"http://a.xhscdn.com/live/{XHS_ROOM}.flv", "quality_type": "HD", "quality_type_name": "原画"},
            {"master_url": "ftp://a.xhscdn.com/live/x.flv", "quality_type": "HD", "quality_type_name": "原画"},
            {"master_url": f"http://a.xhscdn.com/live/{XHS_ROOM}.flv#frag", "quality_type": "HD", "quality_type_name": "原画"},
        ]
    }
    lines = signing.xhs_play_lines({"pull_config": json.dumps(rows), "room_id": XHS_ROOM})
    assert len(lines) == 1 and lines[0]["quality_id"] == "HD"
