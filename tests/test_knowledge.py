# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Knowledge base: store, card extraction, analysis scopes and /api/kb routes."""

import asyncio
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.services import knowledge_analysis, knowledge_card, knowledge_store, knowledge_sync

PLATFORM = "dy"
CREATOR = "creator_1"


@pytest.fixture
def kb_root(tmp_path, monkeypatch):
    """Every knowledge file goes to tmp_path, never the user's .runtime dir."""
    root = tmp_path / "knowledge"
    monkeypatch.setattr(knowledge_store, "kb_dir", lambda: root)
    return root


def _work(
    content_id: str,
    *,
    likes: int = 100,
    collects: int = 10,
    comments: int = 5,
    shares: int = 5,
    kind: str = "video",
    title: str = "",
    desc: str = "",
    series: str = "",
    days_ago: int = 1,
    duration: int = 120,
    tags: list[str] | None = None,
) -> dict:
    return {
        "content_id": content_id,
        "kind": kind,
        "title": title or f"作品 {content_id}",
        "desc": desc or f"{content_id} 的正文内容。第二句给一个观点。",
        "tags": tags or [],
        "duration": duration,
        "published_at": int(time.time()) - days_ago * 86400,
        "likes": likes,
        "collects": collects,
        "comments": comments,
        "shares": shares,
        "cover": "",
        "media_path": "",
        "url": f"https://example.com/{content_id}",
        "series": series,
        "author": "测试博主",
    }


def _seed(creator_id: str = CREATOR, platform: str = PLATFORM) -> None:
    """12 works: 9 baseline, 1 mid, 1 hit (no series), 1 zero-interaction."""
    knowledge_store.upsert_creator(
        {
            "platform": platform,
            "creator_id": creator_id,
            "nickname": "测试博主",
            "scope": "all",
            "state": "idle",
            "work_count": 12,
        }
    )
    works = [_work(f"base_{index}", title=f"职场干货 {index}", series="职场", days_ago=index + 2)
             for index in range(9)]
    works.append(_work("mid_1", collects=20, comments=10, shares=10, title="普通一条", days_ago=12))
    works.append(
        _work("hit_1", collects=300, comments=100, shares=100, title="爆款一条", days_ago=13)
    )
    works.append(
        _work("zero_1", likes=0, collects=0, comments=0, shares=0, title="零互动", days_ago=14)
    )
    knowledge_store.merge_works(platform, creator_id, works)
    knowledge_store.upsert_card(
        platform,
        creator_id,
        {
            "content_id": "base_0",
            "hook": "为什么你越努力越焦虑？",
            "hook_type": "question",
            "tags": ["职场", "成长"],
            "points": ["先承认问题"],
            "quotes": ["努力要有方向"],
            "struct": [{"step": 1, "text": "抛出问题"}],
            "audience": "职场",
            "compare": {"median": 20.83, "current": 20.83, "multiple": 1.0},
            "text": {"platform": "平台文案", "transcript": "", "segments": [], "status": "skipped"},
            "origin": "rule",
            "version": 1,
        },
    )


# ------------------------------------------------------------------- store


def test_merge_works_upserts_without_dropping_old_rows(kb_root):
    knowledge_store.merge_works(PLATFORM, CREATOR, [_work("a"), _work("b")])
    result = knowledge_store.merge_works(PLATFORM, CREATOR, [_work("b", likes=999)])

    assert result == {"added": 0, "updated": 1, "total": 2}
    works = knowledge_store.load_works(PLATFORM, CREATOR)
    assert works["b"]["likes"] == 999
    assert works["a"]["first_seen_at"] == works["a"]["updated_at"]


def test_works_fingerprint_changes_after_new_work(kb_root):
    knowledge_store.merge_works(PLATFORM, CREATOR, [_work("a")])
    first = knowledge_store.works_fingerprint(PLATFORM, CREATOR)
    knowledge_store.merge_works(PLATFORM, CREATOR, [_work("b")])

    assert first != knowledge_store.works_fingerprint(PLATFORM, CREATOR)


def test_safe_shard_path_stays_inside_kb_dir(kb_root):
    path = knowledge_store.works_path(PLATFORM, "../../etc/passwd")

    assert path.parent == kb_root
    assert ".." not in path.name


