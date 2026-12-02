# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2-c2 可选内嵌元数据：离线断言。

硬约束：默认关、只动 mp3/m4a/flac、原子替换、失败只降级不拖垮下载任务；
改写字节后必须刷新索引并同步队列里的 size / bitrate。测试不依赖真实 ffmpeg，
用可注入的 runner 造成功 / 失败 / 无输出三种结果。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import paths
from music import embed as embed_lib
from music.index import MusicIndex
from music.service import MusicManager

EVIL = '晴天"; rm -rf /; $(whoami)\n第二行'


def fake_success(args, **kwargs):
    """模拟 ffmpeg：把「输入音频」加上一段 tag 写到最后一个参数（输出路径）。"""
    src = Path(args[args.index("-i") + 1])
    dst = Path(args[-1])
    dst.write_bytes(src.read_bytes() + b"--embedded-tags--")
    return subprocess.CompletedProcess(args, 0, b"", b"")


def fake_failure(args, **kwargs):
    # 真实 ffmpeg 报错时也可能留下半成品：必须用 returncode 判失败，
    # 不能靠「没有输出文件」间接兜住，否则少一层校验断言也照样全绿。
    Path(args[-1]).write_bytes(b"partial")
    return subprocess.CompletedProcess(args, 1, b"", b"boom")


def fake_no_output(args, **kwargs):
    return subprocess.CompletedProcess(args, 0, b"", b"")


def make_audio(tmp_path: Path, name: str = "晴天.mp3", size: int = 128) -> Path:
    audio = tmp_path / name
    audio.write_bytes(b"fake-audio-" + bytes([size % 251]) * size)
    return audio


def make_cover(tmp_path: Path) -> Path:
    cover = tmp_path / "晴天-cover.jpg"
    cover.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
    return cover


TAGS = {"title": "晴天", "artist": "周杰伦", "album": "叶惠美", "lyrics": "[00:01.00]故事的小黄花"}


def set_embed(monkeypatch, enabled: bool) -> None:
    """内嵌开关现在来自页面配置（设置 → 音乐成品），断言里直接把开关值换掉。

    真实读取链路由 ``tests/test_music_settings.py`` 覆盖，这里只关心行为。
    """
    monkeypatch.setattr(embed_lib, "is_enabled", lambda: enabled)


# ---------------------------------------------------------------- 白名单


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a.mp3", True),
        ("a.MP3", True),
        ("a.m4a", True),
        ("a.flac", True),
        ("a.ape", False),
        ("a.wav", False),
        ("a.aac", False),
        ("a.ogg", False),
        ("a.mp3.tmp", False),
        ("a", False),
    ],
)
def test_supported_formats_are_limited(tmp_path, name, expected):
    assert embed_lib.is_supported(tmp_path / name) is expected


# ---------------------------------------------------------------- 命令构造


def test_mp3_command_has_id3_cover_and_tags(tmp_path):
    src = make_audio(tmp_path)
    dst = tmp_path / "晴天.embed.tmp.mp3"
    cover = make_cover(tmp_path)
    cmd = embed_lib.build_command("ffmpeg", src, dst, TAGS, cover)
    assert cmd[0] == "ffmpeg"
    assert cmd[-1] == str(dst)
    assert cmd[cmd.index("-i") + 1] == str(src)
    assert "-c" in cmd and cmd[cmd.index("-c") + 1] == "copy", "不能重编码音频"
    assert cmd.count("-i") == 2, "封面要作为第二路输入"
    assert "1:v" in cmd and "attached_pic" in cmd
    assert "3" in cmd and "-id3v2_version" in cmd
    for key in ("title", "artist", "album", "lyrics"):
        assert f"{key}={TAGS[key]}" in cmd


def test_flac_command_also_embeds_cover(tmp_path):
    src = make_audio(tmp_path, "晴天.flac")
    dst = tmp_path / "晴天.embed.tmp.flac"
    cover = make_cover(tmp_path)
    cmd = embed_lib.build_command("ffmpeg", src, dst, TAGS, cover)
    assert "attached_pic" in cmd
    assert "-id3v2_version" not in cmd, "FLAC 不该写 ID3v2"


