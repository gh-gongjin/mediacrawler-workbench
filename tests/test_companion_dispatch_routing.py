# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""手机投递按平台分流到自媒体整理队列 / 链接下载。

回归背景：`/api/companion/dispatch` 曾经无视 `capture_mode`，一律走链接下载，
于是手机投「整理」的抖音链接进了「网页」模块，和视频站/网页下载混在一起。
这里锁定当前分流口径：

- 自媒体平台（dy/xhs/ks/...）的搜索、创作者、带评论的详情整理进 `crawler_manager.enqueue`
- 仅下载（video_only）、视频站（qq/iqiyi/...）、普通网页仍走 `link_download_manager`
"""

from __future__ import annotations

import asyncio

import pytest

import api.routers.companion as companion


@pytest.fixture(autouse=True)
def _clean_history():
    companion._COMPANION_DISPATCH_HISTORY.clear()
    yield
    companion._COMPANION_DISPATCH_HISTORY.clear()


def _patch_workers(monkeypatch, calls: dict) -> None:
    """替换两条后台链路，只记录分了哪条。"""

    async def fake_enqueue(req):  # noqa: ANN001
        calls["enqueue"] = req

    async def fake_download(record):  # noqa: ANN001
        calls["download"] = record["extracted_url"]

    monkeypatch.setattr(companion.crawler_manager, "enqueue", fake_enqueue)
    monkeypatch.setattr(companion, "_execute_real_download_for_dispatch", fake_download)


async def _dispatch(text: str, **kwargs):
    request = companion.CompanionDispatchRequest(raw_share_text=text, **kwargs)
    result = await companion.dispatch_from_mobile(request)
    # create_task 创建的后台任务要到下一轮循环才执行
    await asyncio.sleep(0)
    return result


@pytest.mark.asyncio
async def test_douyin_detail_with_comments_enqueues_crawler(monkeypatch):
    """抖音「整理」投递只进自媒体采集队列，不再额外生成网页下载任务"""
    calls: dict = {}
    _patch_workers(monkeypatch, calls)

    result = await _dispatch("https://v.douyin.com/abcdefg/")

    req = calls["enqueue"]
    assert (req.platform.value, req.crawler_type.value) == ("dy", "detail")
    assert req.enable_comments is True
    assert req.specified_ids == "https://v.douyin.com/abcdefg/"
    assert "download" not in calls
    assert result["task_id"].startswith("crawl_")
    assert result["task"]["platform"] == "dy"


@pytest.mark.asyncio
async def test_douyin_video_only_still_goes_to_crawler(monkeypatch):
    """抖音「仅下载」也归自媒体：进整理队列但抓评论"""
    calls: dict = {}
    _patch_workers(monkeypatch, calls)

    result = await _dispatch("https://v.douyin.com/abcdefg/", capture_mode="video_only")

    req = calls["enqueue"]
    assert (req.platform.value, req.crawler_type.value) == ("dy", "detail")
    assert req.enable_comments is False
    assert "download" not in calls
    assert result["task_id"].startswith("crawl_")


@pytest.mark.asyncio
async def test_video_site_link_skips_crawler(monkeypatch):
    """视频站链接不进自媒体整理队列（下载入口按域名归到视频站）"""
    calls: dict = {}
    _patch_workers(monkeypatch, calls)

    result = await _dispatch("https://v.qq.com/x/cover/abcdefg.html")

    assert "enqueue" not in calls
    assert calls["download"] == "https://v.qq.com/x/cover/abcdefg.html"
    assert result["task"]["platform"] == "qq"


@pytest.mark.asyncio
async def test_plain_web_page_skips_crawler(monkeypatch):
    """普通网页投递走链接下载"""
    calls: dict = {}
    _patch_workers(monkeypatch, calls)

    await _dispatch("https://example.com/watch?v=1")

    assert "enqueue" not in calls
    assert calls["download"] == "https://example.com/watch?v=1"


@pytest.mark.asyncio
async def test_quick_submit_douyin_download_only_goes_to_crawler(monkeypatch):
    """云端中继的抖音「仅下载」同样归自媒体，不产生网页下载任务"""
    from api.routers import cloud_protocol

    calls: dict = {}

    async def fake_enqueue(req):  # noqa: ANN001
        calls["enqueue"] = req
        return {"status": "queued", "run_id": "run_test"}

    async def fake_download(record):  # noqa: ANN001
        calls["download"] = record

    monkeypatch.setattr(cloud_protocol.crawler_manager, "enqueue", fake_enqueue)
    monkeypatch.setattr(cloud_protocol, "_execute_real_download_for_dispatch", fake_download)

    request = cloud_protocol.QuickSubmitRequest(
        raw_text="https://v.douyin.com/abcdefg/",
        platform="dy",
        action="download_only",
        options=cloud_protocol.QuickSubmitOptions(
            enable_comments=False, download_media=True
        ),
    )
    await cloud_protocol.quick_submit_task(request)
    await asyncio.sleep(0)

    req = calls["enqueue"]
    assert (req.platform.value, req.crawler_type.value) == ("dy", "detail")
    assert req.enable_comments is False
    assert "download" not in calls


@pytest.mark.asyncio
async def test_quick_submit_web_link_still_downloads(monkeypatch):
    """普通网页/视频站链接仍走链接下载"""
    from api.routers import cloud_protocol

    calls: dict = {}

    async def fake_enqueue(req):  # noqa: ANN001
        calls["enqueue"] = req

    async def fake_download(record):  # noqa: ANN001
        calls["download"] = record["extracted_url"]

    monkeypatch.setattr(cloud_protocol.crawler_manager, "enqueue", fake_enqueue)
    monkeypatch.setattr(cloud_protocol, "_execute_real_download_for_dispatch", fake_download)

    request = cloud_protocol.QuickSubmitRequest(
        raw_text="https://v.qq.com/x/cover/abcdefg.html",
        platform="qq",
        action="download_only",
    )
    await cloud_protocol.quick_submit_task(request)
    await asyncio.sleep(0)

    assert "enqueue" not in calls
    assert calls["download"] == "https://v.qq.com/x/cover/abcdefg.html"


@pytest.mark.asyncio
async def test_share_text_noise_is_not_counted_as_target(monkeypatch):
    """分享口令按逗号拆开后，「5.66 复制打开抖音」这类噪音不能算成一个作品"""
    calls: dict = {}
    _patch_workers(monkeypatch, calls)

    share = (
        "5.66 复制打开抖音，看看【也许你会开心的作品】# 穿搭展示日常 # 厨房跳舞的女人 # 时尚... "
        "https://v.douyin.com/6Dbd4qSsW1U/ qrR:/ 10/24 :8pm L@W.MW"
    )
    await _dispatch(
        share,
        crawler_type="detail",
        specified_ids=[
            "5.66 复制打开抖音",
            "看看【也许你会开心的作品】… https://v.douyin.com/6Dbd4qSsW1U/ qrR:/ 10/24 :8pm L@W.MW",
        ],
    )

    assert calls["enqueue"].specified_ids == "https://v.douyin.com/6Dbd4qSsW1U/"


@pytest.mark.asyncio
async def test_ios_array_payload_is_accepted(monkeypatch):
    """iOS 把多行输入拆成数组传 keywords/specified_ids/creator_ids，不能被 422 拒掉"""
    calls: dict = {}
    _patch_workers(monkeypatch, calls)

    await _dispatch(
        "秋冬穿搭\n夏日穿搭",
        crawler_type="search",
        keywords=["秋冬穿搭", "夏日穿搭"],
        specified_ids=[],
        creator_ids=[],
    )

    assert calls["enqueue"].keywords == "秋冬穿搭\n夏日穿搭"


@pytest.mark.asyncio
async def test_mobile_origin_progress_is_representable():
    """origin='mobile' 能构造采集进度（否则手机投递入队即 500）"""
    from api.schemas import CrawlerProgress

    progress = CrawlerProgress(run_id="r1", origin="mobile")
    assert progress.origin == "mobile"


def test_quick_submit_options_accept_ios_arrays():
    from api.routers.cloud_protocol import QuickSubmitOptions

    options = QuickSubmitOptions(keywords=["a", "b"], specified_ids=[], creator_ids=None)
    assert options.keywords == "a\nb"
    assert options.specified_ids is None
    assert options.creator_ids is None


@pytest.mark.asyncio
async def test_platform_alias_douyin_still_routes_to_crawler(monkeypatch):
    """客户端传 `douyin` 这类别名时也要按自媒体分流，不能滑到网页下载"""
    calls: dict = {}
    _patch_workers(monkeypatch, calls)

    await _dispatch("https://v.douyin.com/abcdefg/", platform="douyin")

    assert calls["enqueue"].platform.value == "dy"
    assert "download" not in calls


@pytest.mark.asyncio
async def test_platform_alias_douyin_in_quick_submit_routes_to_crawler(monkeypatch):
    from api.routers import cloud_protocol

    calls: dict = {}

    async def fake_enqueue(req):  # noqa: ANN001
        calls["enqueue"] = req
        return {"status": "queued", "run_id": "run_test"}

    async def fake_download(record):  # noqa: ANN001
        calls["download"] = record

    monkeypatch.setattr(cloud_protocol.crawler_manager, "enqueue", fake_enqueue)
    monkeypatch.setattr(cloud_protocol, "_execute_real_download_for_dispatch", fake_download)

    request = cloud_protocol.QuickSubmitRequest(
        raw_text="https://v.douyin.com/abcdefg/",
        platform="douyin",
        action="download_only",
    )
    await cloud_protocol.quick_submit_task(request)

    assert calls["enqueue"].platform.value == "dy"
    assert "download" not in calls


@pytest.mark.asyncio
async def test_repeat_dispatch_within_window_is_merged(monkeypatch):
    """同一个链接 16 秒后被重投一次（实测重复下载的间隔）只保留一条任务"""
    calls: list[str] = []

    async def fake_enqueue(req):  # noqa: ANN001
        calls.append("enqueue")

    async def fake_download(record):  # noqa: ANN001
        calls.append(record["extracted_url"])

    monkeypatch.setattr(companion.crawler_manager, "enqueue", fake_enqueue)
    monkeypatch.setattr(companion, "_execute_real_download_for_dispatch", fake_download)

    first = await _dispatch("https://v.qq.com/x/cover/abcdefg.html")
    companion._COMPANION_DISPATCH_HISTORY[0]["created_at"] -= 16
    second = await _dispatch("https://v.qq.com/x/cover/abcdefg.html")

    assert second["task_id"] == first["task_id"]
    assert "已合并" in second["message"]
    assert calls.count("https://v.qq.com/x/cover/abcdefg.html") == 1


@pytest.mark.asyncio
async def test_failed_dispatch_can_be_resubmitted(monkeypatch):
    """上一轮失败的投递不应被合并，否则重试永远起不来"""
    calls: list[str] = []

    async def fake_download(record):  # noqa: ANN001
        calls.append(record["extracted_url"])

    monkeypatch.setattr(companion, "_execute_real_download_for_dispatch", fake_download)

    await _dispatch("https://example.com/watch?v=1")
    companion._COMPANION_DISPATCH_HISTORY[0]["status"] = "failed"
    second = await _dispatch("https://example.com/watch?v=1")

    assert "已合并" not in second["message"]
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_download_worker_reuses_recent_completed_job(monkeypatch):
    """下载工作器层兜底：同链接刚下完就不再解析第二遍"""
    import time

    from api.routers import companion as companion_module

    class _Job:
        id = "dl_reused"
        url = "https://v.douyin.com/abcdefg/"
        title = "reused"
        status = "completed"
        created_at = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())

    class _Resp:
        jobs = [_Job()]

    monkeypatch.setattr(companion_module.link_download_manager, "list_jobs", lambda: _Resp())

    async def _boom(_url):  # noqa: ANN001
        raise AssertionError("同链接不应再次解析")

    monkeypatch.setattr(companion_module.link_download_manager, "parse", _boom)

    watched: list[str] = []

    async def fake_watch(record, job_id, plat, url, fav):  # noqa: ANN001
        watched.append(job_id)

    async def fake_broadcast(_env):  # noqa: ANN001
        return None

    monkeypatch.setattr(companion_module, "_watch_dispatch_download_job", fake_watch)
    monkeypatch.setattr(companion_module, "_broadcast_relay_event", fake_broadcast)

    record = {
        "task_id": "mob_reuse",
        "extracted_url": "https://v.douyin.com/abcdefg/",
        "title": "手机投递",
        "platform": "dy",
        "status": "queued",
    }
    await companion_module._execute_real_download_for_dispatch(record)
    await asyncio.sleep(0)

    assert record["download_job_id"] == "dl_reused"
    assert watched == ["dl_reused"]


@pytest.mark.asyncio
async def test_keyword_search_enqueues_without_download(monkeypatch):
    """关键词搜索只进整理队列，不产生下载任务"""
    calls: dict = {}
    _patch_workers(monkeypatch, calls)

    result = await _dispatch("秋冬穿搭", crawler_type="search", keywords="秋冬穿搭")

    req = calls["enqueue"]
    assert (req.platform.value, req.crawler_type.value) == ("dy", "search")
    assert req.keywords == "秋冬穿搭"
    assert "download" not in calls
    assert result["task_id"].startswith("crawl_")
