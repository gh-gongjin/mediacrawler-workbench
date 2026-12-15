# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""P2 观看链路（docs/10 §6 / §9）：本地分片播放、`/ws/live` 快照、录制播放列表。

播放端读的是**正在录的那份分片**，所以这里钉三件事：
① 播放列表里的分片一律 token 化，响应里不出现本地路径；
② 只接受 ffmpeg 自己的 ``seg_%05d.ts`` 形态，别的形态整份弃用；
③ 本地还没切出分片时回退上游列表，FLV 源不假装有列表。
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers.live import router
from api.services import live_relay, live_session, live_settings, live_state
from api.services.live_relay import (
    LOCAL_PREFIX,
    PLAYLIST_NAME,
    PLAYLIST_TYPE,
    LiveRelay,
    SEGMENT_TYPE,
)
from api.services.live_session import PLAYLIST_WINDOW, SEGMENT_SECONDS, build_segment_argv
from api.services.live_sites.base import LiveLine, PROTOCOL_FLV, PROTOCOL_HLS

UPSTREAM = "https://cdn.example/live/index.m3u8?sign=SECRET"

LIVE_PLAYLIST = "\n".join(
    [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-MEDIA-SEQUENCE:2",
        "#EXT-X-TARGETDURATION:5",
        "#EXTINF:4.017000,",
        "seg_00002.ts",
        "#EXTINF:4.017000,",
        "seg_00003.ts",
        "",
    ]
)


class _Response:
    def __init__(self, status_code=200, content=b""):
        self.status_code = status_code
        self.content = content
        self.headers = {}


class _Transport:
    def __init__(self, response=None):
        self._response = response or _Response()
        self.calls: list[str] = []

    async def get(self, url, headers=None, timeout=10.0):
        self.calls.append(url)
        return self._response


def _record(relay: LiveRelay, segment_dir, protocol: str = PROTOCOL_FLV) -> str:
    relay.open_lease(
        "sid1",
        platform="bilibili",
        room_id="23121424",
        line=LiveLine(url=UPSTREAM, protocol=protocol),
        segment_dir=segment_dir,
    )
    return "sid1"


def _write_playlist(segment_dir, text: str = LIVE_PLAYLIST) -> None:
    segment_dir.mkdir(parents=True, exist_ok=True)
    (segment_dir / PLAYLIST_NAME).write_text(text, encoding="utf-8")


def test_local_playlist_tokens_and_hides_paths(tmp_path):
    relay = LiveRelay(transport=_Transport())
    seg_dir = tmp_path / "live_segments" / "sid1"
    _write_playlist(seg_dir)
    _record(relay, seg_dir)

    body = relay.local_playlist("sid1")
    assert body is not None
    text = body.decode("utf-8")

    # 分片名全部换成 token，本地路径与上游地址都不出现在响应里
    assert "seg_00002.ts" not in text and "seg_00003.ts" not in text
    assert str(tmp_path) not in text and "cdn.example" not in text and "SECRET" not in text
    assert "#EXT-X-MEDIA-SEQUENCE:2" in text and "#EXTINF:4.017000," in text

    names = [line for line in text.splitlines() if line and not line.startswith("#")]
    assert len(names) == 2
    for name in names:
        target = relay.resolve_object("sid1", name)
        assert target is not None and target.startswith(LOCAL_PREFIX)
        # token 只能映射到本会话分片目录里的真实分片
        resolved = target[len(LOCAL_PREFIX) :]
        assert resolved.startswith(str(seg_dir)) and resolved.endswith(".ts")


def test_local_playlist_token_is_stable_for_same_segment(tmp_path):
    relay = LiveRelay(transport=_Transport())
    seg_dir = tmp_path / "live_segments" / "sid1"
    _write_playlist(seg_dir)
    _record(relay, seg_dir)

    first = relay.local_playlist("sid1")
    second = relay.local_playlist("sid1")
    # 确定性 token：同一分片反复取到同一地址，播放器缓存才有效
    assert first == second


def test_local_playlist_rejects_foreign_names(tmp_path):
    relay = LiveRelay(transport=_Transport())
    seg_dir = tmp_path / "live_segments" / "sid1"
    _write_playlist(
        seg_dir,
        "#EXTM3U\n#EXTINF:4.0,\n../../../etc/passwd\n",
    )
    _record(relay, seg_dir)
    # 不是 ffmpeg 写的形态 → 整份弃用，而不是照抄成 token
    assert relay.local_playlist("sid1") is None


