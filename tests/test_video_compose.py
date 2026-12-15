# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频生成：选路、任务生命周期、输出目录、本机导入与素材库联动。"""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict

import pytest

import paths
from api.routers import library as library_router
from api.services import video_compose
from api.services.video_compose import (
    RESTART_INTERRUPTED,
    VideoComposeError,
    VideoComposeManager,
    video_compose_manager,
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


def _clip(**overrides: Any) -> Dict[str, Any]:
    clip: Dict[str, Any] = {
        "kind": "import",
        "ref": "vi_1",
        "title": "片段",
        "source": "local",
        "path": "clip.mp4",
        "start": 0.0,
        "end": 2.0,
        "duration": 2.0,
        "info": _info(),
    }
    clip.update(overrides)
    return clip


def _task(task_id: str = "vc_1", **overrides: Any) -> Dict[str, Any]:
    task: Dict[str, Any] = {
        "id": task_id,
        "status": "completed",
        "stage": "",
        "stage_index": 0,
        "stage_total": 1,
        "progress": 100,
        "title": "成品",
        "filename": "成品.mp4",
        "clip_count": 1,
        "duration": 2.0,
        "width": 640,
        "height": 360,
        "fps": 30.0,
        "mode": "auto",
        "actual_mode": "copy",
        "normalize_audio": True,
        "output_dir": "data/video_compose",
        "output_path": "",
        "output_size": 1024,
        "error": None,
        "plan": {"clips": [], "mode": "auto", "resolution": "source", "fps": "source"},
        "created_at": "2026-11-12T10:00:00",
        "finished_at": "2026-11-12T10:00:02",
    }
    task.update(overrides)
    return task


def _has_ffmpeg() -> bool:
    return bool(video_compose.ffmpeg_path() and video_compose.ffprobe_path())


# ---------------------------------------------------------------------- 选路


def test_can_copy_when_specs_match_without_trim_or_normalize(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    task = {"normalize_audio": False, "clips": [_clip(), _clip(ref="vi_2")]}

    assert manager._can_copy(task) is True


def test_can_copy_rejects_trim_mismatch_and_normalize(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    assert manager._can_copy(
        {"normalize_audio": False, "clips": [_clip(start=0.5)]}
    ) is False
    assert manager._can_copy(
        {"normalize_audio": False, "clips": [_clip(end=1.5)]}
    ) is False
    assert manager._can_copy(
        {"normalize_audio": True, "clips": [_clip(), _clip(ref="vi_2")]}
    ) is False
    assert manager._can_copy(
        {
            "normalize_audio": False,
            "clips": [_clip(), _clip(ref="vi_2", info=_info(width=1280))],
        }
    ) is False
    assert manager._can_copy(
        {
            "normalize_audio": False,
            "clips": [
                _clip(),
                _clip(ref="vi_2", info=_info(has_audio=False, acodec="")),
            ],
        }
    ) is False


def test_can_copy_ignores_normalize_when_clips_have_no_audio(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    silent = _info(has_audio=False, acodec="", sample_rate=0, channels=0)

    task = {"normalize_audio": True, "clips": [_clip(info=silent), _clip(ref="vi_2", info=silent)]}

    assert manager._can_copy(task) is True


def test_can_copy_rejects_contain_when_target_size_differs(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    base = {"normalize_audio": False, "clips": [_clip()], "fit": "contain"}

    # 规格一致：直接拼接与完整显示等价
    assert manager._can_copy({**base, "width": 640, "height": 360}) is True
    # 完整显示必须等比缩放并补黑边，规格不一致只能转码
    assert manager._can_copy({**base, "width": 1920, "height": 1080}) is False
    # 铺满裁切沿用原有路线（单屏同规格素材不强制转码）
    assert manager._can_copy(
        {**base, "fit": "cover", "width": 1920, "height": 1080}
    ) is True


# ---------------------------------------------------------------------- 命名


def test_safe_filename_sanitizes_and_adds_extension(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    assert manager._safe_filename("旅行:合集/01?*") == "旅行_合集_01__.mp4"
    assert manager._safe_filename("合集.MP4") == "合集.MP4"
    assert manager._safe_filename("CON") == "_CON.mp4"
    assert manager._safe_filename("   ").startswith("合成视频_")


def test_unique_output_appends_index(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    target = tmp_path / "out"
    target.mkdir()
    (target / "成品.mp4").write_bytes(b"x")
    (target / "成品 (1).mp4").write_bytes(b"x")

    picked = manager._unique_output(target, "成品.mp4")

    assert picked.name == "成品 (2).mp4"


# ---------------------------------------------------------------------- 路径


def test_resolve_relative_accepts_data_home_and_rejects_escape(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = paths.DATA_HOME / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00" * 8)

    assert manager._resolve_relative("data/downloads/dy/clip.mp4") == source.resolve()

    for raw in ("../../etc/passwd", str(source), "C:/windows/win.ini"):
        with pytest.raises(VideoComposeError) as excinfo:
            manager._resolve_relative(raw)
        assert excinfo.value.status_code == 403

    with pytest.raises(VideoComposeError) as excinfo:
        manager._resolve_relative("data/downloads/dy/lost.mp4")
    assert excinfo.value.status_code == 404


def test_display_path_keeps_external_dirs_absolute(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    inside = paths.DATA_HOME / "data" / "video_compose" / "a.mp4"
    outside_data = paths.DATA_HOME / "video_out" / "b.mp4"
    outside_home = tmp_path / "other" / "c.mp4"

    assert manager._display_path(inside) == "data/video_compose/a.mp4"
    assert Path(manager._display_path(outside_data)).is_absolute()
    assert manager._display_path(outside_data).endswith("video_out/b.mp4")
    assert Path(manager._display_path(outside_home)).is_absolute()
    assert manager._display_path(outside_home).endswith("other/c.mp4")


# ---------------------------------------------------------------------- 设置


def test_settings_default_and_persisted_output_dir(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    default = manager.get_settings()
    assert Path(default.output_dir) == paths.DATA_DIR / "video_compose"
    assert Path(default.default_output_dir) == paths.DATA_DIR / "video_compose"

    custom = tmp_path / "我的成品"
    saved = manager.save_settings(str(custom))

    assert Path(saved.output_dir) == custom.resolve()
    assert custom.is_dir()
    persisted = json.loads(
        (paths.RUNTIME_DIR / "video_compose_settings.json").read_text(encoding="utf-8")
    )
    assert persisted["output_dir"] == str(custom.resolve())

    occupied = tmp_path / "not-a-dir"
    occupied.write_bytes(b"x")
    with pytest.raises(VideoComposeError) as excinfo:
        manager.save_settings(str(occupied))
    assert "文件" in excinfo.value.message

    with pytest.raises(VideoComposeError):
        manager.save_settings("   ")


# ---------------------------------------------------------------------- 导入


def test_scan_folder_registers_videos_and_cleans_stale(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    folder = tmp_path / "素材"
    folder.mkdir()
    (folder / "a.mp4").write_bytes(b"a")
    (folder / "b.MOV").write_bytes(b"b")
    (folder / "note.txt").write_text("x", encoding="utf-8")
    manager._probe = lambda path: _info(size=path.stat().st_size)

    stale = tmp_path / "gone.mp4"
    manager._save_imports(
        {"vi_stale": {"id": "vi_stale", "path": str(stale)},}
    )

    result = manager.scan_folder(str(folder))

    assert result.total == 2
    assert {item.title for item in result.files} == {"a", "b"}
    assert all(item.kind == "import" and item.source == "local" for item in result.files)
    recorded = manager._load_imports()
    assert len(recorded) == 2
    assert "vi_stale" not in recorded

    again = manager.scan_folder(str(folder))
    assert len(manager._load_imports()) == 2
    assert again.total == 2

    with pytest.raises(VideoComposeError) as excinfo:
        manager.scan_folder(str(tmp_path / "missing"))
    assert excinfo.value.status_code == 404

    with pytest.raises(VideoComposeError):
        manager.scan_folder("  ")


def test_list_clips_merges_library_and_imports(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    video_path = paths.DATA_HOME / "data" / "downloads" / "dy" / "旅行.mp4"
    video_path.parent.mkdir(parents=True)
    video_path.write_bytes(b"v")
    imported = tmp_path / "素材" / "花絮.mp4"
    imported.parent.mkdir()
    imported.write_bytes(b"i")
    composed = paths.DATA_HOME / "data" / "video_compose" / "成片.mp4"
    composed.parent.mkdir(parents=True)
    composed.write_bytes(b"c")
    manager._save_imports(
        {manager._import_id(imported): {"id": manager._import_id(imported), "path": str(imported)}}
    )
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [
            {
                "id": "dy_1",
                "type": "video",
                "source": "social",
                "title": "旅行",
                "platform_label": "抖音",
                "author": "小王在旅行",
                "local": True,
                "local_path": "data/downloads/dy/旅行.mp4",
                "size": 10,
            },
            {"id": "xhs_1", "type": "gallery", "title": "图文", "local": True, "local_path": "data/x.jpg"},
            {"id": "dy_2", "type": "video", "title": "没落盘", "local": False, "local_path": ""},
            {
                "id": "compose:vc_1",
                "type": "video",
                "source": "compose",
                "title": "成片",
                "platform_label": "视频生成",
                "local": True,
                "local_path": "data/video_compose/成片.mp4",
                "size": 20,
            },
        ],
    )
    from api.services import media_specs

    monkeypatch.setattr(
        media_specs, "spec_for", lambda path: _info(size=path.stat().st_size, duration=3.0)
    )
    monkeypatch.setattr(media_specs, "schedule", lambda path, **kwargs: None)

    everything = manager.list_clips("all", "")
    assert everything.total == 3
    assert everything.counts == {
        "all": 3,
        "video": 0,
        "social": 1,
        "web": 0,
        "local": 1,
        "compose": 1,
        "other": 0,
    }

    social = manager.list_clips("social", "")
    assert [item.id for item in social.items] == ["dy_1"]
    assert social.items[0].source == "social"
    assert social.items[0].duration == 3.0

    composed_only = manager.list_clips("compose", "")
    assert [item.id for item in composed_only.items] == ["compose:vc_1"]
    assert composed_only.items[0].platform_label == "视频生成"

    keyword = manager.list_clips("all", "花")
    assert [item.title for item in keyword.items] == ["花絮"]

    by_author = manager.list_clips("all", "小王")
    assert [item.id for item in by_author.items] == ["dy_1"]
    assert by_author.items[0].author == "小王在旅行"


def test_list_clips_skips_hidden_materials(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    visible = paths.DATA_HOME / "data" / "downloads" / "dy" / "可见.mp4"
    hidden = paths.DATA_HOME / "data" / "video_compose" / "已隐藏.mp4"
    for path in (visible, hidden):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"v")
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [
            {
                "id": "dy_1",
                "type": "video",
                "source": "social",
                "title": "可见",
                "local": True,
                "local_path": "data/downloads/dy/可见.mp4",
                "size": 1,
            },
            {
                "id": "compose:vc_9",
                "type": "video",
                "source": "compose",
                "title": "已隐藏",
                "local": True,
                "local_path": "data/video_compose/已隐藏.mp4",
                "size": 1,
            },
        ],
    )
    # 素材库里隐藏的成品不能继续出现在合成台候选里
    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: {"compose:vc_9"})
    manager._probe = lambda path: _info(size=path.stat().st_size)

    result = manager.list_clips("all", "")
    assert [item.id for item in result.items] == ["dy_1"]
    assert result.counts["all"] == 1
    assert result.total == 1


def _material_rows(count: int, media: Path) -> list[dict]:
    """造 ``count`` 条已落盘的抖音素材，用来量「探测次数」。

    带上递减的 ``collected_at``：顺序现在跟素材库一致（最新整理在前），
    没有时间戳时会退回按 id 字典序，``dy_10`` 会挤到 ``dy_2`` 前面。
    """
    rows: list[dict] = []
    for index in range(count):
        path = media / f"clip_{index:02d}.mp4"
        path.write_bytes(b"v")
        rows.append(
            {
                "id": f"dy_{index}",
                "type": "video",
                "source": "social",
                "title": f"素材 {index:02d}",
                "platform_label": "抖音",
                "local": True,
                "local_path": path.relative_to(paths.DATA_HOME).as_posix(),
                "size": 10,
                "collected_at": 10_000 - index,
            }
        )
    return rows


def test_list_clips_filters_before_probing(monkeypatch, tmp_path):
    """切分类 / 输关键词时只排队当前页，请求路径上不再起 ffprobe。

    1500+ 条素材时「先全量 ffprobe 再过滤」就是那个几十秒的加载中：
    这里用「排进后台队列的文件名」把顺序守住。
    """
    manager = _manager(monkeypatch, tmp_path)
    media = paths.DATA_HOME / "data" / "downloads" / "dy"
    media.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(library_router, "collect_materials", lambda: _material_rows(30, media))

    from api.services import media_specs

    scheduled: list[str] = []

    def fake_probe(path: Path) -> Dict[str, Any]:  # 列表路径若调用即为回归
        raise AssertionError("list_clips 不允许在请求路径里执行 ffprobe")

    manager._probe = fake_probe
    monkeypatch.setattr(media_specs, "spec_for", lambda path: {})
    monkeypatch.setattr(
        media_specs, "schedule", lambda path, **kwargs: scheduled.append(Path(path).name)
    )

    page = manager.list_clips("social", "", limit=10)
    assert page.total == 30
    assert len(page.items) == 10
    assert page.has_more is True
    assert len(scheduled) == 10

    # 关键词命中的只有一条：只多排这一条
    keyword = manager.list_clips("social", "素材 29", limit=10)
    assert [item.title for item in keyword.items] == ["素材 29"]
    assert len(scheduled) == 11


def test_list_clips_paginates_without_repeating(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    media = paths.DATA_HOME / "data" / "downloads" / "dy"
    media.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(library_router, "collect_materials", lambda: _material_rows(25, media))
    manager._probe = lambda path: _info(duration=2.0)

    first = manager.list_clips("all", "", limit=10, offset=0)
    assert [item.title for item in first.items] == [f"素材 {i:02d}" for i in range(10)]
    assert first.offset == 0 and first.has_more is True

    second = manager.list_clips("all", "", limit=10, offset=10)
    assert second.offset == 10 and second.has_more is True
    assert second.items[0].title == "素材 10"
    assert not set(item.id for item in first.items) & set(item.id for item in second.items)

    last = manager.list_clips("all", "", limit=10, offset=20)
    assert last.total == 25
    assert len(last.items) == 5
    assert last.has_more is False

    # limit=0 仍然是不分页的全量语义，脚本与旧调用不受影响
    everything = manager.list_clips("all", "", limit=0)
    assert len(everything.items) == 25
    assert everything.has_more is False


def _series_rows(media: Path) -> list[dict]:
    """一部两季的短剧 + 一部未标季的剧 + 一条社交作品（标题里也有「第一集」）。"""
    rows = [
        ("ep1", "持械入宋：第一季-第1集", 1, 100),
        ("ep2", "持械入宋：第一季-第2集", 2, 100),
        ("ep3", "持械入宋：第一季-第3集", 3, 100),
        ("ep4", "持械入宋：第二季-第1集", 1, 200),
        ("ep5", "持械入宋：第二季-第3集", 3, 200),
        ("solo", "某剧-第5集", 5, 300),
    ]
    result: list[dict] = []
    for key, title, episode, collected in rows:
        path = media / f"{key}.mp4"
        path.write_bytes(b"v")
        result.append(
            {
                "id": key,
                "type": "video",
                "source": "video",
                "title": title,
                "platform_label": "红果短剧",
                "local": True,
                "local_path": path.relative_to(paths.DATA_HOME).as_posix(),
                "size": 10,
                "collected_at": collected,
                "episode_index": episode,
            }
        )
    # 社交作品没有 episode_index：标题里的「第一集」不能把它并进剧集
    social = media / "social.mp4"
    social.write_bytes(b"v")
    result.append(
        {
            "id": "social",
            "type": "video",
            "source": "social",
            "title": "<猪仔>缅北第一集，入局 弟弟为了拯救姐姐入局",
            "platform_label": "抖音",
            "local": True,
            "local_path": social.relative_to(paths.DATA_HOME).as_posix(),
            "size": 10,
            "collected_at": 999,
        }
    )
    return result


def test_series_fields_split_season_and_episode_from_title():
    key, name, season, episode = video_compose._series_fields("持械入宋：第二季-第3集", 3)
    assert key == "series::持械入宋"
    assert name == "持械入宋"
    assert season == 2
    assert episode == 3

    # 没有 episode_index 就不是剧集：社交作品的标题里也常有「第一集」
    assert video_compose._series_fields("缅北第一集，入局", None) == ("", "", 0, 0)
    # 未标季的散集：季号记 0，剧名去掉集号
    assert video_compose._series_fields("某剧-第5集", 5)[1:] == ("某剧", 0, 5)
    # 中文数字季号
    assert video_compose._series_fields("末哥超凡公路第九季-第3集", 3)[1:] == (
        "末哥超凡公路",
        9,
        3,
    )


def test_list_clips_exposes_series_and_filters_by_season(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    media = paths.DATA_HOME / "data" / "downloads" / "video"
    media.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(library_router, "collect_materials", lambda: _series_rows(media))
    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: set())
    manager._probe = lambda path: _info(duration=60.0)

    page = manager.list_clips("all", "")
    by_id = {item.id: item for item in page.items}
    assert by_id["ep4"].series_key == "series::持械入宋"
    assert by_id["ep4"].series_name == "持械入宋"
    assert by_id["ep4"].season_no == 2
    assert by_id["ep4"].episode_no == 1
    assert by_id["solo"].series_key == "series::某剧"
    assert by_id["social"].series_key == ""

    season = manager.list_clips("all", "", limit=2000, series="series::持械入宋", season=2)
    assert [item.id for item in season.items] == ["ep4", "ep5"]
    assert [item.episode_no for item in season.items] == [1, 3]

    first = manager.list_clips("all", "", limit=2000, series="series::持械入宋", season=1)
    assert [item.id for item in first.items] == ["ep1", "ep2", "ep3"]

    loose = manager.list_clips("all", "", limit=2000, series="series::某剧", season=0)
    assert [item.id for item in loose.items] == ["solo"]


def test_list_series_groups_seasons_and_reports_missing(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    media = paths.DATA_HOME / "data" / "downloads" / "video"
    media.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(library_router, "collect_materials", lambda: _series_rows(media))
    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: set())

    summary = manager.list_series()

    # 单集且没标季的「某剧」不算一部剧，和社交作品一样计入 loose
    assert [item.name for item in summary.series] == ["持械入宋"]
    assert summary.loose == 2

    drama = next(item for item in summary.series if item.name == "持械入宋")
    assert drama.key == "series::持械入宋"
    assert drama.count == 5
    assert drama.loose is False
    assert [season.season for season in drama.seasons] == [1, 2]
    first, second = drama.seasons
    assert (first.count, first.episode_min, first.episode_max, first.missing) == (3, 1, 3, [])
    # 第二季缺第 2 集
    assert (second.count, second.episode_min, second.episode_max, second.missing) == (
        2,
        1,
        3,
        [2],
    )
    assert "series::某剧" not in {item.key for item in summary.series}


def test_list_series_skips_materials_without_files(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    media = paths.DATA_HOME / "data" / "downloads" / "video"
    media.mkdir(parents=True, exist_ok=True)
    rows = _series_rows(media)
    missing = media / "gone.mp4"
    rows.append(
        {
            "id": "gone",
            "type": "video",
            "source": "video",
            "title": "失踪剧-第1集",
            "local": True,
            "local_path": missing.relative_to(paths.DATA_HOME).as_posix(),
            "size": 10,
            "collected_at": 1,
            "episode_index": 1,
        }
    )
    monkeypatch.setattr(library_router, "collect_materials", lambda: rows)
    monkeypatch.setattr(library_router, "hidden_material_ids", lambda: set())

    summary = manager.list_series()
    assert "series::失踪剧" not in {item.key for item in summary.series}


def test_probe_cache_survives_restart(monkeypatch, tmp_path):
    """探测结果要落盘：不然每次重启都得把全部素材重新 ffprobe 一遍。"""
    manager = _manager(monkeypatch, tmp_path)
    video = paths.DATA_HOME / "data" / "downloads" / "dy" / "缓存.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"v")
    stat = video.stat()
    key = str(video.resolve())
    manager._probes[key] = (int(stat.st_mtime), stat.st_size, _info(duration=4.0))
    manager._probes_dirty = True
    manager._save_probe_cache(force=True)

    payload = json.loads(
        (paths.RUNTIME_DIR / "video_compose_probes.json").read_text(encoding="utf-8")
    )
    assert payload["items"][key]["mtime"] == int(stat.st_mtime)
    assert payload["items"][key]["info"]["duration"] == 4.0

    restarted = _manager(monkeypatch, tmp_path)
    with restarted._probe_lock:
        restarted._load_probe_cache_locked()
    assert restarted._probes[key][2]["duration"] == 4.0



# ---------------------------------------------------------------------- 生命周期


def test_public_uses_display_path_and_plan(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = paths.DATA_HOME / "data" / "video_compose" / "成品.mp4"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"x")
    manager._tasks["vc_1"] = _task(output_path=str(output), plan={"mode": "auto"})

    public = manager.get_task("vc_1")

    assert public.status == "completed"
    assert public.output_path == "data/video_compose/成品.mp4"
    assert public.output_name == "成品.mp4"
    assert public.plan.mode == "auto"


def test_completed_materials_skip_missing_files(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    present = paths.DATA_HOME / "data" / "video_compose" / "有.mp4"
    present.parent.mkdir(parents=True)
    present.write_bytes(b"x")
    manager._tasks["vc_1"] = _task(
        "vc_1", output_path=str(present), output_size=1, clip_count=2
    )
    manager._tasks["vc_2"] = _task(
        "vc_2", output_path=str(present.with_name("丢失.mp4"))
    )
    manager._tasks["vc_3"] = _task(
        "vc_3", status="processing", output_path=str(present)
    )

    items = manager.completed_materials()

    assert [item["id"] for item in items] == ["vc_1"]
    assert items[0]["display_path"] == "data/video_compose/有.mp4"
    assert items[0]["file_url"] == "/api/video-compose/tasks/vc_1/file"
    assert items[0]["thumb_url"] == "/api/video-compose/tasks/vc_1/thumb"


@pytest.mark.asyncio
async def test_cancel_running_task_removes_part(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    part = tmp_path / "out" / "成品.part.mp4"
    part.parent.mkdir()
    part.write_bytes(b"\x00" * 8)
    tmp_dir = tmp_path / "tmp" / "vc_1"
    tmp_dir.mkdir(parents=True)
    manager._tasks["vc_1"] = _task(
        "vc_1",
        status="processing",
        stage="preparing",
        part_path=str(part),
        tmp_dir=str(tmp_dir),
    )

    result = await manager.cancel("vc_1")

    assert result.status == "canceled"
    assert result.error == "已取消合成"
    assert not part.exists()
    assert not tmp_dir.exists()
    assert "part_path" not in manager._tasks["vc_1"]

    finished = await manager.cancel("vc_1")
    assert finished.status == "canceled"


def test_delete_refuses_running_and_removes_completed(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = paths.DATA_HOME / "data" / "video_compose" / "成品.mp4"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"x")
    manager._tasks["vc_1"] = _task("vc_1", output_path=str(output))
    manager._tasks["vc_2"] = _task("vc_2", status="processing")

    with pytest.raises(VideoComposeError) as excinfo:
        manager.delete("vc_2")
    assert excinfo.value.status_code == 409

    manager.delete("vc_1")

    assert not output.exists()
    assert "vc_1" not in manager._tasks
    with pytest.raises(VideoComposeError) as excinfo:
        manager.get_task("vc_1")
    assert excinfo.value.status_code == 404


def test_load_recovers_completed_and_fails_interrupted(monkeypatch, tmp_path):
    runtime = tmp_path / "home" / ".runtime"
    runtime.mkdir(parents=True)
    data = tmp_path / "home" / "data"
    data.mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path / "home")
    monkeypatch.setattr(paths, "DATA_DIR", data)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)

    finished = data / "video_compose" / "已完成.mp4"
    finished.parent.mkdir(parents=True)
    finished.write_bytes(b"done")
    stale_tmp = runtime / "tmp" / "vc_2"
    stale_tmp.mkdir(parents=True)

    payload = [
        _task(
            "vc_1",
            status="processing",
            progress=50,
            output_path=str(finished),
            output_size=None,
        ),
        _task(
            "vc_2",
            status="queued",
            progress=0,
            output_path=str(finished.with_name("中断.mp4")),
            tmp_dir=str(stale_tmp),
        ),
        _task("vc_3", status="completed", output_path=str(finished)),
    ]
    (runtime / "video_compose_tasks.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    manager = VideoComposeManager()

    assert manager._tasks["vc_1"]["status"] == "completed"
    assert manager._tasks["vc_1"]["progress"] == 100
    assert manager._tasks["vc_1"]["output_size"] == 4
    assert manager._tasks["vc_2"]["status"] == "failed"
    assert manager._tasks["vc_2"]["error"] == RESTART_INTERRUPTED
    assert not stale_tmp.exists()
    assert manager._tasks["vc_3"]["status"] == "completed"


@pytest.mark.asyncio
async def test_start_clamps_trim_and_records_plan(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "素材" / "clip.mp4"
    source.parent.mkdir()
    source.write_bytes(b"x")
    manager._save_imports(
        {"vi_1": {"id": "vi_1", "path": str(source)}}
    )
    manager._probe = lambda path: _info(duration=2.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    started = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0.2, end=1.4),
            video_compose.VideoComposeClip(kind="import", ref="vi_1", start=0, end=99),
        ],
        filename="合集",
        resolution="320x240",
        fps="24",
        normalize_audio=True,
        output_dir=str(tmp_path / "out"),
    )

    assert started.filename == "合集.mp4"
    assert started.clip_count == 2
    assert started.duration == pytest.approx(1.2 + 2.0)
    assert started.width == 320 and started.height == 240
    assert started.plan.clips[0].start == 0.2
    assert started.plan.clips[0].end == 1.4
    assert started.plan.clips[1].end == 2.0
    assert Path(started.output_dir).is_absolute()
    assert Path(started.output_path).parent.resolve() == (tmp_path / "out").resolve()
    assert started.plan.output_dir == str((tmp_path / "out").resolve())
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_start_rejects_bad_ranges_and_over_limit(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x")
    manager._save_imports({"vi_1": {"id": "vi_1", "path": str(source)}})
    manager._probe = lambda path: _info(duration=2.0)

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    with pytest.raises(VideoComposeError):
        manager.start(
            clips=[video_compose.VideoComposeClip(kind="import", ref="vi_1", start=1.5, end=1.52)],
            output_dir=str(tmp_path / "out"),
        )

    too_many = [
        video_compose.VideoComposeClip(kind="import", ref="vi_1")
        for _ in range(video_compose.MAX_CLIPS + 1)
    ]
    with pytest.raises(VideoComposeError):
        manager.start(clips=too_many, output_dir=str(tmp_path / "out"))

    with pytest.raises(VideoComposeError) as excinfo:
        manager.start(
            clips=[video_compose.VideoComposeClip(kind="import", ref="vi_1")],
            resolution="10x10",
            output_dir=str(tmp_path / "out"),
        )
    assert "分辨率" in excinfo.value.message


# ---------------------------------------------------------------------- 素材库


def test_library_source_list_contains_compose():
    assert "compose" in library_router.SOURCES
    assert library_router.SOURCE_LABELS["compose"] == "视频生成"


def test_library_compose_materials_follow_completed_tasks(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = paths.DATA_HOME / "data" / "video_compose" / "成品.mp4"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"final")
    monkeypatch.setattr(
        video_compose_manager,
        "_tasks",
        {
            "vc_1": _task(
                "vc_1", output_path=str(output), output_size=5, clip_count=3, duration=9.5
            ),
            "vc_2": _task("vc_2", output_path=str(output.with_name("丢失.mp4"))),
        },
    )

    items = library_router._compose_materials()

    assert len(items) == 1
    item = items[0]
    assert item["id"] == "compose:vc_1"
    assert item["source"] == "compose"
    assert item["type"] == "video"
    assert item["title"] == "成品"
    assert item["local_path"] == "data/video_compose/成品.mp4"
    assert item["ref"]["kind"] == "compose"
    assert item["ref"]["id"] == "vc_1"
    assert item["ref"]["clips"] == 3
    assert item["ref"]["file_url"] == "/api/video-compose/tasks/vc_1/file"
    assert item["cover"] == "/api/video-compose/tasks/vc_1/thumb"


def test_router_exposes_video_compose_endpoints():
    from api.routers.video_compose import router

    routes = {route.path for route in router.routes}

    assert routes == {
        "/video-compose/clips",
        "/video-compose/clip-series",
        "/video-compose/clip-file",
        "/video-compose/clip-thumb",
        "/video-compose/watermark-images",
        "/video-compose/watermark-images/{image_id}",
        "/video-compose/watermark-fonts",
        "/video-compose/watermark-fonts/{font_id}/file",
        "/video-compose/bgm-audio",
        "/video-compose/bgm-from-path",
        "/video-compose/clip-images",
        "/video-compose/clip-images/{image_id}",
        "/video-compose/imports/scan",
        "/video-compose/settings",
        "/video-compose/folders",
        "/video-compose/reveal",
        "/video-compose/tasks",
        "/video-compose/tasks/{task_id}",
        "/video-compose/tasks/{task_id}/cancel",
        "/video-compose/tasks/{task_id}/file",
        "/video-compose/tasks/{task_id}/thumb",
    }


# ---------------------------------------------------------------------- 实跑


async def _wait_finished(manager: VideoComposeManager, task_id: str, timeout: float = 90.0) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = manager._tasks[task_id]
        if task["status"] in ("completed", "failed", "canceled"):
            return task
        await asyncio.sleep(0.1)
    raise AssertionError(f"合成任务 {task_id} 超时未结束")


def _make_video(path: Path, seconds: float = 1.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        video_compose.ffmpeg_path(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={seconds}:size=160x120:rate=15",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={seconds}",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要 ffmpeg/ffprobe")
@pytest.mark.asyncio
async def test_compose_transcodes_to_requested_specs(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    first = tmp_path / "素材" / "一.mp4"
    second = tmp_path / "素材" / "二.mp4"
    _make_video(first)
    _make_video(second)
    manager._save_imports(
        {
            "vi_1": {"id": "vi_1", "path": str(first)},
            "vi_2": {"id": "vi_2", "path": str(second)},
        }
    )

    task = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1"),
            video_compose.VideoComposeClip(kind="import", ref="vi_2", start=0.1, end=0.9),
        ],
        filename="统一规格",
        resolution="320x240",
        fps="24",
        normalize_audio=True,
        output_dir=str(tmp_path / "out"),
    )
    finished = await _wait_finished(manager, task.id)

    assert finished["status"] == "completed", finished.get("error")
    assert finished["actual_mode"] == "transcode"
    output = Path(finished["output_path"])
    assert output.is_file() and output.stat().st_size > 0
    info = manager._probe(output)
    assert (info["width"], info["height"]) == (320, 240)
    assert info["fps"] == pytest.approx(24, abs=1.5)
    assert 1.6 <= info["duration"] <= 2.4
    assert not Path(finished["output_path"]).with_name(f"{output.stem}.part.mp4").exists()
    assert not (tmp_path / "out" / ".video_compose_tmp" / task.id).exists()
    assert not (tmp_path / "out" / ".video_compose_tmp").exists()


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要 ffmpeg/ffprobe")
@pytest.mark.asyncio
async def test_compose_copies_when_everything_matches(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    first = tmp_path / "素材" / "一.mp4"
    second = tmp_path / "素材" / "二.mp4"
    _make_video(first)
    _make_video(second)
    manager._save_imports(
        {
            "vi_1": {"id": "vi_1", "path": str(first)},
            "vi_2": {"id": "vi_2", "path": str(second)},
        }
    )

    task = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1"),
            video_compose.VideoComposeClip(kind="import", ref="vi_2"),
        ],
        filename="直接拼接",
        normalize_audio=False,
        output_dir=str(tmp_path / "out"),
    )
    finished = await _wait_finished(manager, task.id)

    assert finished["status"] == "completed", finished.get("error")
    assert finished["actual_mode"] == "copy"
    output = Path(finished["output_path"])
    assert output.is_file() and output.stat().st_size > 0
    assert 1.7 <= manager._probe(output)["duration"] <= 2.4
    assert not (tmp_path / "out" / ".video_compose_tmp").exists()


def test_watermark_xy_keeps_stamp_inside_frame():
    frame = (1920, 1080)
    stamp = (200, 80)
    margin = max(8, round(min(frame) * 0.02))
    assert video_compose._watermark_xy("br", frame, stamp) == (
        1920 - 200 - margin,
        1080 - 80 - margin,
    )
    assert video_compose._watermark_xy("tl", frame, stamp) == (margin, margin)
    assert video_compose._watermark_xy("mc", frame, stamp) == (
        (1920 - 200) // 2,
        (1080 - 80) // 2,
    )
    # 水印比画面还大时不出现负坐标（ffmpeg 对负 overlay 会裁掉）
    assert video_compose._watermark_xy("br", (100, 100), (300, 300)) == (0, 0)


def test_watermark_schema_needs_real_content():
    from api.schemas.video_compose import VideoComposeWatermark

    assert not VideoComposeWatermark(type="text", text="   ").active()
    assert not VideoComposeWatermark(type="image").active()
    assert VideoComposeWatermark(type="text", text="MediaCrawler").active()
    assert VideoComposeWatermark(type="image", image_id="abc12345").active()


def test_save_watermark_image_normalizes_and_dedupes(monkeypatch, tmp_path):
    from PIL import Image

    manager = _manager(monkeypatch, tmp_path)
    buffer = tmp_path / "来源.jpg"
    Image.new("RGB", (64, 32), (255, 0, 0)).save(buffer, "JPEG")
    payload = buffer.read_bytes()

    first = manager.save_watermark_image(payload)
    second = manager.save_watermark_image(payload)

    assert first.id == second.id
    assert (first.width, first.height) == (64, 32)
    saved = manager.watermark_image_file(first.id)
    assert saved.is_file() and saved.suffix == ".png"
    with Image.open(saved) as picture:
        assert picture.mode == "RGBA"

    with pytest.raises(VideoComposeError):
        manager.save_watermark_image(b"")
    with pytest.raises(VideoComposeError):
        manager.save_watermark_image(b"\xff" * 32)


def test_save_watermark_image_rejects_oversized_payload(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    with pytest.raises(VideoComposeError):
        manager.save_watermark_image(b"\x00" * (video_compose.MAX_WATERMARK_BYTES + 1))


def test_watermark_schema_accepts_icon_and_style():
    from pydantic import ValidationError

    from api.schemas.video_compose import VideoComposeWatermark

    # 只有图标也算有效水印
    assert VideoComposeWatermark(type="text", text="", icon_id="abc12345").active()
    spec = VideoComposeWatermark(
        type="text", text="MediaCrawler", weight="regular", color="#22ccaa",
        stroke=False, icon_id="abc12345", icon_layout="top",
    )
    assert (spec.weight, spec.color, spec.stroke, spec.icon_layout) == (
        "regular", "#22ccaa", False, "top",
    )
    assert VideoComposeWatermark().weight == "bold"
    with pytest.raises(ValidationError):
        VideoComposeWatermark(type="text", text="MediaCrawler", color="red")


def test_watermark_font_and_color_helpers():
    assert video_compose._watermark_color("#22ccaa") == (34, 204, 170)
    assert video_compose._watermark_color("#zzzzzz") == (255, 255, 255)
    font = video_compose._watermark_font(40, "bold")
    assert font is not None
    # 随包字体能在任何机器上给出同一字形（不依赖系统字体）
    assert Path(
        Path(video_compose.__file__).resolve().parents[1]
        / "assets"
        / "watermark_fonts"
        / "NotoSansSC-Bold.otf"
    ).is_file()


def _sample_font_bytes() -> bytes:
    return (
        Path(video_compose.__file__).resolve().parents[1]
        / "assets"
        / "watermark_fonts"
        / "LXGWWenKai-Regular.woff2"
    ).read_bytes()


def test_list_watermark_fonts_reports_availability(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    fonts = {font.id: font for font in manager.list_watermark_fonts().fonts}

    assert list(fonts) == ["hei", "song", "kai", "xingkai", "lishu"]
    for family in ("hei", "song", "kai"):
        assert fonts[family].kind == "builtin"
        assert fonts[family].available is True
        assert fonts[family].bold is True
    # 行楷/隶书吃系统字体，是否可用随机器变化；缺字体时必须明确置灰
    for family in ("xingkai", "lishu"):
        assert fonts[family].kind == "system"
        assert fonts[family].available == (video_compose._system_font_path(family) is not None)


def test_save_watermark_font_dedupes_and_lists(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    payload = _sample_font_bytes()

    first = manager.save_watermark_font(payload, "浪漫体.woff2")
    second = manager.save_watermark_font(payload, "另一个名字")

    assert first.id == second.id and len(first.id) == 16
    # 同内容重传沿用第一次的名字，不出现第二条
    assert first.name == second.name == "浪漫体"
    saved = manager.watermark_font_file(first.id)
    assert saved.is_file() and saved.suffix == ".woff2"

    customs = [f for f in manager.list_watermark_fonts().fonts if f.kind == "custom"]
    assert [(f.id, f.name, f.available) for f in customs] == [(first.id, "浪漫体", True)]

    with pytest.raises(VideoComposeError):
        manager.save_watermark_font(b"", "空文件")
    with pytest.raises(VideoComposeError):
        manager.save_watermark_font(b"%PDF-1.4 not-a-font", "假字体")
    with pytest.raises(VideoComposeError):
        manager.save_watermark_font(b"\x00" * (video_compose.MAX_FONT_BYTES + 1), "超大")
    with pytest.raises(VideoComposeError) as missing:
        manager.watermark_font_file("deadbeefdeadbeef")
    assert missing.value.status_code == 404


def test_watermark_font_faces_and_faux_bold(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    payload = _sample_font_bytes()
    custom = manager.save_watermark_font(payload, "导入字体")

    for family in ("hei", "song", "kai"):
        assert video_compose._watermark_font_face(family, "bold")[1] is False
    # 系统字体与导入字体只有单字面，加粗靠二次描字
    assert video_compose._watermark_font_face(custom.id, "bold")[1] is True
    assert video_compose._watermark_font_face(custom.id, "regular")[1] is False
    # 字体文件被删后渲染仍回退随包黑体，不炸整个任务
    manager.watermark_font_file(custom.id).unlink()
    fallback, _ = video_compose._watermark_font_face(custom.id, "regular")
    assert fallback is not None and fallback.name == "NotoSansSC-Regular.otf"


def test_start_rejects_missing_custom_font(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    with pytest.raises(VideoComposeError) as rejected:
        manager.start([], watermark={"type": "text", "text": "MediaCrawler", "font": "deadbeefdeadbeef"})
    assert "字体不存在" in str(rejected.value)


def test_render_watermark_uses_custom_font(monkeypatch, tmp_path):
    from PIL import Image, ImageChops

    from api.schemas.video_compose import VideoComposeWatermark

    manager = _manager(monkeypatch, tmp_path)
    custom = manager.save_watermark_font(_sample_font_bytes(), "霞鹜文楷")

    def render(font: str, target_name: str):
        target = tmp_path / target_name
        spec = VideoComposeWatermark(
            type="text", text="MediaCrawler Workbench", size=10, opacity=100, font=font, stroke=False,
        )
        manager.render_watermark(spec, (1080, 1920), target)
        return Image.open(target).convert("RGBA")

    hei = render("hei", "hei.png")
    kai_custom = render(custom.id, "custom.png")
    diff = ImageChops.difference(hei, kai_custom)
    assert diff.getbbox() is not None


def test_join_watermark_blocks_geometry():
    from PIL import Image

    icon = Image.new("RGBA", (30, 30), (0, 255, 0, 255))
    text = Image.new("RGBA", (100, 20), (255, 255, 255, 255))
    left = video_compose._join_watermark_blocks(icon, text, "left", 10)
    assert left.size == (140, 30)
    top = video_compose._join_watermark_blocks(icon, text, "top", 10)
    assert top.size == (100, 60)
    assert video_compose._join_watermark_blocks(None, text, "left", 10) is text
    assert video_compose._join_watermark_blocks(icon, None, "top", 10) is icon


def test_render_watermark_applies_style_and_icon(monkeypatch, tmp_path):
    from PIL import Image

    manager = _manager(monkeypatch, tmp_path)
    icon_payload = tmp_path / "icon.png"
    Image.new("RGBA", (40, 40), (60, 200, 90, 255)).save(icon_payload, "PNG")
    icon = manager.save_watermark_image(icon_payload.read_bytes())

    def render(**kwargs) -> tuple[int, int]:
        from api.schemas.video_compose import VideoComposeWatermark

        spec = VideoComposeWatermark(size=9, opacity=100, **kwargs)
        target = tmp_path / f"stamp_{len(list(tmp_path.glob('stamp_*')))}.png"
        manager.render_watermark(spec, (1080, 1920), target)
        with Image.open(target) as picture:
            return picture.size

    base = dict(type="text", text="MediaCrawler Workbench")
    regular = render(**base, weight="regular")
    bold = render(**base, weight="bold")
    # 字重不同，排出来的宽度必须不同（证明用的是同一族的两个字面）
    assert regular[0] != bold[0]
    stroked = render(**base, color="#ff0000")
    nostroke = render(**base, color="#ff0000", stroke=False)
    # 关描边后外框变小
    assert nostroke[1] < stroked[1]
    icon_left = render(**base, icon_id=icon.id, icon_layout="left")
    icon_top = render(**base, icon_id=icon.id, icon_layout="top")
    plain = render(**base)
    assert icon_left[0] > plain[0] and icon_left[1] == max(plain[1], 97)
    assert icon_top[1] > plain[1] and icon_top[0] == max(plain[0], 97)
    # 只有图标也能出图
    only_icon = render(type="text", text="", icon_id=icon.id)
    assert only_icon[0] > 0 and only_icon[1] > 0


def test_render_watermark_uses_requested_color(monkeypatch, tmp_path):
    from PIL import Image

    from api.schemas.video_compose import VideoComposeWatermark

    manager = _manager(monkeypatch, tmp_path)
    target = tmp_path / "red.png"
    spec = VideoComposeWatermark(
        type="text", text="MediaCrawler", size=9, opacity=100, color="#ff0000", stroke=False,
    )
    manager.render_watermark(spec, (1080, 1920), target)
    with Image.open(target) as picture:
        data = (
            picture.get_flattened_data()
            if hasattr(picture, "get_flattened_data")
            else picture.getdata()
        )
        pixels = [pixel for pixel in data if pixel[3] > 200]
    assert pixels
    reds = [p for p in pixels if p[0] > 200 and p[1] < 60 and p[2] < 60]
    assert len(reds) > len(pixels) * 0.6


def test_can_copy_refuses_watermarked_task(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    base = {
        "group_size": 1,
        "fit": "contain",
        "normalize_audio": False,
        "width": 640,
        "height": 360,
        "clips": [
            {
                "start": 0.0,
                "end": 2.0,
                "duration": 2.0,
                "info": _info(),
            }
        ],
    }
    assert manager._can_copy(dict(base)) is True
    assert manager._can_copy({**base, "watermark": {"type": "text", "text": "MediaCrawler"}}) is False


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要 ffmpeg/ffprobe")
@pytest.mark.asyncio
async def test_compose_with_watermark_reencodes_and_keeps_audio(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    first = tmp_path / "素材" / "一.mp4"
    second = tmp_path / "素材" / "二.mp4"
    _make_video(first)
    _make_video(second)
    manager._save_imports(
        {
            "vi_1": {"id": "vi_1", "path": str(first)},
            "vi_2": {"id": "vi_2", "path": str(second)},
        }
    )

    task = manager.start(
        clips=[
            video_compose.VideoComposeClip(kind="import", ref="vi_1"),
            video_compose.VideoComposeClip(kind="import", ref="vi_2"),
        ],
        filename="带水印",
        normalize_audio=False,
        watermark={
            "type": "text",
            "text": "MediaCrawler",
            "position": "br",
            "size": 12,
            "opacity": 80,
        },
        output_dir=str(tmp_path / "out"),
    )
    finished = await _wait_finished(manager, task.id)

    assert finished["status"] == "completed", finished.get("error")
    # 水印要走转码路线，不能沿用免转码的 copy 快路径
    assert finished["actual_mode"] == "transcode"
    assert finished["watermark"]["text"] == "MediaCrawler"
    output = Path(finished["output_path"])
    assert output.is_file() and output.stat().st_size > 0
    info = manager._probe(output)
    assert info["has_audio"] is True
    assert not (tmp_path / "out" / ".video_compose_tmp").exists()


def test_clips_follow_library_order_not_title(monkeypatch, tmp_path):
    """片段顺序必须跟素材库一致，不能按标题字典序。

    标题排序对中文就是按 Unicode 码位排，用户看到的是「乱的」；素材库用的是
    「最新整理」（collected_at 倒序）。这里刻意让两种顺序不同，确保走的是后者。
    """
    manager = _manager(monkeypatch, tmp_path)
    data = paths.DATA_HOME / "data" / "downloads" / "dy"
    data.mkdir(parents=True)
    entries = [
        # (id, 标题, collected_at)：标题序 A→B→C，时间序 B(300)→C(200)→A(100)
        ("dy_a", "A 视频", 100),
        ("dy_b", "B 视频", 300),
        ("dy_c", "C 视频", 200),
    ]
    for material_id, title, _ in entries:
        (data / f"{title}.mp4").write_bytes(b"v")
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [
            {
                "id": material_id,
                "type": "video",
                "source": "social",
                "title": title,
                "platform_label": "抖音",
                "local": True,
                "local_path": f"data/downloads/dy/{title}.mp4",
                "size": 10,
                "collected_at": collected_at,
            }
            for material_id, title, collected_at in entries
        ],
    )
    older = tmp_path / "素材" / "旧导入.mp4"
    newer = tmp_path / "素材" / "新导入.mp4"
    older.parent.mkdir(parents=True)
    older.write_bytes(b"o")
    newer.write_bytes(b"n")
    manager._save_imports(
        {
            manager._import_id(older): {"id": manager._import_id(older), "path": str(older)},
            manager._import_id(newer): {"id": manager._import_id(newer), "path": str(newer)},
        }
    )
    manager._probe = lambda path: _info(size=path.stat().st_size)

    result = manager.list_clips("all", "", limit=0)

    assert [item.id for item in result.items] == [
        "dy_b",
        "dy_c",
        "dy_a",
        manager._import_id(newer),
        manager._import_id(older),
    ]
    assert [item.source for item in result.items][-2:] == ["local", "local"]


def test_clips_order_survives_pagination(monkeypatch, tmp_path):
    """分页必须是同一份顺序切段，不能每页各自排。"""
    manager = _manager(monkeypatch, tmp_path)
    data = paths.DATA_HOME / "data" / "downloads" / "dy"
    data.mkdir(parents=True)
    materials = []
    for index in range(6):
        title = f"片段 {index}"
        (data / f"{title}.mp4").write_bytes(b"v")
        materials.append(
            {
                "id": f"dy_{index}",
                "type": "video",
                "source": "social",
                "title": title,
                "local": True,
                "local_path": f"data/downloads/dy/{title}.mp4",
                "size": 10,
                "collected_at": 1000 - index,
            }
        )
    monkeypatch.setattr(library_router, "collect_materials", lambda: materials)
    manager._probe = lambda path: _info(size=path.stat().st_size)

    whole = [item.id for item in manager.list_clips("all", "", limit=0).items]
    pages = []
    for offset in (0, 2, 4):
        pages.extend(item.id for item in manager.list_clips("all", "", limit=2, offset=offset).items)

    assert whole == [f"dy_{index}" for index in range(6)]
    assert pages == whole


# ---------------------------------------------------------------------- Range 流


def _range_request(value: str | None):
    from starlette.requests import Request

    headers = [(b"range", value.encode())] if value else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


def test_range_file_serves_partial_content(tmp_path):
    from api.routers import video_compose as video_compose_router

    media = tmp_path / "clip.mp4"
    body = bytes(range(256)) * 4
    media.write_bytes(body)

    response = video_compose_router._range_file(_range_request("bytes=100-199"), media)

    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 100-199/1024"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.body == body[100:200]


def test_range_file_handles_open_ended_and_invalid_ranges(tmp_path):
    from api.routers import video_compose as video_compose_router

    media = tmp_path / "clip.mp4"
    body = bytes(range(256)) * 4
    media.write_bytes(body)

    tail = video_compose_router._range_file(_range_request("bytes=1000-"), media)
    assert tail.status_code == 206
    assert tail.headers["content-range"] == "bytes 1000-1023/1024"
    assert tail.body == body[1000:]

    # 非法 Range 退化成整文件，浏览器照样能播，只是不能拖
    full = video_compose_router._range_file(_range_request("bytes=abc"), media)
    assert full.status_code == 200
    assert full.headers["accept-ranges"] == "bytes"

    plain = video_compose_router._range_file(_range_request(None), media)
    assert plain.status_code == 200
    assert plain.headers["accept-ranges"] == "bytes"


def test_clip_speed_volume_rotate_and_transition_commands(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")
    info = _info(duration=4.0)
    base_clip = {
        "path": str(tmp_path / "a.mp4"),
        "start": 0.0,
        "end": 4.0,
        "speed": 1.5,
        "volume": 0.5,
        "rotate": 90,
        "duration": 4.0,
        "info": info,
    }
    task = {
        "tmp_dir": str(tmp_path / "tmp"),
        "width": 1280,
        "height": 720,
        "fps_expr": "30",
        "fit": "contain",
        "normalize_audio": False,
        "audio_mix": "first",
        "transition": "dissolve",
        "transition_duration": 0.5,
        "clips": [base_clip],
    }
    assert manager._can_copy(task) is False
    assert video_compose._clip_span(base_clip) == pytest.approx(4.0 / 1.5)

    cmd = manager._segment_command(task, base_clip, tmp_path / "out.mp4")
    joined = " ".join(cmd)
    assert "transpose=1" in joined
    assert "setpts=PTS/1.5000" in joined
    assert "atempo=1.5000" in joined
    assert "volume=0.50" in joined

    xf_cmd = manager._transition_concat_command(
        [tmp_path / "s0.mp4", tmp_path / "s1.mp4"],
        [2.5, 2.5],
        tmp_path / "final.mp4",
        transition="fade",
        duration=0.5,
    )
    xf_joined = " ".join(xf_cmd)
    assert "xfade=transition=fadeblack:duration=0.500:offset=2.000" in xf_joined
    assert "acrossfade=d=0.500" in xf_joined


def test_save_bgm_audio_and_mix_command(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(video_compose, "ffprobe_path", lambda: None)
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")

    uploaded = manager.save_bgm_audio(b"ID3stub-audio-bytes", "配乐.mp3")
    assert len(uploaded.id) == 16
    assert uploaded.name == "配乐"
    assert manager.bgm_audio_file(uploaded.id).is_file()

    with pytest.raises(VideoComposeError):
        manager.save_bgm_audio(b"", "empty.mp3")
    with pytest.raises(VideoComposeError) as missing:
        manager.bgm_audio_file("deadbeefdeadbeef")
    assert missing.value.status_code == 404


def test_clip_image_upload_and_segment_command(monkeypatch, tmp_path):
    import io

    from PIL import Image

    manager = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(video_compose, "ffmpeg_path", lambda: "ffmpeg")
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (12, 34, 56)).save(buf, format="PNG")
    item = manager.save_clip_image(buf.getvalue(), "片头.png")
    assert item.kind == "image"
    assert (item.width, item.height) == (64, 48)
    assert manager.clip_image_file(item.id).is_file()

    clip_dict = {
        "kind": "image",
        "path": str(manager.clip_image_file(item.id)),
        "start": 0.0,
        "end": 3.0,
        "ken_burns": True,
        "speed": 1.0,
        "volume": 0.0,
        "rotate": 0,
        "info": {"width": 64, "height": 48, "duration": 3.0, "fps": 30.0, "has_audio": False},
    }
    task = {
        "tmp_dir": str(tmp_path / "tmp"),
        "width": 1280,
        "height": 720,
        "fps_expr": "30",
        "fit": "contain",
        "normalize_audio": False,
        "audio_mix": "first",
        "clips": [clip_dict],
    }
    assert manager._can_copy(task) is False
    cmd = manager._segment_command(task, clip_dict, tmp_path / "img.mp4")
    joined = " ".join(cmd)
    assert "-loop 1" in joined
    assert "zoompan=" in joined


def test_bgm_from_path_validates_and_imports(tmp_path, monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from api.routers import video_compose as vc_router
    from api.schemas.video_compose import VideoComposeBgmFromPathRequest

    data_home = tmp_path / "data_home"
    data_home.mkdir()
    music_file = data_home / "song.mp3"
    music_file.write_bytes(b"ID3test-audio-bytes")
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"secret")

    monkeypatch.setattr(vc_router.paths, "DATA_HOME", str(data_home))
    monkeypatch.setattr(vc_router.paths, "DATA_DIR", str(data_home))
    saved = {}

    def fake_save(data, name):
        saved["size"] = len(data)
        saved["name"] = name
        return {"id": "bgm_1", "name": name, "duration": 12.0}

    monkeypatch.setattr(vc_router.video_compose_manager, "save_bgm_audio", fake_save)

    res = asyncio.run(
        vc_router.bgm_from_path(VideoComposeBgmFromPathRequest(path="song.mp3", name="测试歌.mp3"))
    )
    assert res["id"] == "bgm_1"
    assert saved["name"] == "测试歌.mp3"
    assert saved["size"] == len(b"ID3test-audio-bytes")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            vc_router.bgm_from_path(VideoComposeBgmFromPathRequest(path=str(outside), name="x.mp3"))
        )
    assert exc.value.status_code == 400
