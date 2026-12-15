# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""通用媒体源与图片去水印的单元测试。

来源分成链接下载任务（download）与数据目录内的媒体文件（material），
素材源只允许读 DATA_DIR 内的文件，成品统一写到下载库的「去水印」目录。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from api.schemas.watermark import WatermarkRegion
from api.services import link_download, watermark


def _manager() -> watermark.WatermarkManager:
    manager = watermark.WatermarkManager.__new__(watermark.WatermarkManager)
    manager._tasks = {}
    manager._procs = {}
    manager._runners = {}
    manager._probes = {}
    return manager


def _write(path: Path, payload: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def test_material_media_accepts_data_prefix(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    target = _write(data_dir / "dy" / "media" / "abc" / "video.mp4")
    monkeypatch.setattr(watermark, "DATA_DIR", data_dir)

    media = _manager()._material_media("data/dy/media/abc/video.mp4")

    assert media.path == target.resolve()
    assert media.media_kind == "video"
    assert media.title == "abc"
    assert media.entry_hint == "video"


def test_material_media_uses_stem_for_named_files(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景-去水印.jpg")
    monkeypatch.setattr(watermark, "DATA_DIR", data_dir)

    media = _manager()._material_media("downloads/风景-去水印.jpg")

    assert media.media_kind == "image"
    assert media.title == "风景-去水印"
    assert media.entry_hint == "web"


@pytest.mark.parametrize(
    "ref,code",
    [
        ("../secret.jpg", 403),
        ("/etc/passwd", 403),
        ("dy/media/missing/video.mp4", 404),
    ],
)
def test_material_media_rejects_outside_or_missing(monkeypatch, tmp_path, ref, code):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(watermark, "DATA_DIR", data_dir)

    with pytest.raises(watermark.WatermarkError) as exc:
        _manager()._material_media(ref)

    assert exc.value.status_code == code


def test_material_media_rejects_unsupported_suffix(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "note.txt")
    monkeypatch.setattr(watermark, "DATA_DIR", data_dir)

    with pytest.raises(watermark.WatermarkError) as exc:
        _manager()._material_media("note.txt")

    assert exc.value.status_code == 400


def test_material_output_goes_to_download_queue(monkeypatch, tmp_path):
    output_dir = tmp_path / "downloads" / "去水印"
    monkeypatch.setattr(watermark, "MATERIAL_OUTPUT_DIR", output_dir)
    media = watermark._Media(
        path=tmp_path / "data" / "dy" / "media" / "abc" / "video.mp4",
        media_kind="video",
        title="abc",
    )

    output = _manager()._output_path(media, ".mp4")

    assert output.parent == output_dir
    assert output.name.startswith("video-去水印-")
    assert output.suffix == ".mp4"


def test_download_output_stays_next_to_source():
    media = watermark._Media(
        path=Path("C:/data/downloads/clip.mp4"),
        media_kind="video",
        title="clip",
        download_id="dl_1",
    )

    output = _manager()._output_path(media, ".mp4")

    assert output == Path("C:/data/downloads/clip-去水印.mp4")


def test_inspect_image_has_no_quality_options(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    image = _write(data_dir / "poster.jpg", b"\x00" * 16)
    monkeypatch.setattr(watermark, "DATA_DIR", data_dir)
    manager = _manager()
    monkeypatch.setattr(
        manager,
        "_probe",
        lambda path: {"width": 320, "height": 180, "size": image.stat().st_size},
    )

    inspect = manager.inspect("material", "poster.jpg")

    assert inspect.media_kind == "image"
    assert inspect.width == 320 and inspect.height == 180
    assert inspect.duration == 0
    assert inspect.options == []
    assert "/api/watermark/preview?" in inspect.preview_url
    assert "source_kind=material" in inspect.preview_url


def test_image_command_uses_single_frame(monkeypatch, tmp_path):
    monkeypatch.setattr(watermark, "ffmpeg_path", lambda: "ffmpeg")
    manager = _manager()
    task = {
        "source_path": str(tmp_path / "in.jpg"),
        "part_path": str(tmp_path / "out.part.jpg"),
        "width": 320,
        "height": 180,
        "region": WatermarkRegion(x=0.1, y=0.1, w=0.2, h=0.2).model_dump(),
        "media_kind": "image",
        "quality": "fast",
    }

    cmd, _mask = manager._command(task)

    assert "-frames:v" in cmd
    assert "1" in cmd
    assert "-progress" not in cmd
    assert any(part.startswith("delogo=") for part in cmd)


@pytest.mark.parametrize("quality,crf", [("balanced", "40"), ("small", "44")])
def test_av1_command_uses_fast_preset_without_layer_parallelism(monkeypatch, tmp_path, quality, crf):
    monkeypatch.setattr(watermark, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(watermark, "_has_delogo_filter", lambda executable: True)
    task = {
        "id": "wm_speed",
        "source_path": str(tmp_path / "in.mp4"),
        "part_path": str(tmp_path / "out.part.mp4"),
        "width": 1920,
        "height": 1080,
        "region": WatermarkRegion(x=0.01, y=0.01, w=0.18, h=0.08).model_dump(),
        "media_kind": "video",
        "quality": quality,
        "audio_codec": "aac",
    }

    cmd, mask = _manager()._command(task)

    assert cmd[cmd.index("-c:v") + 1] == "libsvtav1"
    assert cmd[cmd.index("-preset") + 1] == "9"
    assert cmd[cmd.index("-crf") + 1] == crf
    assert "-svtav1-params" not in cmd
    assert mask is None


@pytest.mark.parametrize("quality,expected", [("balanced", 45), ("small", 48)])
def test_estimate_scales_eta_for_1080p30(quality, expected):
    option = _manager()._estimate(quality, 10_000_000, 100, 1920, 1080, 30)

    assert option.eta_seconds == expected


@pytest.mark.parametrize(
    "seconds,elapsed,expected",
    [(1, 5, 450), (100, 45, 405), (1000, 450, 0)],
)
def test_runtime_eta_uses_scaled_estimate_then_measured_throughput(seconds, elapsed, expected):
    task = {
        "quality": "balanced",
        "duration": 1000,
        "width": 1920,
        "height": 1080,
        "fps": 30,
    }

    assert watermark._runtime_eta(task, seconds, elapsed) == expected


def test_encode_updates_eta_from_measured_throughput(monkeypatch):
    manager = _manager()
    task = {
        "id": "wm_speed",
        "quality": "balanced",
        "duration": 1000,
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "progress": 0,
    }
    manager._tasks["wm_speed"] = task
    monkeypatch.setattr(manager, "_command", lambda current: (["ffmpeg"], None))
    monkeypatch.setattr(manager, "_persist", lambda: None)

    stdout = asyncio.StreamReader()
    stdout.feed_data(b"out_time_us=100000000\n")
    stdout.feed_eof()
    stderr = asyncio.StreamReader()
    stderr.feed_eof()

    async def wait():
        return 1

    process = SimpleNamespace(returncode=1, stdout=stdout, stderr=stderr, wait=wait)

    async def spawn(*args, **kwargs):
        return process

    monkeypatch.setattr(watermark.asyncio, "create_subprocess_exec", spawn)
    ticks = iter((100.0, 130.0))
    monkeypatch.setattr(watermark, "time", SimpleNamespace(monotonic=lambda: next(ticks)))

    with pytest.raises(watermark.WatermarkError):
        asyncio.run(manager._encode(task))

    assert task["progress"] == 10
    assert task["eta_seconds"] == 270


def test_legacy_task_migrates_download_id(monkeypatch, tmp_path):
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "wm_old",
                    "download_id": "dl_old",
                    "title": "旧任务",
                    "status": "completed",
                    "quality": "balanced",
                    "region": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2},
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(watermark, "TASKS_PATH", tasks_path)
    manager = _manager()

    manager._load()

    task = manager._tasks["wm_old"]
    assert task["source_kind"] == "download"
    assert task["source_ref"] == "dl_old"
    assert task["media_kind"] == "video"
    assert "download_id" not in task


def test_public_exposes_generic_source_fields():
    manager = _manager()
    public = manager._public(
        {
            "id": "wm_1",
            "source_kind": "material",
            "source_ref": "dy/media/abc/video.mp4",
            "media_kind": "video",
            "title": "视频",
            "filename": "video.mp4",
            "quality": "balanced",
            "region": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2},
            "status": "completed",
        }
    )

    assert public.source_kind == "material"
    assert public.source_ref == "dy/media/abc/video.mp4"
    assert public.media_kind == "video"


def test_register_material_output_uses_provided_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", tmp_path / "downloads")
    monkeypatch.setattr(link_download, "DATA_HOME", tmp_path)
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    manager = link_download.LinkDownloadManager.__new__(link_download.LinkDownloadManager)
    manager._jobs = {}
    manager._queue = {}
    output = _write(tmp_path / "downloads" / "去水印" / "封面-去水印-ab12cd.jpg", b"\x00" * 8)

    job = manager.register_watermark_output(
        "",
        output,
        "web",
        title="封面标题",
    )

    assert job is not None
    assert job.title == "封面标题"
    assert job.entry == "web"
    assert job.source == "watermark"


def test_multi_region_command_builds_removelogo_mask(monkeypatch, tmp_path):
    monkeypatch.setattr(watermark, "ffmpeg_path", lambda: "ffmpeg")
    manager = _manager()
    regions = [
        WatermarkRegion(x=0.05, y=0.05, w=0.2, h=0.1).model_dump(),
        WatermarkRegion(x=0.75, y=0.80, w=0.2, h=0.1).model_dump(),
    ]
    task = {
        "id": "wm_multi",
        "source_path": str(tmp_path / "in.mp4"),
        "part_path": str(tmp_path / "out.part.mp4"),
        "width": 320,
        "height": 180,
        "region": regions[0],
        "regions": regions,
        "media_kind": "video",
        "quality": "balanced",
    }

    cmd, mask_path = manager._command(task)
    try:
        assert mask_path is not None and mask_path.is_file()
        assert any(part.startswith("removelogo=") for part in cmd)
    finally:
        if mask_path is not None:
            mask_path.unlink(missing_ok=True)


def test_extract_video_mask_isolates_static_logo(tmp_path):
    import cv2
    import numpy as np

    video_path = tmp_path / "sample.mp4"
    writer = cv2.VideoWriter(
        str(video_path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        10.0,
        (160, 120),
    )
    assert writer.isOpened()
    try:
        for idx in range(12):
            frame = np.full((120, 160, 3), (idx * 20) % 255, dtype=np.uint8)
            # 移动背景块
            cv2.circle(frame, (20 + idx * 10, 80), 12, (40, 180, 90), -1)
            # 固定位置亮色水印文字
            cv2.putText(frame, "LOGO", (12, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
            writer.write(frame)
    finally:
        writer.release()

    region = WatermarkRegion(x=0.04, y=0.05, w=0.45, h=0.25)
    mask_path = watermark._extract_video_mask(video_path, [region], 160, 120, "test_smart")
    try:
        assert mask_path is not None and mask_path.is_file()
        mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
        assert mask is not None and mask.shape == (120, 160)
        # 掩码只覆盖水印笔画而非整块矩形，且框外全黑
        assert mask[60:, :].max() == 0
        assert 0.01 < float((mask[:36, :80] > 0).mean()) < 0.85
    finally:
        if mask_path is not None:
            mask_path.unlink(missing_ok=True)


def test_encode_image_uses_lama_when_ready(monkeypatch, tmp_path):
    import base64
    import cv2
    import numpy as np

    src = tmp_path / "photo.jpg"
    img = np.zeros((100, 120, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    src.write_bytes(buf.tobytes())

    out = tmp_path / "photo-去水印.jpg"
    part = tmp_path / "photo-去水印.part.jpg"
    manager = _manager()
    task = {
        "id": "wm_lama",
        "source_kind": "download",
        "source_ref": "dl_1",
        "media_kind": "image",
        "title": "图片",
        "filename": "photo.jpg",
        "source_path": str(src),
        "output_path": str(out),
        "part_path": str(part),
        "quality": "balanced",
        "region": WatermarkRegion(x=0.1, y=0.1, w=0.2, h=0.2).model_dump(),
        "width": 120,
        "height": 100,
        "duration": 0.0,
        "status": "processing",
    }
    manager._tasks["wm_lama"] = task
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(manager, "_register_output", lambda *args, **kwargs: None)
    monkeypatch.setattr(manager, "_probe", lambda p: {"width": 120, "height": 100})
    monkeypatch.setattr(watermark.image_inpaint, "runtime_ready", lambda: True)
    monkeypatch.setattr(watermark.image_inpaint, "files_ready", lambda: True)

    ok_png, png_buf = cv2.imencode(".png", np.full((100, 120, 3), 128, dtype=np.uint8))
    assert ok_png
    fake_data_url = "data:image/png;base64," + base64.b64encode(png_buf.tobytes()).decode("ascii")
    monkeypatch.setattr(
        watermark.image_inpaint,
        "inpaint",
        lambda data, boxes, pad=4: {"image": fake_data_url},
    )

    asyncio.run(manager._encode(task))

    assert task["status"] == "completed"
    assert task["method"] == "lama"
    assert out.is_file() and out.stat().st_size > 0
