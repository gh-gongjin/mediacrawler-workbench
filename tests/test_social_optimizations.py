# -*- coding: utf-8 -*-
"""社交内容 5 项优化点的单元测试：多账号调度槽、账号健康度、通用已采去重、收藏夹标签。"""

from types import SimpleNamespace

from api.schemas.crawler import CrawlerStartRequest, CrawlerTypeEnum, PlatformEnum
from api.services import content_index, creator_favorites
from api.services.crawler_manager import (
    _ACCOUNT_HEALTH,
    CrawlerManagerPool,
    get_account_health,
    record_account_event,
)


def test_crawler_manager_pool_isolates_slots_by_account_id():
    pool = CrawlerManagerPool()
    m_default = pool.get("dy")
    m_acc1 = pool.get("dy", "acc_1")
    m_acc2 = pool.get("dy", "acc_2")

    assert m_default is not m_acc1
    assert m_acc1 is not m_acc2
    assert m_acc1.platform == "dy"
    assert m_acc2.platform == "dy"

    class _FakeProc:
        def poll(self):
            return None

    m_acc2.process = _FakeProc()
    assert pool.is_running("dy") is True
    assert pool.is_running("xhs") is False


def test_account_health_tracks_cooldown_and_recovery():
    _ACCOUNT_HEALTH.clear()
    record_account_event("dy", "acc_a", "risk_control", "触发频控")
    rows = get_account_health("dy")
    assert len(rows) == 1
    assert rows[0]["account_id"] == "acc_a"
    assert rows[0]["status"] == "cooldown"
    assert rows[0]["risk_count"] == 1
    assert rows[0]["cooldown_remaining"] > 0

    record_account_event("dy", "acc_a", "ok")
    rows2 = get_account_health("dy")
    assert rows2[0]["status"] == "healthy"
    assert rows2[0]["cooldown_remaining"] == 0


def test_collected_aweme_ids_supports_non_douyin_platforms(monkeypatch):
    pool = CrawlerManagerPool()
    mgr = pool.get("ks")
    monkeypatch.setattr(
        creator_favorites,
        "get_creator_hash",
        lambda plat, cid: "0123456789abcdef" if plat == "ks" else "",
    )
    called = []

    def _fake_collected(plat, hashes):
        called.append((plat, set(hashes)))
        return {"note_1", "note_2"}

    monkeypatch.setattr(content_index, "get_collected_note_ids", _fake_collected)

    req = CrawlerStartRequest(
        platform=PlatformEnum.KUAISHOU,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="ks_user_1",
        creator_skip_collected=True,
    )
    ids = mgr._collected_aweme_ids(req)
    assert ids == {"note_1", "note_2"}
    assert called == [("ks", {"0123456789abcdef"})]


def test_creator_favorites_tags_save_and_update(tmp_path, monkeypatch):
    fav_path = tmp_path / "creator_favorites.json"
    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", fav_path)

    saved = creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAA123",
            "nickname": "测试博主",
            "tags": ["AI", "竞品", "AI"],
        }
    )
    assert saved["tags"] == ["AI", "竞品"]

    updated = creator_favorites.update_favorite_tags("dy", "MS4wLjABAAAA123", ["素材库"])
    assert updated is not None
    assert updated["tags"] == ["素材库"]
    assert creator_favorites.load_favorites("dy")[0]["tags"] == ["素材库"]


def test_keyword_radar_crud_and_tick_due_rules(tmp_path, monkeypatch):
    import asyncio
    from api.services import keyword_radar

    radar_path = tmp_path / "keyword_radar.json"
    rule = keyword_radar.create_rule(
        keyword="AI剪辑",
        platforms=["dy", "xhs"],
        interval_hours=3,
        max_notes=15,
        path=radar_path,
    )
    assert rule["keyword"] == "AI剪辑"
    assert len(keyword_radar.list_rules(radar_path)) == 1

    updated = keyword_radar.update_rule(rule["id"], {"interval_hours": 6}, path=radar_path)
    assert updated is not None and updated["interval_hours"] == 6

    enqueued = []

    async def _fake_enqueue(cfg):
        enqueued.append((cfg.platform.value, cfg.keywords, cfg.max_notes_count))
        return {"queued": True}

    monkeypatch.setattr(keyword_radar.crawler_manager, "enqueue", _fake_enqueue)
    triggered = asyncio.run(keyword_radar.tick_due_rules(path=radar_path))
    assert triggered == [rule["id"]]
    assert enqueued == [("dy", "AI剪辑", 15), ("xhs", "AI剪辑", 15)]

    assert keyword_radar.delete_rule(rule["id"], path=radar_path) is True
    assert keyword_radar.list_rules(radar_path) == []


def test_aggregate_search_preview_merges_and_sorts(tmp_path, monkeypatch):
    import asyncio
    import json
    from api.routers import crawler as crawler_router

    dy_file = tmp_path / "search_preview_dy_run1.json"
    xhs_file = tmp_path / "search_preview_xhs_run2.json"
    dy_file.write_text(
        json.dumps(
            {
                "fetched_at": "2026-12-15T10:00:00",
                "candidates": [{"aweme_id": "d1", "title": "抖音低赞", "liked_count": 50}],
            }
        ),
        encoding="utf-8",
    )
    xhs_file.write_text(
        json.dumps(
            {
                "fetched_at": "2026-12-15T10:01:00",
                "candidates": [{"aweme_id": "x1", "title": "小红书高赞", "liked_count": 500}],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        crawler_router,
        "_latest_preview_file",
        lambda plat, kind="search": dy_file if plat == "dy" else (xhs_file if plat == "xhs" else None),
    )
    monkeypatch.setattr(crawler_router, "_run_notes_index", lambda: ({}, {"d1": {}}))
    monkeypatch.setattr(crawler_router.crawler_manager, "is_running", lambda plat=None: False)
    monkeypatch.setattr(crawler_router.crawler_manager, "get_status", lambda: {})

    res = asyncio.run(crawler_router.get_aggregate_search_preview(platforms="dy,xhs"))
    assert [c["aweme_id"] for c in res["candidates"]] == ["x1", "d1"]
    assert res["candidates"][0]["platform"] == "xhs"
    assert res["candidates"][0]["collected"] is False
    assert res["candidates"][1]["collected"] is True
