# -*- coding: utf-8 -*-
"""关注房间的离线断言（docs/10 §4 / §17.8 的「不伪造」约束）。

会话状态已迁到 ``live_session.LiveSessionManager``（有独立测试），
这里只管房间：不编造开播态、去重口径、已接入平台不再标 pending_p0。
"""

import pytest

from api.services.live_state import LiveState


@pytest.fixture
def state(tmp_path):
    return LiveState(runtime_dir=tmp_path)


def test_implemented_platform_room_is_unknown_not_pending_p0(state):
    room, code = state.add_room("bilibili", "21452505")
    assert code == ""
    # 有适配器了，但「是否在播」还没有证据 → unknown，不是 live 也不是 pending_p0
    assert room["status"] == "unknown"
    assert room["note"] == ""
    # 新加的房间只在关注列表里，**不自动录**：自动录必须是显式决定
    assert room["watch"] is True
    assert room["auto_record"] is False
    assert room["platform_name"] == "哔哩哔哩"


def test_unimplemented_platform_room_keeps_pending_p0_note(state):
    room, code = state.add_room("bigo", "123")
    assert code == ""
    assert room["status"] == "pending_p0"
    assert "P0" in room["note"]


def test_duplicate_room_uses_normalized_key(state):
    state.add_room("twitch", "AbC")
    _, code = state.add_room("twitch", "abc")
    assert code == "duplicate_room"
    # 不同平台同房间号不冲突
    _, code = state.add_room("bilibili", "AbC")
    assert code == ""


def test_invalid_rooms_are_rejected(state):
    assert state.add_room("huajiao", "1")[1] == "retired"
    assert state.add_room("unknown", "1")[1] == "unsupported_platform"
    assert state.add_room("bilibili", "  ")[1] == "empty_room_id"


def test_get_room_returns_none_for_missing(state):
    room, _ = state.add_room("bilibili", "1")
    assert state.get_room(room["id"])["room_id"] == "1"
    assert state.get_room("missing") is None


def test_watch_toggle_and_persistence(tmp_path):
    first = LiveState(runtime_dir=tmp_path)
    room, _ = first.add_room("douyu", "999")
    assert first.set_watch(room["id"], False)["watch"] is False
    assert first.set_watch("missing", True) is None

    second = LiveState(runtime_dir=tmp_path)
    rooms = second.rooms()
    assert len(rooms) == 1
    assert rooms[0]["watch"] is False
    assert rooms[0]["room_id"] == "999"


def test_remove_room(state):
    room, _ = state.add_room("huya", "123")
    assert state.remove_room(room["id"]) is True
    assert state.remove_room(room["id"]) is False
    assert state.rooms() == []


def test_legacy_auto_record_migrates_to_watch_not_auto(tmp_path):
    """旧数据只有一个 auto_record，前端拿它当关注用 —— 迁移要按关注处理。

    关键：迁移后 auto_record 必须是 False。否则一次字段拆分就把用户所有
    关注房间变成自动录制，等于替人决定录满一块盘。
    """
    import json

    (tmp_path / "live_rooms.json").write_text(
        json.dumps(
            {
                "rooms": [
                    {
                        "id": "old1",
                        "platform": "bilibili",
                        "room_id": "111",
                        "name": "旧房间-开",
                        "auto_record": True,
                        "status": "unknown",
                    },
                    {
                        "id": "old2",
                        "platform": "bilibili",
                        "room_id": "222",
                        "name": "旧房间-关",
                        "auto_record": False,
                        "status": "unknown",
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rooms = {room["id"]: room for room in LiveState(runtime_dir=tmp_path).rooms()}
    assert rooms["old1"]["watch"] is True
    assert rooms["old1"]["auto_record"] is False
    assert rooms["old2"]["watch"] is False
    assert rooms["old2"]["auto_record"] is False


def test_new_format_keeps_both_fields_independent(tmp_path):
    """新数据里有 watch 键，两个字段各读各的，不能被迁移逻辑覆盖。"""
    import json

    (tmp_path / "live_rooms.json").write_text(
        json.dumps(
            {
                "rooms": [
                    {
                        "id": "new1",
                        "platform": "bilibili",
                        "room_id": "333",
                        "name": "只看不录",
                        "watch": True,
                        "auto_record": False,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    room = LiveState(runtime_dir=tmp_path).rooms()[0]
    assert room["watch"] is True and room["auto_record"] is False


def test_watch_toggle_does_not_touch_auto_record(state):
    """关注开关与自动录互不牵连 —— 这是本次拆字段的核心不变量。"""
    room, _ = state.add_room("bilibili", "1")
    state.set_auto_record(room["id"], True)
    assert state.get_room(room["id"])["auto_record"] is True

    state.set_watch(room["id"], False)
    after = state.get_room(room["id"])
    assert after["watch"] is False
    assert after["auto_record"] is True, "取消关注不能顺手关掉自动录设置"


def test_auto_record_rejected_for_unimplemented_platform(state):
    """没有取流适配器就不给开自动录：开了也永远不会录，是假承诺。"""
    room, _ = state.add_room("bigo", "123")
    updated, code = state.set_auto_record(room["id"], True)
    assert code == "platform_not_implemented"
    assert updated is None
    assert state.get_room(room["id"])["auto_record"] is False


def test_auto_record_does_not_touch_watch_flag(state):
    """开自动录不动关注状态：两个字段正交，不能替用户改列表可见性。"""
    room, _ = state.add_room("bilibili", "1")
    state.set_watch(room["id"], False)
    state.set_auto_record(room["id"], True)
    after = state.get_room(room["id"])
    assert after["auto_record"] is True
    assert after["watch"] is False, "开自动录不能把房间偷偷塞回关注列表"


def test_auto_record_rooms_ignores_watch_flag(state):
    """调度只认自动录意图：不关注但开自动录的房间照旧要巡检到。"""
    a, _ = state.add_room("bilibili", "1")
    b, _ = state.add_room("bilibili", "2")
    c, _ = state.add_room("bilibili", "3")
    state.set_auto_record(a["id"], True)  # 关注 + 自动录 → 命中
    state.set_auto_record(b["id"], True)
    state.set_watch(b["id"], False)  # 不关注但自动录 → 仍命中
    state.set_watch(c["id"], True)  # 只关注、不自动录 → 不命中

    ids = {room["id"] for room in state.auto_record_rooms()}
    assert ids == {a["id"], b["id"]}


def test_auto_record_off_is_idempotent(state):
    room, _ = state.add_room("bilibili", "1")
    state.set_auto_record(room["id"], True)
    updated, code = state.set_auto_record(room["id"], False)
    assert code == ""
    assert updated["auto_record"] is False
    assert state.set_auto_record("missing", True)[1] == "room_not_found"
