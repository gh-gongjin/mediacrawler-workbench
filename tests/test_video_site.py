# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频站采集：选集排序、画质挑选、合集过滤与角标口径。"""

from types import SimpleNamespace

import pytest

from api.schemas.video_site import VideoSiteEpisode
from api.services import iqiyi_stream, video_site


def make_episode(index, name="", title="", duration=0, label=""):
    return VideoSiteEpisode(
        index=index, name=name, title=title, url="https://example.com/x.mp4",
        duration=duration, label=label,
    )


def test_episode_display_prefixes_episode_label():
    episode = make_episode(2, name="2", title="挡我者死", label="第2话")
    assert video_site._episode_display(episode) == "第2话 挡我者死"


def test_episode_display_keeps_title_when_label_already_present():
    episode = make_episode(2, name="2", title="第2话 挡我者死", label="第2话")
    assert video_site._episode_display(episode) == "第2话 挡我者死"


def test_episode_display_without_label_returns_title():
    episode = make_episode(2, name="2", title="琅琊榜第2集")
    assert video_site._episode_display(episode) == "琅琊榜第2集"


def test_youku_episode_unit_follows_category():
    assert video_site._youku_episode_unit("动漫") == "话"
    assert video_site._youku_episode_unit("少儿动画") == "话"
    assert video_site._youku_episode_unit("电视剧") == "集"
    assert video_site._youku_episode_unit("") == "集"


def test_youku_episode_label_skips_non_numeric_stage():
    assert video_site._youku_episode_label("12", "话") == "第12话"
    assert video_site._youku_episode_label("02", "集") == "第2集"
    assert video_site._youku_episode_label("", "集") == ""
    assert video_site._youku_episode_label("特别篇", "集") == ""


def test_split_episode_title_splits_number_from_title():
    assert video_site._split_episode_title("仙逆 第01话") == ("第1话", "仙逆")
    assert video_site._split_episode_title("琅琊榜第1集") == ("第1集", "琅琊榜")
    assert video_site._split_episode_title("第01集 花絮") == ("第1集", "花絮")
    assert video_site._split_episode_title("第12集") == ("第12集", "")
    assert video_site._split_episode_title("挡我者死") == ("", "挡我者死")


def test_episode_display_falls_back_to_label():
    episode = make_episode(3, name="3", title="", label="第3集")
    assert video_site._episode_display(episode) == "第3集"


def test_episode_file_stem_keeps_platform_pieces_unique():
    tencent = make_episode(1, name="01", title="仙逆", label="第1话")
    assert video_site._episode_file_stem("仙逆", tencent) == "仙逆 第1话"
    iqiyi = make_episode(1, name="1", title="琅琊榜", label="第1集")
    assert video_site._episode_file_stem("琅琊榜", iqiyi) == "琅琊榜 第1集"
    mgtv = make_episode(1, name="", title="", label="第1集")
    assert video_site._episode_file_stem("庆余年", mgtv) == "庆余年 第1集"
    youku = make_episode(2, name="2", title="挡我者死", label="第2话")
    assert video_site._episode_file_stem("光阴之外", youku) == "光阴之外 第2话 挡我者死"


@pytest.mark.asyncio
async def test_tencent_episodes_split_label_and_title(monkeypatch):
    """腾讯的集标题是「作品名 第01话」，集号拆出来，作品名单独给出去。"""
    collected = [
        {"vid": "v1", "number": "01", "title": "仙逆 第01话", "duration": 0, "cover": ""},
        {"vid": "v2", "number": "02", "title": "仙逆 第02话", "duration": 0, "cover": ""},
    ]

    async def fake_page(self, cid, vid, page_context):
        return {}

    monkeypatch.setattr(video_site.TencentAdapter, "_page", fake_page)
    monkeypatch.setattr(
        video_site.TencentAdapter, "_collect", classmethod(lambda cls, doc: collected)
    )
    episodes, title, _ = await video_site.TencentAdapter().episodes("qq:cid:v1")
    assert title == "仙逆"
    assert [(ep.name, ep.label, ep.title) for ep in episodes] == [
        ("01", "第1话", "仙逆"),
        ("02", "第2话", "仙逆"),
    ]


@pytest.mark.asyncio
async def test_iqiyi_episodes_split_label_and_title(monkeypatch):
    """爱奇艺的集标题是「琅琊榜第1集」，集号拆出来。"""
    album = {
        "title": "琅琊榜",
        "totalNumber": 2,
        "videos": [
            {"number": "1", "title": "琅琊榜第1集", "pageUrl": "https://www.iqiyi.com/v_1.html"},
            {"number": "2", "title": "琅琊榜第2集", "pageUrl": "https://www.iqiyi.com/v_2.html"},
        ],
    }

    async def fake_album(self, album_id, title):
        return album

    monkeypatch.setattr(video_site.IqiyiAdapter, "_album", fake_album)
    item_id = f"iqiyi:202121101:399163400:{video_site._encode_title('琅琊榜')}"
    episodes, title, _ = await video_site.IqiyiAdapter().episodes(item_id)
    assert title == "琅琊榜"
    assert [(ep.name, ep.label, ep.title) for ep in episodes] == [
        ("1", "第1集", "琅琊榜"),
        ("2", "第2集", "琅琊榜"),
    ]


@pytest.mark.asyncio
async def test_mgtv_episodes_split_label_and_title(monkeypatch):
    """芒果的集标题多数是「第01集」，剧情名在副标题里。"""
    payload = {
        "data": {
            "hasMore": False,
            "videoList": [
                {"title": "第01集", "subtitle": "第01集", "url": "/b/1.shtml", "updateInfo": "45:00"},
                {"title": "第02集", "subtitle": "花絮", "url": "/b/2.shtml", "updateInfo": "05:00"},
            ],
        }
    }

    async def fake_json(url, **kwargs):
        return payload

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    item_id = f"mgtv:uuid:cid:2026:{video_site._encode_title('庆余年')}"
    episodes, title, _ = await video_site.MgtvAdapter().episodes(item_id)
    assert title == "庆余年"
    assert [(ep.label, ep.title) for ep in episodes] == [("第1集", ""), ("第2集", "花絮")]