def test_m4a_skips_cover_stream_but_keeps_text_tags(tmp_path):
    """MP4 容器不支持 attached_pic 图像流，降级为只写文字 tag。"""
    src = make_audio(tmp_path, "晴天.m4a")
    dst = tmp_path / "晴天.embed.tmp.m4a"
    cover = make_cover(tmp_path)
    cmd = embed_lib.build_command("ffmpeg", src, dst, TAGS, cover)
    assert cmd.count("-i") == 1
    assert "attached_pic" not in cmd
    assert "1:v" not in cmd
    assert "title=晴天" in cmd


def test_command_without_cover_maps_audio_only(tmp_path):
    src = make_audio(tmp_path)
    dst = tmp_path / "晴天.embed.tmp.mp3"
    cmd = embed_lib.build_command("ffmpeg", src, dst, TAGS, None)
    assert cmd.count("-i") == 1
    assert "1:v" not in cmd and "attached_pic" not in cmd
    assert "0:a" in cmd


def test_missing_cover_file_is_treated_as_no_cover(tmp_path):
    src = make_audio(tmp_path)
    dst = tmp_path / "晴天.embed.tmp.mp3"
    cmd = embed_lib.build_command("ffmpeg", src, dst, TAGS, tmp_path / "not-there.jpg")
    assert cmd.count("-i") == 1


def test_tag_values_stay_single_argv_never_shell(tmp_path):
    src = make_audio(tmp_path)
    dst = tmp_path / "晴天.embed.tmp.mp3"
    cmd = embed_lib.build_command(
        "ffmpeg", src, dst, {**TAGS, "title": EVIL, "artist": EVIL}, None
    )
    assert f"title={EVIL}" in cmd
    assert f"artist={EVIL}" in cmd
    assert all(isinstance(part, str) for part in cmd)
    assert not any("&&" in part or "rm -rf" == part for part in cmd)


def test_empty_tags_are_omitted(tmp_path):
    src = make_audio(tmp_path)
    dst = tmp_path / "晴天.embed.tmp.mp3"
    cmd = embed_lib.build_command(
        "ffmpeg", src, dst, {"title": "晴天", "artist": "", "album": "", "lyrics": ""}, None
    )
    assert "title=晴天" in cmd
    assert not any(part.startswith("artist=") for part in cmd)
    assert not any(part.startswith("lyrics=") for part in cmd)


# ---------------------------------------------------------------- 落盘行为


def test_apply_disabled_does_not_touch_file(tmp_path, monkeypatch):
    set_embed(monkeypatch, False)
    audio = make_audio(tmp_path)
    before = audio.read_bytes()
    result = embed_lib.apply(audio, TAGS, None, ffmpeg="ffmpeg", runner=fake_success)
    assert result["applied"] is False and result["reason"] == "disabled"
    assert audio.read_bytes() == before


def test_apply_unsupported_format_does_not_touch_file(tmp_path, monkeypatch):
    set_embed(monkeypatch, True)
    audio = make_audio(tmp_path, "晴天.ape")
    before = audio.read_bytes()
    result = embed_lib.apply(audio, TAGS, None, ffmpeg="ffmpeg", runner=fake_success)
    assert result["applied"] is False and result["reason"] == "unsupported"
    assert audio.read_bytes() == before


def test_apply_without_ffmpeg_is_a_noop(tmp_path, monkeypatch):
    set_embed(monkeypatch, True)
    audio = make_audio(tmp_path)
    before = audio.read_bytes()
    result = embed_lib.apply(audio, TAGS, None, ffmpeg=None, runner=fake_success)
    assert result["applied"] is False and result["reason"] == "no-ffmpeg"
    assert audio.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp.*"))


def test_apply_success_replaces_atomically(tmp_path, monkeypatch):
    set_embed(monkeypatch, True)
    audio = make_audio(tmp_path)
    before = audio.read_bytes()
    seen: list[dict] = []

    def runner(args, **kwargs):
        seen.append({"args": args, "kwargs": kwargs})
        return fake_success(args, **kwargs)

    result = embed_lib.apply(audio, TAGS, None, ffmpeg="ffmpeg", runner=runner)
    assert result["applied"] is True and result["reason"] == "ok"
    assert result["size"] > len(before)
    assert audio.read_bytes() == before + b"--embedded-tags--"
    assert not list(tmp_path.glob("*.tmp.*")), "临时文件必须清掉"
    assert seen and seen[0]["kwargs"].get("shell") is not True, "不许走 shell"


