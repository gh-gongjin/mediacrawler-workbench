# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""虎牙弹幕行解析离线断言（docs/10 §38）。

行字典的形状由 ``huya_danmaku._DRAIN_JS`` 产出，这里钉的是**语义**：

- ``data-cmid`` 是去重键与事件 id（同一行被隐藏重排两次只能算一条）；
- ``驾临直播间`` 这类进房文案归 ``member``，不混进 ``chat``；
- 认不出的行返回 ``None``，不许产出空壳事件把弹幕区刷成一片空白。
"""
from __future__ import annotations

from api.services.live_sites.huya_danmaku import _Seen, decode_huya_row


def test_chat_row_maps_to_chat_event():
    item = decode_huya_row(
        {"cmid": "128", "nick": "阿阿阿廖廖", "kind": "chat", "text": "漂漂漂", "count": 1},
        now=1700000000.0,
    )
    assert item == {
        "id": "128",
        "type": "chat",
        "user_id": "",
        "user": "阿阿阿廖廖",
        "content": "漂漂漂",
        "ts": 1700000000.0,
    }


def test_member_text_is_retyped_not_leaked_as_chat():
    item = decode_huya_row({"cmid": "88", "nick": "组织、回忆", "kind": "chat", "text": "驾临直播间"})
    assert item is not None
    assert item["type"] == "member"
    assert item["content"] == "驾临直播间"


def test_gift_row_composes_name_and_count():
    item = decode_huya_row(
        {"cmid": "40", "nick": "4uoik", "kind": "gift", "text": "虎粮", "count": 3, "combo": 0}
    )
    assert item is not None
    assert item["type"] == "gift"
    assert item["content"] == "送出 虎粮 × 3"


def test_gift_combo_is_kept_as_extra_context():
    item = decode_huya_row(
        {"cmid": "41", "nick": "土豪", "kind": "gift", "text": "荧光棒", "count": 1, "combo": 19}
    )
    assert item is not None
    assert item["content"] == "送出 荧光棒 × 1 · 19连击"


def test_gift_without_name_falls_back_and_count_never_zero():
    item = decode_huya_row({"cmid": "42", "nick": "x", "kind": "gift", "text": "", "count": 0})
    assert item is not None
    assert item["content"] == "送出 礼物 × 1"
    # 页面偶尔给出负数（连击被折叠时的占位），同样不许印出「× -2」
    negative = decode_huya_row(
        {"cmid": "43", "nick": "x", "kind": "gift", "text": "虎粮", "count": -2}
    )
    assert negative is not None
    assert negative["content"] == "送出 虎粮 × 1"


def test_unknown_rows_are_dropped():
    assert decode_huya_row({"cmid": "1", "nick": "", "kind": "other", "text": ""}) is None
    assert decode_huya_row({"cmid": "1", "nick": "有人", "kind": "other", "text": "x"}) is None
    assert decode_huya_row(None) is None
    assert decode_huya_row("not a dict") is None


def test_chat_row_without_text_is_dropped():
    # 只有昵称没有正文（页面里的骨架行）不该产出空弹幕
    assert decode_huya_row({"cmid": "7", "nick": "有人", "kind": "chat", "text": ""}) is None


def test_missing_cmid_falls_back_to_stable_composite_id():
    item = decode_huya_row({"cmid": "", "nick": "甲", "kind": "chat", "text": "你好"})
    assert item is not None
    assert item["id"] == "甲:你好"
    # 同样的内容再来一次 id 相同 → 上层去重能挡住
    again = decode_huya_row({"cmid": "", "nick": "甲", "kind": "chat", "text": "你好"})
    assert again is not None and again["id"] == item["id"]


def test_seen_is_bounded_and_reports_first_sighting():
    seen = _Seen(limit=3)
    assert seen.add("a") is True
    assert seen.add("a") is False
    assert seen.add("b") is True
    assert seen.add("c") is True
    # 挤掉最早的 a，它可以被再次当作新消息
    assert seen.add("d") is True
    assert seen.add("a") is True
    assert seen.add("d") is False
