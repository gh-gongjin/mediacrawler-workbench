# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""一键出片的离线断言：平台表、选段规则、物料规则与任务落盘。

只测纯函数与文件读写，不启动 ffmpeg、不跑转写、不碰真机。
"""

from __future__ import annotations

import json

import pytest

from api.services import highlights_auto as auto
from api.services import highlights_bundle as bundle
from api.services import highlights_platforms as platforms


# ---------------------------------------------------------------- 平台表


def test_normalize_keeps_table_order_and_dedupes():
    assert platforms.normalize(["bili", "douyin", "bili"]) == ["douyin", "bili"]
    assert platforms.normalize(["", None]) == []


def test_normalize_rejects_unknown_platform():
    with pytest.raises(platforms.PlatformError):
        platforms.normalize(["douyin", "kuaishou"])


def test_get_platform_returns_copy():
    spec = platforms.get_platform("douyin")
    spec["max_duration"] = 1
    # 调用方改字段不该污染全局表，否则后续出片全被截成 1 秒
    assert platforms.get_platform("douyin")["max_duration"] == 180


def test_title_limit_takes_strictest_platform():
    # 同一条物料要同时发抖音与小红书时，标题按小红书 20 字截
    assert platforms.title_limit(["douyin", "xhs"]) == 20
    assert platforms.title_limit(["bili"]) == 80
    assert platforms.title_limit([]) is None


def test_every_platform_ratio_matches_resolution():
    for spec in platforms.list_platforms():
        width, height = (int(part) for part in spec["resolution"].split("x"))
        if spec["ratio"] == "v":
            assert height > width, spec["code"]
        else:
            assert width > height, spec["code"]


# ---------------------------------------------------------------- 阶段与估时


def test_stage_table_skips_analysis_when_cached():
    full = auto._stage_table(analyzed=False, with_bundle=True)
    assert full[: len(auto.ANALYSIS_STAGES)] == auto.ANALYSIS_STAGES
    assert full[-3:] == ["picking", "render", "bundle"]
    cached = auto._stage_table(analyzed=True, with_bundle=False)
    assert cached == ["picking", "render"]


def test_analysis_seconds_grows_with_duration():
    short = auto._analysis_seconds(60)
    long = auto._analysis_seconds(1800)
    assert 0 < short < long
    # 半小时素材要跑完转写+打分，不可能和 1 分钟素材同一量级
    assert long > short * 3


def test_pick_payload_crops_to_full_segment_at_most():
    record = {"material_id": "m1"}
    segment = {"i": 3, "start": 10.0, "end": 40.0, "dur": 30.0, "kind": "claim",
               "shorts": 8.0, "comp": 6.5, "first": "开头", "text": "正文"}
    assert auto._pick_payload(record, segment)["end"] == 40.0
    cropped = auto._pick_payload(record, segment, 12)
    assert cropped["end"] == 22.0
    assert cropped["dur"] == 12
    # 请求的裁剪比原段还长时按原段，不允许越过素材尾
    assert auto._pick_payload(record, segment, 999)["dur"] == 30


# ---------------------------------------------------------------- 自动选段


def _record() -> dict:
    rows = [
        # i, kind, start, dur, shorts, comp
        (1, "claim", 0, 30, 9.0, 8.0),
        (2, "transition", 30, 10, 9.5, 9.5),
        (3, "method", 40, 200, 8.5, 7.0),
        (4, "story", 260, 25, 7.0, 9.2),
        (5, "conclusion", 285, 50, 6.0, 6.0),
    ]
    segments = [
        {
            "i": i, "kind": kind, "start": start, "end": start + dur, "dur": dur,
            "shorts": shorts, "comp": comp, "first": f"第{i}段", "text": f"第{i}段正文。",
            "hook": 6.0, "standalone": 6.0,
            "thumb": "",
        }
        for i, kind, start, dur, shorts, comp in rows
    ]
    return {"material_id": "m1", "duration": 335, "material": {"title": "测试片"}, "segments": segments}


def test_auto_pick_skips_transition_and_over_limit():
    picks, platform_picks, note, warnings = auto.auto_pick(_record(), ["douyin"], per=3, limit=60)
    ids = [item["i"] for item in picks]
    # 过渡句永不入选；200s 的方法段超过 60s 上限
    assert 2 not in ids and 3 not in ids
    # 按 max(shorts, comp) 从高到低：4(9.2) > 1(9.0) > 5(6.0)
    assert ids == [4, 1, 5]
    assert platform_picks["douyin"] == ids
    assert "自动跳过过渡句" in note
    assert warnings == []


def test_auto_pick_respects_per_platform_cap():
    # 抖音单条 180s 上限装不下 200s 的方法段，B站 600s 装得下
    picks, platform_picks, _note, warnings = auto.auto_pick(
        _record(), ["douyin", "bili"], per=4, limit=0
    )
    assert [item["i"] for item in picks] == [4, 1, 3, 5]
    assert platform_picks["douyin"] == [4, 1, 5]
    assert platform_picks["bili"] == [4, 1, 3, 5]
    assert any("抖音" in line and "少出" in line for line in warnings)


def test_auto_pick_falls_back_when_nothing_fits():
    picks, _platform_picks, _note, warnings = auto.auto_pick(
        _record(), ["douyin"], per=2, limit=5
    )
    # 没有段落在 5s 内：退回不按时长筛（仍跳过过渡句），并明确告警
    assert [item["i"] for item in picks] == [4, 1]
    assert any("没有片段落在 5s 内" in line for line in warnings)


def test_auto_pick_returns_empty_when_only_transition():
    record = _record()
    record["segments"] = [item for item in record["segments"] if item["kind"] == "transition"]
    picks, _platform_picks, _note, warnings = auto.auto_pick(record, ["douyin"], per=3, limit=60)
    assert picks == []
    assert any("硬门槛" in line for line in warnings)


def test_auto_pick_keeps_comp_only_segment_for_horizontal():
    """横屏合集仍可用“钩子弱但信息量高”的段，不能被 Shorts 门槛误伤。"""
    record = _record()
    record["segments"] = [
        {
            "i": 1, "kind": "story", "start": 0, "end": 40, "dur": 40,
            "shorts": 3.0, "comp": 8.5, "hook": 3.0, "standalone": 6.0,
            "first": "信息段", "text": "信息段。", "thumb": "",
        }
    ]
    picks, platform_picks, _note, _warnings = auto.auto_pick(
        record, ["shorts", "bili"], per=1, limit=0
    )
    assert platform_picks["shorts"] == []
    assert platform_picks["bili"] == [1]
    assert [item["i"] for item in picks] == [1]


def test_auto_pick_skips_low_standalone_for_shorts():
    """竖屏硬门槛：开头承接上文、脱离上下文听不懂的段不能自动发。"""
    record = _record()
    record["segments"] = [
        {
            "i": 1, "kind": "story", "start": 0, "end": 30, "dur": 30,
            "shorts": 6.5, "comp": 6.0, "hook": 7.0, "standalone": 2.0,
            "first": "了，还好他……", "text": "了，还好他……", "thumb": "",
        },
        {
            "i": 2, "kind": "story", "start": 30, "end": 60, "dur": 30,
            "shorts": 6.5, "comp": 6.0, "hook": 7.0, "standalone": 6.0,
            "first": "主动招惹他就没事", "text": "主动招惹他就没事。", "thumb": "",
        },
    ]
    picks, platform_picks, _note, warnings = auto.auto_pick(
        record, ["douyin"], per=3, limit=0
    )
    assert [item["i"] for item in picks] == [2]
    assert platform_picks["douyin"] == [2]
    assert any("硬门槛" in line for line in warnings)


# ---------------------------------------------------------------- 物料


def test_clean_title_strips_wrapping_punctuation_and_truncates():
    assert bundle._clean_title("，今天聊聊咖啡。", 20) == "今天聊聊咖啡"
    assert len(bundle._clean_title("长" * 40, 20)) == 20


def test_keywords_skip_stopwords_and_nested_terms():
    words = bundle.keywords_of(["我们聊聊咖啡烘焙，咖啡豆很重要，咖啡豆的烘焙温度"], limit=3)
    assert "咖啡" in words or "咖啡豆" in words
    assert "我们" not in words
    # 已选长词后不再保留被它包含的短词
    assert not any(a != b and a in b for a in words for b in words)


def test_build_meta_uses_pick_first_lines_and_source_title():
    picks = [
        {"first": "为什么你总是存不下钱", "text": "为什么你总是存不下钱。第一件事是记账。"},
        {"first": "记账的关键是分类", "text": "记账的关键是分类。分类要固定。"},
    ]
    meta = bundle.build_meta(picks, "理财入门", ["douyin", "xhs"])
    assert meta["titles"][0] == "为什么你总是存不下钱"
    assert "理财入门" in meta["titles"]
    # 小红书 20 字上限对每条标题都生效
    assert all(len(item) <= 20 for item in meta["titles"])
    assert "来自《理财入门》" in meta["desc"]
    assert len(meta["desc"]) <= 300
    assert len(meta["tags"]) <= 5


def test_build_meta_shortens_messy_source_title():
    # 抖音标题常是「一句话\n\n正文…… #话题 #话题」，不能整段塞进标题与简介
    raw = "普通人就做三件事\n第一，做自媒体。第二，会用AI。\n#普通人自救指南 #AI生产力"
    meta = bundle.build_meta([{"first": "先做自媒体", "text": "先做自媒体。触达面越大越好。"}], raw, ["bili"])
    assert meta["titles"] == ["先做自媒体", "普通人就做三件事"]
    assert "来自《普通人就做三件事》" in meta["desc"]
    assert "#" not in meta["desc"]


def test_build_meta_survives_empty_picks():
    meta = bundle.build_meta([], "", ["douyin"])
    assert meta["titles"] == ["高光片段"]
    assert meta["desc"]
    assert meta["tags"] == []


def test_build_meta_titles_action_pick_with_source_title():
    """动作段没有台词：标题用素材名兜底，成品与物料都不能是空标题。"""
    meta = bundle.build_meta([{"i": 3, "kind": "action", "first": "", "text": ""}], "困兽之战-第2集", ["douyin"])
    assert meta["titles"][0] == "困兽之战-第2集 动作高光"
    assert meta["items"][0]["title"] == "困兽之战-第2集 动作高光"
    assert "来自《困兽之战-第2集》" in meta["items"][0]["desc"]


def test_build_meta_gives_each_clip_its_own_copy():
    # 一条任务出多条成品，发布物料每段各一套：标题与简介只讲自己那一段
    picks = [
        {"i": 1, "first": "为什么你总是存不下钱", "text": "为什么你总是存不下钱。第一件事是记账。"},
        {"i": 5, "first": "记账的关键是分类", "text": "记账的关键是分类。分类要固定。"},
    ]
    meta = bundle.build_meta(picks, "理财入门", ["douyin"])
    items = {item["i"]: item for item in meta["items"]}
    assert set(items) == {1, 5}
    assert items[1]["title"] == "为什么你总是存不下钱"
    assert items[5]["title"] == "记账的关键是分类"
    assert items[1]["desc"] != items[5]["desc"]
    assert "第一件事是记账" in items[1]["desc"]
    assert "分类要固定" in items[5]["desc"]
    assert "来自《理财入门》" in items[5]["desc"]


def test_manager_public_backfills_per_clip_meta_for_old_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "_jobs_path", lambda: tmp_path / "auto_jobs.json")
    manager = auto.HighlightsAutoManager()
    manager._jobs["hj_old"] = {
        "id": "hj_old",
        "status": "completed",
        "title": "困兽之战-第1集",
        "platforms": ["douyin"],
        "picks": [
            {"i": 1, "first": "那一天，地球沦为万物厮杀的斗兽场", "text": "那一天，地球沦为万物厮杀的斗兽场。"},
            {"i": 5, "first": "凌渊淋渊，你没事吧", "text": "凌渊淋渊，你没事吧。"},
        ],
        # 老记录只有整批一份，没有每段 items
        "bundle_meta": {"titles": ["那一天，地球沦为万物厮杀的斗兽场"], "desc": "整批简介", "tags": []},
        "files": [],
    }
    row = manager.public("hj_old")
    items = {item["i"]: item for item in row["bundle_meta"]["items"]}
    assert items[1]["title"] == "那一天，地球沦为万物厮杀的斗兽场"
    assert items[5]["title"] == "凌渊淋渊，你没事吧"
    assert row["bundle_meta"]["desc"] == "整批简介"


# ---------------------------------------------------------------- 任务落盘


def test_manager_marks_interrupted_jobs_failed_on_load(tmp_path, monkeypatch):
    path = tmp_path / "auto_jobs.json"
    path.write_text(
        json.dumps(
            [
                {"id": "hj_a", "status": "processing", "created_at": "2026-11-21 10:00:00"},
                {"id": "hj_b", "status": "completed", "created_at": "2026-11-21 09:00:00"},
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(auto, "_jobs_path", lambda: path)
    manager = auto.HighlightsAutoManager()
    assert manager.job("hj_a")["status"] == "failed"
    assert manager.job("hj_a")["error"] == auto.RESTART_INTERRUPTED
    assert manager.job("hj_a")["dirty_platforms"] == []
    assert manager.job("hj_b")["status"] == "completed"


def test_manager_public_sums_file_sizes(tmp_path, monkeypatch):
    path = tmp_path / "auto_jobs.json"
    monkeypatch.setattr(auto, "_jobs_path", lambda: path)
    manager = auto.HighlightsAutoManager()
    job = {
        "id": "hj_c", "status": "completed", "created_at": "2026-11-21 10:00:00",
        "files": [{"size": 10}, {"size": 32}], "_cancel": False,
    }
    manager._jobs["hj_c"] = job
    row = manager.public("hj_c")
    assert row["size"] == 42
    assert "_cancel" not in row


def test_manager_trims_to_last_jobs_on_persist(tmp_path, monkeypatch):
    path = tmp_path / "auto_jobs.json"
    monkeypatch.setattr(auto, "_jobs_path", lambda: path)
    manager = auto.HighlightsAutoManager()
    for index in range(auto.MAX_JOBS + 5):
        manager._jobs[f"hj_{index}"] = {
            "id": f"hj_{index}",
            "status": "completed",
            "created_at": f"2026-11-21 10:{index:02d}:00",
        }
    manager._persist()
    rows = json.loads(path.read_text(encoding="utf-8"))
    assert len(rows) == auto.MAX_JOBS
    assert rows[-1]["id"] == f"hj_{auto.MAX_JOBS + 4}"


def test_manager_job_missing_raises_404(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "_jobs_path", lambda: tmp_path / "auto_jobs.json")
    manager = auto.HighlightsAutoManager()
    with pytest.raises(auto.HighlightsAutoError) as info:
        manager.job("hj_none")
    assert info.value.status_code == 404


def test_output_ids_collects_every_platform_record(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "_jobs_path", lambda: tmp_path / "auto_jobs.json")
    manager = auto.HighlightsAutoManager()
    manager._jobs["hj_d"] = {
        "id": "hj_d",
        "files": [
            {"platform": "douyin", "output_id": "ho_1"},
            {"platform": "douyin", "output_id": "ho_1"},
            {"platform": "bili", "output_id": "ho_2"},
        ],
    }
    assert manager.output_ids() == {"ho_1", "ho_2"}


def test_run_apply_replaces_files_and_refreshes_bundle(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setattr(auto, "_jobs_path", lambda: tmp_path / "auto_jobs.json")
    monkeypatch.setattr(auto.analysis, "_highlights_dir", lambda: tmp_path)
    monkeypatch.setattr(auto.bundle, "build_meta", lambda picks, title, codes: {"titles": ["新标题"], "desc": "", "tags": []})
    monkeypatch.setattr(auto.bundle, "write_cover", lambda job, picks: "")
    monkeypatch.setattr(auto.render.highlights_render_manager, "delete_output", lambda output_id: None)
    manager = auto.HighlightsAutoManager()
    job = {
        "id": "hj_apply",
        "material_id": "m1",
        "title": "片名",
        "status": "queued",
        "stage": "render",
        "stages": ["picking", "render", "bundle"],
        "platforms": ["douyin"],
        "picks": [{"i": 3, "dur": 28, "material_id": "m1"}],
        "files": [
            {"platform": "douyin", "name": "old.mp4", "output_id": "ho_old", "index": 0,
             "segment": 4, "material_id": "m1", "size": 1},
        ],
        "bundle": True,
        "bundle_meta": {"titles": ["旧标题"], "desc": "", "tags": []},
        "dirty_platforms": ["douyin"],
        "_cancel": False,
    }
    manager._jobs["hj_apply"] = job

    async def fake_render(_job, code, picks, base, span):
        assert code == "douyin"
        assert [item["i"] for item in picks] == [3]
        return {
            "output_id": "ho_new",
            "outputs": [{"name": "new.mp4", "segment": 3, "material_id": "m1", "size": 9}],
        }

    monkeypatch.setattr(manager, "_render_platform", fake_render)
    asyncio.run(manager._run_apply("hj_apply", ["douyin"]))

    assert job["status"] == "completed"
    assert [item["name"] for item in job["files"]] == ["new.mp4"]
    assert job["files"][0]["work_id"] == "ho_new-0"
    # 换段后物料必须跟着片单重算，不能再把旧标题发出去
    assert job["bundle_meta"]["titles"] == ["新标题"]
    assert job["dirty_platforms"] == []


def test_manager_file_resolves_and_404s(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "_jobs_path", lambda: tmp_path / "auto_jobs.json")
    monkeypatch.setattr(auto.render, "outputs_root", lambda: tmp_path)
    (tmp_path / "a.mp4").write_bytes(b"x")
    manager = auto.HighlightsAutoManager()
    manager._jobs["hj_e"] = {"id": "hj_e", "files": [{"name": "a.mp4"}, {"name": "gone.mp4"}]}
    assert manager.file("hj_e", 0).name == "a.mp4"
    with pytest.raises(auto.HighlightsAutoError) as moved:
        manager.file("hj_e", 1)
    assert moved.value.status_code == 404
    with pytest.raises(auto.HighlightsAutoError):
        manager.file("hj_e", 5)


def test_framing_for_pick_keeps_dialogue_and_crops_action():
    assert auto.framing_for_pick({"kind": ""}, "v", "skip", True) == "blur"
    assert auto.framing_for_pick({"kind": "action"}, "v", "skip", True) == "skip"
    assert auto.framing_for_pick({"kind": "action"}, "h", "black", True) == "black"


def test_framing_for_pick_honors_manual_mix():
    assert auto.framing_for_pick({"kind": ""}, "v", "skip", False) == "skip"
    assert auto.framing_for_pick({"kind": "action"}, "v", "black", False) == "black"


def test_pick_payload_supports_start_offset():
    record = {"material_id": "m1"}
    segment = {"i": 2, "start": 10.0, "end": 40.0, "shorts": 7.5, "comp": 6.0}
    pick = auto._pick_payload(record, segment, duration=15.0, start_offset=5.0)
    assert pick["start"] == 15.0
    assert pick["end"] == 30.0
    assert pick["dur"] == 15.0
    assert pick["start_offset"] == 5.0


def test_preview_comp_mode_counts_one_file_per_platform(tmp_path, monkeypatch):
    monkeypatch.setattr(auto.analysis, "material_index", lambda: {"m1": {"title": "t", "duration": 100}})
    monkeypatch.setattr(auto.analysis, "resolve_material", lambda mid, idx: (tmp_path / "a.mp4", idx[mid]))
    monkeypatch.setattr(
        auto,
        "_record_or_none",
        lambda mid: {
            "material_id": mid,
            "duration": 100,
            "material": {"title": "t"},
            "segments": [
                {"i": 1, "start": 0, "end": 20, "dur": 20, "shorts": 8.0, "comp": 7.0, "hook": 7.0, "standalone": 7.0},
                {"i": 2, "start": 25, "end": 50, "dur": 25, "shorts": 7.5, "comp": 8.0, "hook": 6.0, "standalone": 6.0},
            ],
        },
    )
    res = auto.preview({"material_id": "m1", "platforms": ["douyin", "bili"], "per": 2, "limit": 60, "kind": "comp", "hook_first": True})
    assert res["kind"] == "comp"
    assert res["hook_first"] is True
    assert res["files"] == 2
    assert res["output_seconds"] == 90.0


def test_start_batch_queues_multiple_materials(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "_jobs_path", lambda: tmp_path / "auto_jobs.json")
    monkeypatch.setattr(auto.analysis, "material_index", lambda: {
        "m1": {"title": "A", "duration": 60},
        "m2": {"title": "B", "duration": 60},
    })
    monkeypatch.setattr(auto.analysis, "resolve_material", lambda mid, idx: (tmp_path / f"{mid}.mp4", idx[mid]))
    monkeypatch.setattr(auto, "_record_or_none", lambda mid: None)
    monkeypatch.setattr(auto.render.highlights_render_manager, "tasks", lambda: [])
    manager = auto.HighlightsAutoManager()
    spawned = []
    monkeypatch.setattr(manager, "_spawn", lambda coro: (coro.close(), spawned.append(1))[1])
    jobs = manager.start_batch({"material_ids": ["m1", "m2", "m1"], "platforms": ["douyin"]})
    assert [j["material_id"] for j in jobs] == ["m1", "m2"]
    assert all(j["status"] == "queued" for j in jobs)
    assert len(spawned) == 2


def test_build_ass_supports_sub_style_presets():
    cues = [(0.0, 3.0, "第一句测试字幕")]
    yellow = auto.render.build_ass(cues, 0.0, 5.0, 1080, 1920, "v", sub_style="bold_yellow")
    assert "&H0000E5FF" in yellow
    boxed = auto.render.build_ass(cues, 0.0, 5.0, 1080, 1920, "v", sub_style="boxed")
    assert "3,6,0,2," in boxed
    safe_top = auto.render.build_ass(cues, 0.0, 5.0, 1080, 1920, "v", sub_style="safe_top")
    classic = auto.render.build_ass(cues, 0.0, 5.0, 1080, 1920, "v", sub_style="classic")
    assert safe_top != classic


def test_update_bundle_persists_edited_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "_jobs_path", lambda: tmp_path / "auto_jobs.json")
    manager = auto.HighlightsAutoManager()
    manager._jobs["hj_b"] = {
        "id": "hj_b",
        "material_id": "m1",
        "platforms": ["douyin"],
        "bundle_meta": {"titles": ["旧标题"], "desc": "旧简介", "tags": ["旧标签"], "cover": "c.jpg", "items": []},
    }
    updated = manager.update_bundle(
        "hj_b",
        {
            "titles": ["新标题"],
            "desc": "新简介",
            "tags": ["#干货", "口播"],
            "items": [{"i": 1, "title": "片段标题", "desc": "片段简介"}],
        },
    )
    assert updated["bundle_meta"]["titles"] == ["新标题"]
    assert updated["bundle_meta"]["tags"] == ["干货", "口播"]
    assert updated["bundle_meta"]["cover"] == "c.jpg"
    assert updated["bundle_meta"]["items"][0]["title"] == "片段标题"


def test_auto_pick_respects_content_preset():
    record = {
        "material_id": "m1",
        "segments": [
            {"i": 1, "start": 0, "end": 20, "dur": 20, "kind": "method", "hook": 8.0, "insight": 9.0, "emotion": 4.0, "standalone": 8.0, "sound": 3.0, "shorts": 7.5, "comp": 7.0},
            {"i": 2, "start": 25, "end": 45, "dur": 20, "kind": "action", "hook": 6.0, "insight": 2.0, "emotion": 8.5, "standalone": 7.0, "sound": 9.5, "shorts": 7.0, "comp": 6.5},
        ],
    }
    talk_picks, _, _, _ = auto.auto_pick(record, ["douyin"], per=1, limit=60, preset="talk")
    assert [p["i"] for p in talk_picks] == [1]
    action_picks, _, _, _ = auto.auto_pick(record, ["douyin"], per=1, limit=60, preset="action")
    assert [p["i"] for p in action_picks] == [2]


def test_polish_meta_uses_model_and_clamps_title(monkeypatch):
    import asyncio

    monkeypatch.setattr(auto.bundle.model_settings, "resolve_settings", lambda: {"provider": "test"})

    async def fake_chat(config, messages, temperature=0.5):
        return '{"titles": ["超长测试爆款标题一二三四五六七八九十"], "desc": "润色后简介", "tags": ["#高光", "燃剪"], "items": [{"i": 1, "title": "片段爆款标题", "desc": "片段润色简介"}]}'

    monkeypatch.setattr(auto.bundle.model_settings, "chat", fake_chat)
    picks = [{"i": 1, "kind": "claim", "first": "原首句", "text": "原正文"}]
    res = asyncio.run(auto.bundle.polish_meta(picks, "测试视频", ["xhs"]))
    assert len(res["titles"][0]) <= 20
    assert res["tags"] == ["高光", "燃剪"]
    assert res["items"][0]["title"] == "片段爆款标题"