@pytest.mark.parametrize(
    ("runner", "reason"),
    [(fake_failure, "ffmpeg-failed"), (fake_no_output, "no-output")],
)
def test_apply_failure_keeps_original_file(tmp_path, monkeypatch, runner, reason):
    set_embed(monkeypatch, True)
    audio = make_audio(tmp_path)
    before = audio.read_bytes()
    result = embed_lib.apply(audio, TAGS, None, ffmpeg="ffmpeg", runner=runner)
    assert result["applied"] is False and result["reason"] == reason
    assert audio.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp.*"))


def test_apply_runner_exception_keeps_original_file(tmp_path, monkeypatch):
    set_embed(monkeypatch, True)
    audio = make_audio(tmp_path)
    before = audio.read_bytes()
    cover = make_cover(tmp_path)

    def explode(args, **kwargs):
        (tmp_path / "晴天.embed.tmp.mp3").write_bytes(b"partial")
        raise OSError("ffmpeg 挂了")

    result = embed_lib.apply(audio, TAGS, cover, ffmpeg="ffmpeg", runner=explode)
    assert result["applied"] is False and result["reason"].startswith("error:")
    assert audio.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp.*")), "失败的临时文件也要清掉"


def test_apply_default_runner_uses_real_subprocess_contract(tmp_path, monkeypatch):
    """不注入 runner 时走 subprocess.run；这里只验证参数拼装，不真跑 ffmpeg。"""
    set_embed(monkeypatch, True)
    audio = make_audio(tmp_path)
    seen: list[dict] = []
    monkeypatch.setattr(
        embed_lib.subprocess,
        "run",
        lambda args, **kwargs: (seen.append(kwargs), fake_success(args))[1],
    )
    result = embed_lib.apply(audio, TAGS, None, ffmpeg="ffmpeg")
    assert result["applied"] is True
    assert seen and seen[0].get("timeout") is not None
    assert seen[0].get("capture_output") is True


# ---------------------------------------------------------------- ffprobe 码率


def test_probe_bitrate_reads_kbps_from_ffprobe_json(tmp_path):
    def runner(args, **kwargs):
        return subprocess.CompletedProcess(
            args, 0,
            json.dumps({"streams": [{"bit_rate": "320000"}], "format": {"bit_rate": "321500"}}).encode(),
            b"",
        )

    assert embed_lib.probe_bitrate(tmp_path / "a.mp3", probe="ffprobe", runner=runner) == 320


def test_probe_bitrate_falls_back_to_format_bitrate(tmp_path):
    def runner(args, **kwargs):
        return subprocess.CompletedProcess(
            args, 0,
            json.dumps({"streams": [{}], "format": {"bit_rate": "128000"}}).encode(),
            b"",
        )

    assert embed_lib.probe_bitrate(tmp_path / "a.mp3", probe="ffprobe", runner=runner) == 128


def test_probe_bitrate_returns_zero_when_unavailable(tmp_path):
    assert embed_lib.probe_bitrate(tmp_path / "a.mp3", probe=None) == 0


# ---------------------------------------------------------------- 索引刷新


