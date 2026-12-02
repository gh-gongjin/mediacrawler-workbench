# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频生成·版式合成：分组、时长聚合、音频策略与 ffmpeg 命令构造。"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any, Dict

import pytest

import paths
from api.services import video_compose
from api.services.video_compose import (
    LAYOUT_SPECS,
    VideoComposeError,
    VideoComposeManager,
)


def _manager(monkeypatch, tmp_path: Path) -> VideoComposeManager:
    home = tmp_path / "home"
    data = home / "data"
    runtime = home / ".runtime"
    data.mkdir(parents=True, exist_ok=True)
    runtime.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", data)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)
    manager = VideoComposeManager.__new__(VideoComposeManager)
    manager._tasks = {}
    manager._procs = {}
    manager._runners = {}
    manager._probes = {}
    manager._probe_lock = threading.Lock()
    manager._persist_at = {}
    manager._semaphore = asyncio.Semaphore(1)
    return manager


def _info(**overrides: Any) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "duration": 2.0,
        "size": 1024,
        "width": 640,
        "height": 360,
        "fps": 30.0,
        "fps_expr": "30/1",
        "vcodec": "h264",
        "pix_fmt": "yuv420p",
        "time_base": "1/15360",
        "has_audio": True,
        "acodec": "aac",
        "sample_rate": 48000,
        "channels": 2,
    }
    info.update(overrides)
    return info


def _clip(start: float = 0.0, end: float = 2.0, **overrides: Any) -> Dict[str, Any]:
    clip: Dict[str, Any] = {
        "kind": "import",
        "ref": "vi_1",
        "title": "片段",
        "source": "local",
        "path": "clip.mp4",
        "start": start,
        "end": end,
        "duration": 2.0,
        "info": _info(),
    }
    clip.update(overrides)
    return clip


def _layout_task(tmp_path: Path, **overrides: Any) -> Dict[str, Any]:
    tmp_dir = tmp_path / "tmp"
    tmp_dir.mkdir(exist_ok=True)
    task: Dict[str, Any] = {
        "id": "vc_layout",
        "layout": "lr",
        "group_align": "pad",
        "audio_mix": "first",
        "normalize_audio": True,
        "width": 1280,
        "height": 720,
        "fps": 30.0,
        "fps_expr": "30/1",
        "tmp_dir": str(tmp_dir),
    }
    task.update(overrides)
    return task


@pytest.fixture(autouse=True)
def _fake_encoder(monkeypatch):
    """命令构造不该真的去试编一帧探测硬件编码器。"""
    monkeypatch.setattr(video_compose, "video_encoder", lambda: "libx264")
    monkeypatch.setattr(video_compose, "encoder_args", lambda name: ["-c:v", name])


# ------------------------------------------------------------------ 版式与几何


def test_layout_specs_cover_single_and_grid_options():
    assert set(LAYOUT_SPECS) == {"single", "lr", "tb", "grid2x2", "grid3x3"}
    assert LAYOUT_SPECS["single"] == (1, 1)
    assert LAYOUT_SPECS["lr"] == (2, 1)
    assert LAYOUT_SPECS["tb"] == (1, 2)
    assert LAYOUT_SPECS["grid2x2"] == (2, 2)
    assert LAYOUT_SPECS["grid3x3"] == (3, 3)


