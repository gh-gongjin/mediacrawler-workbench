# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""素材库列表不能把事件循环堵死。

2026-11-06 的事故：`/api/companion/vault` 里对每条本地记录都做一次全盘
`Path.rglob`，data 目录一万多个文件时单个请求跑十几分钟不返回，整个服务
（手机端投递、Web 端所有接口）跟着假死。这里锁住修复后的两条不变量：
视频定位走一次索引、磁盘兜底只落在最终要返回的条目上。
"""

import paths
from api.routers import companion


def _write_video(path, size=1024):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


def _isolate_roots(tmp_path, monkeypatch):
    """把视频搜索根指到临时目录，别扫到真实 data。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(companion, "DATA_DIR", data_dir)
    monkeypatch.setattr(paths, "DOWNLOADS_DIR", tmp_path / "downloads")
    monkeypatch.setattr(paths, "REPO_ROOT", tmp_path / "repo")
    monkeypatch.setattr(companion, "_VIDEO_INDEX_BUILT_AT", 0.0)
    monkeypatch.setattr(companion, "_VIDEO_INDEX_PATHS", [])
    mp = {"at": 0.0, "index": None}
    monkeypatch.setattr(companion, "_MEDIA_INDEX_CACHE", mp)
    return data_dir


def test_video_index_only_keeps_videos_and_caches(tmp_path, monkeypatch):
    data_dir = _isolate_roots(tmp_path, monkeypatch)
    _write_video(data_dir / "dy" / "media" / "7705013904006967529.mp4")
    _write_video(data_dir / "dy" / "media" / "7705013904006967531.mov")
    (data_dir / "dy" / "media").mkdir(exist_ok=True)
    (data_dir / "dy" / "media" / "cover.jpg").write_bytes(b"\0" * 8)

    found = companion._local_video_index()
    assert sorted(p.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for p in found) == [
        "7705013904006967529.mp4",
        "7705013904006967531.mov",
    ]

    # 新增文件在 TTL 内不会被重新扫到（说明真的走了缓存，不是每次重扫）
    _write_video(data_dir / "dy" / "media" / "7705013904006967532.mp4")
    assert len(companion._local_video_index()) == len(found)

    companion._invalidate_video_index()
    assert len(companion._local_video_index()) == len(found) + 1


def test_find_any_local_video_file_hits_by_note_id(tmp_path, monkeypatch):
    data_dir = _isolate_roots(tmp_path, monkeypatch)
    video = _write_video(data_dir / "dy" / "media" / "7705013904006967529.mp4", 2048)

    hit = companion._find_any_local_video_file("dy_7705013904006967529")
    assert hit is not None
    assert hit.resolve() == video.resolve()


def test_scan_only_probes_items_it_returns(tmp_path, monkeypatch):
    data_dir = _isolate_roots(tmp_path, monkeypatch)
    notes = {
        f"dy_77050139040069675{i:02d}": {
            "platform": "dy",
            "id": f"77050139040069675{i:02d}",
            "title": f"作品{i}",
            "desc": "",
            "author": "@创作者",
        }
        for i in range(8)
    }
    monkeypatch.setattr(
        companion.data_router_module,
        "_collect_groups",
        lambda: ({"note": notes}, []),
    )
    monkeypatch.setattr(companion, "_local_media_index_cached", lambda: {})

    probed = []
    real_probe = companion._find_any_local_video_file

    def counting_probe(item_id, strict=False):
        probed.append(item_id)
        return real_probe(item_id, strict=strict)

    monkeypatch.setattr(companion, "_find_any_local_video_file", counting_probe)

    items = companion._scan_local_data_jsonl_items(limit=3)

    assert len(items) == 3
    # 关键不变量：8 条记录只返回 3 条时，磁盘探测最多 3 次（不是每条都探）
    assert len(probed) <= 3
    assert data_dir.is_dir()
