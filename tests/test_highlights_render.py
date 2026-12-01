# -*- coding: utf-8 -*-
"""高光剪辑出片的离线断言：只看纯函数，不启动 ffmpeg。"""

from __future__ import annotations

from pathlib import Path

from api.services import highlights_render as render


# ---------------------------------------------------------------- 规格


def test_target_size_follows_ratio_for_fixed_resolution():
    assert render.target_size("1080x1920", "v", 1920, 1080) == (1080, 1920)
    assert render.target_size("1920x1080", "h", 1080, 1920) == (1920, 1080)
    # 奇数会被补成偶数，ffmpeg 的 yuv420p 不接受奇数宽高
    assert render.target_size("1081x1921", "v", 0, 0) == (1082, 1922)


def test_target_size_source_keeps_big_source_but_lifts_tiny_one():
    # 源已经比 1280 高：竖屏按源高度出，不额外放大
    width, height = render.target_size("source", "v", 1080, 1920)
    assert (width, height) == (1080, 1920)
    # 横屏合集跟随源宽度
    assert render.target_size("source", "h", 1920, 1080) == (1920, 1080)
    # 640×360 的小片跟随源片会得到 640 宽，字幕都放不下，抬到 1280
    assert render.target_size("source", "h", 640, 360) == (1280, 720)
    # 横屏源要竖屏：高度抬到 1280，宽度按 9:16 算
    assert render.target_size("source", "v", 1920, 1080) == (720, 1280)


def test_even_never_returns_zero():
    assert render._even(0) == 2
    assert render._even(1.2) == 2
    assert render._even(1920) == 1920


# ---------------------------------------------------------------- 滤镜


def test_blur_mix_builds_two_layer_background():
    graph, label = render._video_filter(1080, 1920, "blur")
    assert "split=2" in graph
    assert "gblur" in graph
    assert "overlay=(W-w)/2:(H-h)/2" in graph
    assert label == "base"
    # 模糊在缩略图上做：直接对 1080×1920 上 gblur 会把 CPU 吃满
    assert "scale=-2:480" in graph


def test_blur_mix_crops_baked_letterbox_before_split():
    graph, _ = render._video_filter(
        1080, 1920, "blur", crop=(2560, 1200, 0, 118)
    )
    # 源片自带的电影黑边必须先裁掉，否则会在模糊背景上留下两条黑缝
    assert graph.startswith("[0:v]crop=2560:1200:0:118,split=2[bg][fg]")
    assert "gblur" in graph


def test_black_and_skip_mix_are_different_paths():
    black, _ = render._video_filter(1080, 1920, "black")
    skip, _ = render._video_filter(1080, 1920, "skip")
    assert "pad=1080:1920" in black
    assert "force_original_aspect_ratio=decrease" in black
    assert "crop=1080:1920" in skip
    assert "force_original_aspect_ratio=increase" in skip
    assert "pad=" not in skip


def test_subtitle_chain_only_appended_when_needed():
    plain, label_plain = render._video_filter(1080, 1920, "black")
    assert "ass=" not in plain
    assert label_plain == "base"

    with_ass, label_ass = render._video_filter(1080, 1920, "black", r"C\:/tmp/sub.ass")
    assert "[base]ass=filename='C\\:/tmp/sub.ass'[vout]" in with_ass
    assert label_ass == "vout"


def test_filter_path_escaping_for_windows():
    escaped = render._escape_filter_path(Path(r"C:\Users\a b\sub.ass"))
    assert escaped == r"C\:/Users/a b/sub.ass"
    assert ":" not in escaped.replace(r"\:", "")


# ---------------------------------------------------------------- 命令


def test_piece_command_maps_audio_and_progress():
    cmd = render.piece_command(
        Path("in.mp4"), Path("out.mp4"), 12.5, 30.0, 1080, 1920, "blur", True
    )
    assert cmd[cmd.index("-ss") + 1] == "12.500"
    assert cmd[cmd.index("-t") + 1] == "30.000"
    assert "-filter_complex" in cmd
    assert cmd[cmd.index("-map") + 1] == "[base]"
    assert "0:a:0" in cmd
    assert "loudnorm" in " ".join(cmd)
    assert "pipe:1" in cmd
    # 有音轨时不该补静音源
    assert "anullsrc" not in " ".join(cmd)


