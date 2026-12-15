# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直播模块扩展能力测试：IPTV/M3U、RecommendProvider、弹幕密度、配置备份与路由契约。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.services import live_danmaku, live_session, live_settings, live_state
from api.services.live_sites.base import PROTOCOL_FLV, PROTOCOL_HLS, RecommendProvider, STATUS_LIVE
from api.services.live_sites.errors import StreamUnavailable
from api.services.live_sites.sites.bilibili import BilibiliSite
from api.services.live_sites.sites.douyu import DouyuSite
from api.services.live_sites.sites.huya import HuyaSite
from api.services.live_sites.sites.iptv import IptvSite, parse_m3u


class _FakeTransport:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self._status = status_code

    async def get(self, url: str, headers=None, params=None, timeout: float = 10.0):
        return SimpleNamespace(
            status_code=self._status,
            text=json.dumps(self._payload, ensure_ascii=False),
            json=lambda: self._payload,
        )


def test_parse_m3u_extracts_channels_and_groups():
    raw = """#EXTM3U
#EXTINF:-1 tvg-id="cctv1" group-title="央视",CCTV-1 综合
https://live.example.com/cctv1/index.m3u8
#EXTINF:-1 group-title="卫视",湖南卫视
http://live.example.com/hunan.flv
"""
    channels = parse_m3u(raw)
    assert len(channels) == 2
    assert channels[0] == {
        "name": "CCTV-1 综合",
        "group": "央视",
        "url": "https://live.example.com/cctv1/index.m3u8",
    }
    assert channels[1]["name"] == "湖南卫视"
    assert channels[1]["url"] == "http://live.example.com/hunan.flv"


def test_iptv_site_protocol_and_validation():
    site = IptvSite(transport=_FakeTransport({}))
    detail = asyncio.run(site.get_room_detail("https://tv.example.com/stream.m3u8"))
    assert detail.status == STATUS_LIVE

    hls_info = asyncio.run(site.get_play_info("https://tv.example.com/stream.m3u8"))
    assert hls_info.lines[0].protocol == PROTOCOL_HLS

    flv_info = asyncio.run(site.get_play_info("http://tv.example.com/live.flv?k=1"))
    assert flv_info.lines[0].protocol == PROTOCOL_FLV

    with pytest.raises(StreamUnavailable):
        asyncio.run(site.get_play_info("not-a-url"))


def test_recommend_providers_parse_platform_lists():
    bili = BilibiliSite(
        transport=_FakeTransport(
            {
                "code": 0,
                "data": {
                    "list": [
                        {
                            "roomid": 1001,
                            "uname": "UP主甲",
                            "title": "直播标题",
                            "cover": "https://img/a.jpg",
                            "online": 12345,
                            "area_name": "科技",
                        }
                    ]
                },
            }
        )
    )
    assert isinstance(bili, RecommendProvider)
    b_items = asyncio.run(bili.get_recommend_rooms(1))
    assert b_items == [
        {
            "platform": "bilibili",
            "room_id": "1001",
            "anchor_name": "UP主甲",
            "title": "直播标题",
            "cover": "https://img/a.jpg",
            "online": 12345,
            "area": "科技",
        }
    ]

    douyu = DouyuSite(
        transport=_FakeTransport(
            {
                "error": 0,
                "data": {
                    "rl": [
                        {
                            "rid": 2002,
                            "nn": "斗鱼主播",
                            "rn": "开黑",
                            "rs1": "https://img/b.jpg",
                            "ol": 9999,
                            "c2name": "网游",
                        }
                    ]
                },
            }
        )
    )
    d_items = asyncio.run(douyu.get_recommend_rooms(1))
    assert d_items[0]["room_id"] == "2002"
    assert d_items[0]["anchor_name"] == "斗鱼主播"

    huya = HuyaSite(
        transport=_FakeTransport(
            {
                "data": {
                    "datas": [
                        {
                            "profileRoom": "3003",
                            "nick": "虎牙主播",
                            "introduction": "上分中",
                            "screenshot": "https://img/c.jpg",
                            "totalCount": 8888,
                            "gameFullName": "英雄联盟",
                        }
                    ]
                }
            }
        )
    )
    h_items = asyncio.run(huya.get_recommend_rooms(1))
    assert h_items[0]["room_id"] == "3003"
    assert h_items[0]["area"] == "英雄联盟"