@pytest.mark.asyncio
async def test_mgtv_search_points_to_other_platform(monkeypatch):
    """芒果没有版权的剧只搜得到聚合条目，搜不到时要说清在哪个平台。"""
    payload = {
        "data": {
            "contents": [
                {
                    "data": {
                        "title": "机变苍穹：觉醒",
                        "sourceList": [
                            {
                                "source": "qq",
                                "name": "腾讯视频",
                                "url": "https://v.qq.com/x/cover/mzc00200406wjgn.html",
                            }
                        ],
                    }
                }
            ]
        }
    }

    async def fake_browser_search(self, keyword, page):
        return payload

    monkeypatch.setattr(video_site.MgtvAdapter, "_browser_search", fake_browser_search)
    items, total, notice = await video_site.MgtvAdapter().search("机变苍穹", 1)
    assert items == []
    assert "腾讯视频" in notice
    assert "机变苍穹：觉醒" in notice


@pytest.mark.asyncio
async def test_mgtv_search_keeps_own_programs(monkeypatch):
    """芒果自有的剧照常列出，不受跨平台提示影响。"""
    payload = {
        "data": {
            "contents": [
                {
                    "data": {
                        "title": "机变苍穹：觉醒",
                        "vid": "7109378",
                        "url": "/b/330884/7109378.html",
                    }
                }
            ]
        }
    }

    async def fake_browser_search(self, keyword, page):
        return payload

    monkeypatch.setattr(video_site.MgtvAdapter, "_browser_search", fake_browser_search)
    items, total, notice = await video_site.MgtvAdapter().search("机变苍穹", 1)
    assert len(items) == 1
    assert items[0].id.startswith("mgtv:")
    assert notice == ""


@pytest.mark.asyncio
async def test_mgtv_single_video_item_id_has_three_parts():
    """搜索结果里的单条视频 id 只有三段，取选集不能按剧集的四段解析。"""
    item_id = f"mgtv:7109378:{video_site._encode_title('肖战《余年》')}"
    episodes, title, _ = await video_site.MgtvAdapter().episodes(item_id)
    assert title == "肖战《余年》"
    assert len(episodes) == 1
    assert episodes[0].url.endswith("/b/7109378")


def test_episode_order_prefers_staged_title():
    episodes = [
        make_episode(1, name="2", title="第02集"),
        make_episode(2, name="10", title="第10集"),
        make_episode(3, name="1", title="第01集"),
    ]
    ordered = sorted(episodes, key=video_site._episode_order)
    assert [episode.title for episode in ordered] == ["第01集", "第02集", "第10集"]


def test_episode_order_falls_back_to_numeric_name():
    episodes = [
        make_episode(1, name="2", title="第二集"),
        make_episode(2, name="1", title="第一集"),
    ]
    ordered = sorted(episodes, key=video_site._episode_order)
    assert [episode.name for episode in ordered] == ["1", "2"]


def test_episode_order_keeps_unnumbered_tail_last():
    episodes = [
        make_episode(1, name="", title="花絮"),
        make_episode(2, name="", title="第01集"),
    ]
    ordered = sorted(episodes, key=video_site._episode_order)
    assert [episode.title for episode in ordered] == ["第01集", "花絮"]


def test_album_without_numbered_videos_is_collection_card():
    collection = {"videos": [{"number": "", "title": "迷雾剧场系列"}]}
    series = {"videos": [{"number": "1", "title": "第1集"}]}
    assert video_site._album_has_episodes(series) is True
    assert video_site._album_has_episodes(collection) is False


def test_album_with_number_in_title_counts_as_series():
    album = {"videos": [{"number": "", "title": "隐秘的角落第3集"}]}
    assert video_site._album_has_episodes(album) is True


class FakeOption:
    def __init__(self, option_id, height, label):
        self.id = option_id
        self.height = height
        self.label = label


class FakeParsed:
    def __init__(self, options=None, sniffed=None):
        self.options = options or []
        self.sniffed = sniffed or []


def test_pick_option_prefers_720p():
    parsed = FakeParsed(
        options=[
            FakeOption("a", 1080, "1080P"),
            FakeOption("b", 720, "720P"),
            FakeOption("c", 480, "480P"),
        ]
    )
    assert video_site._pick_option(parsed) == ("b", "720P")


def test_pick_option_takes_highest_when_no_720p():
    parsed = FakeParsed(
        options=[FakeOption("a", 1080, "1080P"), FakeOption("c", 480, "480P")]
    )
    assert video_site._pick_option(parsed) == ("a", "1080P")


def test_pick_option_never_goes_above_1080p():
    parsed = FakeParsed(options=[FakeOption("a", 2160, "4K"), FakeOption("b", 1080, "1080P")])
    assert video_site._pick_option(parsed) == ("b", "1080P")


def test_pick_option_falls_back_to_sniffed_item():
    parsed = FakeParsed(sniffed=[FakeOption("s1", 0, "嗅探")])
    assert video_site._pick_option(parsed) == ("s1", "嗅探")


def test_pick_option_without_anything_returns_empty():
    assert video_site._pick_option(FakeParsed()) == ("", "")


@pytest.mark.asyncio
async def test_youku_episode_total_matches_listed_episodes(monkeypatch):
    payload = {
        "pageComponentList": [
            {
                "commonData": {"showId": "show-1"},
                "componentMap": {
                    "1027": {
                        "data": [
                            {
                                "isYouku": 1,
                                "showId": "show-1",
                                "episodeTotal": 46,
                                "titleDTO": {"displayName": "《庆余年》深度解读"},
                            }
                        ]
                    },
                    "1052": {"data": [{"videoId": f"v{i}"} for i in range(10)]},
                },
            },
            {
                "commonData": {"showId": "show-2"},
                "componentMap": {
                    "1027": {
                        "data": [
                            {
                                "isYouku": 1,
                                "showId": "show-2",
                                "episodeTotal": 5,
                                "titleDTO": {"displayName": "《庆余年2》 疑点揭秘"},
                            }
                        ]
                    }
                },
            },
        ]
    }

    async def fake_json(url, params=None, headers=None):
        return payload

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    items, total, _ = await video_site.YoukuAdapter().search("庆余年", 1)
    counts = {item.title: item.episode_total for item in items}
    assert counts["《庆余年》深度解读"] == 10
    assert counts["《庆余年2》 疑点揭秘"] == 0


