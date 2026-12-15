# -*- coding: utf-8 -*-
"""直播设置的离线断言（docs/10 §2 / §11）。"""

import json

import pytest

from api.services import live_settings as mod
from api.services import download_settings


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    """每个用例都隔离到临时目录，绝不写用户真实数据目录。"""
    monkeypatch.setattr(mod.live_settings, "_runtime_dir", tmp_path)
    monkeypatch.setattr(mod.live_settings, "_data", dict(mod.DEFAULTS))
    monkeypatch.setattr(mod.live_settings, "_loaded", False)
    monkeypatch.setattr(mod.live_settings, "_callbacks", [])
    yield


def test_default_is_four_and_independent_from_download():
    data = mod.get()
    assert data["max_concurrency"] == 4
    assert data["queue_capacity"] == 20
    # auto_record 是「自动录总闸」，默认 True 表示功能可用；
    # 真正的每房间录制意图在 live_state.auto_record，那里默认 False。
    assert data["auto_record"] is True
    assert data["prefetch_enabled"] is False
    # 「合并后保留分片」已移除：合流成功即删 TS，不再作为可配项出现
    assert "retain_after_merge" not in data
    # 直播并发是新增独立配置项，不复用下载通道的 concurrency
    assert "max_concurrency" not in download_settings.DEFAULTS
    assert "concurrency" not in mod.DEFAULTS


@pytest.mark.parametrize(
    "value,expected",
    [(1, 1), (8, 8), (0, 1), (9, 8), (-3, 1), ("6", 6), ("abc", 4), (None, 4)],
)
def test_clamp_boundaries(value, expected):
    assert mod.apply_settings({"max_concurrency": value})["max_concurrency"] == expected


@pytest.mark.parametrize(
    "key,value,expected",
    [
        ("queue_capacity", 999, 200),
        ("prefetch_max_mb", -1, 0),
        ("reconnect_max", 50, 10),
        ("record_max_gb", 0, 1),
        ("auto_record", "false", False),
    ],
)
def test_other_ranges_and_bools(key, value, expected):
    assert mod.apply_settings({key: value})[key] == expected


def test_update_is_immediately_visible_and_atomic(tmp_path):
    mod.apply_settings({"max_concurrency": 6})
    assert mod.get()["max_concurrency"] == 6
    path = tmp_path / "live_settings.json"
    assert path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["max_concurrency"] == 6
    assert not (tmp_path / "live_settings.json.tmp").exists()


def test_reload_reads_disk_and_missing_file_falls_back(tmp_path):
    path = tmp_path / "live_settings.json"
    path.write_text(json.dumps({"max_concurrency": 7}), encoding="utf-8")
    assert mod.reload()["max_concurrency"] == 7
    path.unlink()
    assert mod.reload()["max_concurrency"] == 4


def test_removed_retain_key_is_dropped_on_reload(tmp_path):
    """旧配置里的 ``retain_after_merge`` 必须被静默丢弃：

    这个开关已经移除（合流成功即删分片），但用户数据目录里的旧
    ``live_settings.json`` 还留着它——未知键既不能让读取失败，
    也不能让它重新回到生效配置里。
    """
    path = tmp_path / "live_settings.json"
    path.write_text(
        json.dumps({"retain_after_merge": True, "max_concurrency": 5}),
        encoding="utf-8",
    )
    data = mod.reload()
    assert data["max_concurrency"] == 5
    assert "retain_after_merge" not in data


def test_apply_settings_notifies_subscribers():
    seen = []
    mod.on_apply(lambda data: seen.append(dict(data)))
    mod.apply_settings({"max_concurrency": 2})
    assert len(seen) == 1
    assert seen[0]["max_concurrency"] == 2


def test_auto_highlights_default_false_and_persists(tmp_path):
    assert mod.get()["auto_highlights"] is False
    mod.apply_settings({"auto_highlights": True})
    assert mod.get()["auto_highlights"] is True
    assert json.loads((tmp_path / "live_settings.json").read_text(encoding="utf-8"))["auto_highlights"] is True