def test_grid_layout_expr_accumulates_previous_cells(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    assert manager._grid_layout_expr(2, 2) == (
        "0_0|0+w0_0|0_0+h0|0+w2_0+h0"
    )
    expr = manager._grid_layout_expr(3, 3)
    cells = expr.split("|")
    assert len(cells) == 9
    assert cells[0] == "0_0"
    # 第二列从第一格宽度起，第三列再把第二列宽度累加
    assert cells[1] == "0+w0_0"
    assert cells[2] == "0+w0+w1_0"
    # 第二行整体向下偏移第一行高度
    assert cells[3] == "0_0+h0"
    assert cells[8] == "0+w6+w7_0+h0+h3"


def test_layout_geometry_splits_target_resolution_evenly(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    task = _layout_task(tmp_path, layout="lr", width=1280, height=720)
    assert manager._layout_geometry(task) == (2, 1, 640, 720)

    task = _layout_task(tmp_path, layout="grid2x2", width=1920, height=1080)
    assert manager._layout_geometry(task) == (2, 2, 960, 540)

    # 奇数宽高取偶数，保证每格宽高是整数倍
    task = _layout_task(tmp_path, layout="grid3x3", width=1281, height=723)
    cols, rows, cell_w, cell_h = manager._layout_geometry(task)
    assert (cols, rows) == (3, 3)
    assert cell_w % 2 == 0 and cell_h % 2 == 0
    assert cell_w * cols <= 1281 and cell_h * rows <= 723

    task = _layout_task(tmp_path, layout="single", width=640, height=360)
    assert manager._layout_geometry(task) == (1, 1, 640, 360)


def test_layout_geometry_accepts_per_screen_layout_override(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, layout="mixed", width=1272, height=720)

    assert manager._layout_geometry(task, "lr") == (2, 1, 636, 720)
    assert manager._layout_geometry(task, "grid2x2") == (2, 2, 636, 360)
    assert manager._layout_geometry(task, "single") == (1, 1, 1272, 720)


def test_group_command_fits_stacked_cells_back_to_canvas(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, layout="mixed", width=1272, height=723)

    # 逐屏编排里格子取整后拼回去差几像素：兜底缩放到画幅，拼接才能 -c copy
    cmd, _, _ = manager._group_command(
        task, [_clip(0, 2.0), _clip(0, 1.0)], 1, 1, 2, 1272, 360
    )

    joined = _filters(cmd)
    assert "[vstack]scale=1272:723:flags=bicubic[vfit]" in joined
    assert cmd[cmd.index("-map") + 1] == "[vfit]"


# ------------------------------------------------------------------ 命令构造


def _filters(cmd) -> str:
    return cmd[cmd.index("-filter_complex") + 1]


def test_segment_command_covers_cell_instead_of_letterboxing(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, fit="cover")

    cmd = manager._segment_command(
        task, _clip(0.0, 2.0), tmp_path / "seg.mp4", width=960, height=1080
    )

    vf = cmd[cmd.index("-vf") + 1]
    # 竖屏素材放进 960×1080 的格子：放大到铺满再居中裁切，不补黑边
    assert "scale=960:1080:force_original_aspect_ratio=increase" in vf
    assert "crop=960:1080" in vf
    assert "pad=" not in vf


def test_segment_command_contain_letterboxes_without_crop(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path)

    cmd = manager._segment_command(
        task, _clip(0.0, 2.0), tmp_path / "seg.mp4", width=960, height=1080
    )

    vf = cmd[cmd.index("-vf") + 1]
    # 完整显示：等比缩小到能放进格子，四周补黑边，任何像素都不被裁掉
    assert "scale=960:1080:force_original_aspect_ratio=decrease" in vf
    assert "pad=960:1080:(ow-iw)/2:(oh-ih)/2:color=black" in vf
    assert "crop=" not in vf


def test_segment_command_blur_fills_bars_with_blurred_frame(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, fit="blur")

    cmd = manager._segment_command(
        task, _clip(0.0, 2.0), tmp_path / "seg.mp4", width=1920, height=1080
    )

    joined = cmd[cmd.index("-filter_complex") + 1]
    # 背景铺满格子后缩小模糊再放大，前景等比完整叠在中间，两侧不再是纯黑
    assert "[0:v]split=2[bgsrc][fgsrc]" in joined
    assert "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080" in joined
    assert "boxblur=luma_radius=6:luma_power=2" in joined
    assert "scale=1920:1080:force_original_aspect_ratio=decrease[fgb]" in joined
    assert "overlay=(W-w)/2:(H-h)/2" in joined
    assert "pad=" not in joined
    # 双路滤镜只能用 filter_complex，视频流从 [vout] 取
    assert "-vf" not in cmd
    video_map = cmd.index("-map", cmd.index("-filter_complex"))
    assert cmd[video_map + 1] == "[vout]"


def test_group_command_lr_stacks_side_by_side_with_pad_and_first_audio(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path)
    group = [_clip(0, 2.0), _clip(0, 1.0)]

    cmd, output, duration = manager._group_command(task, group, 0, 2, 1, 640, 720)

    assert output.name == "group_000.mp4"
    assert duration == pytest.approx(2.0)
    assert "-stream_loop" not in cmd
    joined = _filters(cmd)
    assert "hstack=inputs=2[vstack]" in joined
    assert "tpad=stop_mode=clone:stop_duration=2.000" in joined
    # 第一格音轨单独出声，不做混音
    assert joined.startswith("[0:v]")
    assert "[0:a]apad=whole_dur=2.000" in joined
    assert "amix" not in joined
    assert video_compose.LOUDNORM in joined
    # 静音音轨经 loudnorm 会产出 NaN，必须带钳位兜底，否则 AAC 编码报 -22
    assert "asoftclip=type=hard" in joined
    assert "[vstack]" in cmd and "[aout]" in cmd
    assert "-progress" in cmd


def test_group_command_tb_stacks_vertically(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, layout="tb")
    group = [_clip(0, 2.0), _clip(0, 2.0)]

    cmd, _, _ = manager._group_command(task, group, 1, 1, 2, 1280, 360)

    assert "vstack=inputs=2[vstack]" in _filters(cmd)


def test_group_command_grid_uses_xstack_layout(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, layout="grid2x2")
    group = [_clip(0, 2.0), _clip(0, 1.0), _clip(0, 1.5), _clip(0, 0.5)]

    cmd, _, _ = manager._group_command(task, group, 0, 2, 2, 640, 360)

    joined = _filters(cmd)
    assert (
        "xstack=inputs=4:layout=0_0|0+w0_0|0_0+h0|0+w2_0+h0[vstack]" in joined
    )


def test_group_command_pads_empty_cells_with_black(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, layout="grid3x3")
    group = [_clip(0, 2.0)]

    cmd, _, _ = manager._group_command(task, group, 0, 3, 3, 640, 360)

    # 8 个空位 → 8 个 lavfi 黑底输入
    assert cmd.count("color=c=black:s=640x360:r=30/1") == 8
    joined = _filters(cmd)
    assert "xstack=inputs=9" in joined
    assert "[1:v]format=yuv420p,setsar=1[v1]" in joined


def test_group_command_loop_repeats_short_clips(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, group_align="loop")
    group = [_clip(0, 2.0), _clip(0, 1.0)]

    cmd, _, duration = manager._group_command(task, group, 0, 2, 1, 640, 720)

    assert cmd.count("-stream_loop") == 2
    assert cmd[cmd.index("-stream_loop") + 1] == "-1"
    joined = _filters(cmd)
    assert "trim=duration=2.000" in joined
    assert "tpad" not in joined
    assert duration == pytest.approx(2.0)


def test_group_command_mix_uses_amix_without_renormalizing(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, audio_mix="mix")
    group = [_clip(0, 2.0), _clip(0, 1.0)]

    cmd, _, _ = manager._group_command(task, group, 0, 2, 1, 640, 720)

    joined = _filters(cmd)
    assert "amix=inputs=2:duration=longest:normalize=0" in joined
    assert "[0:a]apad=whole_dur=2.000" in joined
    assert "[1:a]apad=whole_dur=2.000" in joined
    assert "[a0][a1]amix" in joined


def test_group_offsets_sequence_plays_cells_one_after_another():
    group = [_clip(0, 2.0), _clip(0, 1.0), _clip(0, 1.5)]

    assert video_compose._group_offsets(group, "sequence") == pytest.approx([0.0, 2.0, 3.0])
    assert video_compose._group_offsets(group, "together") == pytest.approx([0.0, 0.0, 0.0])
    assert video_compose._group_duration(group, "sequence") == pytest.approx(4.5)
    assert video_compose._group_duration(group, "together") == pytest.approx(2.0)


def test_group_command_sequence_holds_first_frame_until_its_turn(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, cell_order="sequence")
    group = [_clip(0, 2.0), _clip(0, 1.0)]

    cmd, _, duration = manager._group_command(task, group, 0, 2, 1, 640, 720)

    # 依次播放：组时长 = 各格相加，而不是取最长
    assert duration == pytest.approx(3.0)
    assert "-stream_loop" not in cmd
    joined = _filters(cmd)
    # 右格停在首帧 2 秒后才播（先左后右），两格都定格末帧等到这一屏结束
    assert (
        "tpad=start_mode=clone:start_duration=0.000:stop_mode=clone:stop_duration=4.000[v0]"
        in joined
    )
    assert (
        "tpad=start_mode=clone:start_duration=2.000:stop_mode=clone:stop_duration=2.000[v1]"
        in joined
    )
    assert "hstack=inputs=2[vstack]" in joined
    # 依次播放时轮到哪格出哪格的声音，默认「第一格音轨」也不能让后播的格子没声
    assert "[0:a]apad=whole_dur=2.000,atrim=0:2.000,asetpts=N/SR/TB,adelay=delays=0:all=1[a0]" in joined
    assert "[1:a]apad=whole_dur=1.000,atrim=0:1.000,asetpts=N/SR/TB,adelay=delays=2000:all=1[a1]" in joined
    assert "[a0][a1]amix=inputs=2:duration=longest:normalize=0" in joined


def test_group_command_sequence_keeps_empty_cells_black_for_whole_screen(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, cell_order="sequence")
    group = [_clip(0, 2.0)]

    cmd, _, duration = manager._group_command(task, group, 0, 2, 1, 640, 720)

    assert duration == pytest.approx(2.0)
    # 空位黑格要覆盖整屏时长（依次播放时等于这一段自己的时长）
    assert cmd.count("color=c=black:s=640x720:r=30/1") == 1
    black_at = cmd.index("color=c=black:s=640x720:r=30/1")
    assert cmd[black_at - 3] == "-t"
    assert cmd[black_at - 2] == "2.000"


def test_group_command_single_cell_mix_keeps_audio_without_amix(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, audio_mix="mix")
    group = [_clip(0, 2.0)]

    cmd, _, _ = manager._group_command(task, group, 0, 2, 1, 640, 720)

    joined = _filters(cmd)
    assert "amix" not in joined
    assert "[a0]anull" in joined


def test_group_command_single_slot_passes_through_without_stacking(monkeypatch, tmp_path):
    """单格屏没有可叠加的画面：xstack 要求 inputs>=2，直接透传，否则 ffmpeg 报 Result too large。"""
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path)
    group = [_clip(0, 2.0)]

    cmd, _, _ = manager._group_command(task, group, 1, 1, 1, 1920, 1080)

    joined = _filters(cmd)
    assert "[v0]null[vstack]" in joined
    assert "xstack" not in joined
    assert "hstack" not in joined and "vstack=inputs" not in joined


def test_group_command_mute_skips_audio_stream(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, audio_mix="mute")
    group = [_clip(0, 2.0), _clip(0, 1.0)]

    cmd, _, _ = manager._group_command(task, group, 0, 2, 1, 640, 720)

    joined = _filters(cmd)
    assert "[aout]" not in joined and "[aout]" not in cmd
    assert "[0:a]" not in joined
    assert video_compose.LOUDNORM not in joined
    assert "-c:a" not in cmd


def test_group_command_skips_loudnorm_when_normalize_disabled(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = _layout_task(tmp_path, normalize_audio=False)
    group = [_clip(0, 2.0), _clip(0, 1.0)]

    cmd, _, _ = manager._group_command(task, group, 0, 2, 1, 640, 720)

    joined = _filters(cmd)
    assert video_compose.LOUDNORM not in joined
    assert "[0:a]apad=whole_dur=2.000,atrim=0:2.000,asetpts=N/SR/TB[aout]" in joined


# ------------------------------------------------------------------ 选路与任务模型


def test_can_copy_rejects_multi_cell_layout(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = {
        "clips": [_clip()],
        "width": 640,
        "height": 360,
        "fps": 30.0,
        "normalize_audio": False,
        "group_size": 2,
    }

    assert manager._can_copy(task) is False

    task["group_size"] = 1
    assert manager._can_copy(task) is True


def test_can_copy_rejects_blur_fit(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = {
        "clips": [_clip()],
        "width": 640,
        "height": 360,
        "fps": 30.0,
        "normalize_audio": False,
        "group_size": 1,
        "fit": "blur",
    }

    # 模糊背景要合成前景与背景两路画面，哪怕规格完全一致也不能直接拼接
    assert manager._can_copy(task) is False


@pytest.mark.asyncio
async def test_start_records_layout_groups_and_group_duration(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "素材" / "clip.mp4"
    source.parent.mkdir()
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    started = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=3.0),
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=1.5),
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=2.0),
        ],
        layout="lr",
        group_align="loop",
        audio_mix="mix",
        resolution="1280x720",
        fps="30",
        output_dir=str(tmp_path / "out"),
    )

    assert started.layout == "lr"
    assert started.group_size == 2
    assert started.group_count == 2
    # 每组取最长一段：max(3,1.5)+max(2)=5.0，而不是各段相加 6.5
    assert started.duration == pytest.approx(5.0)
    assert started.stage_total == 2
    assert started.plan.layout == "lr"
    assert started.plan.group_align == "loop"
    assert started.plan.audio_mix == "mix"
    assert started.width == 1280 and started.height == 720
    stored = manager._tasks[started.id]
    assert stored["group_size"] == 2
    assert stored["group_align"] == "loop"
    assert stored["audio_mix"] == "mix"
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_start_auto_resolution_matches_cell_aspect(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "素材" / "portrait.mp4"
    source.parent.mkdir()
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0, width=1080, height=1920)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    clip = video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=2.0)
    # 左右两格：画幅 = 2×1080 × 1920，每格正好 9:16，contain 也不会留黑边
    side_by_side = manager.start(
        clips=[clip, clip],
        layout="lr",
        resolution="auto",
        fps="30",
        output_dir=str(tmp_path / "out"),
    )
    assert (side_by_side.width, side_by_side.height) == (2160, 1920)

    # 宫格：画幅 = 2×1080 × 2×1920
    grid = manager.start(
        clips=[clip, clip, clip, clip],
        layout="grid2x2",
        resolution="auto",
        fps="30",
        output_dir=str(tmp_path / "out"),
    )
    assert (grid.width, grid.height) == (2160, 3840)

    # 单屏（无多段屏）时 auto 等同首段原始分辨率
    single = manager.start(
        clips=[clip],
        layout="single",
        resolution="auto",
        fps="30",
        output_dir=str(tmp_path / "out"),
    )
    assert (single.width, single.height) == (1080, 1920)