@pytest.mark.asyncio
async def test_youku_episodes_use_open_api_and_map_fields(monkeypatch):
    payload = {
        "total": "3",
        "videos": [
            {"id": "v1", "seq": "2", "title": "第二话", "duration": "61.5", "thumbnail": "http://img/2"},
            {"id": "v2", "seq": "1", "title": "第一话", "duration": "60", "thumbnail_v2": "https://img/1"},
            {"id": "v3", "seq": "3", "title": "", "duration": 0},
        ],
    }

    async def fake_json(url, **kwargs):
        if url.endswith("/shows/show.json"):
            return {"name": "光阴之外", "category": "电视剧"}
        assert url == "https://openapi.youku.com/v2/shows/videos.json"
        return payload

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    episodes, title, notice = await video_site.YoukuAdapter().episodes("youku:show-1:5L2g5aW9")
    assert title == "光阴之外"
    assert notice == ""
    assert [(e.index, e.name, e.title) for e in episodes] == [
        (1, "1", "第一话"),
        (2, "2", "第二话"),
        (3, "3", ""),
    ]
    assert [e.label for e in episodes] == ["第1集", "第2集", "第3集"]
    assert episodes[0].cover == "https://img/1"
    assert episodes[1].duration == 61
    assert episodes[0].url == "https://v.youku.com/v_show/id_v2.html"


@pytest.mark.asyncio
async def test_youku_episodes_fall_back_to_encoded_title(monkeypatch):
    """开放接口拿不到作品名时，退回作品标识里带的名字。"""
    payload = {
        "total": "1",
        "videos": [{"id": "v1", "seq": "1", "title": "第一话"}],
    }

    async def fake_json(url, **kwargs):
        if url.endswith("/shows/show.json"):
            return {}
        return payload

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    episodes, title, _ = await video_site.YoukuAdapter().episodes("youku:show-1:5L2g5aW9")
    assert title == "你好"
    assert episodes[0].label == "第1集"


@pytest.mark.asyncio
async def test_youku_episodes_label_uses_hua_for_anime(monkeypatch):
    payload = {
        "total": "1",
        "videos": [
            {"id": "v1", "seq": "2", "title": "挡我者死", "category": "动漫"},
        ],
    }

    async def fake_json(url, **kwargs):
        return payload

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    episodes = await video_site.YoukuAdapter()._episodes_from_open_api("show-1")
    assert episodes[0].label == "第2话"
    assert video_site._episode_display(episodes[0]) == "第2话 挡我者死"


@pytest.mark.asyncio
async def test_youku_episodes_page_through_until_total(monkeypatch):
    monkeypatch.setattr(video_site, "YOUKU_PAGE_SIZE", 2)
    pages = {
        1: {"total": "3", "videos": [{"id": "v1", "seq": "1"}, {"id": "v2", "seq": "2"}]},
        2: {"total": "3", "videos": [{"id": "v3", "seq": "3"}]},
    }
    requested = []

    async def fake_json(url, **kwargs):
        page = kwargs["params"]["page"]
        requested.append(page)
        return pages[page]

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    episodes = await video_site.YoukuAdapter()._episodes_from_open_api("show-1")
    assert requested == [1, 2]
    assert [episode.name for episode in episodes] == ["1", "2", "3"]


@pytest.mark.asyncio
async def test_youku_episodes_fall_back_to_search(monkeypatch):
    search_payload = {
        "pageComponentList": [
            {
                "commonData": {"showId": "show-1"},
                "componentMap": {
                    "1052": {
                        "data": [
                            {"videoId": "s1", "showVideoStage": "1", "displayName": "第一集"},
                            {"videoId": "s2", "showVideoStage": "2", "displayName": "第二集"},
                        ]
                    }
                },
            }
        ]
    }

    async def fake_json(url, **kwargs):
        if "openapi.youku.com" in url:
            raise RuntimeError("openapi down")
        return search_payload

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    episodes, _, notice = await video_site.YoukuAdapter().episodes("youku:show-1:5L2g5aW9")
    assert notice == ""
    assert [episode.url for episode in episodes] == [
        "https://v.youku.com/v_show/id_s1.html",
        "https://v.youku.com/v_show/id_s2.html",
    ]


@pytest.mark.asyncio
async def test_youku_episodes_notice_when_both_sources_empty(monkeypatch):
    async def fake_json(url, **kwargs):
        if "openapi.youku.com" in url:
            return {"total": "0", "videos": []}
        return {"pageComponentList": []}

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    episodes, _, notice = await video_site.YoukuAdapter().episodes("youku:show-1:5L2g5aW9")
    assert episodes == []
    assert notice == "暂时拿不到优酷选集，请稍后再试"


@pytest.mark.asyncio
async def test_youku_search_badge_uses_open_api_totals(monkeypatch):
    search_payload = {
        "pageComponentList": [
            {
                "commonData": {"showId": "show-1"},
                "componentMap": {
                    "1027": {
                        "data": [
                            {"isYouku": 1, "showId": "show-1", "titleDTO": {"displayName": "第一季"}},
                            {"isYouku": 1, "showId": "show-2", "titleDTO": {"displayName": "预告合集"}},
                        ]
                    }
                },
            }
        ]
    }
    totals = {"show-1": {"episode_collected": "45", "episode_count": "78"}, "show-2": {"episode_collected": "1"}}

    async def fake_json(url, **kwargs):
        if url.endswith("/shows/show.json"):
            return totals[kwargs["params"]["show_id"]]
        return search_payload

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    adapter = video_site.YoukuAdapter()
    items, _, _ = await adapter.search("光明之外", 1)
    counts = {item.title: item.episode_total for item in items}
    assert counts == {"第一季": 45, "预告合集": 1}

    # 第二次搜索直接用缓存，不再打开放接口
    calls = []

    async def counting_json(url, **kwargs):
        calls.append(url)
        return await fake_json(url, **kwargs)

    monkeypatch.setattr(video_site, "_http_json", counting_json)
    await adapter.search("光明之外", 1)
    assert calls.count("https://openapi.youku.com/v2/shows/show.json") == 0


