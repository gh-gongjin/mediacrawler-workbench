# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""机械守卫：AI 校对的差异/歌词提示必须落在页面内，且不许用 toast 反馈。

这些断言读源码而不跑界面，防止后续改动又把「只弹提示没有页面落点」带回来。
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "webui/src/components/library/mediaOutputs/useTextOutputs.tsx"
TYPES = ROOT / "webui/src/types/textExtract.ts"
SCHEMA = ROOT / "server/api/schemas/text_extract.py"
LOCALES = ROOT / "webui/src/i18n/locales"


def _panel_source() -> str:
    return PANEL.read_text(encoding="utf-8")


def test_text_panel_never_uses_toast():
    source = _panel_source()

    assert "from 'sonner'" not in source
    assert "toast." not in source
    assert "SuccessNote" in source


def test_diff_and_lyrics_have_in_panel_landing():
    source = _panel_source()

    assert "polishReview.diffs" in source
    assert "polishDiffTitle" in source
    assert "polishDiffMore" in source
    assert "polishLyricsHint" in source
    assert "polishShowOriginal" in source
    assert "polishShowPolished" in source
    assert "polishReview.original" in source


def test_three_locales_warn_about_lyrics():
    needles = {"zh-CN": "歌词", "en-US": "lyrics", "ko-KR": "가사"}
    for locale, needle in needles.items():
        payload = json.loads(
            (LOCALES / locale / "library.json").read_text(encoding="utf-8")
        )
        section = payload["textExtract"]
        assert "polishLyricsHint" in section, locale
        assert "polishDiffTitle" in section, locale
        assert needle in section["polishHint"].lower(), locale


def test_types_and_schema_expose_diffs_and_lyrics():
    types_source = TYPES.read_text(encoding="utf-8")
    schema_source = SCHEMA.read_text(encoding="utf-8")

    assert "diffs: TextPolishDiff[]" in types_source
    assert "lyrics: boolean" in types_source
    assert "class TextPolishDiff" in schema_source
    assert "diffs:" in schema_source
    assert "lyrics:" in schema_source