@pytest.mark.asyncio
async def test_start_auto_resolution_uses_first_multi_cell_screen(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0, width=640, height=360)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    clip = video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=2.0)
    started = manager.start(
        clips=[clip, clip, clip],
        resolution="auto",
        fps="30",
        groups=[{"size": 2, "layout": "lr"}, {"size": 1, "layout": "single"}],
        output_dir=str(tmp_path / "out"),
    )

    # 以第一个多段屏（左右 2 格）为基准：1280×360
    assert (started.width, started.height) == (1280, 360)
    assert started.groups[0].layout == "lr"


@pytest.mark.asyncio
async def test_start_rejects_unknown_layout_and_aligns_odd_resolution(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    with pytest.raises(VideoComposeError):
        manager.start(
            clips=[video_compose.VideoComposeClip(kind="import", ref="vi_1")],
            layout="diagonal",
            output_dir=str(tmp_path / "out"),
        )

    started = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1"),
            video_compose.VideoComposeClip(kind="import", ref="vi_1"),
        ],
        layout="grid2x2",
        resolution="1281x721",
        fps="30",
        output_dir=str(tmp_path / "out"),
    )
    assert started.width % 2 == 0 and started.height % 2 == 0
    assert started.width % 2 == 0
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_start_keeps_per_screen_groups_and_mixed_layout(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    started = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=3.0),
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=1.5),
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=2.0),
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=1.0),
        ],
        layout="single",
        resolution="1280x720",
        fps="30",
        groups=[
            {"size": 2, "layout": "lr"},
            {"size": 1, "layout": "single"},
            {"size": 1, "layout": "single"},
        ],
        output_dir=str(tmp_path / "out"),
    )

    # 只有多段同屏的屏参与版式判定：末尾单独一段的屏不影响「左右」
    assert started.layout == "lr"
    assert [(item.size, item.layout) for item in started.groups] == [
        (2, "lr"),
        (1, "single"),
        (1, "single"),
    ]
    assert [item.model_dump() for item in started.plan.groups] == [
        {"size": 2, "layout": "lr"},
        {"size": 1, "layout": "single"},
        {"size": 1, "layout": "single"},
    ]
    # 同屏取最长一段：max(3,1.5) + 2 + 1 = 6.0
    assert started.duration == pytest.approx(6.0)
    assert started.group_count == 3 and started.stage_total == 3
    # 逐屏编排按 12 取整，二/三分格都还是整数格
    assert started.width % 12 == 0 and started.height % 12 == 0
    assert started.width == 1272 and started.height == 720
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_start_one_clip_screen_ignores_split_layout(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    started = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1"),
            video_compose.VideoComposeClip(kind="import", ref="vi_1"),
        ],
        groups=[{"size": 1, "layout": "lr"}, {"size": 1, "layout": "single"}],
        resolution="1280x720",
        fps="30",
        output_dir=str(tmp_path / "out"),
    )

    # 只有一段的屏不留空位：lr 被收敛成整屏，全部单屏时回退旧顺序路线
    assert started.groups == []
    assert started.layout == "single"
    assert started.group_size == 1
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_start_marks_mixed_only_when_multi_screens_differ(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    started = manager.start(
        clips=[video_compose.VideoComposeClip(kind="import", ref="vi_1") for _ in range(4)],
        resolution="1280x720",
        fps="30",
        groups=[
            {"size": 2, "layout": "lr"},
            {"size": 2, "layout": "tb"},
        ],
        output_dir=str(tmp_path / "out"),
    )

    assert started.layout == "mixed"
    # 屏大小一致（都是 2 段），只是排版方向不同
    assert started.group_size == 2
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_start_rejects_groups_that_do_not_match_clips(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")
    clips = [
        video_compose.VideoComposeClip(kind="import", ref="vi_1"),
        video_compose.VideoComposeClip(kind="import", ref="vi_1"),
    ]

    with pytest.raises(VideoComposeError):
        manager.start(
            clips=clips,
            groups=[{"size": 1, "layout": "single"}],
            output_dir=str(tmp_path / "out"),
        )
    with pytest.raises(VideoComposeError):
        manager.start(
            clips=clips,
            groups=[{"size": 3, "layout": "lr"}, {"size": 1, "layout": "single"}],
            output_dir=str(tmp_path / "out"),
        )
    with pytest.raises(VideoComposeError):
        manager.start(
            clips=clips,
            groups=[{"size": 2, "layout": "diagonal"}],
            output_dir=str(tmp_path / "out"),
        )
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_compose_layout_uses_each_screen_geometry(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    segment_calls: list[Dict[str, Any]] = []
    group_calls: list[Dict[str, Any]] = []
    concat_paths: list[list[Path]] = []

    monkeypatch.setattr(manager, "_touch_progress", lambda *args, **kwargs: None)
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(
        video_compose, "ffmpeg_path", lambda: "ffmpeg"
    )
    monkeypatch.setattr(
        video_compose, "encoder_args", lambda name: ["-c:v", name]
    )

    def fake_segment(task, clip, output, width=None, height=None, normalize=None):
        segment_calls.append(
            {"name": output.name, "width": width, "height": height}
        )
        return ["ffmpeg", "segment"]

    async def fake_run(task, cmd, expected, progress=None):
        if cmd[:2] == ["ffmpeg", "segment"]:
            target = Path(
                str(task["tmp_dir"])
            ) / segment_calls[len(segment_calls) - 1]["name"]
            target.write_bytes(b"x")
        elif cmd and cmd[0] == "group":
            Path(str(cmd[1])).write_bytes(b"x")

    def fake_group(task, group, index, cols, rows, cell_width, cell_height):
        group_calls.append(
            {
                "size": len(group),
                "cols": cols,
                "rows": rows,
                "cell": (cell_width, cell_height),
            }
        )
        target = Path(str(task["tmp_dir"])) / f"group_{index:03d}.mp4"
        return ["group", str(target)], target, 2.0

    def fake_concat(task, paths):
        concat_paths.append(list(paths))
        listing = Path(str(task["tmp_dir"])) / "concat.txt"
        listing.write_text("", encoding="utf-8")
        return listing

    async def fake_finalize(task, part):
        return None

    monkeypatch.setattr(manager, "_run_ffmpeg", fake_run)
    monkeypatch.setattr(manager, "_segment_command", fake_segment)
    monkeypatch.setattr(manager, "_group_command", fake_group)
    monkeypatch.setattr(manager, "_concat_list", fake_concat)
    monkeypatch.setattr(manager, "_finalize", fake_finalize)

    task = _layout_task(
        tmp_path,
        layout="mixed",
        width=1272,
        height=720,
        duration=4.0,
        groups=[
            {"size": 2, "layout": "lr"},
            {"size": 1, "layout": "single"},
        ],
        clips=[_clip(0, 2.0), _clip(0, 1.0), _clip(0, 1.5)],
        part_path=str(tmp_path / "out.part.mp4"),
    )

    await manager._compose_layout(task)

    # 前两段按左右分屏的格子转码，第三段按整屏转码
    assert segment_calls == [
        {"name": "seg_000_00.mp4", "width": 636, "height": 720},
        {"name": "seg_000_01.mp4", "width": 636, "height": 720},
        {"name": "seg_001_00.mp4", "width": 1272, "height": 720},
    ]
    assert group_calls == [
        {"size": 2, "cols": 2, "rows": 1, "cell": (636, 720)},
        {"size": 1, "cols": 1, "rows": 1, "cell": (1272, 720)},
    ]
    assert [path.name for path in concat_paths[0]] == [
        "group_000.mp4",
        "group_001.mp4",
    ]


@pytest.mark.asyncio
async def test_start_sequence_cell_order_sums_group_duration(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=5.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    started = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=3.0),
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=1.5),
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=2.0),
        ],
        layout="lr",
        cell_order="sequence",
        resolution="1280x720",
        fps="30",
        output_dir=str(tmp_path / "out"),
    )

    # 依次播放：左右屏 3 + 1.5 = 4.5，末尾单段屏 2.0，合计 6.5（不是同时播的 5.0）
    assert started.cell_order == "sequence"
    assert started.duration == pytest.approx(6.5)
    assert started.plan.cell_order == "sequence"
    stored = manager._tasks[started.id]
    assert stored["cell_order"] == "sequence"
    assert stored["plan"]["cell_order"] == "sequence"
    await asyncio.sleep(0)