def test_danmaku_density_finds_peak_and_highlights(tmp_path):
    jsonl = tmp_path / "demo.danmaku.jsonl"
    events = [
        {"type": "chat", "ts": 1.0, "content": "a"},
        {"type": "chat", "ts": 2.0, "content": "b"},
        # 20-30s 区间密集爆发 8 条
        *[
            {"type": "chat", "ts": 20.0 + i * 0.5, "content": f"hi{i}"}
            for i in range(8)
        ],
        {"type": "gift", "ts": 41.0, "content": "rocket"},
    ]
    jsonl.write_text(
        "\n".join(json.dumps(e) for e in events),
        encoding="utf-8",
    )

    density = live_danmaku.danmaku_density(jsonl, bucket_seconds=10)
    assert density["total"] == 11
    assert density["peak_sec"] == 20
    assert 20 in density["highlights"]
    assert len(density["buckets"]) == 5


def test_backup_export_and_restore(tmp_path, monkeypatch):
    state_mgr = live_state.LiveState(runtime_dir=tmp_path)
    monkeypatch.setattr(live_state, "rooms", state_mgr.rooms)
    monkeypatch.setattr(live_state, "add_room", state_mgr.add_room)
    monkeypatch.setattr(live_state, "set_watch", state_mgr.set_watch)
    monkeypatch.setattr(live_state, "set_auto_record", state_mgr.set_auto_record)
    monkeypatch.setattr(live_state, "set_preferred_quality", state_mgr.set_preferred_quality)
    monkeypatch.setattr(live_state, "set_record_rules", state_mgr.set_record_rules)

    settings_mgr = live_settings.LiveSettings(runtime_dir=tmp_path)
    monkeypatch.setattr(live_settings, "get", settings_mgr.get)
    monkeypatch.setattr(live_settings, "apply_settings", settings_mgr.apply_settings)

    live_settings.apply_settings({"max_concurrency": 6, "auto_record": False})
    room, _ = live_state.add_room("bilibili", "777", name="测试房")
    assert room is not None
    live_state.set_auto_record(room["id"], True)
    live_state.set_preferred_quality(room["id"], "10000")
    live_state.set_record_rules(room["id"], record_keywords="歌回")

    bundle = live_settings.export_backup()
    assert bundle["settings"]["max_concurrency"] == 6
    assert len(bundle["rooms"]) == 1

    # 清空后恢复
    fresh_state = live_state.LiveState(runtime_dir=tmp_path / "fresh")
    monkeypatch.setattr(live_state, "rooms", fresh_state.rooms)
    monkeypatch.setattr(live_state, "add_room", fresh_state.add_room)
    monkeypatch.setattr(live_state, "set_watch", fresh_state.set_watch)
    monkeypatch.setattr(live_state, "set_auto_record", fresh_state.set_auto_record)
    monkeypatch.setattr(live_state, "set_preferred_quality", fresh_state.set_preferred_quality)
    monkeypatch.setattr(live_state, "set_record_rules", fresh_state.set_record_rules)

    live_settings.apply_settings({"max_concurrency": 2, "auto_record": True})
    summary = live_settings.restore_backup(bundle)
    assert summary == {"settings_restored": True, "rooms_restored": 1}
    assert live_settings.get()["max_concurrency"] == 6
    restored = live_state.rooms()
    assert len(restored) == 1
    assert restored[0]["record_keywords"] == "歌回"
    assert restored[0]["auto_record"] is True