@pytest.mark.asyncio
async def test_youku_search_keeps_listed_count_when_open_api_fails(monkeypatch):
    search_payload = {
        "pageComponentList": [
            {
                "commonData": {"showId": "show-1"},
                "componentMap": {
                    "1027": {
                        "data": [
                            {"isYouku": 1, "showId": "show-1", "titleDTO": {"displayName": "合集"}},
                        ]
                    },
                    "1052": {"data": [{"videoId": f"v{i}"} for i in range(6)]},
                },
            }
        ]
    }

    async def fake_json(url, **kwargs):
        if url.endswith("/shows/show.json"):
            raise RuntimeError("openapi down")
        return search_payload

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    items, _, _ = await video_site.YoukuAdapter().search("合集", 1)
    assert items[0].episode_total == 6


def test_public_task_exposes_item_id_for_episode_status():
    record = {
        "id": "vs_1",
        "platform": "qq",
        "item_id": "qq:mzc00200aaogpgh:r0047gdjpw6",
        "title": "仙逆",
        "status": "running",
        "total": 1,
        "finished": 0,
        "failed": 0,
        "items": [video_site.VideoSiteDownloadItem(index=1, title="第01话")],
        "created_at": "2026-10-28T21:00:00",
    }
    task = video_site.VideoSiteManager._public_task(record)
    assert task.item_id == "qq:mzc00200aaogpgh:r0047gdjpw6"


@pytest.mark.asyncio
async def test_sohu_episodes_mark_member_episodes(monkeypatch):
    """搜狐逐集标了会员（tvIsFee），免费的集不能也标成会员。"""
    playlist = {
        "albumName": "屌丝男士第四季",
        "totalSet": 3,
        "videos": [
            {
                "name": "第1集",
                "order": 1,
                "pageUrl": "https://tv.sohu.com/v/aaaa.html",
                "playLength": 931,
                "tvIsFee": 0,
                "tvFeeType": 0,
            },
            {
                "name": "第2集",
                "order": 2,
                "pageUrl": "https://tv.sohu.com/v/bbbb.html",
                "playLength": 747,
                "tvIsFee": 1,
                "tvFeeType": 2,
                "tvFeeText": {"text": "会员"},
            },
        ],
    }
    monkeypatch.setattr(
        video_site.SohuAdapter,
        "_page_info",
        staticmethod(lambda url: ("2390965", "屌丝男士")),
    )
    monkeypatch.setattr(
        video_site.SohuAdapter,
        "_play_info",
        staticmethod(lambda vid: {"pid": "8400079"}),
    )
    monkeypatch.setattr(
        video_site.SohuAdapter,
        "_video_list",
        staticmethod(lambda pid, vid: playlist),
    )
    episodes, title, notice = await video_site.SohuAdapter().episodes("sohu:aaaa:xxxx")
    assert title == "屌丝男士第四季"
    assert [(ep.index, ep.label, ep.duration, ep.member) for ep in episodes] == [
        (1, "第1集", 931, False),
        (2, "第2集", 747, True),
    ]
    assert "1 集是会员内容" in notice


@pytest.mark.asyncio
async def test_sohu_single_video_takes_member_flag_from_play_info(monkeypatch):
    """单条视频没有所属剧集，会员标记取播放信息里的 is_member_play。"""
    monkeypatch.setattr(
        video_site.SohuAdapter,
        "_page_info",
        staticmethod(lambda url: ("2390965", "某视频")),
    )
    monkeypatch.setattr(
        video_site.SohuAdapter,
        "_play_info",
        staticmethod(
            lambda vid: {
                "pid": "",
                "is_member_play": 1,
                "pvpic": {"big": "//i1.example.com/cover.jpg"},
            }
        ),
    )
    monkeypatch.setattr(
        video_site.SohuAdapter,
        "_video_list",
        staticmethod(lambda pid, vid: {}),
    )
    episodes, title, notice = await video_site.SohuAdapter().episodes("sohu:aaaa:xxxx")
    assert len(episodes) == 1
    assert episodes[0].member is True
    assert episodes[0].cover == "https://i1.example.com/cover.jpg"
    assert "没有所属剧集" in notice


@pytest.mark.asyncio
async def test_download_task_title_is_work_name(monkeypatch):
    """任务标题是作品名，子项才是集号加集标题。"""
    episodes = [
        VideoSiteEpisode(
            index=1, title="杀，为了活着", name="1", label="第1话",
            url="https://v.youku.com/v_show/id_v1.html",
        ),
    ]

    class FakeAdapter:
        platform = "youku"

        async def episodes(self, item_id):
            return episodes, "光阴之外", ""

    async def no_download(record):
        return None

    monkeypatch.setattr(video_site, "ADAPTERS", {"youku": FakeAdapter()})
    manager = video_site.VideoSiteManager(storage=None)
    monkeypatch.setattr(manager, "_run_download", no_download)
    task = await manager.download("youku", "youku:show-1:abc", [1])
    assert task.title == "光阴之外"
    assert task.items[0].title == "第1话 杀，为了活着"


def test_episode_file_stem_joins_work_label_and_title():
    """优酷的集标题只有剧情名，文件名要补上作品名和集号。"""
    episode = make_episode(2, name="2", title="挡我者死", label="第2话")
    assert video_site._episode_file_stem("光阴之外", episode) == "光阴之外 第2话 挡我者死"


def test_episode_file_stem_keeps_title_without_duplicates():
    """平台自己的集标题带了作品名和集号时不再重复拼。"""
    episode = make_episode(1, name="01", title="庆余年第二季 第01集")
    assert video_site._episode_file_stem("庆余年第二季", episode) == "庆余年第二季 第01集"


def test_episode_file_stem_without_work_name():
    """作品名拿不到时只留集号和集标题。"""
    episode = make_episode(2, name="2", title="挡我者死", label="第2话")
    assert video_site._episode_file_stem("", episode) == "第2话 挡我者死"


def make_task_record(**overrides):
    record = {
        "id": "vs_task",
        "platform": "qq",
        "item_id": "qq:cid:vid",
        "title": "仙逆",
        "status": "running",
        "total": 2,
        "finished": 0,
        "failed": 0,
        "items": [
            video_site.VideoSiteDownloadItem(index=1, title="第01话"),
            video_site.VideoSiteDownloadItem(index=2, title="第02话"),
        ],
        "created_at": "2026-10-28T21:00:00",
        "notice": "",
    }
    record.update(overrides)
    return record