def test_delete_creator_removes_shards_and_pool_survives(kb_root):
    _seed()
    knowledge_store.save_analysis(PLATFORM, CREATOR, {"fingerprint": "x"})
    knowledge_store.upsert_pool({"title": "独立选题"})

    assert knowledge_store.delete_creator(PLATFORM, CREATOR) is True

    assert knowledge_store.load_works(PLATFORM, CREATOR) == {}
    assert not knowledge_store.works_path(PLATFORM, CREATOR).exists()
    assert not knowledge_store.cards_path(PLATFORM, CREATOR).exists()
    assert not knowledge_store.analysis_path(PLATFORM, CREATOR).exists()
    assert knowledge_store.delete_creator(PLATFORM, CREATOR) is False
    assert [item["title"] for item in knowledge_store.list_pool()] == ["独立选题"]


def test_pool_status_lifecycle_and_clear_done(kb_root):
    todo = knowledge_store.upsert_pool({"title": "待做选题", "refs": []})
    done = knowledge_store.upsert_pool({"title": "已发布选题"})
    knowledge_store.update_pool(done["id"], status="done")

    items = knowledge_store.list_pool()
    assert {item["id"]: item["status"] for item in items} == {
        todo["id"]: "todo",
        done["id"]: "done",
    }

    assert knowledge_store.delete_pool_by_status("done") == 1
    assert [item["title"] for item in knowledge_store.list_pool()] == ["待做选题"]


def test_pool_dedupes_same_work_ref_and_keeps_status(kb_root):
    first = knowledge_store.upsert_pool(
        {
            "title": "同一作品",
            "creator": "MediaCrawler研究社",
            "refs": [{"content_id": "w1", "title": "t", "vs": 2.0, "rate": 30.0}],
        }
    )
    knowledge_store.update_pool(first["id"], status="doing")

    again = knowledge_store.upsert_pool(
        {
            "title": "同一作品（重复点击）",
            "creator": "MediaCrawler研究社",
            # 路由层会补默认 status=todo，命中已有条目时不能把用户改过的状态打回
            "status": "todo",
            "refs": [{"content_id": "w1", "title": "t", "vs": 2.0, "rate": 30.0}],
        }
    )
    assert again["id"] == first["id"]
    assert again["status"] == "doing"

    other_creator = knowledge_store.upsert_pool(
        {"title": "别人家的同 id 作品", "creator": "另一个博主", "refs": [{"content_id": "w1"}]}
    )
    assert other_creator["id"] != first["id"]
    assert len(knowledge_store.list_pool()) == 2


# -------------------------------------------------------------------- card


def test_rule_card_extracts_hook_points_and_quotes():
    work = _work(
        "hook_1",
        title="为什么越努力越焦虑",
        desc="为什么你越努力越焦虑？第一点，目标定得太多。第二点，正反馈来得太慢。他说「方向比速度重要」。",
        likes=10,
        collects=10,
        comments=0,
        shares=0,
    )

    card = knowledge_card.build_rule_card(work, median=50.0)

    assert card["hook"] == "为什么你越努力越焦虑？"
    assert card["hook_type"] == "question"
    assert card["points"][0] == "第一点，目标定得太多"
    assert "方向比速度重要" in card["quotes"]
    assert card["compare"]["multiple"] == 1.0
    assert card["text"]["status"] == "skipped"
    assert card["origin"] == "rule"


def test_rate_of_is_bounded_and_zero_for_silent_works():
    assert knowledge_card.rate_of(_work("x", likes=0, collects=0, comments=0, shares=0)) == 0.0
    assert knowledge_card.rate_of(_work("y", likes=0, collects=100, comments=100, shares=100)) == 100.0
    assert knowledge_card.has_interactions(_work("z", likes=1, collects=0, comments=0, shares=0))


def test_card_needs_build_tracks_fingerprint():
    work = _work("fp_1", desc="旧文案")
    card = knowledge_card.build_rule_card(work, median=0)

    assert knowledge_card.card_needs_build(None, work) is True
    assert knowledge_card.card_needs_build(card, work) is False
    changed = dict(work, desc="新文案")
    assert knowledge_card.card_needs_build(card, changed) is True


# ---------------------------------------------------------------- analysis


