# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""红果同系列补召回：季探测要探到收敛，非季条目（新编/长版/裸名）也要列出。

旧实现把季上限写死成 6，「持械入宋」实际 10 季，搜索结果只出 6 条；
同系列里没有「第N季」尾缀的条目（新编、无冒号长版、裸名）一条都进不来。
"""

from __future__ import annotations

import re

import pytest

from api.services import video_site
from api.services.video_site import HongguoAdapter

SEASON_RE = re.compile(r"第([0-9０-９一二两三四五六七八九十]+)(季|部)")


def _row(sid: str, title: str, count: int = 100) -> dict:
    return {"id": sid, "title": title, "episode_count": count, "cover": "", "description": ""}


def _season_label(num: int) -> str:
    return HongguoAdapter._season_label(num, False)


@pytest.fixture(autouse=True)
def _clear_series_cache():
    HongguoAdapter._series_cache.clear()
    yield
    HongguoAdapter._series_cache.clear()


def _make_search(page_rows, seasons, noise=None):
    """seasons: {季号: row 或 [row, ...]}；其他季返回推荐流里的无关剧。"""
    calls = []

    async def fake(keyword, count=20, offset=0):
        calls.append(keyword)
        if "第" in keyword:
            match = SEASON_RE.search(keyword)
            num = HongguoAdapter._season_number(match.group(1)) if match else 0
            hit = seasons.get(num)
            if hit is None:
                return noise or [_row("noise", "无关剧", 10)], True
            return (hit if isinstance(hit, list) else [hit]), True
        return page_rows, True

    return fake, calls


@pytest.mark.asyncio
async def test_probes_past_six_seasons(monkeypatch):
    page = [_row("s1", "持械入宋：第一季")]
    seasons = {
        n: _row(f"s{n}", f"持械入宋：第{_season_label(n)}季") for n in range(1, 11)
    }
    fake, calls = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    items, total, notice = await HongguoAdapter().search("持械入宋", 1)

    # 第一页就够 10 条，第七季以后必须真的探过（默认用阿拉伯写法），且不能无限探下去
    assert total == 10
    assert [item.title for item in items][-1] == "持械入宋：第十季"
    assert any("第7季" in keyword or "第七季" in keyword for keyword in calls)
    assert len(calls) <= 20
    # 后面还有没有季还没探完，首屏不能提前说「没有更多」
    assert notice == ""

    items2, total2, notice2 = await HongguoAdapter().search("持械入宋", 2)
    assert total2 == 0
    assert notice2 == "没有更多结果了"


@pytest.mark.asyncio
async def test_official_extras_are_listed_last_and_bare_repack_dropped(monkeypatch):
    page = [
        _row("s1", "持械入宋：第一季"),
        _row("extra-new", "持械入宋：新编", 121),
        # 与长版同属另一套上传的裸条目，不能混进正版季里
        _row("extra-bare", "持械入宋", 138),
    ]
    seasons = {
        n: _row(f"s{n}", f"持械入宋：第{_season_label(n)}季") for n in range(1, 5)
    }
    fake, _ = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    items, _, _ = await HongguoAdapter().search("持械入宋", 1)

    titles = [item.title for item in items]
    assert titles[:4] == [f"持械入宋：第{_season_label(n)}季" for n in range(1, 5)]
    assert titles.index("持械入宋：新编") > titles.index("持械入宋：第四季")
    assert "持械入宋" not in titles


@pytest.mark.asyncio
async def test_parallel_long_version_is_dropped(monkeypatch):
    # 实测同一季并存「持械入宋：第三季」100 集与「持械入宋第三季」341 集，
    # 后者是另一套上传，只能留正版那一条
    page = [_row("s1", "持械入宋：第一季")]
    seasons = {
        1: _row("s1", "持械入宋：第一季"),
        2: _row("s2", "持械入宋：第二季"),
        3: [
            _row("s3", "持械入宋：第三季", 100),
            _row("s3-long", "持械入宋第三季", 341),
        ],
    }
    fake, _ = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    items, _, _ = await HongguoAdapter().search("持械入宋", 1)

    titles = [item.title for item in items]
    assert titles == [
        f"持械入宋：第{_season_label(n)}季" for n in range(1, 4)
    ]


@pytest.mark.asyncio
async def test_uncoloned_series_keeps_its_own_naming(monkeypatch):
    # 万妖图录传这类正版本就没有冒号，另一套带冒号的才是要剔掉的
    page = [_row("w1", "万妖图录传第一季")]
    seasons = {
        n: _row(f"w{n}", f"万妖图录传第{_season_label(n)}季")
        for n in range(1, 4)
    }
    seasons[2] = [
        _row("w2", "万妖图录传第二季"),
        _row("w2-other", "万妖图录传：第二季"),
    ]
    fake, _ = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    items, _, _ = await HongguoAdapter().search("万妖图录传", 1)

    titles = [item.title for item in items]
    assert "万妖图录传第二季" in titles
    assert "万妖图录传：第二季" not in titles


@pytest.mark.asyncio
async def test_single_work_without_season_never_probes(monkeypatch):
    page = [_row("7647789981687106622", "烬九州", 98)]
    fake, calls = _make_search(page, {})
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    async def fake_series(sid):
        return {"id": sid, "title": "烬九州", "is_multi_season": False}, []

    monkeypatch.setattr(video_site.hongguo_client, "series", fake_series)

    items, total, _ = await HongguoAdapter().search("烬九州", 1)

    assert total == 1
    assert calls == ["烬九州"]


@pytest.mark.asyncio
async def test_bare_title_with_multi_season_flag_triggers_probe(monkeypatch):
    # 裸词只回无后缀主条目时，靠 is_multi_season 决定要不要找后面的季
    page = [_row("7647789981687106622", "烬九州", 115)]
    seasons = {
        n: _row(f"s{n}", f"烬九州第{_season_label(n)}季") for n in range(1, 4)
    }
    fake, calls = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    async def fake_series(sid):
        return {"id": sid, "title": "烬九州", "is_multi_season": True}, []

    monkeypatch.setattr(video_site.hongguo_client, "series", fake_series)

    items, total, _ = await HongguoAdapter().search("烬九州", 1)

    assert total == 4
    assert [item.title for item in items][-1] == "烬九州"
    assert any("第1季" in keyword or "第一季" in keyword for keyword in calls)


@pytest.mark.asyncio
async def test_probe_stops_after_two_empty_batches(monkeypatch):
    page = [_row("s1", "持械入宋：第一季")]
    seasons = {n: _row(f"s{n}", f"持械入宋：第{_season_label(n)}季") for n in (1, 2)}
    fake, calls = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    await HongguoAdapter().search("持械入宋", 1)

    # 2 季之后连续两批空就停：不会探满 20 个季号
    assert len(calls) <= 1 + 2 * HongguoAdapter._SEASON_PROBE_BATCH * 2


@pytest.mark.asyncio
async def test_broad_keyword_never_expands_unrelated_prefix_works(monkeypatch):
    # 搜「大明」时第一页会带出「大明军火库第一季」，但它不是「大明」的季，不能当同系列
    page = [
        _row("other1", "大明军火库第一季", 506),
        _row("other2", "大明，李景隆的别样人生", 70),
    ]
    fake, calls = _make_search(page, {})
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    items, total, _ = await HongguoAdapter().search("大明", 1)

    assert total == 2
    assert calls == ["大明"]


@pytest.mark.asyncio
async def test_series_cache_skips_reprobe(monkeypatch):
    page = [_row("s1", "持械入宋：第一季")]
    seasons = {n: _row(f"s{n}", f"持械入宋：第{_season_label(n)}季") for n in range(1, 4)}
    fake, calls = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)

    adapter = HongguoAdapter()
    await adapter.search("持械入宋", 1)
    first = len(calls)
    await adapter.search("持械入宋", 1)

    # 刷新只重发种子搜索，不再重新探季
    assert len(calls) == first + 1


@pytest.mark.asyncio
async def test_load_more_probes_next_batch_without_duplicates(monkeypatch):
    page = [_row("w1", "万妖图录传：第一季")]
    seasons = {
        n: _row(f"w{n}", f"万妖图录传：第{_season_label(n)}季") for n in range(1, 21)
    }
    fake, _ = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)
    adapter = HongguoAdapter()

    first, total1, notice1 = await adapter.search("万妖图录传", 1)
    assert (total1, notice1) == (10, "")
    second, total2, notice2 = await adapter.search("万妖图录传", 2)
    assert (total2, notice2) == (10, "")

    ids = [item.id for item in first + second]
    assert len(set(ids)) == 20
    assert first[0].title == "万妖图录传：第一季"
    assert second[-1].title == "万妖图录传：第二十季"

    _, total3, notice3 = await adapter.search("万妖图录传", 3)
    assert (total3, notice3) == (0, "没有更多结果了")


@pytest.mark.asyncio
async def test_last_page_returns_remainder(monkeypatch):
    page = [_row("s1", "持械入宋：第一季")]
    seasons = {n: _row(f"s{n}", f"持械入宋：第{_season_label(n)}季") for n in range(1, 12)}
    fake, _ = _make_search(page, seasons)
    monkeypatch.setattr(video_site.hongguo_client, "search", fake)
    adapter = HongguoAdapter()

    first, total1, _ = await adapter.search("持械入宋", 1)
    assert total1 == 10
    second, total2, notice2 = await adapter.search("持械入宋", 2)
    assert total2 == 1
    assert second[0].title == f"持械入宋：第{_season_label(11)}季"
    assert notice2 == "没有更多结果了"