def test_public_task_exposes_live_progress_fields():
    record = make_task_record(
        items=[
            video_site.VideoSiteDownloadItem(
                index=1,
                title="第01话",
                status="running",
                size=1000,
                downloaded=420,
                progress=42,
                speed=64,
            )
        ]
    )
    task = video_site.VideoSiteManager._public_task(record)
    entry = task.items[0]
    assert (entry.size, entry.downloaded, entry.progress, entry.speed) == (
        1000,
        420,
        42,
        64,
    )


def test_cancel_marks_pending_episodes_immediately():
    manager = video_site.VideoSiteManager(storage=None)
    record = make_task_record()
    manager._tasks[record["id"]] = record
    task = manager.cancel(record["id"])
    assert record["cancel_requested"] is True
    assert [entry.status for entry in task.items] == ["canceled", "canceled"]


def test_cancel_rejects_finished_task():
    manager = video_site.VideoSiteManager(storage=None)
    manager._tasks["vs_task"] = make_task_record(status="completed")
    with pytest.raises(video_site.VideoSiteError):
        manager.cancel("vs_task")


def test_delete_stops_running_task_then_removes_record():
    """删「下载中」的任务不再抛错：先请求取消，再把记录删掉（同 fe63941 队列中止语义）。"""
    manager = video_site.VideoSiteManager(storage=None)
    record = make_task_record()
    manager._tasks[record["id"]] = record
    manager.delete(record["id"])
    assert record["cancel_requested"] is True, "运行中的任务要先请求取消"
    assert record["id"] not in manager._tasks
    # 记录没了之后再删一次要给 404，而不是静默成功
    with pytest.raises(video_site.VideoSiteError):
        manager.delete(record["id"])


@pytest.mark.asyncio
async def test_run_download_finishes_canceled_task_as_canceled():
    manager = video_site.VideoSiteManager(storage=None)
    record = make_task_record()
    record["cancel_requested"] = True
    manager._tasks[record["id"]] = record
    await manager._run_download(record)
    assert record["status"] == "canceled"
    assert [entry.status for entry in record["items"]] == ["canceled", "canceled"]
    assert record["id"] not in manager._workers


def make_link_job(**overrides):
    job = SimpleNamespace(
        id="dl_done",
        status="completed",
        path="data/downloads/仙逆 第01话.mp4",
        quality="720P",
        size=1234,
        error=None,
    )
    for key, value in overrides.items():
        setattr(job, key, value)
    return job


def test_tasks_are_persisted_and_restored(tmp_path, monkeypatch):
    path = tmp_path / "video_site_tasks.json"
    manager = video_site.VideoSiteManager(storage=path)
    record = make_task_record(
        status="completed",
        finished=2,
        items=[
            video_site.VideoSiteDownloadItem(
                index=1, title="第01话", status="completed", job_id="dl_done",
                path="data/downloads/a.mp4", quality="720P", progress=100,
            ),
            video_site.VideoSiteDownloadItem(
                index=2, title="第02话", status="completed", job_id="dl_done2",
                path="data/downloads/b.mp4", quality="720P", progress=100,
            ),
        ],
    )
    manager._tasks[record["id"]] = record
    manager._persist()
    assert path.exists()

    monkeypatch.setattr(
        video_site, "link_download_manager",
        SimpleNamespace(list_jobs=lambda: SimpleNamespace(jobs=[])),
    )
    restored = video_site.VideoSiteManager(storage=path)
    tasks = restored.list_tasks().tasks
    assert [task.id for task in tasks] == ["vs_task"]
    assert tasks[0].status == "completed"
    assert [entry.status for entry in tasks[0].items] == ["completed", "completed"]
    assert tasks[0].items[1].path == "data/downloads/b.mp4"


def test_restore_settles_finished_episode_from_link_job(tmp_path, monkeypatch):
    path = tmp_path / "video_site_tasks.json"
    writer = video_site.VideoSiteManager(storage=None)
    record = make_task_record(
        status="running",
        items=[
            video_site.VideoSiteDownloadItem(
                index=1, title="第01话", status="merging", job_id="dl_done"
            ),
            video_site.VideoSiteDownloadItem(index=2, title="第02话", status="pending"),
        ],
    )
    writer._tasks[record["id"]] = record
    writer._storage = path
    writer._persist()

    monkeypatch.setattr(
        video_site, "link_download_manager",
        SimpleNamespace(
            list_jobs=lambda: SimpleNamespace(jobs=[make_link_job()])
        ),
    )
    restored = video_site.VideoSiteManager(storage=path)
    task = restored.list_tasks().tasks[0]
    assert task.status == "completed"
    assert [entry.status for entry in task.items] == ["completed", "canceled"]
    assert task.items[0].path == "data/downloads/仙逆 第01话.mp4"
    assert (task.items[0].size, task.items[0].progress, task.items[0].quality) == (
        1234, 100, "720P",
    )
    assert task.finished == 1


def test_restore_marks_unfinished_episode_interrupted(tmp_path, monkeypatch):
    path = tmp_path / "video_site_tasks.json"
    writer = video_site.VideoSiteManager(storage=None)
    record = make_task_record(
        status="running",
        items=[
            video_site.VideoSiteDownloadItem(
                index=1, title="第01话", status="running", job_id="dl_gone"
            ),
        ],
    )
    writer._tasks[record["id"]] = record
    writer._storage = path
    writer._persist()

    monkeypatch.setattr(
        video_site, "link_download_manager",
        SimpleNamespace(list_jobs=lambda: SimpleNamespace(jobs=[])),
    )
    restored = video_site.VideoSiteManager(storage=path)
    task = restored.list_tasks().tasks[0]
    assert task.status == "failed"
    assert task.items[0].status == "failed"
    assert task.items[0].error == video_site.RESTART_INTERRUPTED


def test_public_task_reports_start_and_elapsed_time():
    record = make_task_record(
        status="completed",
        finished=1,
        started_at="2026-10-29 09:52:00",
        finished_at="2026-10-29 09:54:32",
        items=[
            video_site.VideoSiteDownloadItem(
                index=1,
                title="第01话",
                status="completed",
                started_at="2026-10-29 09:52:00",
                finished_at="2026-10-29 09:54:32",
            )
        ],
    )
    task = video_site.VideoSiteManager._public_task(record)
    assert task.started_at == "2026-10-29 09:52:00"
    assert task.finished_at == "2026-10-29 09:54:32"
    assert task.elapsed == 152
    assert task.items[0].elapsed == 152


