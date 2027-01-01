# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""VideoLingo 级字幕术语表、词级语义重切分与一键译制任务单元测试。"""

from __future__ import annotations

from api.services import subtitle_refine, tts_video_dub


def test_parse_and_extract_glossary():
    raw = '```json\n{"Playwright": "Playwright", "Whisper": "Whisper 语音识别", "RAG": "检索增强生成"}\n```'
    parsed = subtitle_refine.parse_glossary_json(raw)
    assert parsed == {"Whisper": "Whisper 语音识别", "RAG": "检索增强生成"}

    extracted = subtitle_refine.extract_glossary(
        lambda cfg, sys_p, text: '{"Agent": "智能体"}',
        {},
        "This video explains how an Agent works.",
        source_lang="English",
        target_lang="中文",
    )
    assert extracted == {"Agent": "智能体"}

    # 异常时安全返回空字典
    assert (
        subtitle_refine.extract_glossary(
            lambda cfg, sys_p, text: (_ for _ in ()).throw(RuntimeError("boom")),
            {},
            "hello",
        )
        == {}
    )


def test_resegment_words_and_cues_semantic():
    words = [
        (0.0, 0.3, "Hello"),
        (0.3, 0.6, "everyone."),
        (0.7, 1.0, "Today"),
        (1.0, 1.3, "we"),
        (1.3, 1.6, "test"),
        (1.6, 2.0, "subtitles."),
    ]
    segs = subtitle_refine.resegment_words_semantic(words, lang="en")
    assert len(segs) == 2
    assert segs[0] == (0.0, 0.6, "Hello everyone.")
    assert segs[1] == (0.7, 2.0, "Today we test subtitles.")

    # cue 级跨条合并与重切
    cues = [
        (0.0, 1.0, "你好，这是"),
        (1.0, 2.0, "一句话！"),
        (3.5, 4.5, "这是停顿后的第二句。"),
    ]
    merged = subtitle_refine.resegment_cues_semantic(cues, lang="zh", pause_gap=0.8)
    assert len(merged) == 2
    assert merged[0][2] == "你好，这是一句话！"
    assert merged[1][2] == "这是停顿后的第二句。"


def test_refine_batch_injects_glossary():
    captured_prompts = []

    def fake_ask(cfg, sys_prompt, lines):
        captured_prompts.append(sys_prompt)
        return ["使用智能体提升效率"]

    out = subtitle_refine.refine_batch_three_step(
        fake_ask,
        {},
        ["Use Agent to boost efficiency"],
        ["使用代理提高效率"],
        source_lang="en",
        target_lang="zh",
        glossary={"Agent": "智能体"},
    )
    assert out == ["使用智能体提升效率"]
    assert captured_prompts
    assert "Agent → 智能体" in captured_prompts[0]


def test_video_dub_create_task_persists_videolingo_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(tts_video_dub.paths, "RUNTIME_DIR", tmp_path)
    video_file = tmp_path / "demo.mp4"
    video_file.write_bytes(b"fake_mp4")

    mgr = tts_video_dub.VideoDubManager()
    task = mgr.create_task(
        media_path=str(video_file),
        voice_id="v1",
        target_lang="zh",
        use_llm_refine=True,
        separate_bgm=True,
        burn_subtitles=True,
        bilingual_subtitles=True,
        custom_glossary={"OpenClaw": "OpenClaw"},
    )
    assert task["use_llm_refine"] is True
    assert task["separate_bgm"] is True
    assert task["burn_subtitles"] is True
    assert task["bilingual_subtitles"] is True
    assert task["custom_glossary"] == {"OpenClaw": "OpenClaw"}