def test_local_playlist_absent_before_first_segment(tmp_path):
    relay = LiveRelay(transport=_Transport())
    seg_dir = tmp_path / "live_segments" / "sid1"
    seg_dir.mkdir(parents=True)
    _record(relay, seg_dir)
    # 还没切出第一片：没有播放列表文件
    assert relay.local_playlist("sid1") is None
    # 列表文件存在但内容为空（ffmpeg 刚创建）
    (seg_dir / PLAYLIST_NAME).write_text("", encoding="utf-8")
    assert relay.local_playlist("sid1") is None


def test_fetch_object_reads_local_segment_without_network(tmp_path):
    relay = LiveRelay(transport=_Transport())
    seg_dir = tmp_path / "live_segments" / "sid1"
    _write_playlist(seg_dir)
    payload = b"\x47" + b"payload" * 64
    (seg_dir / "seg_00002.ts").write_bytes(payload)
    transport = _Transport()
    relay._transport = transport
    _record(relay, seg_dir)

    text = relay.local_playlist("sid1").decode("utf-8")
    token = next(line for line in text.splitlines() if line and not line.startswith("#"))
    content_type, body = asyncio.run(relay.fetch_object("sid1", token))

    assert content_type == SEGMENT_TYPE
    assert body == payload
    assert transport.calls == []  # 本地分片绝不回源


def test_local_segment_missing_on_disk_is_404(tmp_path):
    relay = LiveRelay(transport=_Transport())
    seg_dir = tmp_path / "live_segments" / "sid1"
    _write_playlist(seg_dir)
    _record(relay, seg_dir)
    text = relay.local_playlist("sid1").decode("utf-8")
    token = next(line for line in text.splitlines() if line and not line.startswith("#"))
    # 列表已登记但文件被清掉：按 404 处理，让播放器重试而不是拿半截数据
    with pytest.raises(KeyError):
        asyncio.run(relay.fetch_object("sid1", token))


def test_fetch_playlist_refuses_flv_lease():
    relay = LiveRelay(transport=_Transport(_Response(content=b"#EXTM3U\n")))
    relay.open_lease(
        "sid1",
        platform="kuaishou",
        room_id="1",
        line=LiveLine(url="https://cdn.example/a.flv", protocol=PROTOCOL_FLV),
    )
    # FLV 源的「播放列表」就是流本身，去取它没有意义
    with pytest.raises(KeyError):
        asyncio.run(relay.fetch_playlist("sid1"))


def test_segment_argv_writes_live_playlist():
    argv = build_segment_argv(
        "ffmpeg", LiveLine(url="https://cdn.example/a.flv"), __import__("pathlib").Path("d")
    )
    assert argv[argv.index("-segment_list_type") + 1] == "m3u8"
    assert argv[argv.index("-segment_list") + 1].endswith(PLAYLIST_NAME)
    assert argv[argv.index("-segment_list_flags") + 1] == "+live"
    assert argv[argv.index("-segment_list_size") + 1] == str(PLAYLIST_WINDOW)
    assert argv[argv.index("-segment_time") + 1] == str(SEGMENT_SECONDS)
    # 首轮不带续号参数，与已验收的形态一致
    assert "-segment_start_number" not in argv


def test_segment_argv_keeps_continuous_timestamps():
    """分片时间戳必须连续，否则 HLS 播放器串不成时间轴（真实踩过）。

    `-reset_timestamps 1` 会让每段都从 ~0 重新计时：分片单独能解码、列表也正常，
    但播放器播完第一段就卡住。录制端与播放端共用这份分片，所以这条参数只能去掉。
    """
    argv = build_segment_argv(
        "ffmpeg", LiveLine(url="https://cdn.example/a.flv"), __import__("pathlib").Path("d")
    )
    assert "-reset_timestamps" not in argv