def test_public_task_old_record_uses_created_at_but_hides_elapsed():
    record = make_task_record(status="completed", created_at="2026-10-29 09:52:00")
    task = video_site.VideoSiteManager._public_task(record)
    assert task.started_at == "2026-10-29 09:52:00"
    assert task.elapsed == 0


def test_elapsed_seconds_ignores_bad_timestamps():
    assert video_site._elapsed_seconds("", "", True) == 0
    assert video_site._elapsed_seconds("not-a-time", "", True) == 0


def test_parse_play_url_extracts_tvid_and_vid():
    tvid, vid = iqiyi_stream.parse_play_url(
        "qips://tvid=399163400;vid=c9ac6a3348dfe6eef12eb58adf85bd13;ischarge=false;"
    )
    assert (tvid, vid) == ("399163400", "c9ac6a3348dfe6eef12eb58adf85bd13")
    assert iqiyi_stream.parse_play_url("") == ("", "")


@pytest.mark.asyncio
async def test_iqiyi_episodes_carry_tvid_and_vid(monkeypatch):
    """爱奇艺播放页读不出分片，选集要带上 tvid 与 vid 才能换播放清单。"""
    album = {
        "title": "琅琊榜",
        "totalNumber": 1,
        "videos": [
            {
                "number": "1",
                "title": "琅琊榜第1集",
                "pageUrl": "https://www.iqiyi.com/v_1.html",
                "playUrl": "qips://tvid=399163400;vid=c9ac6a3348dfe6eef12eb58adf85bd13;",
                "qipuId": 399163400,
            },
        ],
    }

    async def fake_album(self, album_id, title):
        return album

    monkeypatch.setattr(video_site.IqiyiAdapter, "_album", fake_album)
    item_id = f"iqiyi:202121101:399163400:{video_site._encode_title('琅琊榜')}"
    episodes, _, _ = await video_site.IqiyiAdapter().episodes(item_id)
    assert episodes[0].tvid == "399163400"
    assert episodes[0].vid == "c9ac6a3348dfe6eef12eb58adf85bd13"


@pytest.mark.asyncio
async def test_iqiyi_resolve_prefers_h264_over_hevc(monkeypatch):
    """同分辨率下优先 H.264，HEVC 封装进 mp4 浏览器放不出来。"""
    payloads = {
        "vid_default": {
            "m3u": "http://mus.video.iqiyi.com/a.m3u8",
            "screenSize": "896x504",
            "ff": "f4v",
            "duration": 2632,
            "ctl": {"configs": {"18": {"vid": "vid_hevc"}, "5": {"vid": "vid_h264"}}},
        },
        "vid_hevc": {
            "m3u": "http://mus.video.iqiyi.com/b.m3u8",
            "screenSize": "1920x1080",
            "ff": "265ts",
            "duration": 2632,
        },
        "vid_h264": {
            "m3u": "http://mus.video.iqiyi.com/c.m3u8",
            "screenSize": "1920x1080",
            "ff": "f4v",
            "duration": 2632,
        },
    }

    async def fake_fetch_tmts(tvid, vid):
        return payloads[vid]

    monkeypatch.setattr(iqiyi_stream, "fetch_tmts", fake_fetch_tmts)
    best = await iqiyi_stream.resolve("399163400", "vid_default")
    assert best["vid"] == "vid_h264"
    assert best["label"] == "1080P"
    assert best["slug"] == "1080p"


@pytest.mark.asyncio
async def test_iqiyi_resolve_skips_preview_stream(monkeypatch):
    """会员清晰度只给试看时不能用，退回默认的那一份。"""
    payloads = {
        "vid_default": {
            "m3u": "http://mus.video.iqiyi.com/a.m3u8",
            "screenSize": "896x504",
            "ff": "f4v",
            "duration": 2632,
            "ctl": {"configs": {"5": {"vid": "vid_preview"}}},
        },
        "vid_preview": {
            "m3u": "http://mus.video.iqiyi.com/b.m3u8",
            "screenSize": "1920x1080",
            "ff": "f4v",
            "duration": 300,
        },
    }

    async def fake_fetch_tmts(tvid, vid):
        return payloads[vid]

    monkeypatch.setattr(iqiyi_stream, "fetch_tmts", fake_fetch_tmts)
    best = await iqiyi_stream.resolve("399163400", "vid_default", expected_duration=2632)
    assert best["vid"] == "vid_default"
    assert best["label"] == "540P"


@pytest.mark.asyncio
async def test_iqiyi_download_uses_player_manifest(monkeypatch):
    """爱奇艺下载走遗留清单，不再经过嗅探。"""
    episode = VideoSiteEpisode(
        index=1,
        title="麒麟才子得之得天下",
        name="1",
        label="第1集",
        url="https://www.iqiyi.com/v_1.html",
        duration=2632,
        tvid="399163400",
        vid="c9ac6a3348dfe6eef12eb58adf85bd13",
    )
    calls = {}

    class FakeManager:
        async def start_iqiyi_player(
            self, page_url, tvid, vid, title, entry="video", duration=0, work=""
        ):
            calls.update(
                {
                    "page_url": page_url,
                    "tvid": tvid,
                    "vid": vid,
                    "title": title,
                    "duration": duration,
                    "work": work,
                }
            )
            return SimpleNamespace(id="dl_test", size=0, quality="")

        def list_jobs(self):
            return SimpleNamespace(
                jobs=[
                    SimpleNamespace(
                        id="dl_test",
                        size=100,
                        downloaded=100,
                        progress=100,
                        quality="1080P",
                        status="completed",
                        path="data/downloads/x.mp4",
                    )
                ]
            )

    monkeypatch.setattr(video_site, "link_download_manager", FakeManager())
    manager = video_site.VideoSiteManager(storage=None)
    record = {"platform": "iqiyi", "title": "琅琊榜", "id": "vs_1"}
    entry = video_site.VideoSiteDownloadItem(index=1, title="第1集")
    job_id, quality, path = await manager._download_one(record, entry, episode)
    assert calls["tvid"] == "399163400"
    assert calls["vid"] == "c9ac6a3348dfe6eef12eb58adf85bd13"
    assert calls["duration"] == 2632
    assert calls["title"] == "琅琊榜 第1集 麒麟才子得之得天下"
    assert calls["work"] == "琅琊榜"
    assert (job_id, quality) == ("dl_test", "1080P")


