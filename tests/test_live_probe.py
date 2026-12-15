# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""P0 探针离线断言（docs/10 §10 / §26：探针走真实网络，单测禁止联网）。

全部用注入式 FakeTransport；断言覆盖：
- B站 base_url 自带 '?' 的拼接规则、快手 \\u002F 还原；
- 三家按参照实现的纯函数：斗鱼 auth/表单、虎牙 anticode 重签、抖音 a_bogus；
- SM3 标准测试向量、签名确定性、签名与实际 query 一致；
- 多线路游标：单条 CDN 被网络层拦住要继续试下一条；
- 报告脱敏（url / headers / 房间号 / 签名不入库）；
- CLI 全流程在 fake transport 下离线跑通，A 批 5/5。
"""

from __future__ import annotations

import base64
import json
import random
import sys
import time
from pathlib import Path
from urllib.parse import quote

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "server") not in sys.path:
    sys.path.insert(0, str(ROOT / "server"))

from api.services.live_sites.site_ids import P0_MEDIA_FIRST_BYTE, PROBE_BATCH_A  # noqa: E402
from tool.probes.adapters import PROBE_ADAPTERS  # noqa: E402
from tool.probes import live_probe  # noqa: E402
from tool.probes.adapters.base import (  # noqa: E402
    STATUS_MEDIA_FIRST_BYTE,
    STATUS_NETWORK_ERROR,
    STATUS_NOT_IMPLEMENTED,
    STATUS_PARSE_FAILED,
    ProbeOutcome,
    Response,
    StreamResult,
    assert_no_secrets,
    cdn_host_of,
    is_media_magic,
    room_ref,
)
from tool.probes.adapters.bilibili import parse_play_info  # noqa: E402
from tool.probes.adapters.douyin import (  # noqa: E402
    anonymous_cookie,
    first_web_rid,
    parse_enter,
)
from tool.probes.adapters.douyin_sign import (  # noqa: E402
    a_bogus,
    browser_fingerprint,
    signed_url,
    sm3,
)
from tool.probes.adapters.douyu import (  # noqa: E402
    build_auth,
    cdn_choices,
    parse_descriptor,
    parse_play_data,
    signed_form,
)
from tool.probes.adapters.huya import (  # noqa: E402
    parse_stream_fields,
    rotate_uid,
    sign_anti_code,
)
from tool.probes.adapters.kuaishou import (  # noqa: E402
    BOARD_ROOM_LIMIT,
    parse_board_room,
    parse_board_rooms,
    parse_home_page,
)
from tool.probes import live_probe  # noqa: E402

FLV = b"FLV\x01\x05\x00\x00\x00" + b"\x00" * 200
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)


def bili_payload(host="https://d1--cn-gotcha04.bilivideo.com", base="live-bvc/6/demo_2500.flv?"):
    return {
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
                                            "current_qn": 250,
                                            "base_url": base,
                                            "url_info": [
                                                {"host": host, "extra": "expires=123&qn=250"},
                                            ],
                                        }
                                    ],
                                }
                            ],
                        }
                    ]
                }
            }
        }
    }


DOUYU_DESCRIPTOR = {
    "data": {
        "key": "k1",
        "rand_str": "r1",
        "enc_data": "e1",
        "enc_time": 2,
        "expire_at": 9999999999,
        "is_special": 0,
    }
}


def douyu_play(cdn=""):
    host = "https://bad.edgesrv.com" if not cdn else "https://good.douyucdn2.cn"
    return {
        "error": 0,
        "data": {
            "rtmp_url": host + "/live",
            "rtmp_live": "abc.flv?x=1",
            "cdnsWithName": [{"name": "线路7", "cdn": "hw-h5"}] if not cdn else [],
        },
    }


def huya_page():
    template = "prefix-$0-$1-$2-$3-suffix"
    fm = base64.b64encode(template.encode()).decode().rstrip("=")
    ws_time = format(int(time.time()), "x")
    # fm 必须 URL 编码：base64 里的 '+' 会被 parse_qsl 当成空格。
    anti = f"wsTime={ws_time}&ctype=huya_webh5&t=100&fm={quote(fm)}&u=9"
    return (
        'var hyPlayerConfig={"stream":{"flv":{'
        f'"sFlvUrl":"https://al.flv.huya.com/live",'
        f'"sStreamName":"stream-123","sFlvAntiCode":"{anti}",'
        '"lPresenterUid":123456}}};'
    )


class FakeTransport:
    def __init__(self, routes=None, post_routes=None, stream_data=FLV, stream_status=200):
        self.routes = routes or {}
        self.post_routes = post_routes or {}
        self.stream_data = stream_data
        self.stream_status = stream_status
        self.get_calls: list[str] = []
        self.post_calls: list[tuple[str, dict]] = []
        self.stream_calls: list[str] = []

    def close(self):
        pass

    def get(self, url, headers=None, timeout=10.0):
        self.get_calls.append(url)
        for needle, response in self.routes.items():
            if needle in url:
                return response
        return Response(404, text="")

    def post(self, url, headers=None, data=None, timeout=10.0, content=None):
        # content 是 YY stream-manager 的 JSON 原文通道：按解析后的 dict 记账，
        # 这样断言可以看 gear / sequence，而不必解字节串。
        body = dict(data or {}) if data is not None else json.loads(content or b"{}")
        self.post_calls.append((url, body))
        for needle, response in self.post_routes.items():
            if needle in url:
                if callable(response):
                    return Response(200, payload=response(body))
                return response
        return Response(404, text="")

    def stream(self, url, headers=None, limit=4096, timeout=8.0):
        self.stream_calls.append(url)
        # 模拟本机代理拦掉某条 CDN：单条失败必须继续试下一条。
        if "edgesrv.com" in url:
            raise OSError("simulated TLS handshake failure")
        return StreamResult(self.stream_status, self.stream_data[:limit], "video/x-flv")


def universal_transport():
    """覆盖 A 批全部页面/API，CLI 离线跑通用。"""
    return FakeTransport(
        {
            "get_user_recommend": Response(200, payload={"data": [{"roomid": "6"}]}),
            "getRoomPlayInfo": Response(200, payload=bili_payload()),
            "live.kuaishou.com": Response(
                200,
                text=r'<script>{"homeLiveStream":[{"playUrls":[{"adaptationSet":{"representation":[{"url":"https:\u002F\u002Ftx-origin.pull.yximgs.com\u002Fgifshow\u002Fdemo.flv"}]}}]}]}</script>',
            ),
            "mixList": Response(200, payload={"data": {"rl": [{"rid": "475252"}]}}),
            "getEncryption": Response(200, payload=DOUYU_DESCRIPTOR),
            "cache.php": Response(200, payload={"data": {"datas": [{"profileRoom": "10188"}]}}),
            "www.huya.com/": Response(200, text=huya_page()),
            "?from_nav=1": Response(
                200,
                text="<html></html>",
                headers={"set-cookie": "ttwid=abc123; Path=/\nUIFID_TEMP=xyz; Path=/"},
            ),
            "partition/detail/room/v2": Response(
                200, payload={"data": {"data": [{"web_rid": "313415256138"}]}}
            ),
            "webcast/room/web/enter/": Response(
                200,
                payload={
                    "status_code": 0,
                    "data": {
                        "room_status": 0,
                        "data": [
                            {
                                "stream_url": {
                                    "flv_pull_url": {"HD1": "https://pull.example.com/a.flv"},
                                }
                            }
                        ],
                    },
                },
            ),
        },
        {
            "getH5PlayV1": lambda data: douyu_play((data or {}).get("cdn", "")),
        },
    )


# ---------------------------------------------------------------- 纯解析


def test_bilibili_join_rule_keeps_question_mark():
    lines = parse_play_info(bili_payload())
    assert len(lines) == 1
    url = lines[0].url
    assert url.startswith("https://d1--cn-gotcha04.bilivideo.com/live-bvc/")
    assert url.endswith("demo_2500.flv?expires=123&qn=250")
    assert ".bilivideo.comexpires" not in url
    assert cdn_host_of(url) == "d1--cn-gotcha04.bilivideo.com"


def test_bilibili_adds_separator_when_base_has_no_question_mark():
    lines = parse_play_info(bili_payload(base="live-bvc/6/demo.flv"))
    assert lines[0].url.endswith("demo.flv?expires=123&qn=250")


def test_bilibili_payload_without_lines_is_empty():
    assert parse_play_info({"data": {}}) == []


def test_kuaishou_unescapes_and_filters():
    html = (
        r'{"playUrls":[{"representation":[{"url":"https:\u002F\u002Ftx-origin.pull.yximgs.com\u002Fgifshow\u002Fa.flv"}]}]}'
        r'{"other":"https:\u002F\u002Flive2.static.yximgs.com\u002Fcover.jpg"}'
    )
    lines = parse_home_page(html)
    assert len(lines) == 1
    assert lines[0].cdn_host == "tx-origin.pull.yximgs.com"
    assert lines[0].protocol == "flv"


def test_kuaishou_deduplicates_and_respects_limit():
    parts = []
    for name in ("a", "b", "c"):
        url = rf"https:\u002F\u002Ftx-origin.pull.yximgs.com\u002Fgifshow\u002F{name}.flv"
        parts.append(r'{"url":"' + url + r'"}')
    html = ("".join(parts) + parts[0]) * 2
    lines = parse_home_page(html, limit=2)
    assert len(lines) == 2
    assert len({line.url for line in lines}) == 2


def test_kuaishou_board_room_requires_playurls_and_uses_author_id():
    """分区列表里 ``living`` 对在播房间也回 false，唯一可信的流证据是 playUrls。"""
    payload = {
        "data": {
            "list": [
                {"id": "ZiBp2m6V4EE", "living": False, "author": {"id": "nobody"}},
                {"id": "ZiBp2m6V4EE", "living": False, "author": {"id": "3x9ub53fgtbzb8e"},
                 "playUrls": [{"type": "dynamic"}]},
            ]
        }
    }
    assert parse_board_room(payload) == "3x9ub53fgtbzb8e"
    # 一条有 playUrls 的都没有 → 空串，由长跑记 no_live_room 而不是编一个房间号
    assert parse_board_room({"data": {"list": [{"author": {"id": "x"}}]}}) == ""
    assert parse_board_room({"data": {}}) == ""
    assert parse_board_room({}) == ""


def test_kuaishou_adapter_discovers_a_live_room_from_the_board_api():
    """两轮长跑都判 no_live_room 的根因：这一家原来根本没有发现逻辑。"""
    transport = FakeTransport(
        {
            "live_api/gameboard/list": Response(
                200,
                payload={"data": {"list": [
                    {"author": {"id": "3x9ub53fgtbzb8e"}, "playUrls": [{"type": "dynamic"}]},
                ]}},
            ),
        }
    )
    adapter = PROBE_ADAPTERS["kuaishou"](transport)
    assert adapter.discover_room() == "3x9ub53fgtbzb8e"
    assert any("gameboard/list" in url for url in transport.get_calls)

    # 接口回非 JSON（风控页 / 维护页）时返回空串，不许抛出去炸整批
    broken = FakeTransport({"live_api/gameboard/list": Response(200, text="<html>busy</html>")})
    assert PROBE_ADAPTERS["kuaishou"](broken).discover_room() == ""
    assert PROBE_ADAPTERS["kuaishou"](broken).discover_rooms() == []


def test_kuaishou_board_returns_a_rotatable_room_pool():
    """首条主播下播后，工具还得有下一条候选可试（§32.8 老欠账）。"""
    payload = {"data": {"list": [
        {"author": {"id": "aaa111"}, "playUrls": [], "living": True},          # 无流证据
        {"author": {"id": "bbb222"}, "playUrls": [{}], "living": False},       # living 不可信
        {"author": {"id": "bbb222"}, "playUrls": [{}]},                        # 重复
        {"id": "live-session-id", "author": {"id": "bad/id"}},                 # id 不合规
        {"author": {"id": "ccc333"}, "playUrls": [{}]},
        {"author": {"id": "ddd444"}, "playUrls": [{}]},
    ]}}
    assert parse_board_rooms(payload) == ["bbb222", "ccc333", "ddd444"]
    assert parse_board_rooms(payload, limit=2) == ["bbb222", "ccc333"]
    assert parse_board_rooms(payload, limit=0) == []
    assert parse_board_rooms({"data": {}}) == []
    assert BOARD_ROOM_LIMIT >= 2

    transport = FakeTransport({"live_api/gameboard/list": Response(200, payload=payload)})
    adapter = PROBE_ADAPTERS["kuaishou"](transport)
    assert adapter.discover_rooms() == ["bbb222", "ccc333", "ddd444"]
    # 单条入口仍给第一条，探针 CLI 的行为不变
    assert adapter.discover_room() == "bbb222"


def test_default_discover_rooms_wraps_the_single_room_without_leaking_errors():
    """其它 15 家没实现候选池时，默认把单条发现包成一个元素的列表。"""
    from tool.probes.adapters.base import BaseProbeAdapter

    class _One(BaseProbeAdapter):
        id, name = "fake", "假平台"

        def __init__(self, room="", boom=False):
            self.room, self.boom = room, boom

        def discover_room(self):
            if self.boom:
                raise RuntimeError("接口抽风")
            return self.room

    assert _One("123").discover_rooms() == ["123"]
    assert _One("").discover_rooms() == []
    assert _One(boom=True).discover_rooms() == []


def test_media_magic_recognition():
    assert is_media_magic(b"FLV\x01\x05")
    assert is_media_magic(b"#EXTM3U\n#EXTINF:2,\nseg.ts")
    assert is_media_magic(b"\x47" + b"\x00" * 187 + b"\x47")
    assert not is_media_magic(b"<!DOCTYPE html>")
    assert not is_media_magic(b"")


def test_redaction_helpers():
    assert assert_no_secrets('{"cdn_host":"a.example.com"}') is None
    with pytest.raises(ValueError):
        assert_no_secrets('{"url":"https://a.example.com/x.flv?sign=abc"}')
    with pytest.raises(ValueError):
        assert_no_secrets('{"set-cookie":"session=1"}')
    ref = room_ref("bilibili", "6")
    assert ref.startswith("bilibili:") and len(ref.split(":")[1]) == 12
    assert ref != "bilibili:6"


# ---------------------------------------------------------------- 三家参照链路


def test_douyu_signed_form():
    descriptor = parse_descriptor(DOUYU_DESCRIPTOR)
    assert descriptor["enc_time"] == 2
    form = signed_form(descriptor, room_id="475252", tt=1700000000, did="d" * 32)
    assert set(form) == {
        "enc_data", "tt", "did", "auth", "cdn", "rate", "hevc",
        "fa", "ive", "ver", "iar",
    }
    assert len(form) == 11
    assert form["auth"] == build_auth(descriptor, "475252", 1700000000)
    # special 描述符不带 rid/tt：换房间号不应改变 auth
    special = {**descriptor, "is_special": True}
    assert build_auth(special, "475252", 1700000000) == build_auth(special, "999", 1700000000)
    with pytest.raises(ValueError):
        parse_descriptor({"data": {}})
    with pytest.raises(ValueError):
        parse_descriptor({"data": {**DOUYU_DESCRIPTOR["data"], "enc_time": 9999}})


def test_douyu_cdn_choices_and_join_rule():
    payload = douyu_play()
    assert cdn_choices(payload) == ["hw-h5"]
    lines = parse_play_data(payload)
    assert len(lines) == 1
    assert lines[0].url == "https://bad.edgesrv.com/live/abc.flv?x=1"
    assert parse_play_data({"error": -5, "data": {}}) == []


def test_huya_sign_anti_code():
    fields = parse_stream_fields(huya_page())
    assert fields["uid"] == 123456
    assert fields["sStreamName"] == "stream-123"
    assert rotate_uid(0x1234) == ((0x1234 << 8) & 0xFFFFFFFF)
    signed = sign_anti_code(
        fields["sFlvAntiCode"],
        stream_name=fields["sStreamName"],
        uid=fields["uid"],
        now_ms=int(time.time() * 1000),
    )
    values = dict(
        part.split("=", 1) for part in signed.split("&") if "=" in part
    )
    assert len(values["wsSecret"]) == 32
    assert values["ctype"] == "huya_webh5"
    assert values["ver"] == "1"
    assert "fm" not in values
    assert int(values["seqid"]) > fields["uid"]
    with pytest.raises(ValueError):
        sign_anti_code(fields["sFlvAntiCode"], stream_name="x", uid=0,
                       now_ms=int(time.time() * 1000))
    with pytest.raises(ValueError):
        sign_anti_code("wsTime=1&fm=abcd", stream_name="x", uid=1, now_ms=int(time.time() * 1000))


def test_douyin_signed_url():
    assert sm3(b"abc").hex() == (
        "66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0"
    )
    kwargs = dict(user_agent=UA, rng=random.Random(7), now_ms=1730000000000)
    first = signed_url("https://live.douyin.com/webcast/room/web/enter/",
                       {"web_rid": "313415256138"}, **kwargs)
    second = signed_url("https://live.douyin.com/webcast/room/web/enter/",
                        {"web_rid": "313415256138"},
                        user_agent=UA, rng=random.Random(7), now_ms=1730000000000)
    assert first == second  # 随机量与时钟固定时签名确定
    assert "a_bogus=" in first and "msToken=" in first
    assert "browser_platform=Win32" in first
    # 换一个参数必须重签，签名值不能复用
    changed = signed_url("https://live.douyin.com/webcast/room/web/enter/",
                         {"web_rid": "999999999999"}, **kwargs)
    assert changed != first
    # a_bogus 对 query 与 UA 都敏感，固定随机量/时钟时结果可复现
    bogus = lambda q, ua=UA: a_bogus(  # noqa: E731
        q, ua, rng=random.Random(7), fingerprint="fixed-fingerprint",
        now_ms=1730000000000,
    )
    assert bogus("a=1&b=2") == bogus("a=1&b=2")
    assert bogus("a=1&b=2") != bogus("a=1&b=3")
    assert bogus("a=1&b=2") != bogus("a=1&b=2", UA + "x")
    assert browser_fingerprint(random.Random(1)) == browser_fingerprint(random.Random(1))


def test_douyin_anonymous_cookie_and_enter():
    cookie = anonymous_cookie({"set-cookie": "ttwid=abc; Path=/\nUIFID_TEMP=xyz; Path=/\nother=1"})
    assert cookie == "ttwid=abc; UIFID_TEMP=xyz"
    assert anonymous_cookie({"set-cookie": "other=1"}) == ""
    assert first_web_rid({"data": {"data": [{"web_rid": "313415256138"}]}}) == "313415256138"
    lines = parse_enter(
        {"data": {"data": [{"stream_url": {"flv_pull_url": {"HD1": "https://pull.example.com/a.flv"}}}]}}
    )
    assert len(lines) == 1 and lines[0].protocol == "flv"
    assert parse_enter({"data": {"data": []}}) == []


# ---------------------------------------------------------------- 适配器


def test_bilibili_adapter_reaches_media_first_byte_without_leaking_url():
    transport = FakeTransport(
        {
            "get_user_recommend": Response(200, payload={"data": [{"roomid": "6"}]}),
            "getRoomPlayInfo": Response(200, payload=bili_payload()),
        }
    )
    adapter = PROBE_ADAPTERS["bilibili"](transport)
    assert adapter.discover_room() == "6"
    outcome = adapter.probe("6")
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE
    assert outcome.magic_hex == "464c560105000000"
    assert outcome.bytes_read == len(FLV)
    payload = outcome.to_dict()
    assert "url" not in payload and "headers" not in payload
    assert json.dumps(payload, ensure_ascii=False).find("https://") == -1


def test_kuaishou_adapter_reaches_media_first_byte():
    outcome = PROBE_ADAPTERS["kuaishou"](universal_transport()).probe("")
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE
    assert outcome.cdn_host == "tx-origin.pull.yximgs.com"


def test_bilibili_non_200_is_not_reported_as_media():
    transport = FakeTransport(
        {"getRoomPlayInfo": Response(200, payload=bili_payload())},
        stream_status=403,
        stream_data=b"<!DOCTYPE html>",
    )
    outcome = PROBE_ADAPTERS["bilibili"](transport).probe("6")
    assert outcome.status != STATUS_MEDIA_FIRST_BYTE
    assert outcome.bytes_read == 0


@pytest.mark.parametrize("platform", ["douyu", "huya", "douyin"])
def test_three_platforms_reach_media_first_byte(platform):
    transport = universal_transport()
    adapter = PROBE_ADAPTERS[platform](transport)
    room = adapter.discover_room()
    assert room, f"{platform} 自动发现房间失败"
    outcome = adapter.probe(room)
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE, f"{platform}: {outcome.reason}"
    assert outcome.magic_hex == "464c560105000000"
    assert "url" not in outcome.to_dict()


def test_douyu_multi_line_cursor_survives_one_bad_cdn():
    """默认线路被网络层拦住时，必须继续试下一条 CDN，而不是立刻判平台失败。"""
    transport = universal_transport()
    outcome = PROBE_ADAPTERS["douyu"](transport).probe("475252")
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE
    assert len(transport.stream_calls) >= 2
    assert transport.stream_calls[0] != transport.stream_calls[-1]


def test_all_lines_network_failure_is_network_error_not_http_error():
    """一条都没连上 → network_error；连上但非媒体 → http_error，两者不能混。"""
    class AllFail(FakeTransport):
        def stream(self, url, headers=None, limit=4096, timeout=8.0):
            self.stream_calls.append(url)
            raise OSError("all lines blocked")

    transport = AllFail(
        {
            "getRoomPlayInfo": Response(200, payload=bili_payload()),
        }
    )
    outcome = PROBE_ADAPTERS["bilibili"](transport).probe("6")
    assert outcome.status == STATUS_NETWORK_ERROR
    assert outcome.evidence["lines_tried"] == 1


def test_adapter_registry_matches_batch_a():
    # 适配器集合 = A 批 ∪ 已跑到首字节的平台（B 批接一家多一个）
    assert tuple(sorted(PROBE_ADAPTERS)) == tuple(
        sorted(set(PROBE_BATCH_A) | set(P0_MEDIA_FIRST_BYTE))
    )


def test_adapters_have_no_network_imports():
    """单测禁止联网：适配器层必须是注入式，不能直接 import httpx/requests。"""
    adapters_dir = ROOT / "tool" / "probes" / "adapters"
    for path in adapters_dir.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "import httpx" not in text, path.name
        assert "import requests" not in text, path.name


# ---------------------------------------------------------------- CLI / 资源


def test_cli_runs_fully_offline_with_fake_transport(monkeypatch, tmp_path):
    monkeypatch.setattr(live_probe, "HttpxTransport", lambda *a, **k: universal_transport())
    out = tmp_path / "report.json"
    code = live_probe.main(["--batch", "A", "--duration", "0", "--out", str(out)])
    assert code == 0  # A 批 5/5 全绿
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["summary"] == {"total": 5, "passed": 5, "failed": 0}
    raw = out.read_text(encoding="utf-8")
    assert "https://" not in raw and "http://" not in raw
    assert all("url" not in item and "headers" not in item for item in report["outcomes"])


def test_resource_delta_is_per_interval_not_cumulative(monkeypatch):
    """*_mb_delta 必须是「本区间增量」；累计语义会让 30 分钟曲线读数越来越大。"""
    import psutil

    class _Counter:
        def __init__(self):
            self.n = 0

        def _next(self, step=10 * 1024 * 1024):
            self.n += step
            return self.n

    disk = _Counter()
    net = _Counter()

    class _Disk:
        def __init__(self):
            self.read_bytes = disk._next()
            self.write_bytes = disk._next()

    class _Net:
        def __init__(self):
            self.bytes_recv = net._next()
            self.bytes_sent = net._next()

    monkeypatch.setattr(psutil, "disk_io_counters", lambda *a, **k: _Disk())
    monkeypatch.setattr(psutil, "net_io_counters", lambda *a, **k: _Net())

    curve = live_probe.collect_resources(duration=2, interval=1)
    deltas = [s["disk_read_mb_delta"] for s in curve["samples"]]
    assert len(deltas) >= 2, deltas
    assert len(set(deltas)) == 1 and deltas[0] > 0, deltas


def test_resource_curve_shape_with_real_short_sample():
    """真实采 1 秒（不 mock 时钟），验证 30 分钟曲线用的字段结构。"""
    curve = live_probe.collect_resources(duration=1, interval=1)
    assert curve["duration_sec"] == 1 and curve["interval_sec"] == 1
    assert curve["sample_count"] >= 1
    sample = curve["samples"][0]
    assert {"cpu_percent", "proc_rss_mb", "mem_available_mb", "disk_read_mb_delta", "net_recv_mb_delta"} <= set(sample)
    assert "4 路 ffmpeg" in curve["load_note"]


def test_acfun_probe_opens_visitor_session_before_start_play():
    """AcFun 不登录时 startPlay 只回 result 11：必须先 visitor/login 再打。"""
    transport = FakeTransport(
        routes={
            "live.acfun.cn/api/channel/list": Response(
                200, payload={"channelListData": {"liveList": [{"authorId": 555}]}}
            ),
        },
        post_routes={
            "visitor/login": Response(
                200, payload={"result": 0, "userId": 9, "acfun.api.visitor_st": "tok"}
            ),
            "startPlay": Response(200, payload={
                "result": 1,
                "data": {"videoPlayRes": {"liveAdaptiveManifest": [
                    {"adaptationSet": {"representation": [
                        {"url": "https://cdn.example/live.flv", "qualityType": "HIGH"},
                    ]}}
                ]}},
            }),
        },
    )
    adapter = PROBE_ADAPTERS["acfun"](transport)
    assert adapter.discover_room() == "555"

    outcome = adapter.probe("555")
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE
    assert outcome.content_type == "video/x-flv"
    assert transport.stream_calls == ["https://cdn.example/live.flv"]
    posts = [url for url, _ in transport.post_calls]
    assert posts[0].startswith("https://id.app.acfun.cn/rest/app/visitor/login")
    assert "startPlay" in posts[1]


def test_acfun_probe_reports_parse_failed_without_touching_media():
    transport = FakeTransport(post_routes={
        "visitor/login": Response(
            200, payload={"result": 0, "userId": 9, "acfun.api.visitor_st": "tok"}
        ),
        "startPlay": Response(200, payload={"result": 11, "error_msg": "网络错误，请稍后再试"}),
    })
    outcome = PROBE_ADAPTERS["acfun"](transport).probe("555")
    assert outcome.status == STATUS_PARSE_FAILED
    assert transport.stream_calls == [], "没解析出线路就不该去拉媒体"





def test_kugoulive_probe_confirms_room_is_live_before_probing():
    """推荐列表里的房间未必在播：取房间信息确认后才拿去探，别白拉 CDN。"""
    transport = FakeTransport(routes={
        "mfanxing-home/h5/cdn/room/index/list": Response(
            200, payload={"code": 0, "data": {"list": [
                {"roomId": 7415328, "label": "标题"},
                {"roomId": "bad", "label": "非数字房间号丢掉"},
            ]}}
        ),
        "getEnterRoomInfo": Response(
            200, payload={"code": 0, "data": {
                "liveType": 1, "liveSessionId": "sess",
                "normalRoomInfo": {"nick": "酷狗主播"},
            }}
        ),
        "mutiline/streamaddr": Response(200, payload={"code": 0, "data": {
            "status": 1,
            "lines": [{"sid": 5, "streamProfiles": [
                {"rate": 4, "httpsFlv": ["https://cdn.example/kg.flv"], "httpsHls": []},
            ]}],
        }}),
    })
    adapter = PROBE_ADAPTERS["kugoulive"](transport)
    assert adapter.discover_room() == "7415328"

    outcome = adapter.probe("7415328")
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE
    assert transport.stream_calls == ["https://cdn.example/kg.flv"]


def test_kugoulive_probe_skips_offline_room_from_list():
    transport = FakeTransport(routes={
        "mfanxing-home/h5/cdn/room/index/list": Response(
            200, payload={"code": 0, "data": {"list": [{"roomId": 7415328}]}}
        ),
        "getEnterRoomInfo": Response(
            200, payload={"code": 0, "data": {"liveType": -1, "liveSessionId": ""}}
        ),
    })
    # 关播就不返回房间号：上层记「没找到在播房间」，而不是拿离线房间去探
    assert PROBE_ADAPTERS["kugoulive"](transport).discover_room() == ""


def test_baidulive_probe_uses_signed_feed_then_room_command():
    """feed 必须带 sign，且发现的是 live_status=1 的卡片。"""
    transport = FakeTransport(
        routes={"mbd.baidu.com/searchbox": Response(200, payload={"data": {"371": {
            "status": 0, "host": {"nick_name": "百度主播"},
            "video": {
                "live_flv_url": "https://hls-live.bdstatic.com/live/a.flv",
                "live_flv_url_origin": "https://flv-live.bdstatic.com/live/a.flv",
            },
        }}})},
        post_routes={"tiebac.baidu.com/livefeed/feed": Response(200, payload={"data": {"feed": {
            "items": [
                {"room_id": 111, "live_status": 0, "title": "预告场"},
                {"room_id": 222, "live_status": 1, "title": "在播场"},
            ],
        }}})},
    )
    adapter = PROBE_ADAPTERS["baidulive"](transport)
    assert adapter.discover_room() == "222"
    # feed 表单必须带 sign（md5 排序字段 + web 常量）
    form = transport.post_calls[0][1]
    assert form["sign"] == signing_feed_sign(form)

    outcome = adapter.probe("222")
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE
    assert transport.stream_calls[0].startswith("https://hls-live.bdstatic.com/")


def signing_feed_sign(fields):
    import hashlib

    canonical = "&".join(f"{k}={fields[k]}" for k in sorted(fields) if k != "sign")
    return hashlib.md5(
        f"{canonical}&CtmXzYPtdE58nCCcvqM0ectyqW3N5rfY".encode("utf-8")
    ).hexdigest()


def test_sixroom_probe_uses_ruid_from_list_card():
    """inroom 的 ruid 是主播 uid（不是房间号）：拿不到就不要往下打。"""
    transport = FakeTransport(
        routes={"coop-mobile-getlivelistnew": Response(200, payload={"flag": "001", "content": {
            "u0": [{"rid": "13896", "uid": "113942219", "username": "主播"}],
        }})},
        post_routes={"coop-mobile-inroom.php": Response(200, payload={"flag": "001", "content": {
            "roominfo": {"rid": "13896", "id": "113942219"},
            "liveinfo": {"id": "222518796", "title": "六间房直播",
                         "content": {"1": {"flvtitle": "v113942219-222518796"}}},
        }})},
    )
    adapter = PROBE_ADAPTERS["sixroom"](transport)
    assert adapter.discover_room() == "13896"

    outcome = adapter.probe("13896")
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE
    # inroom 是 POST，表单里 ruid 必须是主播 uid（用房间号会拿不到房）
    form = transport.post_calls[0][1]
    assert form["ruid"] == "113942219", "ruid 必须是主播 uid"
    assert transport.stream_calls == [
        "https://wlive.6rooms.com/httpflv/v113942219-222518796.flv"
    ]


# ------------------------------------------- B 批：猫耳 / 微博 / 映客 / 克拉克拉 / YY


def test_missevan_probe_reads_flv_before_hls():
    transport = FakeTransport(routes={
        "chatroom/open/list": Response(200, payload={"code": 0, "info": {"Datas": [
            {"room_id": 111, "status": {"open": 0}},
            {"room_id": 222, "status": {"open": 1}},
        ]}}),
        "api/v2/live/": Response(200, payload={"code": 0, "info": {"room": {"channel": {
            "flv_pull_url": "https://d1-missevan04.bilivideo.com/live/a.flv?expires=1",
            "hls_pull_url": "https://d1-missevan104.bilivideo.com/live/a.m3u8?expires=1",
        }}}}),
    })
    adapter = PROBE_ADAPTERS["missevan"](transport)
    # 列表里第一个是关播的房间，必须跳过
    assert adapter.discover_room() == "222"
    assert adapter.probe("222").status == STATUS_MEDIA_FIRST_BYTE
    assert transport.stream_calls[0].startswith("https://d1-missevan04.bilivideo.com/")


def test_weibo_probe_uses_the_broadcast_id_from_the_snapshot():
    transport = FakeTransport(routes={
        "pc_recommend": Response(200, payload={"code": 100000, "error_code": 0, "data": {"data": [
            {"liveid": "1022:2321325364091731968033"},
            {"liveid": "not-an-id"},
        ]}}),
        "show_pc_live": Response(200, payload={"code": 100000, "error_code": 0, "data": {
            "liveId": "1022:2321325364091731968033",
            "status": 1, "watch_limit": 0, "play_switch": 1,
            "live_origin_flv_url": "https://plwb01.live.weibo.com/live/a.flv",
        }}),
    })
    adapter = PROBE_ADAPTERS["weibo"](transport)
    assert adapter.discover_room() == "1022:2321325364091731968033"
    assert adapter.probe("1022:2321325364091731968033").status == STATUS_MEDIA_FIRST_BYTE
    # live_id 必须 query 编码（冒号不能原样出现在请求里）
    assert any("live_id=1022%3A" in url for url in transport.get_calls)


def test_inke_probe_prefers_the_origin_line():
    transport = FakeTransport(routes={
        "Live_top_pc": Response(200, payload={"error_code": 0, "data": {"list": [
            {"uid": "772864597", "live_id": "1"},
        ]}}),
        "now_publish": Response(200, payload={"dm_error": 0, "live": {
            "creator": "772864597", "id": "1794300000000000", "status": 1,
            "stream_addr": "https://live-pull-ws.ikstatic.cn/live/1794300000000000_t.flv",
            "stream_multi_addr": "https://live-pull-zego.ikstatic.cn/inkemain/1794300000000000_0_en.flv",
        }}),
    })
    adapter = PROBE_ADAPTERS["inke"](transport)
    assert adapter.discover_room() == "772864597"
    assert adapter.probe("772864597").status == STATUS_MEDIA_FIRST_BYTE
    assert transport.stream_calls[0].startswith("https://live-pull-zego.ikstatic.cn/")


def test_kilakila_probe_walks_timeline_then_profile_then_room_info():
    transport = FakeTransport(routes={
        "pcLive/timeline": Response(200, payload={"code": 200, "data": {"body": {"b": {"data": [
            {"dataType": 2, "roomResq": {"uid": 1, "status": 4}},
            {"dataType": 8, "roomResq": {"uid": 4329268613160, "status": 4}},
        ]}}}}),
        "personalH5": Response(200, payload={"code": 200, "data": {
            "userResp": {"id": 4329268613160, "nickname": "克拉克拉主播"},
            "liveCard": {"uid": 4329268613160, "roomIdStr": "2285003892586446930", "status": 4},
        }}),
        "getRoomInfo": Response(200, payload={"h": {"code": 200, "success": True}, "b": {
            "roomIdStr": "2285003892586446930",
            "flvPlayUrl": "https://pull.live.hongrenshuo.com.cn/hrs/2285003892586446930.flv?auth_key=1",
        }}),
    })
    adapter = PROBE_ADAPTERS["kilakila"](transport)
    # dataType 2 的行不是直播，跳过
    assert adapter.discover_room() == "4329268613160"
    assert adapter.probe("4329268613160").status == STATUS_MEDIA_FIRST_BYTE


def test_yy_probe_posts_json_body_not_a_form():
    transport = FakeTransport(
        routes={"more/page.action": Response(200, payload={"resultCode": 0, "data": {"data": [
            {"sid": "1414786472", "ssid": "1414786472"},
        ]}})},
        post_routes={"stream-manager": Response(200, payload={
            "avp_info_res": {"stream_line_addr": {"0_0_0": {"line_seq": 10, "cdn_info": {
                "url": "https://tx-flv-web.yy.com/live/a.flv?t=1794300600",
            }}}},
        })},
    )
    adapter = PROBE_ADAPTERS["yy"](transport)
    assert adapter.discover_room() == "1414786472"
    assert adapter.probe("1414786472").status == STATUS_MEDIA_FIRST_BYTE

    url, body = transport.post_calls[0]
    # 正文是 JSON 原文（不是表单）：gear 与 sequence 在 avp_parameter 里
    assert body["avp_parameter"]["gear"] == 1
    assert body["head"]["cidstr"] == "1414786472"
    assert "sequence=" in url and "encode=json" in url


def _xhs_html(page="success", live="success", status=2, room="570536649694488112", pull=True) -> str:
    info = {
        "roomId": room,
        "roomTitle": "小红书探针",
        "status": status,
        "monetizeType": 0,
        "joinLimitTypes": [0],
    }
    rows = [] if not pull else [
        {"master_url": f"http://live-source-play.xhscdn.com/live/{room}.m3u8",
         "quality_type": "HD", "quality_type_name": "原画"},
        {"master_url": f"http://live-source-play.xhscdn.com/live/{room}.flv",
         "quality_type": "HD", "quality_type_name": "原画"},
    ]
    info["pullConfig"] = json.dumps({"h264": rows, "h265": []})
    stream = {
        "pageStatus": page,
        "liveStatus": live,
        "roomData": {"roomInfo": info, "hostInfo": {"nickName": "探针主播"}},
        "nextRoomInfo": {"roomId": "570536649694488112"},
    }
    return f"<html><script>window.__INITIAL_STATE__={json.dumps({'liveStream': stream})};</script></html>"


def test_xiaohongshu_probe_walks_next_room_until_live():
    ended = _xhs_html(status=3, live="end", room="570235147191998259")
    live = _xhs_html()
    transport = FakeTransport(routes={
        "livestream/570235147191998259": Response(200, text=ended),
        "livestream/570536649694488112": Response(200, text=live),
    })
    adapter = PROBE_ADAPTERS["xiaohongshu"](transport)
    # 种子房间已下播，顺着 nextRoomInfo 找到在播的那一场
    assert adapter.discover_room() == "570536649694488112"
    outcome = adapter.probe("570536649694488112")
    assert outcome.status == STATUS_MEDIA_FIRST_BYTE
    assert outcome.cdn_host == "live-source-play.xhscdn.com"
    # 首字节只读一条：拿到就停
    assert len(transport.stream_calls) == 1


def test_xiaohongshu_probe_reports_parse_failed_when_page_has_no_state():
    transport = FakeTransport(routes={"livestream/": Response(200, text="<html></html>")})
    adapter = PROBE_ADAPTERS["xiaohongshu"](transport)
    assert adapter.discover_room() == ""
    assert adapter.probe("570536649694488112").status == "parse_failed"


def test_batch_b_lists_platforms_that_have_no_adapter_instead_of_crashing(monkeypatch):
    """名单里有、适配器还没写的平台（jdlive / looklive）要如实标注，不能 KeyError。

    之前 ``--batch B`` 跑到 jdlive 直接崩，后面的酷狗 / 百度 / 六间房一条数据都没有。
    """

    class _DummyTransport:
        def close(self) -> None:
            pass

    class _DummyAdapter:
        def __init__(self, transport) -> None:
            self.transport = transport

        def discover_room(self) -> str:
            return ""

        def probe(self, room_id: str):
            return ProbeOutcome(platform="bilibili", status=STATUS_PARSE_FAILED)

    monkeypatch.setattr(live_probe, "HttpxTransport", lambda: _DummyTransport())
    monkeypatch.setattr(live_probe, "PROBE_ADAPTERS", {"bilibili": _DummyAdapter})

    outcomes = live_probe.run_probe(["bilibili", "jdlive"], None)

    assert outcomes[0]["status"] == STATUS_PARSE_FAILED
    assert outcomes[1]["status"] == STATUS_NOT_IMPLEMENTED
    assert "适配器" in outcomes[1]["reason"]


def test_batch_b_only_lists_unimplemented_platforms_that_really_have_no_adapter():
    from api.services.live_sites.site_ids import PROBE_BATCH_B

    missing = [item for item in PROBE_BATCH_B if item not in PROBE_ADAPTERS]
    # 名单里没有适配器的只能是那两家待接平台；多出来说明注册表漏了接线
    assert set(missing) <= {"jdlive", "looklive"}