def test_invalidate_dir_forces_rescan_even_when_signature_is_unchanged(
    tmp_path, monkeypatch
):
    home = tmp_path / "data_home"
    folder = home / "data" / "downloads" / paths.MUSIC_DIR_NAME / "QQ音乐" / "周杰伦"
    folder.mkdir(parents=True)
    (home / ".runtime").mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")
    monkeypatch.setattr(paths, "DOWNLOADS_DIR", home / "data" / "downloads")
    monkeypatch.setattr(paths, "RUNTIME_DIR", home / ".runtime")

    audio = folder / "晴天.mp3"
    audio.write_bytes(b"a" * 100)

    def builder(directory):
        return [
            {
                "track": {
                    "path": str(
                        (directory / "晴天.mp3").relative_to(home).as_posix()
                    ),
                    "size": (directory / "晴天.mp3").stat().st_size,
                },
                "meta": {},
            }
        ]

    # 签名恒定要在第一次扫描前就固定：模拟「内嵌后字节变长但目录签名因
    # Windows 同毫秒时间戳精度没跟上」的极端情况，索引自己发现不了变化。
    monkeypatch.setattr(MusicIndex, "_dir_signature", staticmethod(lambda _d: "fixed"))
    index = MusicIndex(builder=builder)
    assert index.records()[0]["track"]["size"] == 100

    audio.write_bytes(b"a" * 200)
    assert index.records()[0]["track"]["size"] == 100, "签名没变时缓存应仍是旧值"

    assert index.invalidate_dir(folder) is True
    assert index.records()[0]["track"]["size"] == 200, "主动失效后必须重扫到新体积"


