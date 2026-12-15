# -*- coding: utf-8 -*-
"""直播路由契约：用独立 FastAPI app 跑 TestClient，不启服务、不联网。

P1 起 ``/sessions`` 是真会话，所以这里只测**不触网的路径**：未实现平台明确拒绝、
未知会话 404、会话列表字段齐备；真实录制链路由 ``test_live_concurrency.py``
用 fake adapter / fake recorder 覆盖。
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers.live import router
from api.services import (
    live_probe_patrol,
    live_session,
    live_settings,
    live_state,
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    # 全局单例隔离到临时目录，绝不写用户真实数据目录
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
    # 探针巡检单例也隔离：/platforms 会读它的快照，跨测试串数据会让断言失真
    monkeypatch.setattr(live_probe_patrol, "_patrol", None)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def test_settings_default_and_save(client):
    response = client.get("/api/live/settings")
    assert response.status_code == 200
    data = response.json()
    assert data["max_concurrency"] == 4
    assert data["running"] == 0
    assert data["queued"] == 0
    assert data["recording"] == 0
    assert data["watching"] == 0
    assert data["effective_limit"] == 4
    # 已有两个平台真跑到媒体首字节，不再对外宣称「P0 全未完成」
    assert data["p0_pending"] is False

    saved = client.put("/api/live/settings", json={"max_concurrency": 2})
    assert saved.status_code == 200
    assert saved.json()["max_concurrency"] == 2
    assert client.get("/api/live/settings").json()["max_concurrency"] == 2


def test_start_request_defaults_to_watch_only():
    """``record`` 默认 False：请求里不写就是只看不录，不靠前端自觉。"""
    from api.routers.live import StartSessionRequest

    assert StartSessionRequest(room_id="1").record is False
    assert StartSessionRequest(room_id="1", record=True).record is True


def test_settings_clamps_out_of_range(client):
    assert client.put("/api/live/settings", json={"max_concurrency": 99}).json()[
        "max_concurrency"
    ] == 8


def test_platforms_report_only_real_implementations(client):
    data = client.get("/api/live/platforms").json()
    assert data["total"] == 35
    implemented = {item["id"] for item in data["items"] if item["implemented"]}
    assert implemented == {
        "bilibili", "douyu", "huya", "douyin", "kuaishou", "acfun", "cc",
        "kugoulive", "baidulive", "sixroom",
        "yy", "missevan", "inke", "kilakila", "xiaohongshu", "weibo",
        "iptv", "twitch", "kick", "youtube",
    }
    assert data["implemented_total"] == 20
    assert data["p0_pending"] is False
    assert [group["count"] for group in data["groups"]] == [18, 16, 1]

    by_id = {item["id"]: item for item in data["items"]}
    for platform_id in implemented:
        assert by_id[platform_id]["probe_status"] == "media_first_byte_verified"
        assert by_id[platform_id]["next_action"] == "已接入，可录制"
    # 旧归因「虎牙 CDN 权限拒绝」已被 anticode 重签证伪，页面不得再出现
    assert "权限策略" not in by_id["huya"]["next_action"]
    assert by_id["bigo"]["probe_status"] == "not_implemented"
    # 未实现平台仍然是 implemented=false，不因为「清单里有」就算可用
    assert by_id["bigo"]["implemented"] is False


def test_room_crud_and_watch(client):
    created = client.post(
        "/api/live/rooms", json={"platform": "bilibili", "room_id": "21452505"}
    )
    assert created.status_code == 200
    room = created.json()
    # 已接入平台不再标 pending_p0；开播与否还没证据，所以是 unknown
    assert room["status"] == "unknown"
    room_id = room["id"]

    assert client.get("/api/live/rooms").json()["total"] == 1
    assert client.post(
        "/api/live/rooms", json={"platform": "bilibili", "room_id": "21452505"}
    ).status_code == 409
    assert client.post(
        f"/api/live/rooms/{room_id}/watch", json={"enabled": False}
    ).json()["watch"] is False
    # 自动录是独立开关，接口也要能单独拨
    assert client.post(
        f"/api/live/rooms/{room_id}/auto-record", json={"enabled": True}
    ).json()["auto_record"] is True
    assert client.delete(f"/api/live/rooms/{room_id}").status_code == 200
    assert client.delete(f"/api/live/rooms/{room_id}").status_code == 404


def test_room_url_parsing_and_rejections(client):
    created = client.post(
        "/api/live/rooms", json={"url": "https://live.bilibili.com/777"}
    )
    assert created.status_code == 200
    assert created.json()["room_id"] == "777"
    assert client.post("/api/live/rooms", json={"url": "https://v.douyin.com/abc"}).status_code == 400
    assert client.post("/api/live/rooms", json={"url": "https://huajiao.com/1"}).status_code == 400
    assert client.post("/api/live/rooms", json={"url": "https://example.com/x"}).status_code == 400


def test_sessions_reject_unimplemented_platform_instead_of_faking(client):
    sessions = client.get("/api/live/sessions").json()
    assert sessions["items"] == []
    assert sessions["running"] == 0

    # 2026-11-11 起斗鱼已按参照链路接入，未实现的示例改用 bigo。
    room = client.post(
        "/api/live/rooms", json={"platform": "bigo", "room_id": "1"}
    ).json()
    started = client.post("/api/live/sessions", json={"room_id": room["id"]})
    assert started.status_code == 409
    assert started.json()["detail"]["code"] == "platform_not_implemented"
    assert client.get("/api/live/sessions").json()["items"] == []

    missing = client.post("/api/live/sessions", json={"room_id": "nope"})
    assert missing.status_code == 404


def test_hls_unknown_session_is_404_and_path_traversal_blocked(client):
    hls = client.get("/api/live/hls/sid-1/index.m3u8")
    assert hls.status_code == 404
    assert hls.json()["detail"]["code"] == "session_not_found"
    assert client.get("/api/live/hls/sid-1/..%2Fsecret").status_code in (404, 422)


def test_stop_unknown_session_is_404(client):
    assert client.post("/api/live/sessions/nope/stop").status_code == 404


class _NoNetworkAdapter:
    """探针巡检的假适配器：房间列表为空时一次网络请求都不会发。"""

    id = "bilibili"

    async def get_room_status_batch(self, room_ids):
        return {}

    async def get_room_detail(self, room_id):
        raise AssertionError("空房间列表不该打房间接口")

    async def get_play_info(self, room_id, quality_id=""):
        raise AssertionError("没有在播样本就不该打 playurl")


def test_probe_patrol_endpoints_and_platform_link_check(client, monkeypatch):
    """§25：探针快照有独立接口，结果还要落到 /platforms 的每平台行上。"""
    fake = live_probe_patrol.LiveProbePatrol(
        platform_ids_getter=lambda: ["bilibili"],
        rooms_getter=lambda: [],
        adapter_getter=lambda _: _NoNetworkAdapter(),
        now=lambda: 1000.0,
    )
    monkeypatch.setattr(live_probe_patrol, "_patrol", fake)

    snapshot = client.get("/api/live/probe-patrol").json()
    assert snapshot["interval_seconds"] == 300
    assert snapshot["running"] is False
    assert snapshot["ok"] == 0
    assert snapshot["platforms"] == {}

    ran = client.post("/api/live/probe-patrol/run", json={}).json()
    assert ran["rounds"] == 1
    assert ran["skipped"] == 1
    assert ran["platforms"]["bilibili"]["reason"] == "no_room"

    # 页面只读 /platforms 就能拿到「链路巡检」结果，不必再发第二个请求
    by_id = {
        item["id"]: item for item in client.get("/api/live/platforms").json()["items"]
    }
    assert by_id["bilibili"]["link_check"]["status"] == "skipped"
    assert by_id["bilibili"]["link_check"]["reason"] == "no_room"
    assert by_id["bilibili"]["link_check"]["checked_at"] == 1000.0
    # 没有适配器的平台明确标 not_implemented，不是空状态也不是「正常」
    assert by_id["bigo"]["link_check"]["status"] == "not_implemented"
    assert by_id["bigo"]["link_check"]["reason"] == "not_implemented"


def test_extract_douyin_live_info_from_candidates():
    from media_platform.douyin.client import extract_douyin_user_candidates

    payload = {
        "user_list": [
            {
                "user_info": {
                    "sec_uid": "sec-live",
                    "nickname": "开播主播",
                    "room_id": 7412345678901234567,
                    "room_data": '{"web_rid": "800123456", "title": "今晚连麦"}',
                }
            },
            {
                "user_info": {
                    "sec_uid": "sec-off",
                    "nickname": "未开播主播",
                    "room_id": 0,
                }
            },
        ]
    }
    candidates = extract_douyin_user_candidates(payload)
    assert candidates[0]["is_live"] is True
    assert candidates[0]["web_rid"] == "800123456"
    assert candidates[0]["live_room_id"] == "7412345678901234567"
    assert candidates[0]["live_title"] == "今晚连麦"
    assert candidates[1]["is_live"] is False
    assert candidates[1]["web_rid"] == ""
    assert candidates[1]["live_room_id"] == ""


def test_live_rooms_search_douyin_and_unsupported(client, monkeypatch):
    from api.services import douyin_resolver

    async def fake_search(keyword: str):
        return [
            {
                "sec_uid": "sec-1",
                "nickname": keyword,
                "unique_id": "dy123",
                "short_id": "",
                "follower_count": 100,
                "aweme_count": 10,
                "avatar": "",
                "is_live": True,
                "web_rid": "99887766",
                "live_room_id": "741000",
                "live_title": "直播中",
            }
        ]

    monkeypatch.setattr(douyin_resolver, "search_douyin_live_rooms", fake_search)

    res = client.get("/api/live/rooms/search", params={"platform": "douyin", "q": "测试主播"})
    assert res.status_code == 200
    body = res.json()
    assert body["platform"] == "douyin"
    assert len(body["items"]) == 1
    assert body["items"][0]["web_rid"] == "99887766"

    # 哔哩哔哩/斗鱼已接入，这里换成确实没实现搜索的平台
    bad = client.get("/api/live/rooms/search", params={"platform": "acfun", "q": "测试"})
    assert bad.status_code == 400


def test_live_rooms_search_huya_uses_capability_probe(client, monkeypatch):
    """虎牙走同一支接口；能力靠协议探测，不按平台名写分支。"""
    from api.services.live_sites.sites.huya import HuyaSite

    async def fake_search(self, keyword: str):
        return [
            {
                "sec_uid": "10188",
                "nickname": "DANK1NG",
                "unique_id": "dank1ng",
                "short_id": "",
                "follower_count": 0,
                "aweme_count": 0,
                "avatar": "",
                "is_live": True,
                "web_rid": "10188",
                "live_room_id": "10188",
                "live_title": "够爷们",
            }
        ]

    monkeypatch.setattr(HuyaSite, "search_rooms", fake_search)

    res = client.get("/api/live/rooms/search", params={"platform": "huya", "q": "dank1ng"})
    assert res.status_code == 200
    body = res.json()
    assert body["platform"] == "huya"
    assert body["items"][0]["web_rid"] == "10188"

    # 加了能力不等于所有平台都能搜：没实现 search_rooms 的仍然明确拒绝
    unsupported = client.get("/api/live/rooms/search", params={"platform": "acfun", "q": "x"})
    assert unsupported.status_code == 400
    assert unsupported.json()["detail"]["code"] == "search_unsupported"


def test_live_rooms_search_huya_upstream_failure_is_502(client, monkeypatch):
    from api.services.live_sites.errors import NetworkFailure
    from api.services.live_sites.sites.huya import HuyaSite

    async def boom(self, keyword: str):
        raise NetworkFailure("huya search HTTP 503")

    monkeypatch.setattr(HuyaSite, "search_rooms", boom)
    res = client.get("/api/live/rooms/search", params={"platform": "huya", "q": "x"})
    assert res.status_code == 502
    assert res.json()["detail"]["code"] == "search_upstream_failed"


def test_live_rooms_search_bilibili_and_douyu_use_capability_probe(client, monkeypatch):
    """哔哩哔哩/斗鱼也走同一支接口，能力同样靠协议探测。"""
    from api.services.live_sites.sites.bilibili import BilibiliSite
    from api.services.live_sites.sites.douyu import DouyuSite

    async def fake_bili(self, keyword: str):
        return [{"sec_uid": "66556492", "nickname": keyword, "web_rid": "22174141", "is_live": True}]

    async def fake_douyu(self, keyword: str):
        return [{"sec_uid": "138243", "nickname": keyword, "web_rid": "138243", "is_live": True}]

    monkeypatch.setattr(BilibiliSite, "search_rooms", fake_bili)
    monkeypatch.setattr(DouyuSite, "search_rooms", fake_douyu)

    bili = client.get("/api/live/rooms/search", params={"platform": "bilibili", "q": "赵俊日"})
    assert bili.status_code == 200
    assert bili.json()["platform"] == "bilibili"
    assert bili.json()["items"][0]["web_rid"] == "22174141"

    douyu = client.get("/api/live/rooms/search", params={"platform": "douyu", "q": "洞主"})
    assert douyu.status_code == 200
    assert douyu.json()["platform"] == "douyu"
    assert douyu.json()["items"][0]["web_rid"] == "138243"


def test_live_rooms_search_bilibili_risk_control_is_502(client, monkeypatch):
    """-352 风控属于上游失败，不能让用户看到「空结果」。"""
    from api.services.live_sites.errors import ApiChanged
    from api.services.live_sites.sites.bilibili import BilibiliSite

    async def boom(self, keyword: str):
        raise ApiChanged("bilibili search code=-352")

    monkeypatch.setattr(BilibiliSite, "search_rooms", boom)
    res = client.get("/api/live/rooms/search", params={"platform": "bilibili", "q": "x"})
    assert res.status_code == 502
    assert res.json()["detail"]["code"] == "search_upstream_failed"


def test_parse_share_link_extracts_url_from_share_copy():
    from api.services.live_sites.site_ids import extract_share_url, parse_share_link

    copy = "4- #在抖音，记录美好生活#【千面曦之】正在直播！ https://v.douyin.com/bn7cC66mJNE/ 1@7.com :1pm"
    assert extract_share_url(copy) == "https://v.douyin.com/bn7cC66mJNE/"
    parsed = parse_share_link(copy)
    assert parsed["needs_resolving"] is True
    assert parsed["reason"] == "short_link"

    reflow = parse_share_link("https://webcast.amemv.com/douyin/webcast/reflow/7714956903772130082?app=aweme")
    assert reflow["needs_resolving"] is True
    assert reflow["reason"] == "douyin_reflow"
    assert reflow["reflow_room_id"] == "7714956903772130082"


def test_add_room_resolves_douyin_share_copy(client, monkeypatch):
    from api.services.live_sites import share_resolver

    async def fake_follow(url: str) -> str:
        assert url == "https://v.douyin.com/bn7cC66mJNE/"
        return "https://webcast.amemv.com/douyin/webcast/reflow/7714956903772130082?app=aweme"

    async def fake_reflow(reflow_id: str):
        assert reflow_id == "7714956903772130082"
        return {"platform": "douyin", "room_id": "389226333700", "name": "千面曦之"}

    monkeypatch.setattr(share_resolver, "_follow_short_link", fake_follow)
    monkeypatch.setattr(share_resolver, "_resolve_douyin_reflow", fake_reflow)

    res = client.post(
        "/api/live/rooms",
        json={
            "url": "4- #在抖音，记录美好生活#【千面曦之】正在直播！ https://v.douyin.com/bn7cC66mJNE/ 1@7.com :1pm"
        },
    )
    assert res.status_code == 200
    room = res.json()
    assert room["platform"] == "douyin"
    assert room["room_id"] == "389226333700"
    assert room["name"] == "千面曦之"


def _pb_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_bytes(field_no: int, data: bytes) -> bytes:
    return _pb_varint((field_no << 3) | 2) + _pb_varint(len(data)) + data


def _pb_int(field_no: int, value: int) -> bytes:
    return _pb_varint((field_no << 3) | 0) + _pb_varint(value)


def test_decode_douyin_danmaku_frame_and_router(client):
    import gzip
    from api.services import live_session
    from api.services.live_sites.douyin_danmaku import decode_danmaku_frame

    user = _pb_int(1, 12345) + _pb_bytes(3, "测试观众".encode("utf-8"))
    chat = _pb_bytes(2, user) + _pb_bytes(3, "主播666".encode("utf-8"))
    msg = _pb_bytes(1, b"WebcastChatMessage") + _pb_bytes(2, chat) + _pb_int(3, 999)
    resp = _pb_bytes(1, msg)
    frame = _pb_bytes(8, gzip.compress(resp))

    events = decode_danmaku_frame(frame)
    assert len(events) == 1
    assert events[0]["type"] == "chat"
    assert events[0]["user"] == "测试观众"
    assert events[0]["content"] == "主播666"

    live_session.session_manager._danmaku_buffers["sid-test"] = [{**events[0], "seq": 1}]
    try:
        res = client.get("/api/live/sessions/sid-test/danmaku")
        assert res.status_code == 200
        assert res.json()["items"][0]["content"] == "主播666"
    finally:
        live_session.session_manager._danmaku_buffers.pop("sid-test", None)


def test_session_record_endpoint_refuses_downgrade_and_unknown_sid(client):
    """会话内补录只做单向升级：关录制被拒，未知会话 404。"""
    denied = client.post("/api/live/sessions/whatever/record", json={"record": False})
    assert denied.status_code == 409
    assert denied.json()["detail"]["code"] == "record_downgrade_unsupported"

    missing = client.post("/api/live/sessions/nope/record", json={"record": True})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "session_not_found"


def test_room_qualities_lists_only_real_options(client, monkeypatch):
    """档位表只列适配器真的给过的档位，两种键名都要归一成 id/label。"""
    from api.services.live_sites import registry
    from api.services.live_sites.base import LiveLine, LivePlayInfo

    class _Adapter:
        async def get_play_info(self, room_id: str, quality_id: str = "") -> LivePlayInfo:
            return LivePlayInfo(
                platform="bilibili",
                room_id=room_id,
                lines=[LiveLine(url="https://cdn.example/live.flv")],
                qualities=[
                    {"quality_id": "10000", "quality_label": "原画"},
                    {"id": "250", "label": "超清"},
                    {"quality_id": "10000", "quality_label": "原画"},
                ],
                applied_quality_id="10000",
            )

    room, code = live_state.live_state.add_room("bilibili", "777", "测试房")
    assert code == ""
    monkeypatch.setattr(registry, "get", lambda platform: _Adapter())
    data = client.get(f"/api/live/rooms/{room['id']}/qualities").json()
    assert data["implemented"] is True
    assert data["items"] == [
        {"id": "10000", "label": "原画"},
        {"id": "250", "label": "超清"},
    ]
    assert data["applied_quality_label"] == "原画"

    assert client.get("/api/live/rooms/not-a-room/qualities").status_code == 404


def test_room_qualities_survive_platform_error(client, monkeypatch):
    """查档位失败只影响下拉，不许把页面打成 500。"""
    from api.services.live_sites import registry
    from api.services.live_sites.errors import StreamUnavailable

    class _Adapter:
        async def get_play_info(self, room_id: str, quality_id: str = ""):
            raise StreamUnavailable("douyin: enter 未下发 stream_url")

    room, _ = live_state.live_state.add_room("douyin", "888", "主播房")
    monkeypatch.setattr(registry, "get", lambda platform: _Adapter())
    response = client.get(f"/api/live/rooms/{room['id']}/qualities")
    assert response.status_code == 200
    assert response.json()["items"] == []
    assert "stream_url" in response.json()["reason"]


def test_session_record_endpoint_returns_upgraded_session(client, monkeypatch):
    """补录成功的返回体：record 置真 + 记升级时间，前端据此改开关与文案。"""
    from api.services.live_session import LiveSessionRecord

    record = LiveSessionRecord(
        sid="sid-up",
        room_key="room-1",
        room_id="777",
        platform="bilibili",
        status="live",
        record=False,
        created_at=1.0,
        started_at=1.0,
    )
    manager = live_session.session_manager
    monkeypatch.setattr(manager, "_sessions", {"sid-up": record})
    monkeypatch.setattr(manager, "_reclaim", {})

    response = client.post("/api/live/sessions/sid-up/record", json={"record": True})
    assert response.status_code == 200
    session = response.json()["session"]
    assert session["record"] is True
    assert session["record_upgraded_at"] > 0


def test_session_quality_endpoint_updates_quality(client, monkeypatch):
    """会话中换档的返回体：quality_id 改掉，会话本身不换（sid 不变）。"""
    from api.services.live_session import LiveSessionRecord

    record = LiveSessionRecord(
        sid="sid-q",
        room_key="room-1",
        room_id="777",
        platform="douyin",
        status="live",
        record=False,
        quality_id="",
        created_at=1.0,
        started_at=1.0,
    )
    manager = live_session.session_manager
    monkeypatch.setattr(manager, "_sessions", {"sid-q": record})
    monkeypatch.setattr(manager, "_handles", {})

    response = client.post("/api/live/sessions/sid-q/quality", json={"quality_id": "SD1"})
    assert response.status_code == 200
    session = response.json()["session"]
    assert session["sid"] == "sid-q"
    assert session["quality_id"] == "SD1"


def test_session_quality_endpoint_rejects_unknown_and_terminal(client):
    """不存在的会话 404；已经结束的会话 409（不静默假装切成功）。"""
    assert client.post("/api/live/sessions/nope/quality", json={"quality_id": "SD1"}).status_code == 404
    # fixture 里会话表是空的，等价于「找不到」；终态判定由 services 层测试覆盖
    assert (
        client.post("/api/live/sessions/nope/quality", json={"quality_id": ""}).status_code == 404
    )


def test_session_clip_endpoint_merges_recent_segments(client, tmp_path, monkeypatch):
    from api.services.live_session import LiveSessionRecord

    seg_dir = tmp_path / "segs"
    seg_dir.mkdir(parents=True, exist_ok=True)
    for i in range(5):
        (seg_dir / f"seg_{i:05d}.ts").write_bytes(b"ts-data")

    record = LiveSessionRecord(
        sid="sid-clip",
        room_key="room-1",
        room_id="777",
        platform="douyin",
        anchor_name="主播A",
        title="测试直播",
        status="live",
        record=False,
        segment_dir=str(seg_dir),
        created_at=1.0,
        started_at=1.0,
    )
    manager = live_session.session_manager
    monkeypatch.setattr(manager, "_sessions", {"sid-clip": record})
    monkeypatch.setattr(manager, "_data_dir", tmp_path / "data")
    monkeypatch.setattr(manager, "_runtime_dir", tmp_path / "runtime")

    async def fake_merge(sdir, out_path, segments):
        assert len(segments) == 3  # 12s -> 3 segments (4s each)
        out_path.write_bytes(b"mp4-clip-data")
        return True

    monkeypatch.setattr(manager._recorder, "_merge", fake_merge)

    missing = client.post("/api/live/sessions/nope/clip", json={"seconds": 60})
    assert missing.status_code == 404

    res = client.post("/api/live/sessions/sid-clip/clip", json={"seconds": 12})
    assert res.status_code == 200
    clip = res.json()["clip"]
    assert clip["seconds"] == 12
    assert clip["material_id"].startswith("live:sid-clip_clip_")
    assert clip["size"] == len(b"mp4-clip-data")
    assert len(manager.recordings()) == 1


def test_room_quality_and_rules_endpoints(client, monkeypatch):
    from api.services import live_state

    created, _ = live_state.add_room("bilibili", "10086", "测试房间")
    rid = created["id"]

    res_q = client.post(f"/api/live/rooms/{rid}/quality", json={"quality_id": "10000"})
    assert res_q.status_code == 200
    assert res_q.json()["room"]["preferred_quality"] == "10000"

    res_r = client.post(
        f"/api/live/rooms/{rid}/rules",
        json={"record_keywords": "专场,赛事", "record_schedule": "20:00-23:00"},
    )
    assert res_r.status_code == 200
    assert res_r.json()["room"]["record_keywords"] == "专场,赛事"
    assert res_r.json()["room"]["record_schedule"] == "20:00-23:00"


def test_danmaku_jsonl_to_ass_and_live_subtitles(client, tmp_path, monkeypatch):
    import json
    from api.services import live_danmaku, live_session, subtitle

    jsonl = tmp_path / "rec.danmaku.jsonl"
    ass = tmp_path / "rec.danmaku.ass"
    jsonl.write_text(
        "\n".join(
            [
                json.dumps({"offset_sec": 1.2, "text": "前方高能"}),
                json.dumps({"offset_sec": 3.5, "text": "666666"}),
            ]
        ),
        encoding="utf-8",
    )
    count = live_danmaku.danmaku_jsonl_to_ass(jsonl, ass)
    assert count == 2
    content = ass.read_text(encoding="utf-8")
    assert "Dialogue:" in content and "前方高能" in content

    seg_dir = tmp_path / "segs"
    seg_dir.mkdir()
    (seg_dir / "seg_00000.ts").write_bytes(b"ts0")
    (seg_dir / "seg_00001.ts").write_bytes(b"ts1")
    rec = live_session.LiveSessionRecord(
        sid="sid-sub",
        room_key="r1",
        room_id="1",
        platform="douyin",
        status="live",
        segment_dir=str(seg_dir),
    )
    monkeypatch.setattr(live_session.session_manager, "_sessions", {"sid-sub": rec})
    monkeypatch.setattr(subtitle.subtitle_manager, "_whisper_files_ready", lambda: True)
    monkeypatch.setattr(subtitle.subtitle_manager, "_translate_files_ready", lambda: False)

    async def fake_transcribe(path):
        assert path.name == "seg_00000.ts"
        return "zh", [(0.0, 2.0, "大家好欢迎来到直播间")], 4.0

    monkeypatch.setattr(subtitle.subtitle_manager, "transcribe_path", fake_transcribe)
    res = client.get("/api/live/sessions/sid-sub/subtitles")
    assert res.status_code == 200
    assert res.json()["text"] == "大家好欢迎来到直播间"
    assert res.json()["segment"] == "seg_00000.ts"