def make_bili_season(**overrides):
    season = {
        "season_id": 336505,
        "title": "少年骇客 第四季 中文配音",
        "type": 1,
        "total": 3,
        "cover": "http://i0.hdslb.com/bfs/bangumi/cover.png",
        "evaluate": "少年骇客的<em>新</em>冒险",
        "publish": {"pub_time": "2026-10-23 18:00:00"},
        "episodes": [
            {
                "id": 7066729,
                "title": "1",
                "long_title": "Omnitrix的奥秘（上）",
                "duration": 1551000,
                "badge": "",
                "link": "https://www.bilibili.com/bangumi/play/ep7066729",
                "cover": "http://i0.hdslb.com/bfs/archive/ep1.png",
            },
            {
                "id": 7066730,
                "title": "2",
                "long_title": "",
                "duration": 1107000,
                "badge": "会员",
                "link": "https://www.bilibili.com/bangumi/play/ep7066730",
                "cover": "",
            },
        ],
    }
    season.update(overrides)
    return season


def test_bili_link_ids_accept_ep_ss_and_media_page():
    adapter = video_site.BilibiliAdapter
    assert adapter._link_ids("https://www.bilibili.com/bangumi/play/ep7066729") == (
        "ep", "7066729",
    )
    assert adapter._link_ids("https://www.bilibili.com/bangumi/play/ss336505") == (
        "ss", "336505",
    )
    assert adapter._link_ids(
        "https://www.bilibili.com/bangumi/media/md500950282?spm_id_from=333.1"
    ) == ("md", "500950282")
    # 普通 UGC 稿件归链接下载页，不在这里认
    assert adapter._link_ids("https://www.bilibili.com/video/BV1VXnc6EEhK") == ("", "")


@pytest.mark.asyncio
async def test_bili_resolve_ep_builds_work_card(monkeypatch):
    async def fake_json(url, **kwargs):
        assert url == "https://api.bilibili.com/pgc/view/web/season"
        assert kwargs["params"] == {"ep_id": "7066729"}
        return {"code": 0, "result": make_bili_season()}

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    item = await video_site.BilibiliAdapter().resolve(
        "https://www.bilibili.com/bangumi/play/ep7066729"
    )
    assert item.platform == "bili"
    assert item.title == "少年骇客 第四季 中文配音"
    assert item.subtitle == "番剧 · 2026"
    assert item.episode_total == 3
    assert item.cover == "https://i0.hdslb.com/bfs/bangumi/cover.png"
    assert item.description == "少年骇客的新冒险"
    assert item.url == "https://www.bilibili.com/bangumi/play/ss336505"


@pytest.mark.asyncio
async def test_bili_resolve_media_page_then_season(monkeypatch):
    calls = []

    async def fake_json(url, **kwargs):
        calls.append((url, kwargs.get("params")))
        if url == "https://api.bilibili.com/pgc/review/user":
            return {"code": 0, "result": {"media": {"season_id": 336505}}}
        return {"code": 0, "result": make_bili_season()}

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    item = await video_site.BilibiliAdapter().resolve(
        "https://www.bilibili.com/bangumi/media/md500950282"
    )
    assert calls[0] == (
        "https://api.bilibili.com/pgc/review/user", {"media_id": "500950282"}
    )
    assert calls[1][1] == {"season_id": "336505"}
    assert item.id.startswith("bili:336505:")


@pytest.mark.asyncio
async def test_bili_episodes_map_ms_duration_and_member(monkeypatch):
    async def fake_json(url, **kwargs):
        return {"code": 0, "result": make_bili_season()}

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    item_id = f"bili:336505:{video_site._encode_title('少年骇客')}"
    episodes, title, notice = await video_site.BilibiliAdapter().episodes(item_id)
    assert title == "少年骇客 第四季 中文配音"
    assert [(ep.index, ep.label, ep.title, ep.duration, ep.member) for ep in episodes] == [
        (1, "第1话", "Omnitrix的奥秘（上）", 1551, False),
        (2, "第2话", "", 1107, True),
    ]
    assert episodes[0].cover == "https://i0.hdslb.com/bfs/archive/ep1.png"
    assert "共 3 话，目前放出 2 话" in notice
    assert "其中 1 话是大会员内容" in notice


@pytest.mark.asyncio
async def test_bili_live_action_episodes_use_ji_not_hua(monkeypatch):
    season = make_bili_season(
        type=5,
        title="亮剑",
        episodes=[{"id": 1, "title": "正片", "long_title": "", "duration": 2000000}],
    )

    async def fake_json(url, **kwargs):
        return {"code": 0, "result": season}

    monkeypatch.setattr(video_site, "_http_json", fake_json)
    episodes, _, _ = await video_site.BilibiliAdapter().episodes("bili:21448:xxxx")
    assert episodes[0].label == "正片"
    assert episodes[0].url == "https://www.bilibili.com/bangumi/play/ep1"


