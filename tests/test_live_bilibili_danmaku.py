# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""哔哩哔哩实时弹幕的解码断言（docs/10 §39）。

基准值都来自 2026-12-06 真机抓包：

- wbi：``img + sub`` 两个文件名重排成 32 位 mixin key，再对排序后的 query
  取 md5。这一对 key 与算出来的 ``ea1db1…`` 属于公开样本，可以当金值；
- 帧头 16 字节大端，op5 的载荷**单条是对象、批量是数组**；
- ``INTERACT_WORD_V2`` 的 ``pb`` 是 base64 裸 protobuf（字段 1 uid、
  2 昵称、5 动作、7 秒级时间戳），下面这条是真实抓到的进房包。
"""
from __future__ import annotations

import asyncio
import json
import struct
import zlib

import pytest

from api.services.live_sites import bilibili_danmaku as bd
from api.services.live_sites.errors import ApiChanged, NetworkFailure

# 真机抓到的进房包：Chaser丶 / uid 344125675 / 动作 1 / 时间 1796558243
REAL_INTERACT_PB = (
    "COvhi6QBEglDaGFzZXLkuLYiAQEoATCkv8ILOKOb1dgGQLCK3dmkNEotCIm5ljEQFxoJ5LiJ5Y2D5YWr"
    "IMuoaSjAgYMGMMCBgwY4wIGDBmCkv8ILaO4eYgB4m/Tf2r2GqvcYmgEAsgHMAQjr4YukARJXCglDaGFz"
    "ZXLkuLYSSmh0dHBzOi8vaTEuaGRzbGIuY29tL2Jmcy9mYWNlLzRmZjQwNmU5M2EzZmViOTUyMjk5MzY0"
    "NmM4MGZhMzk1NWFiOGFlNGUuanBnGmUKCeS4ieWNg+WFqxAXGMCBgwYgwIGDBijAgYMGMMuoaTiV2SBQib"
    "mWMWDuHnoJIzkxOTI5OENDggEJIzkxOTI5OENDigEJIzkxOTI5OENDkgEHI0ZGRkZGRpoBCSM5MTkyOThF"
    "NiICCAQyALoBAMIBAA=="
)


def _frame(op, body, proto=0, seq=1):
    return bd.PACKET_HEADER.pack(16 + len(body), 16, proto, op, seq) + body


def _chat_payload(text="赚大了", uid=1410795467, nick="硝化棉反杀活塞", millis=1796559593571):
    return {
        "cmd": "DANMU_MSG",
        "info": [[0, 1, 25, 16777215, millis, 1806751941, 0, "9f2bc3f1"], text, [uid, nick]],
    }


# --------------------------------------------------------------- wbi 签名


def test_wbi_file_stem_takes_the_file_name():
    assert bd.wbi_file_stem("https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png") == (
        "7cd084941338484aae1ad9425b84077c"
    )
    assert bd.wbi_file_stem("") == ""


def test_wbi_mixin_key_matches_the_published_sample():
    key = bd.wbi_mixin_key(
        "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
        "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
    )
    assert key == "ea1db124af3c7062474693fa704f4ff8"
    assert len(key) == 32


@pytest.mark.parametrize(
    "img,sub",
    [("", ""), ("https://i0.hdslb.com/bfs/wbi/x.png", ""), ("", "https://i0.hdslb.com/a.png")],
)
def test_wbi_mixin_key_needs_both_keys(img, sub):
    assert bd.wbi_mixin_key(img, sub) == ""


def test_wbi_sign_is_a_fixed_md5_over_sorted_query():
    signed = bd.wbi_sign({"id": "24158116", "type": 0}, "ea1db124af3c7062474693fa704f4ff8", ts=1796560000)
    assert signed["wts"] == "1796560000"
    assert signed["w_rid"] == "e64a781decc3d24dbc51e08cd984665c"


def test_wbi_sign_does_not_depend_on_dict_order():
    """签名对排序后的 query 计算：换一下入参顺序，结果必须一样。"""
    one = bd.wbi_sign({"z": "1", "a": "2"}, "k", ts=1)
    two = bd.wbi_sign({"a": "2", "z": "1"}, "k", ts=1)
    assert one == two


def test_wbi_sign_drops_characters_the_server_cleans_away():
    """``!'()*`` 四种字符在服务端会被剔除；本地不先剔签名必然对不上。"""
    signed = bd.wbi_sign({"keyword": "abc!d(e)f*g'h"}, "k", ts=1)
    assert signed["keyword"] == "abcdefgh"


# --------------------------------------------------------------- 帧拆装