def test_public_defaults_layout_fields_for_legacy_tasks(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    manager._tasks["vc_old"] = {
        "id": "vc_old",
        "status": "completed",
        "title": "旧任务",
        "filename": "旧任务.mp4",
        "clip_count": 2,
        "duration": 4.0,
        "width": 640,
        "height": 360,
        "fps": 30.0,
        "mode": "auto",
        "actual_mode": "copy",
        "normalize_audio": True,
        "plan": {"clips": []},
        "created_at": "2026-01-01T00:00:00",
    }

    public = manager._public(manager._tasks["vc_old"])

    assert public.layout == "single"
    assert public.group_align == "pad"
    assert public.audio_mix == "first"
    assert public.fit == "contain"
    assert public.cell_order == "together"
    assert public.group_size == 1
    assert public.group_count == 0


def test_public_keeps_cover_fit(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    manager._tasks["vc_cover"] = {
        "id": "vc_cover",
        "status": "completed",
        "fit": "cover",
        "plan": {"clips": []},
        "created_at": "2026-01-01T00:00:00",
    }

    public = manager._public(manager._tasks["vc_cover"])

    assert public.fit == "cover"


def test_public_keeps_blur_fit(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    manager._tasks["vc_blur"] = {
        "id": "vc_blur",
        "status": "completed",
        "fit": "blur",
        "plan": {"clips": []},
        "created_at": "2026-01-01T00:00:00",
    }

    public = manager._public(manager._tasks["vc_blur"])

    assert public.fit == "blur"
