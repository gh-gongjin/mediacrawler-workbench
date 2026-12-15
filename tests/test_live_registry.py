# -*- coding: utf-8 -*-
"""平台清单、注册表与错误分类的离线断言（docs/10 §3 / §10 / §16）。"""

from api.services.live_sites import (
    CASE_INSENSITIVE_ROOM_IDS,
    GROUP_DOMESTIC,
    GROUP_IPTV,
    GROUP_OVERSEAS,
    PLATFORM_GROUPS,
    PROBE_BATCH_A,
    RETIRED_PLATFORMS,
    SUPPORTED_PLATFORMS,
    VOICE_ONLY_PLATFORMS,
    ApiChanged,
    NetworkFailure,
    RateLimited,
    RiskControl,
    SiteRegistry,
    UnknownStatus,
    is_retired_link,
    is_transient,
    normalize_room_key,
    parse_share_link,
    public_payload,
    should_reconnect,
)


def test_platform_list_is_single_source_and_counts():
    assert len(SUPPORTED_PLATFORMS) == 35
    assert len(set(SUPPORTED_PLATFORMS)) == 35
    assert "iptv" in SUPPORTED_PLATFORMS
    groups = [PLATFORM_GROUPS[pid] for pid in SUPPORTED_PLATFORMS]
    assert groups.count(GROUP_DOMESTIC) == 18
    assert groups.count(GROUP_OVERSEAS) == 16
    assert groups.count(GROUP_IPTV) == 1
    assert len(PROBE_BATCH_A) == 5


def test_constants_are_explicit_sets():
    assert len(CASE_INSENSITIVE_ROOM_IDS) == 10
    assert VOICE_ONLY_PLATFORMS == {"missevan", "kilakila"}
    assert len(RETIRED_PLATFORMS) == 11


def test_empty_registry_has_no_implementations():
    """新建的注册表是空的；真实注册发生在 live_sites 包导入时（见下一个用例）。"""
    registry = SiteRegistry()
    assert registry.implemented_ids() == ()
    assert registry.capabilities("bilibili") == frozenset()
    assert registry.get("bilibili") is None
    assert registry.available_ids(list(SUPPORTED_PLATFORMS)) == ()


def test_default_registry_registers_only_verified_platforms():
    """只有 P0 跑到媒体首字节的平台被注册，其余仍是 implemented=false。

    2026-11-11：A 批三家按参照项目签名链路重接后真机 5/5，注册集合从 2 家变 5 家。
    """
    from api.services.live_sites import IMPLEMENTED_PLATFORMS, P0_MEDIA_FIRST_BYTE, registry
    from api.services.live_sites.base import LiveSiteAdapter
    from api.services.live_sites.site_recipe import recipe_for

    assert IMPLEMENTED_PLATFORMS == P0_MEDIA_FIRST_BYTE
    assert set(IMPLEMENTED_PLATFORMS) == {
        "bilibili", "douyu", "huya", "douyin", "kuaishou", "acfun", "cc",
        "kugoulive", "baidulive", "sixroom",
        "yy", "missevan", "inke", "kilakila", "xiaohongshu", "weibo",
        "iptv", "twitch", "kick", "youtube",
    }
    for platform_id in IMPLEMENTED_PLATFORMS:
        adapter = registry.get(platform_id)
        assert isinstance(adapter, LiveSiteAdapter), f"{platform_id} 必须满足最小契约"
        assert "play_info" in registry.capabilities(platform_id)
        assert recipe_for(platform_id) is not None, f"{platform_id} 缺接入骨架清单"
    assert registry.is_implemented("huya") is True
    assert registry.is_implemented("bigo") is False
    assert registry.get("bilibili") is registry.get("bilibili")


def test_registry_caches_adapter_instance():
    registry = SiteRegistry()
    created = []

    class Dummy:
        id = "bilibili"
        name = "哔哩哔哩"

        async def get_room_detail(self, room_id):
            return room_id

    def factory():
        adapter = Dummy()
        created.append(adapter)
        return adapter

    registry.register("bilibili", factory)
    first = registry.get("bilibili")
    second = registry.get("bilibili")
    assert first is second
    assert len(created) == 1
    assert registry.implemented_ids() == ("bilibili",)
    # 清单顺序 + 去重 + 与已实现取交集
    assert registry.available_ids(["douyu", "bilibili", "bilibili", "unknown"]) == ("bilibili",)


def test_registry_rejects_unknown_platform():
    registry = SiteRegistry()
    try:
        registry.register("not-a-platform", lambda: object())
    except ValueError:
        pass
    else:
        raise AssertionError("未登记平台必须拒绝")


def test_room_key_normalization():
    assert normalize_room_key("twitch", "ABC") == "twitch:abc"
    assert normalize_room_key("douyu", " 123 ") == "douyu:123"
    # 平台必须参与 key，否则跨平台房间号会撞车
    assert normalize_room_key("bilibili", "123") != normalize_room_key("huya", "123")


def test_share_link_parsing_is_offline_and_honest():
    assert parse_share_link("https://live.bilibili.com/21452505") == {
        "platform": "bilibili",
        "room_id": "21452505",
    }
    assert parse_share_link("https://v.douyin.com/abc123")["needs_resolving"] is True
    assert parse_share_link("https://example.com/watch?v=1") == {}
    assert parse_share_link("https://live.example.com/channel.m3u8")["platform"] == GROUP_IPTV
    assert is_retired_link("https://huajiao.com/room/1") is True
    assert is_retired_link("https://live.bilibili.com/1") is False


def test_errors_dispatch_by_type_not_message():
    assert is_transient(RateLimited("限流")) is True
    assert is_transient(NetworkFailure("网络")) is True
    assert is_transient(ApiChanged("改版")) is False
    assert is_transient(RiskControl("风控")) is False
    # 消息文本长得像网络失败，也不能被当成可重试
    assert is_transient(UnknownStatus("network failure 5xx")) is False
    assert should_reconnect(NetworkFailure()) is True
    assert should_reconnect(RateLimited(retry_after=30)) is False


def test_public_payload_never_leaks_detail():
    payload = public_payload(RiskControl("需重新登录", detail="cookie=secret; sig=abc"))
    assert "detail" not in payload
    assert payload["code"] == "risk_control"
    assert "secret" not in json_dumps(payload)
    assert payload["next_action"]


def json_dumps(value):
    import json

    return json.dumps(value, ensure_ascii=False)