def test_pack_packet_writes_the_big_endian_header():
    raw = bd.pack_packet(bd.OP_AUTH, b'{"a":1}')
    total, head_len, proto, op, seq = bd.PACKET_HEADER.unpack_from(raw, 0)
    assert total == len(raw) == 16 + len(b'{"a":1}')
    assert head_len == 16
    assert proto == bd.PROTO_PLAIN
    assert op == bd.OP_AUTH == 7
    assert seq == 1
    # 大端：前 4 字节是长度，不能是 0x08000000
    assert raw[:4] == struct.pack(">I", len(raw))


def test_iter_packets_reads_a_plain_message():
    packets = list(bd.iter_packets(_frame(bd.OP_MESSAGE, b"hello")))
    assert packets == [(bd.OP_MESSAGE, b"hello")]


def test_iter_packets_unwraps_a_zlib_bundle():
    inner = _frame(bd.OP_MESSAGE, b'{"cmd":"A"}') + _frame(bd.OP_MESSAGE, b'{"cmd":"B"}')
    outer = _frame(bd.OP_MESSAGE, zlib.compress(inner), proto=bd.PROTO_ZLIB)
    assert list(bd.iter_packets(outer)) == [
        (bd.OP_MESSAGE, b'{"cmd":"A"}'),
        (bd.OP_MESSAGE, b'{"cmd":"B"}'),
    ]


def test_iter_packets_stops_on_truncated_frame():
    raw = _frame(bd.OP_MESSAGE, b"hello")
    assert list(bd.iter_packets(raw[: len(raw) - 2])) == []


def test_iter_packets_skips_brotli_instead_of_guessing():
    outer = _frame(bd.OP_MESSAGE, b"\x00\x01\x02", proto=bd.PROTO_BROTLI)
    assert list(bd.iter_packets(outer)) == []


def test_iter_packets_gives_up_on_broken_zlib():
    outer = _frame(bd.OP_MESSAGE, b"not-zlib", proto=bd.PROTO_ZLIB)
    assert list(bd.iter_packets(outer)) == []


# --------------------------------------------------------------- 消息解码


def test_parse_message_body_accepts_object_and_array():
    """单条消息时服务端直接发对象；只按数组解会把对象拆成一串 key。"""
    assert bd.parse_message_body(b'{"cmd":"DANMU_MSG"}') == [{"cmd": "DANMU_MSG"}]
    assert bd.parse_message_body(b'[{"cmd":"A"},{"cmd":"B"}]') == [{"cmd": "A"}, {"cmd": "B"}]


@pytest.mark.parametrize("body", [b"", b"{}x", b"123", b"\xff\xfe", b'"str"'])
def test_parse_message_body_tolerates_garbage(body):
    assert bd.parse_message_body(body) == []


def test_decode_chat_message():
    event = bd.decode_bilibili_cmd(_chat_payload(), now=1796560000.0)
    assert event == {
        "id": "1410795467-1796559593571",
        "type": "chat",
        "user_id": "1410795467",
        "user": "硝化棉反杀活塞",
        "content": "赚大了",
        "ts": 1796560000.0,
    }


def test_decode_chat_message_without_nickname_falls_back():
    event = bd.decode_bilibili_cmd(_chat_payload(nick=""), now=1.0)
    assert event["user"] == "匿名观众"


def test_decode_chat_message_needs_text():
    assert bd.decode_bilibili_cmd(_chat_payload(text="   "), now=1.0) is None
    assert bd.decode_bilibili_cmd({"cmd": "DANMU_MSG", "info": []}, now=1.0) is None


def test_decode_interact_word_v2_from_real_capture():
    event = bd.decode_bilibili_cmd(
        {"cmd": "INTERACT_WORD_V2", "data": {"pb": REAL_INTERACT_PB, "dmscore": 10}},
        now=1796560000.0,
    )
    assert event == {
        "id": "344125675-1-1796558243",
        "type": "member",
        "user_id": "344125675",
        "user": "Chaser丶",
        "content": "进入直播间",
        "ts": 1796560000.0,
    }


def test_decode_interact_word_maps_follow_and_share_to_member():
    """前端只认 chat/gift/like/member 四种类型，关注/分享也走 member。"""
    for action, text in ((2, "关注了主播"), (3, "分享了直播间")):
        pb = _interact_pb(uid=7, nick="观众", action=action, seconds=1796558243)
        event = bd.decode_bilibili_cmd({"cmd": "INTERACT_WORD_V2", "data": {"pb": pb}}, now=1.0)
        assert event["type"] == "member"
        assert event["content"] == text


def test_decode_interact_word_skips_unknown_action_and_bad_base64():
    assert bd.decode_bilibili_cmd(
        {"cmd": "INTERACT_WORD_V2", "data": {"pb": _interact_pb(action=9)}}, now=1.0
    ) is None
    assert bd.decode_bilibili_cmd({"cmd": "INTERACT_WORD_V2", "data": {"pb": "!!!"}}, now=1.0) is None
    assert bd.decode_bilibili_cmd({"cmd": "INTERACT_WORD_V2", "data": {}}, now=1.0) is None