def test_invalidate_dir_ignores_path_outside_music_root(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DOWNLOADS_DIR", tmp_path / "downloads")
    index = MusicIndex(builder=lambda _d: [])
    assert index.invalidate_dir(tmp_path / "elsewhere") is False


# ---------------------------------------------------------------- service 接线


def _bare_manager(index=None) -> MusicManager:
    manager = MusicManager.__new__(MusicManager)
    manager._index = index
    return manager


def test_manager_helper_disabled_keeps_job_unchanged(tmp_path, monkeypatch):
    set_embed(monkeypatch, False)
    audio = make_audio(tmp_path)
    job = {"size": len(audio.read_bytes()), "bitrate": 320, "ext": "mp3"}
    manager = _bare_manager()

    def must_not_run(*_args, **_kwargs):
        raise AssertionError("默认关时不该调用 ffmpeg")

    monkeypatch.setattr(embed_lib, "apply", must_not_run)
    manager._maybe_embed_metadata(audio, tmp_path, "晴天", job, TAGS)
    assert job["size"] == len(audio.read_bytes())
    assert job["bitrate"] == 320


def test_manager_helper_updates_size_bitrate_and_invalidates(tmp_path, monkeypatch):
    set_embed(monkeypatch, True)
    audio = make_audio(tmp_path)
    job = {"size": len(audio.read_bytes()), "bitrate": 320, "ext": "mp3"}
    cover = make_cover(tmp_path)
    calls: list[str] = []

    class StubIndex:
        def invalidate_dir(self, directory):
            calls.append(str(directory))

    monkeypatch.setattr(
        embed_lib, "apply", lambda *a, **k: (audio.write_bytes(audio.read_bytes() + b"tags"), {"applied": True, "reason": "ok", "size": audio.stat().st_size})[1]
    )
    monkeypatch.setattr(embed_lib, "probe_bitrate", lambda *a, **k: 317)
    manager = _bare_manager(StubIndex())
    manager._maybe_embed_metadata(audio, tmp_path, "晴天", job, TAGS, cover=cover)
    assert job["size"] == audio.stat().st_size, "队列体积必须跟着改写后的文件更新"
    assert job["bitrate"] == 317, "码率要用 ffprobe 的真实值"
    assert calls == [str(tmp_path)], "改写后必须主动让索引目录失效"


def test_manager_helper_failure_leaves_job_alone(tmp_path, monkeypatch):
    set_embed(monkeypatch, True)
    audio = make_audio(tmp_path)
    before = audio.read_bytes()
    size = len(before)
    job = {"size": size, "bitrate": 320, "ext": "mp3"}
    invalidated: list[str] = []

    class StubIndex:
        def invalidate_dir(self, directory):
            invalidated.append(str(directory))
            return True

    monkeypatch.setattr(
        embed_lib, "apply", lambda *a, **k: {"applied": False, "reason": "ffmpeg-failed", "size": size}
    )
    # 失败分支绝不能碰 ffprobe / 队列标记 / 索引：给个明显不同的值好抓变异
    monkeypatch.setattr(embed_lib, "probe_bitrate", lambda *a, **k: 999)
    manager = _bare_manager(StubIndex())
    manager._maybe_embed_metadata(audio, tmp_path, "晴天", job, TAGS)
    assert audio.read_bytes() == before
    assert job["size"] == size and job["bitrate"] == 320
    assert "embedded_metadata" not in job, "内嵌失败不能标记成功"
    assert invalidated == [], "内嵌失败不该让索引失效"


# ---------------------------------------------------------------- 真实下载接线


class _FakeProvider:
    """只负责在 _process 指定的目录里放一个假音频，不发任何网络请求。"""

    async def download_track(self, track, target_dir, stem, on_progress, cancelled):
        target_dir.mkdir(parents=True, exist_ok=True)
        audio = target_dir / f"{stem}.mp3"
        audio.write_bytes(b"fake-audio-payload")
        return {
            "path": str(audio),
            "title": "晴天",
            "artist": "周杰伦",
            "album": "叶惠美",
            "ext": "mp3",
            "quality": "mp3_320",
            "bitrate": 320,
            "duration": 269,
        }


def _applied_stub(calls):
    def stub(audio, tags, cover=None, **kwargs):
        audio = Path(audio)
        calls.append(audio)
        audio.write_bytes(audio.read_bytes() + b"--embedded-tags--")
        return {"applied": True, "reason": "ok", "size": audio.stat().st_size}
    return stub


def _run_process(tmp_path, monkeypatch, enabled: bool, stub_factory):
    import asyncio
    from collections import OrderedDict

    from music import service as service_mod

    root = tmp_path / "音乐"
    monkeypatch.setattr(service_mod, "_music_root", lambda: root)
    monkeypatch.setattr(service_mod, "_relative", lambda p: str(p))
    if enabled:
        set_embed(monkeypatch, True)
    else:
        set_embed(monkeypatch, False)

    calls: list[Path] = []
    monkeypatch.setattr(embed_lib, "apply", stub_factory(calls))
    monkeypatch.setattr(embed_lib, "probe_bitrate", lambda *a, **k: 317)

    class StubIndex:
        def __init__(self):
            self.invalidated: list[str] = []

        def invalidate_dir(self, directory):
            self.invalidated.append(str(directory))
            return True

    manager = MusicManager.__new__(MusicManager)
    manager._jobs = OrderedDict()
    manager._providers = {"soda": _FakeProvider()}
    manager._index = StubIndex()
    manager._dirty = False
    manager._flush = lambda: None
    job = {
        "platform": "soda",
        "source": {"title": "晴天", "artist": "周杰伦", "album": "叶惠美"},
        "requested_quality": "auto",
        "quality": "auto",
    }
    asyncio.run(manager._process(job))

    folder = root / service_mod.PLATFORM_LABELS["soda"] / "周杰伦"
    audio = folder / "晴天.mp3"
    meta = json.loads((folder / "晴天.json").read_text(encoding="utf-8"))
    return job, meta, calls, manager._index.invalidated, audio


def test_process_enabled_embeds_and_syncs_queue_index_meta(tmp_path, monkeypatch):
    job, meta, calls, invalidated, audio = _run_process(
        tmp_path, monkeypatch, True, _applied_stub
    )
    assert calls == [audio], "开关打开时必须真的走内嵌"
    assert audio.read_bytes().endswith(b"--embedded-tags--")
    assert job["size"] == audio.stat().st_size, "队列体积要跟着改写后的文件走"
    assert job["bitrate"] == 317 and meta["bitrate"] == 317
    assert job["embedded_metadata"] is True
    assert meta["embedded_metadata"] is True
    assert invalidated == [str(audio.parent)], "必须主动让索引目录失效"
    assert not list(audio.parent.glob("*.tmp.*"))


def test_process_disabled_never_touches_audio(tmp_path, monkeypatch):
    def must_not_run(*_args, **_kwargs):
        raise AssertionError("默认关时不该调用 ffmpeg")

    job, meta, calls, invalidated, audio = _run_process(
        tmp_path, monkeypatch, False, lambda _calls: must_not_run
    )
    assert calls == [] and invalidated == []
    assert meta["embedded_metadata"] is False
    assert job["size"] == audio.stat().st_size
    assert audio.read_bytes() == b"fake-audio-payload"
