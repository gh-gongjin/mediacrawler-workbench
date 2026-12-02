# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI 校对：逐处差异清单、歌词风险判定与接口契约的离线断言。"""

from __future__ import annotations

from api.schemas.text_extract import TextPolishResponse
from api.services import text_polish


def test_build_diffs_keeps_changed_words_and_context():
    original = "且把那半壶酒，举手紧古灯。"
    polished = "且把那半壶酒，举杯敬孤灯。"

    diffs = text_polish.build_diffs(original, polished)

    assert diffs
    item = diffs[0]
    assert item["before"] and item["after"]
    assert item["before"] != item["after"]
    # 上下文取自原文，改动片段仍在原句里
    assert "且把那半壶酒" in item["prefix"]
    assert item["before"] in original
    assert item["after"] in polished
    assert "灯。" in item["suffix"]
    assert len(diffs) == text_polish.count_changes(original, polished)


def test_build_diffs_is_empty_for_identical_text():
    assert text_polish.build_diffs("同一句话。", "同一句话。") == []


def test_build_diffs_caps_count_and_piece_length():
    original = "".join(f"第{i}句原文甲" for i in range(120))
    polished = "".join(f"第{i}句原文乙" for i in range(120))

    diffs = text_polish.build_diffs(original, polished)

    assert 0 < len(diffs) <= text_polish.MAX_DIFFS
    for item in diffs:
        assert len(item["before"]) <= text_polish.MAX_DIFF_TEXT
        assert len(item["after"]) <= text_polish.MAX_DIFF_TEXT
        assert len(item["prefix"]) <= text_polish.DIFF_CONTEXT
        assert len(item["suffix"]) <= text_polish.DIFF_CONTEXT


def test_looks_like_lyrics_true_for_repeated_unpunctuated_lines():
    text = "\n".join(
        [
            "月亮代表我的心",
            "你问我爱你有多深",
            "月亮代表我的心",
            "你问我爱你有多深",
            "轻轻的一个吻",
            "叫我思念到如今",
        ]
    )
    assert text_polish.looks_like_lyrics(text) is True


def test_looks_like_lyrics_false_for_punctuated_prose():
    text = "\n".join(
        [
            "今天我们讨论一下语音识别的准确率问题，先看一组实测数据。",
            "同一段音频用两套引擎分别解码，标点与简繁差异非常明显。",
            "因此校对环节只处理同音字，不应该改写原来的措辞和结构。",
            "最后把差异逐条列出来，由使用者自己决定要不要应用。",
        ]
    )
    assert text_polish.looks_like_lyrics(text) is False


def test_looks_like_lyrics_false_for_short_or_empty_text():
    assert text_polish.looks_like_lyrics("第一行\n第二行") is False
    assert text_polish.looks_like_lyrics("") is False


def test_polish_response_schema_exposes_diffs_and_lyrics():
    response = TextPolishResponse(
        original="甲",
        content="乙",
        changed=1,
        diffs=[{"before": "甲", "after": "乙", "prefix": "", "suffix": ""}],
        lyrics=True,
    )

    assert response.diffs[0].before == "甲"
    assert response.diffs[0].after == "乙"
    assert response.lyrics is True