def test_live_extension_routes(tmp_path, monkeypatch):
    state_mgr = live_state.LiveState(runtime_dir=tmp_path)
    monkeypatch.setattr(live_state, "rooms", state_mgr.rooms)
    client = TestClient(app)

    m3u_res = client.post(
        "/api/live/iptv/parse-m3u",
        json={"content": "#EXTINF:-1,测试台\nhttps://example.com/a.m3u8\n"},
    )
    assert m3u_res.status_code == 200
    assert m3u_res.json()["total"] == 1

    monkeypatch.setattr(
        live_session,
        "session",
        lambda sid: {"sid": sid, "merged_path": str(tmp_path / "rec.mp4")},
    )
    (tmp_path / "rec.danmaku.jsonl").write_text(
        json.dumps({"type": "chat", "ts": 12.0, "content": "666"}) + "\n",
        encoding="utf-8",
    )
    den_res = client.get("/api/live/sessions/ls_1/danmaku-density?bucket_seconds=10")
    assert den_res.status_code == 200
    assert den_res.json()["total"] == 1
    assert den_res.json()["peak_sec"] == 10

    bkp = client.get("/api/live/backup")
    assert bkp.status_code == 200
    assert "settings" in bkp.json()


def test_transport_injects_platform_auth_cookie(monkeypatch):
    from api.services import platform_auth
    from api.services.live_sites.transport import HttpxAsyncTransport

    monkeypatch.setattr(
        platform_auth,
        "get_cookies",
        lambda key: "SESSDATA=abc123" if key == "bili" else "",
    )
    t = HttpxAsyncTransport(platform_id="bilibili")
    merged = t._merge_cookie({"Referer": "https://live.bilibili.com/"})
    assert merged["Cookie"] == "SESSDATA=abc123"
    assert merged["Referer"] == "https://live.bilibili.com/"

    # 已有 Cookie 时不覆盖
    explicit = t._merge_cookie({"cookie": "SESSDATA=custom"})
    assert explicit == {"cookie": "SESSDATA=custom"}


def test_flv_relay_404_when_missing_or_hls(tmp_path, monkeypatch):
    from api.services import live_relay
    from api.services.live_sites.base import LiveLine

    client = TestClient(app)
    assert client.get("/api/live/flv/missing_sid").status_code == 404

    live_relay.relay.open_lease(
        "ls_hls_only",
        platform="twitch",
        room_id="shroud",
        line=LiveLine(url="https://usher.ttvnw.net/a.m3u8", protocol=PROTOCOL_HLS),
        segment_dir=tmp_path,
    )
    try:
        assert client.get("/api/live/flv/ls_hls_only").status_code == 404
    finally:
        live_relay.relay.close_lease("ls_hls_only")


def test_twitch_kick_youtube_adapters():
    from api.services.live_sites.sites.kick import KickSite
    from api.services.live_sites.sites.twitch import TwitchSite
    from api.services.live_sites.sites.youtube import YouTubeLiveSite

    class _SeqTransport:
        def __init__(self, responses):
            self._responses = list(responses)

        async def get(self, url, headers=None, timeout=10.0):
            return self._responses.pop(0)

        async def post(self, url, headers=None, data=None, timeout=10.0, content=None):
            return self._responses.pop(0)

    def _resp(text: str, status: int = 200):
        return SimpleNamespace(status_code=status, text=text, content=text.encode())

    # Twitch
    tw = TwitchSite(
        transport=_SeqTransport(
            [
                _resp(
                    json.dumps(
                        {
                            "data": {
                                "user": {
                                    "id": "1",
                                    "login": "shroud",
                                    "displayName": "shroud",
                                    "stream": {"id": "99", "title": "FPS Live"},
                                }
                            }
                        }
                    )
                ),
                _resp(
                    json.dumps(
                        {
                            "data": {
                                "streamPlaybackAccessToken": {
                                    "value": "tok",
                                    "signature": "sig",
                                }
                            }
                        }
                    )
                ),
                _resp(
                    '#EXTM3U\n#EXT-X-STREAM-INF:VIDEO="chunked"\nhttps://edge.twitch.tv/src.m3u8\n'
                ),
            ]
        )
    )
    tw_detail = asyncio.run(tw.get_room_detail("shroud"))
    assert tw_detail.status == STATUS_LIVE
    assert tw_detail.title == "FPS Live"
    tw_play = asyncio.run(tw.get_play_info("shroud"))
    assert tw_play.lines[0].protocol == PROTOCOL_HLS
    assert tw_play.lines[0].quality_id == "chunked"

    # Kick
    kc = KickSite(
        transport=_SeqTransport(
            [
                _resp(
                    json.dumps(
                        {
                            "id": 42,
                            "slug": "xqc",
                            "user": {"username": "xQc"},
                            "livestream": {"is_live": True, "session_title": "Just Chatting"},
                            "playback_url": "https://fa723fc1b171.us-west-2.playback.live-video.net/a.m3u8",
                        }
                    )
                )
            ]
        )
    )
    kc_play = asyncio.run(kc.get_play_info("xqc"))
    assert kc_play.lines[0].protocol == PROTOCOL_HLS
    assert "playback.live-video.net" in kc_play.lines[0].url

    # YouTube Live
    yt_html = (
        '<script>var ytInitialPlayerResponse = {"videoDetails":{"isLive":true,'
        '"title":"Lofi Radio","author":"Lofi Girl","channelId":"UC123"},'
        '"streamingData":{"hlsManifestUrl":"https://manifest.googlevideo.com/live.m3u8"}};</script>'
    )
    yt = YouTubeLiveSite(transport=_SeqTransport([_resp(yt_html)]))
    yt_play = asyncio.run(yt.get_play_info("@LofiGirl"))
    assert yt_play.lines[0].protocol == PROTOCOL_HLS
    assert yt_play.lines[0].url == "https://manifest.googlevideo.com/live.m3u8"