def test_analysis_flags_insufficient_sample_and_missing_trend_data(kb_root):
    knowledge_store.upsert_creator(
        {"platform": PLATFORM, "creator_id": "small", "nickname": "小号"}
    )
    knowledge_store.merge_works(
        PLATFORM, "small", [_work(f"small_{index}") for index in range(3)]
    )

    data = knowledge_analysis.build_analysis(PLATFORM, "small")

    assert data["sample"] == {"total": 3, "threshold": 10, "insufficient": True}
    assert data["radar"]["gap"]["available"] is False
    assert data["radar"]["gap"]["reason"]
    assert len(data["attrib"]["hours"]) == 24


def test_analysis_series_singles_and_ideas_cite_real_works(kb_root):
    _seed()

    data = knowledge_analysis.build_analysis(PLATFORM, CREATOR)
    work_ids = set(knowledge_store.load_works(PLATFORM, CREATOR))

    assert data["sample"]["insufficient"] is False
    assert data["stats"]["total"] == 12
    assert data["stats"]["hit_count"] == 1
    assert data["stats"]["median_rate"] == pytest.approx(20.83, abs=0.01)
    series = {item["name"]: item for item in data["series"]}
    assert series["职场"]["count"] == 9
    assert [item["content_id"] for item in data["singles"]] == ["hit_1"]
    assert data["ideas"], "爆款应推导出提案"
    assert all(ref["content_id"] in work_ids for idea in data["ideas"] for ref in idea["refs"])


def test_radar_and_series_tab_share_the_same_groups(kb_root):
    """雷达的内容分布与「系列拆解」必须是同一套系列口径。"""
    _seed()

    data = knowledge_analysis.build_analysis(PLATFORM, CREATOR)

    radar_names = {item["name"] for item in data["radar"]["sat"] + data["radar"]["go"]}
    series_names = {item["name"] for item in data["series"]}
    assert radar_names == series_names
    assert "职场" in radar_names


def test_radar_uses_auto_series_from_shared_tags(kb_root):
    """没有合集信息时，雷达也要吃到标签共现的自动系列，而不是整块空着。"""
    knowledge_store.upsert_creator(
        {"platform": PLATFORM, "creator_id": "auto_tags", "nickname": "无合集博主"}
    )
    works = [
        _work(f"auto_{index}", title=f"涨粉复盘 {index}", days_ago=index + 1)
        for index in range(12)
    ]
    knowledge_store.merge_works(PLATFORM, "auto_tags", works)
    for index in range(3):
        knowledge_store.upsert_card(
            PLATFORM,
            "auto_tags",
            {
                "content_id": f"auto_{index}",
                "hook": "为什么你涨粉慢？",
                "hook_type": "question",
                "tags": ["自媒体运营", "涨粉"],
                "points": ["先定位"],
                "quotes": [],
                "struct": [],
                "audience": "自媒体",
                "compare": {"median": 20.0, "current": 20.0, "multiple": 1.0},
                "text": {"platform": "", "transcript": "", "segments": [], "status": "skipped"},
                "origin": "rule",
                "version": 1,
            },
        )

    data = knowledge_analysis.build_analysis(PLATFORM, "auto_tags")

    sat = {item["name"]: item for item in data["radar"]["sat"]}
    assert sat["自媒体运营"]["count"] == 3
    assert sat["自媒体运营"]["auto"] is True
    assert "自媒体运营" in {item["name"] for item in data["series"]}


def test_analysis_cache_invalidated_by_version_bump(kb_root):
    """口径改了以后，旧缓存不能继续返回空雷达。"""
    _seed()
    stale = knowledge_analysis.build_analysis(PLATFORM, CREATOR)
    stale.pop("version", None)
    knowledge_store.save_analysis(PLATFORM, CREATOR, stale)

    fresh = knowledge_analysis.get_analysis(PLATFORM, CREATOR)

    assert fresh["version"] == knowledge_analysis.ANALYSIS_VERSION
    assert fresh["generated_at"] != stale["generated_at"]


def test_analysis_is_cached_until_works_change(kb_root):
    _seed()
    first = knowledge_analysis.get_analysis(PLATFORM, CREATOR)
    again = knowledge_analysis.get_analysis(PLATFORM, CREATOR)

    assert again["generated_at"] == first["generated_at"]

    knowledge_store.merge_works(PLATFORM, CREATOR, [_work("fresh_1")])
    after = knowledge_analysis.get_analysis(PLATFORM, CREATOR)

    assert after["generated_at"] != first["generated_at"]
    assert after["stats"]["total"] == 13


