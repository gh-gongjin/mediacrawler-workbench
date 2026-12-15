# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""斗鱼实时弹幕（STT 协议）的解码断言（docs/10 §39）。

基准值都是 2026-12-06 真机抓到的原始载荷：

- 帧头 **12 字节**、长度字段 = 载荷长 + 8、整帧 = 长度 + 4、类型占 **4 字节**；
  按 2 字节类型组包服务端会一句不回（这个坑最贵，专门写断言钉死）；
- 载荷 ``key@=value/`` 串联，``@A``=``@``、``@S``=``/``、``@=``=``=``；
- ``chatmsg``/``dgb``/``uenter`` 三种各有真实样本。
"""
from __future__ import annotations

import pytest

from api.services.live_sites import douyu_danmaku as dd

# 真机载荷（房间 9999）
CHAT = (
    "type@=chatmsg/rid@=9999/uid@=161744/nn@=名字好难想就这样吧/txt@=他肥了会送/"
    "cid@=e745d5344b8e4ef445ad260000000000/ic@=avatar@S000@S16@S17@S44_avatar/"
    "level@=38/sahf@=0/cst@=1796559159501/bnn@=小僵尸/bl@=25/brid@=9999/"
    "hc@=8ccfd113d28375263b0964c7221773bf/lk@=/fl@=25/dms@=4/pdg@=60/pdk@=19/ext@=/if@=1/"
)
GIFT = (
    "type@=dgb/rid@=9999/gfid@=824/gs@=0/uid@=20155230/nn@=自己的鹏鹏哥/"
    "ic@=avanew@Sface@S201712@S23@S21@See3ebb53d22b1e9e3fbc0e68bace94a4/eid@=0/eic@=0/"
    "level@=32/gfcnt@=90/hits@=90/bcnt@=1/bst@=19/ct@=1/bnn@=小僵尸/bl@=18/brid@=9999/"
    "sahf@=0/fc@=0/gpf@=1/pid@=268/receive_uid@=204389/receive_nn@=yyfyyf/from@=2/"
    "gfn@=粉丝荧光棒/fl@=18/"
)
ENTER = (
    "type@=uenter/rid@=9999/uid@=4657951/nn@=fdgfdgdr/level@=32/ic@=avatar@Sdefault@S13/"
    "sahf@=0/fl@=19/bnn@=小僵尸/bl@=19/brid@=9999/if@=1/"
)


# --------------------------------------------------------------- 帧头


def test_pack_frame_uses_twelve_byte_header_and_four_byte_type():
    raw = dd.pack_frame("type@=mrkl/")
    payload = b"type@=mrkl/\x00"
    assert len(raw) == 12 + len(payload)
    # 长度字段 = 载荷长 + 8，前 8 字节是同一个值
    assert raw[0:4] == (len(payload) + 8).to_bytes(4, "little")
    assert raw[4:8] == raw[0:4]
    # 类型占 4 字节，不是老教程里的 2 字节
    assert raw[8:12] == (689).to_bytes(4, "little")
    assert raw[12:] == payload


def test_iter_payloads_splits_two_frames():
    buffer = dd.pack_frame("type@=loginres/") + dd.pack_frame("type@=mrkl/")
    payloads, rest = dd.iter_payloads(buffer)
    assert payloads == [b"type@=loginres/", b"type@=mrkl/"]
    assert rest == b""


def test_iter_payloads_keeps_partial_frame():
    buffer = dd.pack_frame("type@=chatmsg/x@=1/")
    whole = buffer
    payloads, rest = dd.iter_payloads(whole[:-3])
    assert payloads == []
    assert rest == whole[:-3]
    # 补齐后能切出来
    payloads, rest = dd.iter_payloads(whole)
    assert payloads == [b"type@=chatmsg/x@=1/"]
    assert rest == b""


def test_iter_payloads_ignores_short_buffer():
    assert dd.iter_payloads(b"\x01\x02\x03") == ([], b"\x01\x02\x03")


# --------------------------------------------------------------- 转义


@pytest.mark.parametrize(
    "raw,expect",
    [
        ("avatar@S000@S16_avatar", "avatar/000/16_avatar"),
        ("a@Ab", "a@b"),
        ("a@=b", "a=b"),
        # '@' 被转义后再接 S：@AS 应该是「字面 @ + S」，不能变成 "@/"
        ("x@ASy", "x@Sy"),
        ("no-escape", "no-escape"),
        ("trailing@", "trailing@"),
        # 不认识的 @x 原样保留
        ("a@Zb", "a@Zb"),
    ],
)
def test_stt_unescape(raw, expect):
    assert dd.stt_unescape(raw) == expect


def test_parse_stt_splits_keys_and_unescapes_values():
    fields = dd.parse_stt(CHAT.encode("utf-8"))
    assert fields["type"] == "chatmsg"
    assert fields["nn"] == "名字好难想就这样吧"
    assert fields["txt"] == "他肥了会送"
    assert fields["ic"] == "avatar/000/16/17/44_avatar"
    # 空值字段保留成空串，不要丢键
    assert fields["lk"] == ""


# --------------------------------------------------------------- 消息解码


def test_decode_chat_uses_cid_as_id():
    event = dd.decode_douyu_message(CHAT, now=1796560000.0)
    assert event == {
        "id": "e745d5344b8e4ef445ad260000000000",
        "type": "chat",
        "user_id": "161744",
        "user": "名字好难想就这样吧",
        "content": "他肥了会送",
        "ts": 1796560000.0,
    }


def test_decode_gift_counts_at_least_one():
    event = dd.decode_douyu_message(GIFT, now=1.0)
    assert event["type"] == "gift"
    assert event["user"] == "自己的鹏鹏哥"
    assert event["content"] == "送出 粉丝荧光棒 × 1"


def test_decode_gift_floors_zero_count():
    """``bcnt`` 缺失或 0 时不能印出「× 0」。"""
    zero = GIFT.replace("bcnt@=1/", "bcnt@=0/")
    assert dd.decode_douyu_message(zero, now=1.0)["content"].endswith("× 1")
    missing = GIFT.replace("bcnt@=1/", "")
    assert dd.decode_douyu_message(missing, now=1.0)["content"].endswith("× 1")


def test_decode_enter_is_member():
    event = dd.decode_douyu_message(ENTER, now=1.0)
    assert event["type"] == "member"
    assert event["user"] == "fdgfdgdr"
    assert event["content"] == "进入直播间"
    assert event["user_id"] == "4657951"


def test_decode_chat_without_text_is_dropped():
    assert dd.decode_douyu_message("type@=chatmsg/uid@=1/nn@=x/txt@=/", now=1.0) is None


def test_decode_enter_without_identity_is_dropped():
    assert dd.decode_douyu_message("type@=uenter/rid@=9999/", now=1.0) is None


@pytest.mark.parametrize(
    "payload",
    [
        "type@=loginres/userid@=1/",
        "type@=mrkl/",
        "type@=pingreq/",
        "type@=uenter/stt@=1/",
        "",
        b"\x00\x01\x02",
    ],
)
def test_decode_ignores_non_danmaku(payload):
    assert dd.decode_douyu_message(payload, now=1.0) is None


def test_decode_falls_back_to_anonymous_nickname():
    event = dd.decode_douyu_message("type@=chatmsg/uid@=9/txt@=hi/cid@=c1/", now=1.0)
    assert event["user"] == "匿名观众"


# --------------------------------------------------------------- TLS


def test_tls_context_keeps_verification_and_adds_rsa_suites():
    """斗鱼边缘只给非前向保密套件；补套件不能顺手把证书校验关掉。"""
    import ssl

    context = dd.tls_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    names = {item["name"] for item in context.get_ciphers()}
    assert "AES256-GCM-SHA384" in names
    assert "ECDHE-RSA-AES128-GCM-SHA256" in names  # 默认套件表还在