def test_maybe_trigger_auto_highlights_respects_setting(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from api.services import highlights, live_session

    called = []
    monkeypatch.setattr(highlights.highlights_manager, "start", lambda mid: called.append(mid) or {"id": "hl_test"})
    mgr = live_session.LiveSessionManager()
    record = SimpleNamespace(sid="s_live_01", merged_path="data/live/records/s_live_01.mp4")

    mod.apply_settings({"auto_highlights": False})
    asyncio.run(mgr._maybe_trigger_auto_highlights(record))
    assert called == []

    mod.apply_settings({"auto_highlights": True})
    asyncio.run(mgr._maybe_trigger_auto_highlights(record))
    assert called == ["live:s_live_01"]


def test_disk_auto_prune_removes_oldest_recording(tmp_path, monkeypatch):
    import os
    from types import SimpleNamespace
    from api.services import live_session

    data_dir = tmp_path / "data"
    rec_dir = data_dir / "live" / "records"
    rec_dir.mkdir(parents=True, exist_ok=True)
    old_mp4 = rec_dir / "old.mp4"
    new_mp4 = rec_dir / "new.mp4"
    old_mp4.write_bytes(b"a" * 1024)
    (rec_dir / "old.danmaku.jsonl").write_text("{}\n", encoding="utf-8")
    new_mp4.write_bytes(b"b" * 1024)
    os.utime(old_mp4, (1000, 1000))
    os.utime(new_mp4, (2000, 2000))

    mgr = live_session.LiveSessionManager(runtime_dir=tmp_path / "rt", data_dir=data_dir)
    mgr.records_path.parent.mkdir(parents=True, exist_ok=True)
    mgr.records_path.write_text(
        json.dumps([{"merged_path": str(old_mp4)}, {"merged_path": str(new_mp4)}]),
        encoding="utf-8",
    )

    calls = {"n": 0}

    def fake_usage(_):
        calls["n"] += 1
        if calls["n"] == 1:
            return SimpleNamespace(total=100 * 1024 ** 3, free=2 * 1024 ** 3 - 512)
        return SimpleNamespace(total=100 * 1024 ** 3, free=3 * 1024 ** 3)

    monkeypatch.setattr(live_session.shutil, "disk_usage", fake_usage)

    assert mgr._disk_ok({"record_max_gb": 50, "disk_auto_prune": True}) is True
    assert not old_mp4.exists()
    assert not (rec_dir / "old.danmaku.jsonl").exists()
    assert new_mp4.exists()
    assert len(mgr.recordings()) == 1


def test_webhook_url_normalization_and_payloads():
    mod.apply_settings({"webhook_url": "  https://oapi.dingtalk.com/robot/send?access_token=abc  "})
    assert mod.get()["webhook_url"] == "https://oapi.dingtalk.com/robot/send?access_token=abc"

    mod.apply_settings({"webhook_url": "ftp://invalid.example.com"})
    assert mod.get()["webhook_url"] == ""

    ding = mod._build_webhook_payload("https://oapi.dingtalk.com/robot/send?a=1", "live.started", "开播", "主播A开播")
    assert ding["msgtype"] == "text" and "主播A开播" in ding["text"]["content"]

    feishu = mod._build_webhook_payload("https://open.feishu.cn/open-apis/bot/v2/hook/x", "live.started", "开播", "主播A开播")
    assert feishu["msg_type"] == "text" and "主播A开播" in feishu["content"]["text"]

    generic = mod._build_webhook_payload("https://example.com/hook", "live.recorded", "录完", "完成", {"sid": "1"})
    assert generic["event"] == "live.recorded" and generic["data"] == {"sid": "1"}


def test_auto_split_merges_older_segments_and_keeps_live_tail(tmp_path):
    import asyncio
    from api.services import live_session

    data_dir = tmp_path / "data"
    seg_dir = tmp_path / "segs"
    seg_dir.mkdir(parents=True, exist_ok=True)
    for i in range(10):
        (seg_dir / f"seg_{i:05d}.ts").write_bytes(b"ts")

    mod.apply_settings({"auto_split_minutes": 30, "auto_highlights": False})
    now = 5000.0
    mgr = live_session.LiveSessionManager(
        settings_getter=mod.get,
        runtime_dir=tmp_path / "rt",
        data_dir=data_dir,
        now=lambda: now,
    )

    async def fake_merge(sdir, out_path, segments):
        assert len(segments) == 4  # 10 - 6 = 4 older segments
        out_path.write_bytes(b"part1-mp4")
        return True

    mgr._recorder._merge = fake_merge
    rec = live_session.LiveSessionRecord(
        sid="s_split",
        room_key="r1",
        room_id="100",
        platform="douyin",
        anchor_name="主播",
        status="live",
        record=True,
        started_at=1000.0,  # 4000s elapsed >= 30*60s
        segment_dir=str(seg_dir),
    )
    mgr._last_split_at["s_split"] = 1000.0
    out = asyncio.run(mgr._maybe_split_segments(rec, seg_dir))
    assert out is not None and out.endswith("s_split_part01.mp4")
    assert rec.split_index == 1
    assert len(live_session.segment_files(seg_dir)) == 6
    assert len(mgr.recordings()) == 1