@pytest.mark.parametrize("cmd", ["ONLINE_RANK_COUNT", "WATCHED_CHANGE", "SEND_GIFT", ""])
def test_decode_ignores_unverified_commands(cmd):
    assert bd.decode_bilibili_cmd({"cmd": cmd, "data": {}}, now=1.0) is None


def _interact_pb(uid=1, nick="n", action=1, seconds=1):
    """按字段号手工拼一个 INTERACT_WORD_V2 的 pb（1 uid、2 昵称、5 动作、7 时间）。"""
    def varint(value):
        out = bytearray()
        while True:
            byte = value & 0x7F
            value >>= 7
            out.append(byte | (0x80 if value else 0))
            if not value:
                return bytes(out)

    raw = b"\x08" + varint(uid)
    encoded = nick.encode("utf-8")
    raw += b"\x12" + varint(len(encoded)) + encoded
    raw += b"\x28" + varint(action)
    raw += b"\x38" + varint(seconds)
    import base64

    return base64.b64encode(raw).decode("ascii")


# --------------------------------------------------------------- 端点协商


class _Response:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self.text = json.dumps(payload)
        self.content = self.text.encode("utf-8")
        self.headers = {}


class _Transport:
    """按 URL 前缀回不同响应，同时记录每次请求的头。"""

    def __init__(self, routes):
        self.routes = routes
        self.calls: list[tuple[str, dict]] = []

    async def get(self, url, headers=None, timeout=10.0):
        self.calls.append((url, headers or {}))
        for prefix, response in self.routes:
            if url.startswith(prefix):
                return response
        raise AssertionError(f"没预料到的请求: {url}")


def _routes(danmu=None, *, nav_code=0, buvid="B3-XXX"):
    nav = {
        "code": nav_code,
        "data": {
            "wbi_img": {
                "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
                "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
            }
        },
    }
    info = danmu if danmu is not None else {
        "code": 0,
        "data": {
            "token": "T" * 32,
            "host_list": [{"host": "zj-cn-live-comet.chat.bilibili.com", "wss_port": 2245}],
        },
    }
    return [
        (bd.API_FINGER_SPI, _Response({"code": 0, "data": {"b_3": buvid}})),
        (bd.API_NAV, _Response(nav)),
        (bd.API_DANMU_INFO, _Response(info)),
    ]


def test_fetch_endpoint_walks_the_three_steps():
    transport = _Transport(_routes())
    endpoint = asyncio.run(bd.fetch_danmu_endpoint("24158116", transport))

    assert endpoint["url"] == "wss://zj-cn-live-comet.chat.bilibili.com:2245/sub"
    assert endpoint["token"] == "T" * 32
    assert endpoint["buvid"] == "B3-XXX"
    # getDanmuInfo 必须带 buvid3 Cookie，否则服务端直接 -352
    info_url, info_headers = transport.calls[-1]
    assert "w_rid=" in info_url and "wts=" in info_url
    assert "buvid3=B3-XXX" in {k.lower(): v for k, v in info_headers.items()}["cookie"]


def test_fetch_endpoint_requires_buvid():
    routes = _routes()
    routes[0] = (bd.API_FINGER_SPI, _Response({"code": 0, "data": {}}))
    with pytest.raises(ApiChanged):
        asyncio.run(bd.fetch_danmu_endpoint("1", _Transport(routes)))


def test_fetch_endpoint_requires_wbi_keys():
    routes = _routes()
    routes[1] = (bd.API_NAV, _Response({"code": 0, "data": {"wbi_img": {}}}))
    with pytest.raises(ApiChanged):
        asyncio.run(bd.fetch_danmu_endpoint("1", _Transport(routes)))


def test_fetch_endpoint_surfaces_danmu_info_code():
    with pytest.raises(ApiChanged):
        asyncio.run(bd.fetch_danmu_endpoint("1", _Transport(_routes({"code": -352}))))


def test_fetch_endpoint_requires_host_list():
    with pytest.raises(ApiChanged):
        asyncio.run(
            bd.fetch_danmu_endpoint("1", _Transport(_routes({"code": 0, "data": {"token": "t"}})))
        )


def test_fetch_endpoint_rejects_blank_room():
    with pytest.raises(ApiChanged):
        asyncio.run(bd.fetch_danmu_endpoint("  ", _Transport(_routes())))


def test_fetch_endpoint_maps_http_failures():
    routes = _routes()
    routes[2] = (bd.API_DANMU_INFO, _Response({"code": 0}, status_code=502))
    with pytest.raises(NetworkFailure):
        asyncio.run(bd.fetch_danmu_endpoint("1", _Transport(routes)))
    routes[2] = (bd.API_DANMU_INFO, _Response({"code": 0}, status_code=418))
    with pytest.raises(ApiChanged):
        asyncio.run(bd.fetch_danmu_endpoint("1", _Transport(routes)))