@pytest.mark.asyncio
async def test_bili_search_merges_bangumi_and_film(monkeypatch):
    async def fake_keys(self):
        return ("img", "sub")

    def fake_sign(params):
        return dict(params)

    calls = []

    async def fake_json(url, **kwargs):
        search_type = kwargs["params"]["search_type"]
        calls.append(search_type)
        if search_type == "media_bangumi":
            return {
                "code": 0,
                "data": {
                    "result": [
                        {
                            "season_id": 28747,
                            "title": '<em class="keyword">凡人修仙传</em>',
                            "cover": "http://i0.hdslb.com/bfs/bangumi/fanren.png",
                            "index_show": "更新至第198话",
                            "areas": "中国大陆",
                        }
                    ]
                },
            }
        return {
            "code": 0,
            "data": {
                "result": [
                    {
                        "season_id": 28747,
                        "title": "凡人修仙传",
                        "cover": "",
                        "index_show": "",
                        "areas": "",
                    },
                    {
                        "season_id": 21448,
                        "title": "亮剑",
                        "cover": "",
                        "index_show": "全30集",
                        "areas": "中国大陆",
                    },
                ]
            },
        }

    monkeypatch.setattr(video_site.BilibiliAdapter, "_wbi_sign_keys", fake_keys)
    monkeypatch.setattr(
        video_site, "BilibiliSign", lambda img, sub: SimpleNamespace(sign=fake_sign)
    )
    monkeypatch.setattr(video_site, "_http_json", fake_json)
    items, total, notice = await video_site.BilibiliAdapter().search("凡人", 1)
    assert calls == ["media_bangumi", "media_ft"]
    assert total == 2
    assert notice == ""
    assert [item.id.split(":")[1] for item in items] == ["28747", "21448"]
    assert items[0].title == "凡人修仙传"
    assert items[0].subtitle == "更新至第198话 · 中国大陆"
    assert items[0].cover == "https://i0.hdslb.com/bfs/bangumi/fanren.png"
    assert items[1].subtitle == "全30集 · 中国大陆"
    assert items[1].url == "https://www.bilibili.com/bangumi/play/ss21448"


def test_pick_option_respects_preferred_quality():
    parsed = SimpleNamespace(
        options=[
            SimpleNamespace(id="480", height=480, label="480P"),
            SimpleNamespace(id="720", height=720, label="720P"),
            SimpleNamespace(id="1080", height=1080, label="1080P"),
            SimpleNamespace(id="2160", height=2160, label="4K"),
        ],
        sniffed=[],
    )
    assert video_site._pick_option(parsed, "best") == ("2160", "4K")
    assert video_site._pick_option(parsed, "1080p") == ("1080", "1080P")
    assert video_site._pick_option(parsed, "720p") == ("720", "720P")
    assert video_site._pick_option(parsed, "480p") == ("480", "480P")


@pytest.mark.asyncio
async def test_retry_failed_uses_persisted_episodes_snapshot(tmp_path, monkeypatch):
    path = tmp_path / "tasks.json"
    mgr = video_site.VideoSiteManager(storage=None)
    ep1 = video_site.VideoSiteEpisode(index=1, title="第01话", url="https://v.example/1")
    ep2 = video_site.VideoSiteEpisode(index=2, title="第02话", url="https://v.example/2")
    record = make_task_record(
        status="failed",
        total=2,
        finished=1,
        failed=1,
        items=[
            video_site.VideoSiteDownloadItem(index=1, title="第01话", status="completed", path=""),
            video_site.VideoSiteDownloadItem(index=2, title="第02话", status="failed", error="超时"),
        ],
    )
    record["episodes_snapshot"] = {1: ep1, 2: ep2}
    mgr._tasks[record["id"]] = record
    mgr._storage = path
    mgr._persist()

    monkeypatch.setattr(
        video_site, "link_download_manager",
        SimpleNamespace(list_jobs=lambda: SimpleNamespace(jobs=[])),
    )
    restored = video_site.VideoSiteManager(storage=path)
    downloaded_calls = []

    async def fake_download_one(rec, entry, ep, reuse_job_id=""):
        downloaded_calls.append(ep.index)
        return "job_2", "1080P", ""

    monkeypatch.setattr(restored, "_download_one", fake_download_one)
    task = await restored.retry_failed(record["id"])
    await restored._workers[task.id]
    assert downloaded_calls == [2]
    final_task = restored.list_tasks().tasks[0]
    assert final_task.status == "completed"
    assert final_task.finished == 2
    assert final_task.failed == 0


@pytest.mark.asyncio
async def test_search_all_aggregates_and_isolates_errors(monkeypatch):
    class _OkAdapter:
        async def search(self, keyword, page):
            return (
                [
                    video_site.VideoSiteItem(
                        id="qq:1", platform="qq", title=f"{keyword}-腾讯"
                    )
                ],
                1,
                "",
            )

    class _FailAdapter:
        async def search(self, keyword, page):
            raise video_site.VideoSiteError("需要登录", status_code=401)

    monkeypatch.setattr(
        video_site,
        "ADAPTERS",
        {"qq": _OkAdapter(), "youku": _FailAdapter()},
    )
    mgr = video_site.VideoSiteManager(storage=None)
    res = await mgr.search_all("凡人", 1, platforms=["qq", "youku"])
    assert len(res.results) == 2
    assert res.results[0].platform == "qq"
    assert len(res.results[0].items) == 1
    assert res.results[1].platform == "youku"
    assert res.results[1].error == "需要登录"


@pytest.mark.asyncio
async def test_watchlist_add_check_and_auto_download(tmp_path, monkeypatch):
    storage = tmp_path / "tasks.json"
    wl_storage = tmp_path / "watchlist.json"
    mgr = video_site.VideoSiteManager(storage=storage, watchlist_storage=wl_storage)
    mgr._episodes["abc"] = [
        video_site.VideoSiteEpisode(index=1, title="第1集", url="https://qq.example/1"),
        video_site.VideoSiteEpisode(index=2, title="第2集", url="https://qq.example/2"),
    ]

    added = mgr.add_watchlist("qq", "abc", title="测试剧集", quality="1080p")
    assert added.last_episode_index == 2

    class _Adapter:
        async def episodes(self, item_id):
            return (
                [
                    video_site.VideoSiteEpisode(index=1, title="第1集", url="https://qq.example/1"),
                    video_site.VideoSiteEpisode(index=2, title="第2集", url="https://qq.example/2"),
                    video_site.VideoSiteEpisode(index=3, title="第3集", url="https://qq.example/3"),
                ],
                "测试剧集",
                "",
            )

    monkeypatch.setattr(mgr, "_adapter", lambda p: _Adapter())
    enqueued = []

    async def fake_download(platform, item_id, indexes, quality="720p", concurrency=1):
        enqueued.append((platform, item_id, indexes, quality))
        return video_site.VideoSiteDownloadTask(id="vs_auto_1", platform=platform, title="测试剧集")

    monkeypatch.setattr(mgr, "download", fake_download)
    check = await mgr.check_watchlist()
    assert check.checked == 1
    assert check.updated == 1
    assert check.enqueued_tasks == ["vs_auto_1"]
    assert enqueued == [("qq", "abc", [3], "1080p")]
    assert mgr.remove_watchlist("qq:abc") is True