def test_watch_flv_direct_skips_ffmpeg_until_upgrade_or_fallback(tmp_path):
    from api.services.live_session import (
        LiveRecorder,
        LiveSessionManager,
        STATUS_COMPLETED,
        STATUS_LIVE,
        STATUS_WATCHED,
    )
    from api.services.live_sites.base import LiveLine, LivePlayInfo, LiveRoomDetail

    class _FakeHandle:
        def __init__(self, gate):
            self._gate = gate
            self.terminated = False

            class _Stream:
                async def read(self) -> bytes:
                    return b""

            self.stderr = _Stream()

        async def wait(self) -> None:
            await self._gate.wait()

        def terminate(self) -> None:
            self.terminated = True
            self._gate.set()

    class _FakeRecorder(LiveRecorder):
        def __init__(self, gate):
            super().__init__(executable="ffmpeg")
            self._gate = gate
            self.spawn_calls = 0

        def executable(self) -> str:
            return "ffmpeg"

        async def spawn(self, argv, cwd):
            self.spawn_calls += 1
            (cwd / "seg_00000.ts").write_bytes(b"ts" * 10)
            return _FakeHandle(self._gate)

        async def merge(self, segment_dir, output_path):
            output_path.write_bytes(b"mp4")
            return True

    class _FlvAdapter:
        async def get_room_detail(self, room_id: str) -> LiveRoomDetail:
            return LiveRoomDetail(platform="bilibili", room_id=room_id, status=STATUS_LIVE, title="FLV")

        async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
            return LivePlayInfo(
                platform="bilibili",
                room_id=room_id,
                lines=[LiveLine(url="https://cdn.example.com/live.flv", protocol=PROTOCOL_FLV)],
            )

    async def run():
        gate = asyncio.Event()
        rec = _FakeRecorder(gate)
        mgr = LiveSessionManager(
            settings_getter=lambda: {
                "max_concurrency": 4,
                "queue_capacity": 10,
                "watch_flv_direct": True,
                "reconnect_max": 0,
                "record_max_gb": 50,
                "watch_buffer_seconds": 36,
            },
            adapter_getter=lambda pid: _FlvAdapter(),
            recorder=rec,
            runtime_dir=tmp_path / "rt",
            data_dir=tmp_path / "data",
        )
        # 1) 纯看播启动：不应调用 recorder.spawn
        sess, code = await mgr.start({"id": "r1", "platform": "bilibili", "room_id": "100"}, record=False)
        assert code == "" and sess is not None
        sid = sess["sid"]
        await asyncio.sleep(0.05)
        assert mgr.session(sid).status == STATUS_LIVE
        assert rec.spawn_calls == 0

        # 2) 点升级录制：此时才按需启动 ffmpeg
        ok, err = mgr.upgrade_to_record(sid)
        assert ok and err == ""
        await asyncio.sleep(0.05)
        assert rec.spawn_calls == 1
        assert mgr.session(sid).record is True

        # 3) 停止后正常定稿入库
        mgr.stop(sid)
        await mgr._tasks[sid]
        assert mgr.session(sid).status == STATUS_COMPLETED

        # 4) 再起一个纯看播并直接停止：全程 0 次 spawn
        gate.clear()
        sess2, _ = await mgr.start({"id": "r2", "platform": "bilibili", "room_id": "101"}, record=False)
        await asyncio.sleep(0.05)
        assert rec.spawn_calls == 1
        mgr.stop(sess2["sid"])
        await mgr._tasks[sess2["sid"]]
        assert mgr.session(sess2["sid"]).status == STATUS_WATCHED
        assert rec.spawn_calls == 1

    asyncio.run(run())