def test_segment_argv_resumes_numbering_after_reconnect():
    argv = build_segment_argv(
        "ffmpeg",
        LiveLine(url="https://cdn.example/a.flv"),
        __import__("pathlib").Path("d"),
        start_number=7,
    )
    # 重连必须续号，否则 ffmpeg 从 seg_00000 重写，把上一轮录到的分片覆盖掉
    assert argv[argv.index("-segment_start_number") + 1] == "7"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(live_settings.live_settings, "_runtime_dir", tmp_path)
    monkeypatch.setattr(live_settings.live_settings, "_data", dict(live_settings.DEFAULTS))
    monkeypatch.setattr(live_settings.live_settings, "_loaded", False)
    monkeypatch.setattr(live_settings.live_settings, "_callbacks", [])
    monkeypatch.setattr(live_state.live_state, "_runtime_dir", tmp_path)
    monkeypatch.setattr(live_state.live_state, "_loaded", False)
    monkeypatch.setattr(live_state.live_state, "_rooms", {})
    manager = live_session.session_manager
    monkeypatch.setattr(manager, "_runtime_dir", tmp_path)
    monkeypatch.setattr(manager, "_loaded", True)
    monkeypatch.setattr(manager, "_sessions", {})
    monkeypatch.setattr(manager, "_queue", [])
    monkeypatch.setattr(manager, "_tasks", {})
    monkeypatch.setattr(manager, "_handles", {})
    fresh = LiveRelay(transport=_Transport())
    monkeypatch.setattr(live_relay, "relay", fresh)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def test_router_serves_local_playlist_for_flv_session(client, tmp_path):
    seg_dir = tmp_path / "live_segments" / "sid1"
    _write_playlist(seg_dir)
    # FLV 源也要能播：播放端读的是本地分片，与源协议无关
    _record(live_relay.relay, seg_dir, PROTOCOL_FLV)

    response = client.get("/api/live/hls/sid1/index.m3u8")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(PLAYLIST_TYPE)
    assert response.headers["cache-control"] == "no-store"
    text = response.text
    assert "seg_00002.ts" not in text and str(tmp_path) not in text


def test_router_serves_local_segment_bytes(client, tmp_path):
    seg_dir = tmp_path / "live_segments" / "sid1"
    _write_playlist(seg_dir)
    payload = b"\x47" * 377
    (seg_dir / "seg_00002.ts").write_bytes(payload)
    _record(live_relay.relay, seg_dir)

    playlist = client.get("/api/live/hls/sid1/index.m3u8").text
    token = next(line for line in playlist.splitlines() if line and not line.startswith("#"))
    segment = client.get(f"/api/live/hls/sid1/{token}")
    assert segment.status_code == 200
    assert segment.content == payload


def test_router_serves_empty_playlist_while_first_segment_pending(client, tmp_path):
    """FLV 会话还没切出第一片时，播放列表要 200 空窗口，不能 404。

    2026-12-03 现场：会话状态已经是 live、平台侧还在拉流，前端拿 index.m3u8 连续 404，
    hls.js 用完 manifestLoadingMaxRetry 就报 fatal，播放器停在「播放失败」永不恢复，
    而十几个分片其实一直在写。
    """
    seg_dir = tmp_path / "live_segments" / "sid1"
    seg_dir.mkdir(parents=True, exist_ok=True)
    _record(live_relay.relay, seg_dir, PROTOCOL_FLV)

    response = client.get("/api/live/hls/sid1/index.m3u8")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(PLAYLIST_TYPE)
    text = response.text
    assert text.startswith("#EXTM3U")
    assert "#EXT-X-TARGETDURATION:" in text
    # 空窗口：没有任何分片行，也别把本地路径泄漏出去
    assert not [line for line in text.splitlines() if line and not line.startswith("#")]
    assert str(tmp_path) not in text


def test_router_rejects_unknown_session_and_traversal(client):
    assert client.get("/api/live/hls/nope/index.m3u8").status_code == 404
    assert client.get("/api/live/hls/sid1/..%2F.env").status_code == 404


def test_ws_live_pushes_snapshot_frame(client):
    with client.websocket_connect("/api/live/ws/live") as websocket:
        frame = websocket.receive_json()
    # 与 GET /sessions 同形，前端可直接拿它覆盖缓存
    assert frame["type"] == "live_snapshot"
    assert isinstance(frame["ts"], int)
    assert frame["items"] == []
    assert frame["running"] == 0 and frame["queued"] == 0
    assert frame["effective_limit"] == 4
