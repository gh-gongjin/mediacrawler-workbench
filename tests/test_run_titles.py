# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""详情任务要显示作品标题，而不是用户贴进来的分享短链。"""

import json

import pytest

import paths
import tools.crawl_progress as crawl_progress
from api.services import run_titles


def _titles(progress_path):
    return json.loads(progress_path.read_text(encoding="utf-8")).get("titles") or {}


@pytest.mark.asyncio
async def test_record_target_title_keeps_input_link_as_key(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    progress_path.write_text(json.dumps({"counts": {"contents": 0, "comments": 0}}), encoding="utf-8")
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_target_title("https://v.douyin.com/abc/", "  第一行\n第二行  ")
    await crawl_progress.record_target_title("https://v.douyin.com/abc/", "第一行 第二行")
    # 空目标或空标题不写盘，避免脏数据
    await crawl_progress.record_target_title("", "标题")
    await crawl_progress.record_target_title("https://v.douyin.com/xyz/", "   ")

    assert _titles(progress_path) == {"https://v.douyin.com/abc/": "第一行 第二行"}
    # 计数不能被标题写入带偏
    assert json.loads(progress_path.read_text(encoding="utf-8"))["counts"] == {
        "contents": 0,
        "comments": 0,
    }


@pytest.fixture
def legacy_env(tmp_path, monkeypatch):
    """造一份「只有运行日志和本地采集结果」的老数据环境。"""
    data_dir = tmp_path / "data"
    log_dir = tmp_path / ".runtime" / "crawler_logs"
    (data_dir / "douyin" / "jsonl").mkdir(parents=True)
    log_dir.mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_DIR", data_dir)
    monkeypatch.setattr(paths, "CRAWLER_LOG_DIR", log_dir)
    monkeypatch.setattr(run_titles, "_title_index", {})
    monkeypatch.setattr(run_titles, "_title_signature", None)
    monkeypatch.setattr(run_titles, "_run_cache", {})
    return data_dir, log_dir


def test_fill_titles_backfills_legacy_detail_runs(legacy_env):
    data_dir, log_dir = legacy_env
    (data_dir / "douyin" / "jsonl" / "detail_contents_2026-11-05.jsonl").write_text(
        json.dumps({"aweme_id": "7704490908931265699", "title": "看完感觉整个人都通透了"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    (log_dir / "run1.log").write_text(
        json.dumps(
            {
                "message": "[DouYinCrawler.get_specified_awemes] Parsed aweme ID: "
                "7704490908931265699 from https://v.douyin.com/abc/"
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    items = [
        {
            "run_id": "run1",
            "platform": "dy",
            "crawler_type": "detail",
            "queries": ["https://v.douyin.com/abc/"],
        },
        # 已有标题的运行记录不被覆盖
        {
            "run_id": "run2",
            "platform": "dy",
            "crawler_type": "detail",
            "queries": ["https://v.douyin.com/abc/"],
            "titles": {"https://v.douyin.com/abc/": "采集器写下的标题"},
        },
        # 其它平台先不动
        {"run_id": "run3", "platform": "xhs", "crawler_type": "detail", "queries": ["https://x/1"]},
        # 关键词搜索任务和标题无关
        {"run_id": "run4", "platform": "dy", "crawler_type": "search", "queries": ["美食"]},
    ]

    run_titles.fill_titles(items)

    assert items[0]["titles"] == {"https://v.douyin.com/abc/": "看完感觉整个人都通透了"}
    assert items[1]["titles"] == {"https://v.douyin.com/abc/": "采集器写下的标题"}
    assert "titles" not in items[2]
    assert "titles" not in items[3]


def test_fill_titles_handles_missing_log_and_data(legacy_env):
    items = [
        {"run_id": "gone", "platform": "dy", "crawler_type": "detail", "queries": ["https://v.douyin.com/x/"]}
    ]

    run_titles.fill_titles(items)

    assert items[0]["titles"] == {}


def test_bvid_to_aid_matches_bilibili_algorithm():
    assert run_titles.bvid_to_aid("BV1b7xr6AEhR") == "117533910827234"
    assert run_titles.bvid_to_aid("") == ""
    assert run_titles.bvid_to_aid("av12345") == ""


def test_fill_titles_backfills_bilibili_detail_runs(legacy_env, monkeypatch):
    data_dir, _ = legacy_env
    (data_dir / "bili" / "jsonl").mkdir(parents=True)
    (data_dir / "bili" / "jsonl" / "detail_contents_2026-11-28.jsonl").write_text(
        json.dumps(
            {"video_id": "117533910827234", "title": "残灯 5 小时全集精修版"},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(run_titles, "_bili_title_index", {})
    monkeypatch.setattr(run_titles, "_bili_title_signature", None)

    long_url = "https://www.bilibili.com/video/BV1b7xr6AEhR/?buvid=x&share_from=ugc"
    short_url = "https://www.bilibili.com/video/BV1b7xr6AEhR/"
    items = [
        {"run_id": "b1", "platform": "bili", "crawler_type": "detail", "queries": [long_url]},
        {"run_id": "b2", "platform": "bili", "crawler_type": "detail", "queries": ["BV1b7xr6AEhR"]},
        # 已经有标题的不覆盖
        {
            "run_id": "b3",
            "platform": "bili",
            "crawler_type": "detail",
            "queries": [short_url],
            "titles": {short_url: "采集器写下的标题"},
        },
        # 搜索任务与标题无关
        {"run_id": "b4", "platform": "bili", "crawler_type": "search", "queries": ["残灯"]},
    ]

    run_titles.fill_titles(items)

    assert items[0]["titles"] == {long_url: "残灯 5 小时全集精修版"}
    assert items[1]["titles"] == {"BV1b7xr6AEhR": "残灯 5 小时全集精修版"}
    assert items[2]["titles"] == {short_url: "采集器写下的标题"}
    assert "titles" not in items[3]


def test_record_run_keeps_target_titles(tmp_path, monkeypatch):
    from api.services import run_history

    runs_path = tmp_path / "crawler_runs.json"
    monkeypatch.setattr(run_history, "RUNS_PATH", runs_path)

    run_history.record_run(
        {
            "run_id": "rid",
            "platform": "dy",
            "crawler_type": "detail",
            "queries": ["https://v.douyin.com/abc/"],
            "titles": {"https://v.douyin.com/abc/": "标题"},
        }
    )

    assert run_history.load_runs()[0]["titles"] == {"https://v.douyin.com/abc/": "标题"}
