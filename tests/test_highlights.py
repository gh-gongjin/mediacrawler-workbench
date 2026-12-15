# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""高光剪辑的离线断言：分段信号、DP 约束、首句修剪、打分权重。

只测纯函数，不碰转写/模型/ffmpeg——那些必须真机验证。
"""

import pytest

from api.services.highlights import (
    COMP_WEIGHTS,
    HIGHLIGHT_FLOOR,
    HIGHLIGHT_MAX_KEEP,
    HIGHLIGHT_MIN_KEEP,
    SEG_MAX_SECONDS,
    SEG_MIN_SECONDS,
    SHORTS_WEIGHTS,
    _is_fragment,
    _rule_scores,
    _tokens,
    boundary_scores,
    build_action_segments,
    file_key,
    plan_action_spans,
    score_sound,
    segment_cues,
    select_highlights,
    settle_segments,
)


def test_build_sources_reads_spec_index_without_probing(tmp_path, monkeypatch):
    """左栏首屏只读规格索引：请求路径上不出现 ffprobe，缺条目只排后台队列。"""
    import api.services.highlights as highlights
    from api.routers import library as library_router
    from api.services import media_specs

    index = {}
    file_by_id = {}
    for i in range(3):
        path = tmp_path / f"v{i}.mp4"
        path.write_bytes(b"x")
        material_id = f"m{i}"
        file_by_id[material_id] = path
        index[material_id] = {
            "id": material_id,
            "type": "video",
            "local": True,
            "local_path": str(path),
            "title": f"视频{i}",
        }

    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: set())
    monkeypatch.setattr(library_router, "sorted_materials", lambda items, key: items)
    monkeypatch.setattr(
        highlights, "resolve_material", lambda material_id, index: (file_by_id[material_id], {})
    )
    monkeypatch.setattr(highlights, "_probe_cache_path", lambda: tmp_path / "probe.json")

    stored = {}
    scheduled = []

    def fake_spec(path):
        return stored.get(path.name, {})

    monkeypatch.setattr(media_specs, "spec_for", fake_spec)
    monkeypatch.setattr(media_specs, "warm_library", lambda: None)
    monkeypatch.setattr(
        media_specs,
        "schedule_many",
        lambda paths, **kwargs: scheduled.extend([path.name for path in paths]),
    )

    first = highlights.build_sources(index, {}, "", "all", 1, 0)
    assert first["total"] == 3
    assert first["offset"] == 0
    assert first["has_more"] is True
    assert [item["material_id"] for item in first["items"]] == ["m0"]
    # 索引未命中：本次返回 0 时长，只把文件排进后台队列
    assert first["items"][0]["duration"] == 0
    assert scheduled == ["v0.mp4"]

    # 后台探测写回索引后，下一次请求直接带出规格
    stored["v0.mp4"] = {"duration": 120, "width": 1920, "height": 1080, "vcodec": "h264"}
    again = highlights.build_sources(index, {}, "", "all", 1, 0)
    assert again["items"][0]["duration"] == 120
    assert again["items"][0]["width"] == 1920
    assert scheduled == ["v0.mp4"]


def _topic_cues() -> list:
    """三话题、话题内高度同词、话题间几乎不重词，用于验证低谷信号。"""
    a = "咖啡 烘焙 温度 时间 豆子 研磨 手冲 水温".split()
    b = "贷款 利率 银行 抵押 还款 审批 额度 征信".split()
    c = "跑步 配速 心率 训练 拉伸 膝盖 恢复 有氧".split()
    cues = []
    clock = 0.0
    for group_index, words in enumerate((a, b, c)):
        for step in range(8):
            text = f"{words[step % len(words)]}{words[(step + 1) % len(words)]}这件事要这样看。"
            cues.append((clock, clock + 4.2, text))
            clock += 4.6 if step < 7 else 7.0
    return cues


def test_tokens_are_bigrams_not_single_chars():
    """单字不进集合：否则任意两句相似度都被抬到 0.2 以上，低谷失效。"""
    grams = _tokens("这是一个测试")
    assert "这" not in grams
    assert "这是" in grams
    assert "测试" in grams


def test_boundary_prefers_discourse_marker_and_pause():
    cues = [
        (0.0, 5.0, "咖啡豆要新鲜。"),
        (5.1, 10.0, "研磨要均匀。"),
        (12.5, 17.0, "那么第二个问题是水温。"),
        (17.1, 22.0, "水温要控制。"),
    ]
    scores = boundary_scores(cues)
    # 切在「那么第二个…」之前（索引 1）应明显高于句内其它位置
    assert scores[1] > scores[0]
    assert scores[1] > scores[2]


def test_boundary_penalises_fragment_head():
    normal = [(0.0, 5.0, "咖啡豆要新鲜。"), (5.2, 10.0, "研磨要均匀一点。")]
    fragmented = [(0.0, 5.0, "咖啡豆要新鲜。"), (5.2, 10.0, "然后呢，")]
    assert boundary_scores(normal)[0] > boundary_scores(fragmented)[0]


def test_segment_respects_duration_bounds():
    cues = _topic_cues()
    spans = segment_cues(cues)
    assert len(spans) >= 2
    for order, (start, end) in enumerate(spans):
        duration = cues[end - 1][1] - cues[start][0]
        if order < len(spans) - 1:
            assert duration >= SEG_MIN_SECONDS - 0.01, f"第 {order + 1} 段过短：{duration:.1f}s"
        assert duration <= SEG_MAX_SECONDS * 1.4, f"第 {order + 1} 段过长：{duration:.1f}s"


def test_segment_is_deterministic():
    cues = _topic_cues()
    assert segment_cues(cues) == segment_cues(cues)


def test_segment_covers_every_cue_exactly_once():
    cues = _topic_cues()
    spans = segment_cues(cues)
    assert spans[0][0] == 0
    assert spans[-1][1] == len(cues)
    for (_, end), (next_start, _) in zip(spans, spans[1:]):
        assert end == next_start, "前一段的结尾必须接上后一段的开头"


def test_segment_cuts_between_topics():
    """话题切换点的切分收益最高，DP 应从这里切，而不是切在话题中间。"""
    cues = _topic_cues()
    spans = segment_cues(cues)
    cuts = {start for start, _ in spans[1:]}
    # 话题边界是第 8 句与第 16 句（0-based 8 / 16）
    assert cuts & {8, 16}, f"没有切在话题边界，实际切点：{sorted(cuts)}"


def test_settle_trims_fragment_head():
    cues = [
        (0.0, 2.0, "然后呢，"),
        (2.1, 6.0, "其实这件事我一直想做。"),
        (6.1, 12.0, "但一直没有找到合适的机会。"),
    ]
    scored = [
        {
            "i": 1,
            "cue_start": 0,
            "cue_end": 3,
            "hook": 5,
            "insight": 5,
            "emotion": 5,
            "standalone": 4,
            "kind": "story",
            "why": "测试",
            "trim": 1,
        }
    ]
    settled = settle_segments(cues, scored)
    assert settled[0]["start"] == 2.1, "「然后呢，」这种碎片句应被推掉"
    assert settled[0]["first"].startswith("其实")


def test_settle_keeps_long_hook_intact():
    """「这个世界是可以作弊的」11 字，不能被碎片规则误杀（docs/16 §4.4 踩过的坑）。"""
    cues = [
        (0.0, 4.0, "这个世界是可以作弊的，"),
        (4.1, 9.0, "而且正大光明的作弊。"),
        (9.1, 15.0, "我给你讲个例子。"),
    ]
    scored = [
        {
            "i": 1,
            "cue_start": 0,
            "cue_end": 3,
            "hook": 8,
            "insight": 4,
            "emotion": 5,
            "standalone": 6,
            "kind": "claim",
            "why": "反直觉开场",
            "trim": 2,
        }
    ]
    settled = settle_segments(cues, scored)
    assert settled[0]["start"] == 4.1, "模型要求 trim=2 时仍应生效"
    assert not _is_fragment("这个世界是可以作弊的，")


def test_fragment_detection_rules():
    """纯语气词即使带句号也算碎片；11 字钩子不能被误杀。"""
    assert _is_fragment("啊。") is True
    assert _is_fragment("呃，") is True
    assert _is_fragment("然后呢，") is True
    assert _is_fragment("这个世界是可以作弊的，") is False
    assert _is_fragment("你一次没高考，你还有机会吗？") is False


def test_scores_follow_two_weight_tables():
    cues = [(0.0, 10.0, "一句话。"), (10.1, 20.0, "第二句。")]
    scored = [
        {
            "i": 1,
            "cue_start": 0,
            "cue_end": 2,
            "hook": 8,
            "insight": 2,
            "emotion": 5,
            "standalone": 6,
            "kind": "claim",
            "why": "",
            "trim": 1,
        }
    ]
    segment = settle_segments(cues, scored)[0]
    expect_shorts = sum(SHORTS_WEIGHTS[k] * scored[0][k] for k in SHORTS_WEIGHTS)
    expect_comp = sum(COMP_WEIGHTS[k] * scored[0][k] for k in COMP_WEIGHTS)
    assert segment["shorts"] == pytest.approx(expect_shorts, abs=0.01)
    assert segment["comp"] == pytest.approx(expect_comp, abs=0.01)
    # 同一份打分下两套权重不同：切片偏爱钩子，合集偏爱信息量
    assert segment["shorts"] != segment["comp"]
    # 没有声音维度时保持旧口径，老记录与重算结果可比
    assert segment["sound"] is None


def test_sound_is_ten_percent_bonus_on_top_of_four_dimensions():
    cues = [(0.0, 10.0, "一句话。"), (10.1, 20.0, "第二句。")]
    scored = [
        {
            "i": 1,
            "cue_start": 0,
            "cue_end": 2,
            "hook": 8,
            "insight": 2,
            "emotion": 5,
            "standalone": 6,
            "kind": "claim",
            "why": "",
            "trim": 1,
        }
    ]
    base = settle_segments(cues, scored)[0]
    boosted = settle_segments(cues, scored, [10.0])[0]
    assert boosted["sound"] == 10.0
    assert boosted["shorts"] == pytest.approx(
        base["shorts"] * 0.9 + 10.0 * 0.1, abs=0.01
    )
    assert boosted["comp"] == pytest.approx(base["comp"] * 0.9 + 10.0 * 0.1, abs=0.01)


def test_score_sound_uses_top_decile_and_relative_scale():
    cues = [(0.0, 10.0, "甲"), (10.0, 20.0, "乙"), (20.0, 30.0, "丙")]
    spans = [(0, 1), (1, 2), (2, 3)]
    frames = [(1.0, 0.1), (5.0, 0.1), (11.0, 0.6), (15.0, 0.2), (21.0, 0.35)]
    sounds = score_sound(frames, cues, spans)
    # 段内取最响的 10% 帧：0.1 / 0.6 / 0.35，再按片内相对映射
    assert sounds[0] == pytest.approx(2.0, abs=0.01)
    assert sounds[1] == pytest.approx(10.0, abs=0.01)
    assert sounds[2] == pytest.approx(2.0 + 8.0 * (0.35 - 0.1) / 0.5, abs=0.01)


def test_score_sound_skips_dimension_without_spread_or_frames():
    cues = [(0.0, 10.0, "甲"), (10.0, 20.0, "乙")]
    spans = [(0, 1), (1, 2)]
    flat = [(1.0, 0.2), (11.0, 0.2)]
    # 片内各段一样响：没有区分度，不能凭空给分
    assert score_sound(flat, cues, spans) == [None, None]
    assert score_sound([], cues, spans) == [None, None]


def test_risky_flag_does_not_drop_segment():
    """独立性低只标风险、不物理排除，否则候选池会突然缩水。"""
    cues = [(0.0, 10.0, "指代前文的一句话。"), (10.1, 20.0, "第二句。")]
    scored = [
        {
            "i": 1,
            "cue_start": 0,
            "cue_end": 2,
            "hook": 4,
            "insight": 4,
            "emotion": 4,
            "standalone": 2,
            "kind": "story",
            "why": "",
            "trim": 1,
        }
    ]
    settled = settle_segments(cues, scored)
    assert len(settled) == 1
    assert settled[0]["risky"] is True


def test_trim_is_clamped_inside_segment():
    cues = [(0.0, 4.0, "第一句。"), (4.1, 8.0, "第二句。")]
    scored = [
        {
            "i": 1,
            "cue_start": 0,
            "cue_end": 2,
            "hook": 5,
            "insight": 5,
            "emotion": 5,
            "standalone": 5,
            "kind": "story",
            "why": "",
            "trim": 99,
        }
    ]
    settled = settle_segments(cues, scored)
    assert settled[0]["trim"] == 2
    assert settled[0]["start"] == 4.1


def test_file_key_is_windows_safe():
    """素材 id 带冒号，不能直接做文件名。"""
    key = file_key("social:dy:7401507931113475363")
    assert key.isalnum()
    assert ":" not in key
    assert len(key) == 16
    assert file_key("social:dy:1") != file_key("social:dy:2")


def test_rule_scores_shape_matches_model_output():
    cues = _topic_cues()
    spans = segment_cues(cues)
    rows = _rule_scores(cues, spans)
    assert len(rows) == len(spans)
    for row in rows:
        assert set(row) >= {"i", "start", "end", "text", "first", "hook", "insight", "emotion", "standalone", "kind", "why", "trim", "cue_start", "cue_end"}
        assert 0 <= row["hook"] <= 10
        assert row["kind"] in {"claim", "method", "conclusion", "story", "transition"}
    # 规则结果也必须能走完定型，产出可渲染的候选
    settled = settle_segments(cues, rows)
    assert len(settled) == len(spans)


def _seg(index: int, shorts: float, comp: float = 0.0) -> dict:
    """造一条已定型段：i 从 1 起，时间按 40 秒一段递增。"""
    start = round((index - 1) * 40.0, 2)
    return {
        "i": index,
        "start": start,
        "end": round(start + 38.0, 2),
        "dur": 38.0,
        "first": f"第{index}段",
        "text": f"第{index}段正文",
        "hook": 5.0,
        "insight": 5.0,
        "emotion": 5.0,
        "standalone": 5.0,
        "shorts": shorts,
        "comp": comp,
        "kind": "story",
        "why": "",
        "trim": 1,
        "risky": False,
        "thumb": f"seg{index:02d}.jpg",
    }


def test_settle_trims_sentence_starting_mid_sentence():
    """段首“了，还好……”是上一句尾巴，定型时应该往后推，不能原样发布。"""
    cues = [
        (0.0, 2.0, "了，还好他属于混沌中立阵营。"),
        (2.0, 10.0, "主动招惹他就没事。"),
        (10.0, 15.0, "他们得赶紧离开。"),
    ]
    scored = [{
        "i": 1, "cue_start": 0, "cue_end": 3, "hook": 7, "insight": 5,
        "emotion": 5, "standalone": 6, "kind": "story", "trim": 1,
    }]
    settled = settle_segments(cues, scored)
    assert len(settled) == 1
    assert settled[0]["first"].startswith("主动招惹")
    assert settled[0]["trim"] == 2

    """主线：20 段里 6 段过线，落盘就只留这 6 段，不再是全片每一段。"""
    scores = [6.2, 5.7, 5.55, 5.3, 5.3, 5.1, 4.8, 4.3, 4.2, 4.15,
              4.15, 4.15, 4.15, 4.05, 3.8, 3.8, 3.8, 3.65, 3.5, 2.8]
    segments = [_seg(index, value) for index, value in enumerate(scores, start=1)]
    kept, timeline, selection = select_highlights(segments)

    assert len(kept) == 6
    assert selection == {"floor": HIGHLIGHT_FLOOR, "kept": 6, "total": 20}
    # 段号必须重编号成 1..6，否则缩略图 segNN 与候选卡对不上
    assert [item["i"] for item in kept] == [1, 2, 3, 4, 5, 6]
    assert [item["thumb"] for item in kept] == [f"seg{n:02d}.jpg" for n in range(1, 7)]
    # 保留的必须是最高的那 6 条，按时间正序
    assert [item["shorts"] for item in kept] == [6.2, 5.7, 5.55, 5.3, 5.3, 5.1]


def test_select_keeps_full_timeline_for_overview():
    """概览条要能画出「高光落在片子的哪个位置」，所以全片时间轴不能丢。"""
    segments = [_seg(index, 5.5 if index in (3, 7, 9) else 3.0) for index in range(1, 11)]
    kept, timeline, _ = select_highlights(segments)

    assert len(kept) == 3
    assert len(timeline) == 10
    assert sum(1 for row in timeline if row["keep"]) == len(kept)
    assert [row["i"] for row in timeline] == list(range(1, 11))
    # 时间轴顺序即全片顺序，概览按它画色块
    assert [row["start"] for row in timeline] == sorted(row["start"] for row in timeline)
    # 高光在第 3、7、9 段，其余段画淡但不能点
    assert [row["i"] for row in timeline if row["keep"]] == [3, 7, 9]


def test_select_drops_floor_when_too_few_pass():
    """高分不够 3 段时降到 4.5，而不是只给一两张卡。"""
    segments = [_seg(1, 6.15), _seg(2, 5.95), _seg(3, 4.85), _seg(4, 4.15), _seg(5, 3.55)]
    kept, _, selection = select_highlights(segments)

    assert len(kept) == 3
    assert selection["floor"] == 4.5


def test_select_falls_back_to_top_three_when_flat():
    """整条素材都平淡时取前 3，宁可不收窄成空列表。"""
    segments = [_seg(index, value) for index, value in enumerate([3.2, 3.1, 3.0, 2.6, 2.4], 1)]
    kept, _, selection = select_highlights(segments)

    assert len(kept) == HIGHLIGHT_MIN_KEEP
    assert [item["shorts"] for item in kept] == [3.2, 3.1, 3.0]  # 按时间正序
    assert selection["floor"] == 3.0


def test_select_caps_long_material():
    """一小时素材能切上百段，不设上限等于没收窄。"""
    segments = [_seg(index, 6.0) for index in range(1, 41)]
    kept, timeline, selection = select_highlights(segments)

    assert len(kept) == HIGHLIGHT_MAX_KEEP
    assert len(timeline) == 40
    assert selection["kept"] == HIGHLIGHT_MAX_KEEP


def test_select_respects_comp_only_segments():
    """钩子弱但信息量足的段要留下：合集口径认得它，只看 shorts 会误砍。"""
    segments = [_seg(1, 3.0, 6.2), _seg(2, 3.1, 5.9), _seg(3, 3.2, 5.8)]
    kept, _, selection = select_highlights(segments)

    assert len(kept) == 3
    assert selection["floor"] == HIGHLIGHT_FLOOR


def test_select_handles_empty_and_tiny_input():
    assert select_highlights([]) == ([], [], {"floor": 0.0, "kept": 0, "total": 0})

    one = [_seg(1, 5.8)]
    kept, timeline, selection = select_highlights(one)
    assert [item["i"] for item in kept] == [1]
    assert len(timeline) == 1
    assert selection["total"] == 1


def _levels(seconds, loud):
    """0.48 秒一帧的电平序列，``loud`` 里的秒段给高电平。"""
    rows = []
    for step in range(int(seconds / 0.48)):
        second = round(step * 0.48, 2)
        rows.append((second, 0.3 if any(a <= second < b for a, b in loud) else 0.01))
    return rows


def _events(seconds, loud, quiet=0.02, strength=0.4):
    return [
        (second, strength if any(a <= second < b for a, b in loud) else quiet)
        for second, _value in _levels(seconds, [])
    ]


def test_plan_action_spans_finds_loud_line_free_run():
    """无对白 + 持续高电平 + 有声音事件 → 单独成一段动作候选。"""
    levels = _levels(80, [(20, 50)])
    events = _events(80, [(20, 50)])
    spans = plan_action_spans(levels, events, [(0.0, 15.0)], 80)

    assert len(spans) == 1
    begin, finish = spans[0]
    assert begin == pytest.approx(20.0, abs=1.0)
    assert finish == pytest.approx(50.0, abs=1.5)


def test_plan_action_spans_rejects_bgm_only_loudness():
    """间奏 BGM 电平也高，但没有喊叫/撞击事件，不能当动作段。"""
    levels = _levels(80, [(20, 50)])
    events = _events(80, [])
    assert plan_action_spans(levels, events, [(0.0, 15.0)], 80) == []


def test_plan_action_spans_caps_to_target_window():
    """一场打斗太长时只留 20–45 秒窗口，不能出一条分钟级长片。"""
    levels = _levels(120, [(20, 110)])
    events = _events(120, [(20, 110)])
    for index, (second, value) in enumerate(levels):
        if 80 <= second < 110:
            levels[index] = (second, 0.6)
    spans = plan_action_spans(levels, events, [(0.0, 10.0)], 120)

    assert len(spans) == 1
    begin, finish = spans[0]
    assert finish - begin == pytest.approx(45.0, abs=1.0)
    assert begin >= 50.0


def test_plan_action_spans_prefers_visual_motion_peak():
    """同样响的两段，画面在打斗的那段应该被选中。"""
    levels = _levels(120, [(20, 110)])
    events = _events(120, [(20, 110)])
    motion = [(float(second), 0.05) for second in range(121)]
    for second in range(85, 111):
        motion[second] = (float(second), 1.0)
    spans = plan_action_spans(
        levels, events, [(0.0, 10.0)], 120, motion=motion
    )

    assert len(spans) == 1
    begin, finish = spans[0]
    assert finish - begin == pytest.approx(45.0, abs=1.0)
    assert begin >= 55.0


def test_plan_action_spans_rejects_flat_visual_with_weak_audio():
    """画面完全不动、声音事件也不强时，不能只凭电平算动作。"""
    levels = _levels(80, [(20, 50)])
    events = _events(80, [(20, 50)], strength=0.2)
    motion = [(float(second), 0.0) for second in range(81)]

    assert plan_action_spans(levels, events, [(0.0, 15.0)], 80, motion=motion) == []


def test_build_action_segments_only_scores_by_sound():
    """动作段没有台词：文本四维为 0，总分只从声音强度折算，且不压过对白段。"""
    levels = _levels(80, [(20, 50)])
    events = _events(80, [(20, 50)])
    cues = [(0.0, 15.0, "前面是对话。")]
    settled = settle_segments(cues, [{"i": 1, "cue_start": 0, "cue_end": 1,
                                      "hook": 5, "insight": 5, "emotion": 5,
                                      "standalone": 5, "kind": "story"}])
    rows = build_action_segments(levels, events, cues, settled, 80)

    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "action"
    assert row["text"] == "" and row["first"] == ""
    assert row["hook"] == row["insight"] == row["emotion"] == row["standalone"] == 0.0
    assert 2.0 <= row["shorts"] <= 7.0
    assert row["sound"] is not None and 2.0 <= row["sound"] <= 10.0
    assert row["dur"] >= 6.0


def test_build_action_segments_adds_visual_score():
    levels = _levels(80, [(20, 50)])
    events = _events(80, [(20, 50)])
    cues = [(0.0, 15.0, "前面是对话。")]
    settled = settle_segments(cues, [{"i": 1, "cue_start": 0, "cue_end": 1,
                                      "hook": 5, "insight": 5, "emotion": 5,
                                      "standalone": 5, "kind": "story"}])
    motion = [(float(second), 0.05) for second in range(81)]
    for second in range(20, 51):
        motion[second] = (float(second), 1.0)
    rows = build_action_segments(levels, events, cues, settled, 80, motion, [22, 28, 34])

    assert len(rows) == 1
    row = rows[0]
    assert row["visual"] > 0.7
    assert "画面运动/切镜密集" in row["why"]
    assert row["shorts"] > 5.0


def _series_index(tmp_path):
    """三条困兽之战 + 一条非剧集作品，字段与素材库一致。"""
    index = {}
    files = {}
    for mid, title, episode in (
        ("e3", "困兽之战-第3集", 3),
        ("e1", "困兽之战-第1集", 1),
        ("e2", "困兽之战-第2集", 2),
        ("solo", "随手拍", None),
    ):
        path = tmp_path / f"{mid}.mp4"
        path.write_bytes(b"x")
        files[mid] = path
        index[mid] = {
            "id": mid,
            "type": "video",
            "local": True,
            "local_path": str(path),
            "title": title,
            "episode_index": episode,
            "collected_at": 1,
        }
    return index, files


def _stub_sources(monkeypatch, highlights, library_router, media_specs, files):
    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: set())
    monkeypatch.setattr(library_router, "sorted_materials", lambda items, key: items)
    monkeypatch.setattr(
        highlights, "resolve_material", lambda material_id, index: (files[material_id], {})
    )
    monkeypatch.setattr(media_specs, "spec_for", lambda path: {})
    monkeypatch.setattr(media_specs, "warm_library", lambda: None)
    monkeypatch.setattr(media_specs, "schedule_many", lambda paths, **kwargs: None)


def test_build_sources_tags_series_and_filters_one_season(tmp_path, monkeypatch):
    """按剧分组展开一季：只留该剧该季，按集号正序，并带出剧名/季/集字段。"""
    import api.services.highlights as highlights
    from api.routers import library as library_router
    from api.services import media_specs

    index, files = _series_index(tmp_path)
    _stub_sources(monkeypatch, highlights, library_router, media_specs, files)

    result = highlights.build_sources(
        index, {}, "", "all", 0, 0, "series::困兽之战", 0
    )
    assert [item["material_id"] for item in result["items"]] == ["e1", "e2", "e3"]
    assert result["total"] == 3
    first = result["items"][0]
    assert (first["series_name"], first["season_no"], first["episode_no"]) == ("困兽之战", 0, 1)

    flat = highlights.build_sources(index, {}, "", "all", 0, 0)
    solo = next(item for item in flat["items"] if item["material_id"] == "solo")
    assert solo["series_key"] == "" and solo["episode_no"] == 0


def test_build_source_series_reports_analyzed_per_season(tmp_path, monkeypatch):
    """剧目录与视频生成同一口径：单条非剧集计入 loose，按季统计已分析条数。"""
    import api.services.highlights as highlights
    import api.services.video_compose as video_compose
    from api.routers import library as library_router

    index, _ = _series_index(tmp_path)
    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: set())
    monkeypatch.setattr(video_compose, "quick_material_path", lambda raw: raw or None)

    result = highlights.build_source_series(
        index, {"e1": {"segment_count": 2}, "e2": {"segment_count": 3}}
    )
    assert result["loose"] == 1
    assert len(result["series"]) == 1
    drama = result["series"][0]
    assert drama["name"] == "困兽之战"
    assert (drama["count"], drama["analyzed"]) == (3, 2)
    season = drama["seasons"][0]
    assert (season["season"], season["count"], season["analyzed"]) == (0, 3, 2)
    assert (season["episode_min"], season["episode_max"], season["missing"]) == (1, 3, [])


def test_danmaku_offsets_and_boost_highlights(tmp_path):
    import json
    import api.services.highlights as highlights

    video = tmp_path / "rec_1.mp4"
    video.write_bytes(b"mp4")
    danmaku = tmp_path / "rec_1.danmaku.jsonl"
    rows = [
        {"offset_sec": 5.0, "text": "a"},
        {"offset_sec": 12.0, "text": "b"},
        {"offset_sec": 13.0, "text": "c"},
        {"offset_sec": 14.0, "text": "d"},
        {"offset_sec": 15.0, "text": "e"},
        {"offset_sec": 16.0, "text": "f"},
        {"offset_sec": 17.0, "text": "g"},
        {"offset_sec": 18.0, "text": "h"},
    ]
    danmaku.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    offsets = highlights.load_danmaku_offsets(video)
    assert len(offsets) == 8

    segs = [
        {"i": 1, "start": 0.0, "end": 10.0, "shorts": 5.0, "comp": 5.0},
        {"i": 2, "start": 10.0, "end": 20.0, "shorts": 5.2, "comp": 5.2},
    ]
    boosted = highlights.apply_danmaku_boost(segs, offsets)
    assert boosted[0]["danmaku_count"] == 1
    assert "danmaku_boost" not in boosted[0]
    assert boosted[1]["danmaku_count"] == 7
    assert boosted[1]["danmaku_boost"] > 0
    assert boosted[1]["shorts"] > 5.2
    assert boosted[1]["shorts_ready"] is True