# ------------------------------------------------------------------- routes


@pytest.fixture
def client(kb_root):
    return TestClient(app)


def test_creators_endpoint_reports_platform_capabilities(client, kb_root):
    _seed()

    body = client.get("/api/kb/creators").json()

    assert body["storage"]["works"] == 12
    caps = {item["key"]: item for item in body["platforms"]}
    assert caps["dy"]["search"] is True
    assert caps["xhs"]["search"] is False
    assert body["creators"][0]["capabilities"] == {"link": True, "search": True}


def test_works_endpoint_filters_by_kind_hot_and_query(client, kb_root):
    _seed()
    knowledge_store.merge_works(
        PLATFORM, CREATOR, [_work("img_1", kind="image", title="图文一条")]
    )

    videos = client.get(f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?kind=video").json()
    assert videos["total"] == 12
    assert all(item["kind"] == "video" for item in videos["items"])

    hot = client.get(f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?hot=true").json()
    assert [item["content_id"] for item in hot["items"]] == ["hit_1"]

    found = client.get(f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?q=爆款").json()
    assert [item["content_id"] for item in found["items"]] == ["hit_1"]

    by_card = client.get(f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?q=越努力").json()
    assert [item["content_id"] for item in by_card["items"]] == ["base_0"]
    assert by_card["items"][0]["hook"] == "为什么你越努力越焦虑？"
    assert by_card["items"][0]["has_card"] is True


def test_works_endpoint_paginates_with_cursor(client, kb_root):
    _seed()

    first = client.get(f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?limit=5").json()
    second = client.get(
        f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?limit=5&cursor={first['next_cursor']}"
    ).json()
    last = client.get(
        f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?limit=5&cursor={second['next_cursor']}"
    ).json()

    assert (first["total"], len(first["items"]), first["next_cursor"]) == (12, 5, 5)
    assert (len(second["items"]), second["next_cursor"]) == (5, 10)
    assert (len(last["items"]), last["next_cursor"]) == (2, None)
    assert first["summary"]["total"] == 12


def test_card_endpoint_builds_rule_card_when_missing(client, kb_root):
    _seed()

    first = client.get(f"/api/kb/works/{PLATFORM}/base_1/card").json()
    assert first["card"]["origin"] == "rule"
    assert first["work"]["content_id"] == "base_1"
    assert first["creator"]["creator_id"] == CREATOR
    assert knowledge_store.get_card(PLATFORM, CREATOR, "base_1") is not None

    missing = client.get(f"/api/kb/works/{PLATFORM}/nope/card")
    assert missing.status_code == 404


def test_card_markdown_export_includes_card_sections(client, kb_root):
    _seed()

    response = client.get(f"/api/kb/works/{PLATFORM}/base_0/card.md")

    assert response.status_code == 200
    body = response.text
    assert "## 开场钩子" in body
    assert "为什么你越努力越焦虑？" in body
    assert "attachment" in response.headers["content-disposition"]


def test_pool_endpoints_create_patch_and_delete(client, kb_root):
    created = client.post(
        "/api/kb/pool",
        json={"title": "新选题", "hook": "开场", "score": 80, "refs": []},
    ).json()["item"]
    assert created["status"] == "todo"

    patched = client.patch(f"/api/kb/pool/{created['id']}", json={"status": "doing"}).json()
    assert patched["item"]["status"] == "doing"

    assert client.get("/api/kb/pool").json()["items"][0]["id"] == created["id"]
    assert client.delete(f"/api/kb/pool/{created['id']}").json() == {"deleted": True}
    assert client.delete(f"/api/kb/pool/{created['id']}").status_code == 404
    assert client.patch("/api/kb/pool/nope", json={"status": "done"}).status_code == 404


def test_delete_creator_via_api_cascades_works(client, kb_root):
    _seed()

    assert client.delete(f"/api/kb/creators/{PLATFORM}/{CREATOR}").json() == {"deleted": True}

    assert client.get("/api/kb/creators").json()["creators"] == []
    assert not knowledge_store.works_path(PLATFORM, CREATOR).exists()
    assert client.delete(f"/api/kb/creators/{PLATFORM}/{CREATOR}").status_code == 404


def test_analysis_endpoint_rejects_unknown_creator(client, kb_root):
    assert client.get(f"/api/kb/creators/{PLATFORM}/ghost/analysis").status_code == 404


# --------------------------------------------------------------------- sync


def test_parse_profile_url_supports_four_platforms():
    cases = {
        "https://www.douyin.com/user/MS4wLjABAAAA": ("dy", "MS4wLjABAAAA"),
        "https://www.xiaohongshu.com/user/profile/5f8a1b2c": ("xhs", "5f8a1b2c"),
        "https://space.bilibili.com/123456": ("bili", "123456"),
        "https://www.zhihu.com/people/alice-01": ("zhihu", "alice-01"),
    }
    for url, expected in cases.items():
        assert knowledge_sync.parse_profile_url(url) == expected

    with pytest.raises(knowledge_sync.SyncError):
        knowledge_sync.parse_profile_url("https://example.com/nobody")


def test_start_sync_rejects_bad_scope_and_unknown_creator(kb_root):
    _seed()

    with pytest.raises(knowledge_sync.SyncError):
        knowledge_sync.start_sync(PLATFORM, CREATOR, "last7", fetch=False)
    with pytest.raises(knowledge_sync.SyncError):
        knowledge_sync.start_sync("tt", CREATOR, "all", fetch=False)
    with pytest.raises(knowledge_sync.SyncError):
        knowledge_sync.start_sync(PLATFORM, "ghost", "all", fetch=False)


def test_nickname_search_only_for_supported_platforms(kb_root):
    for platform in ("xhs", "zhihu"):
        with pytest.raises(knowledge_sync.SyncError):
            asyncio.run(knowledge_sync.resolve_nickname(platform, "某博主"))


def test_cancel_sync_returns_false_without_running_task(kb_root):
    _seed()

    assert knowledge_sync.cancel_sync(PLATFORM, CREATOR) is False
    assert knowledge_sync.is_syncing(PLATFORM, CREATOR) is False


def test_custom_scope_maps_days_and_count_to_crawler_window():
    by_days = knowledge_sync._crawler_request("dy", "c1", "custom", 30, 0)
    assert by_days.creator_scope == "since"
    assert by_days.creator_since_date == (
        datetime.now(timezone.utc) - timedelta(days=30)
    ).date().isoformat()
    assert by_days.max_notes_count is None

    by_count = knowledge_sync._crawler_request("dy", "c1", "custom", 0, 500)
    assert by_count.creator_scope == "latest"
    assert by_count.max_notes_count == 500
    assert by_count.creator_since_date == ""


def test_start_sync_requires_exactly_one_custom_value(kb_root):
    _seed()

    for days, count in ((0, 0), (7, 10)):
        with pytest.raises(knowledge_sync.SyncError):
            knowledge_sync.start_sync(
                PLATFORM, CREATOR, "custom", fetch=False,
                custom_days=days, custom_count=count,
            )
    with pytest.raises(knowledge_sync.SyncError):
        knowledge_sync.start_sync(
            PLATFORM, CREATOR, "custom", fetch=False, custom_days=3651
        )
    with pytest.raises(knowledge_sync.SyncError):
        knowledge_sync.start_sync(
            PLATFORM, CREATOR, "custom", fetch=False, custom_count=10001
        )


def test_start_sync_remembers_custom_window(kb_root, monkeypatch):
    _seed()
    monkeypatch.setattr(knowledge_sync, "collect_local_works", lambda *a, **k: [])

    async def go() -> dict:
        result = knowledge_sync.start_sync(
            PLATFORM, CREATOR, "custom", fetch=False, custom_days=7
        )
        knowledge_sync.cancel_sync(PLATFORM, CREATOR)
        return result

    result = asyncio.run(go())
    stored = knowledge_store.get_creator(PLATFORM, CREATOR)

    assert result["started"] is True
    assert stored["scope"] == "custom"
    assert stored["custom_days"] == 7
    assert stored["custom_count"] == 0


def test_add_creator_rejects_custom_scope_without_value(client, kb_root):
    body = {"platform": "dy", "creator_id": "nobody_9", "scope": "custom"}

    response = client.post("/api/kb/creators", json=body)

    assert response.status_code == 400
    assert knowledge_store.get_creator("dy", "nobody_9") is None


# --------------------------------------------------- 封面走本地缓存（签名会过期）


def test_works_endpoint_routes_remote_cover_through_local_cache(client, kb_root):
    """抖音封面是带 ``x-expires`` 的临时地址，到期后 CDN 403，卡片变破图。

    素材库/采集记录早就走 ``/api/data/cover-cache``，知识库漏了这条改写，
    于是把裸的签名地址直接发给浏览器。这里钉住两条：远端地址必须换成缓存
    端点（并且原地址塞进 ``u`` 供首次抓取落盘）；本地地址不许被改写。
    """
    _seed()
    remote = "https://p9-pc-sign.douyinpic.com/tos-cn-p-0015/a.jpeg?x-expires=4102444800&x-signature=abc"
    local = "/api/data/media/dy/media/local_1/cover.jpeg"
    knowledge_store.merge_works(
        PLATFORM,
        CREATOR,
        [{**_work("cdn_1"), "cover": remote}, {**_work("local_1"), "cover": local}],
    )

    body = client.get(f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?limit=200").json()
    by_id = {item["content_id"]: item for item in body["items"]}

    cached = by_id["cdn_1"]["cover"]
    assert cached.startswith(f"/api/data/cover-cache/{PLATFORM}/cdn_1?u=https%3A%2F%2F")
    # 浏览器拿到的永远是本机地址，签名参数只是 query 里的原料（整段 URL 被 quote）
    assert "douyinpic.com%2Ftos-cn-p-0015%2Fa.jpeg" in cached
    assert by_id["local_1"]["cover"] == local


def test_works_endpoint_keeps_empty_cover_empty(client, kb_root):
    """没有封面就返回空串，别造一个指向缓存端点的 404 地址。"""
    _seed()

    body = client.get(f"/api/kb/creators/{PLATFORM}/{CREATOR}/works?limit=5").json()

    assert all(item["cover"] == "" for item in body["items"])


def test_creators_endpoint_routes_remote_avatar_through_local_cache(client, kb_root):
    """博主头像同样是签名地址，一样会过期；缓存 key 用 ``avatar_`` 前缀避免撞车。"""
    _seed()
    knowledge_store.upsert_creator(
        {
            "platform": PLATFORM,
            "creator_id": CREATOR,
            "nickname": "测试博主",
            "avatar": "https://p3-pc-sign.douyinpic.com/aweme/100x100/a.jpeg?x-expires=4102444800",
            "state": "idle",
        }
    )

    body = client.get("/api/kb/creators").json()

    avatar = body["creators"][0]["avatar"]
    assert avatar.startswith(f"/api/data/cover-cache/{PLATFORM}/avatar_{CREATOR}?u=https%3A%2F%2F")



def test_expired_signed_cover_is_not_offered_back_to_the_cache():
    """过期签名不再带 ``u`` 出去：否则每次渲染都要拿 403 白等一次超时。"""
    from api.routers import knowledge as kb

    live = "https://p9.douyinpic.com/a.jpeg?x-expires=2000000000"
    dead = "https://p9.douyinpic.com/a.jpeg?x-expires=1000000000"
    unsupported = "/api/data/media/dy/media/x/cover.jpeg"

    assert "?u=" in kb._cache_remote("dy", "w1", live, now=1700000000)
    # 已过期：只给端点，不塞远端地址
    assert kb._cache_remote("dy", "w1", dead, now=1700000000) == "/api/data/cover-cache/dy/w1"
    # 本地路径一律不动
    assert kb._cache_remote("dy", "w1", unsupported, now=1700000000) == unsupported


def test_kb_generate_script_calls_model_settings(monkeypatch):
    import asyncio
    from api.routers import knowledge as kb_router
    from api.schemas.knowledge import ScriptGenerateRequest

    monkeypatch.setattr(kb_router.model_settings, "resolve_settings", lambda: {"provider": "test"})

    async def fake_chat(config, messages, temperature=0.6):
        assert "测试选题" in messages[0]["content"]
        return "大家好，今天聊聊测试选题！"

    monkeypatch.setattr(kb_router.model_settings, "chat", fake_chat)
    res = asyncio.run(
        kb_router.generate_script(
            ScriptGenerateRequest(title="测试选题", hook="一句话钩子", steps=["步骤1", "步骤2"], duration_sec=60)
        )
    )
    assert res.script == "大家好，今天聊聊测试选题！"