def test_twitch_kick_youtube_danmaku_decoders():
    from api.services.live_sites.base import DanmakuProvider
    from api.services.live_sites.kick_danmaku import decode_kick_pusher_message
    from api.services.live_sites.sites.kick import KickSite
    from api.services.live_sites.sites.twitch import TwitchSite
    from api.services.live_sites.sites.youtube import YouTubeLiveSite
    from api.services.live_sites.twitch_danmaku import parse_twitch_irc_line
    from api.services.live_sites.youtube_danmaku import decode_youtube_chat_response

    assert isinstance(TwitchSite(), DanmakuProvider)
    assert isinstance(KickSite(), DanmakuProvider)
    assert isinstance(YouTubeLiveSite(), DanmakuProvider)

    # Twitch IRC
    irc = "@id=msg1;display-name=ShroudFan :sf!sf@sf.tmi.twitch.tv PRIVMSG #shroud :nice shot!\r\n"
    tw_evs = parse_twitch_irc_line(irc, now=100.0)
    assert tw_evs == [{"id": "msg1", "type": "chat", "user": "ShroudFan", "content": "nice shot!", "ts": 100.0}]

    # Kick Pusher
    pusher = json.dumps(
        {
            "event": "App\\Events\\ChatMessageEvent",
            "data": json.dumps({"id": "k1", "content": "W stream", "sender": {"username": "viewer1"}}),
        }
    )
    kc_ev = decode_kick_pusher_message(pusher, now=200.0)
    assert kc_ev == {"id": "k1", "type": "chat", "user": "viewer1", "content": "W stream", "ts": 200.0}

    # YouTube Live Chat
    yt_payload = {
        "continuationContents": {
            "liveChatContinuation": {
                "actions": [
                    {
                        "addChatItemAction": {
                            "item": {
                                "liveChatTextMessageRenderer": {
                                    "id": "y1",
                                    "authorName": {"simpleText": "Alice"},
                                    "message": {"runs": [{"text": "Hello "}, {"text": "world"}]},
                                }
                            }
                        }
                    },
                    {
                        "addChatItemAction": {
                            "item": {
                                "liveChatPaidMessageRenderer": {
                                    "id": "y2",
                                    "authorName": {"simpleText": "Bob"},
                                    "message": {"runs": [{"text": "SuperChat!"}]},
                                }
                            }
                        }
                    },
                ],
                "continuations": [
                    {"invalidationContinuationData": {"continuation": "next_tok", "timeoutMs": 4000}}
                ],
            }
        }
    }
    yt_evs, next_tok, wait_s = decode_youtube_chat_response(yt_payload, now=300.0)
    assert next_tok == "next_tok"
    assert wait_s == 4.0
    assert yt_evs == [
        {"id": "y1", "type": "chat", "user": "Alice", "content": "Hello world", "ts": 300.0},
        {"id": "y2", "type": "gift", "user": "Bob", "content": "SuperChat!", "ts": 300.0},
    ]