def test_piece_command_adds_silence_track_when_muted_source():
    cmd = render.piece_command(
        Path("in.mp4"), Path("out.mp4"), 0, 10, 1080, 1920, "black", False
    )
    joined = " ".join(cmd)
    assert "anullsrc" in joined
    assert "1:a:0" in cmd
    assert "-shortest" in cmd
    # 无音轨时 loudnorm 会把 0 样本算成 NaN，必须跳过
    assert "loudnorm" not in joined


# ---------------------------------------------------------------- 字幕


CUES = [
    (0.0, 3.0, "开头这句不在段里"),
    (10.0, 13.0, "第一句"),
    (13.2, 15.0, "第二句挨得很近"),
    (30.0, 33.0, "太晚了不要"),
]


def test_build_ass_keeps_only_cues_inside_span():
    body = render.build_ass(CUES, 9.0, 20.0, 1080, 1920, "v")
    assert "开头这句不在段里" not in body
    assert "太晚了不要" not in body
    assert "第一句" in body
    # 时间轴平移到段起点：第 10 秒的句子在段里是第 1 秒
    assert "0:00:01.00" in body
    # 间隔 0.2 秒的两句并成一条，避免字幕闪
    assert "第一句第二句挨得很近" in body


def test_long_cue_is_split_into_readable_lines():
    """一条 40 秒的整段文本必须被切成多条：实测不切会让整段视频只有一条字幕。"""
    long_text = "这是一句非常长的口播内容，需要被切成多条字幕，否则整段视频只会有一条字幕压在上面，根本没法看。"
    body = render.build_ass([(0.0, 12.0, long_text)], 0.0, 12.0, 1080, 1920, "v")
    rows = [line for line in body.splitlines() if line.startswith("Dialogue:")]
    assert len(rows) >= 3
    for line in rows:
        assert len(line.split(",", 9)[-1]) <= 20
    # 切分不改变总时长：最后一条要收在段尾
    assert rows[-1].split(",")[2].startswith("0:00:12")


def test_build_ass_style_scales_with_resolution():
    vertical = render.build_ass(CUES, 9.0, 20.0, 1080, 1920, "v")
    horizontal = render.build_ass(CUES, 9.0, 20.0, 1920, 1080, "h")
    size_v = int([line for line in vertical.splitlines() if line.startswith("Style:")][0].split(",")[2])
    size_h = int([line for line in horizontal.splitlines() if line.startswith("Style:")][0].split(",")[2])
    assert size_v > size_h
    assert "PlayResX: 1080" in vertical
    assert "PlayResY: 1920" in vertical


def test_build_ass_clips_partial_cue_to_span():
    body = render.build_ass([(5.0, 12.0, "跨边界的句子")], 9.0, 20.0, 1080, 1920, "v")
    # 起点被裁到 0，而不是负数
    assert "0:00:00.00,0:00:03.00" in body


def test_ass_text_strips_markup_characters():
    body = render.build_ass([(1.0, 4.0, "这里{像样式}还有\\反斜杠")], 0.0, 10.0, 1080, 1920, "v")
    assert "（像样式）" in body
    assert "{像样式}" not in body


def test_build_ass_skips_toolong_gap_merge():
    body = render.build_ass(
        [(1.0, 3.0, "甲"), (4.0, 6.0, "乙")], 0.0, 10.0, 1080, 1920, "v"
    )
    # 间隔 1 秒：不合并，保持两条
    assert body.count("Dialogue:") == 2


# ---------------------------------------------------------------- 阶段表


def test_clips_stage_table_has_no_concat():
    """切片没有拼接这一步，界面不该勾上一个没发生的步骤。"""
    assert render.stages_for("clips") == ["prepare", "render", "finalize"]
    assert render.stages_for("comp") == ["prepare", "render", "concat", "finalize"]


def test_concat_filter_command_builds_all_streams():
    parts = [Path("p1.mp4"), Path("p2.mp4"), Path("p3.mp4")]
    cmd = render.concat_filter_command(parts, Path("out.mp4"))
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.startswith("[0:v:0][0:a:0][1:v:0][1:a:0][2:v:0][2:a:0]concat=n=3")
    assert "[vout][aout]" in graph
    assert cmd[cmd.index("-map") + 1] == "[vout]"
