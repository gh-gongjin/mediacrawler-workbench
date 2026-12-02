# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.services import wordcloud_stats as wc


def _write_comments(tmp: Path, platform: str, records, filename="media_comments_2026-11-03.jsonl"):
    jsonl_dir = tmp / platform / "jsonl"
    jsonl_dir.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, ensure_ascii=False) for r in records]
    path = jsonl_dir / filename
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _comment(content, **overrides):
    record = {
        "comment_id": "c1",
        "content": content,
        "nickname": "路人甲",
        "like_count": 1,
        "create_time": 1700000000,
        "note_id": "note-1",
        "parent_comment_id": "",
        "last_modify_ts": 1700000000000,
    }
    record.update(overrides)
    return record


def test_tokenize_filters_emoji_url_digits_and_single_chars():
    # "这个" 在 docs/hit_stopwords.txt 中，属真实停用词，应被过滤
    tokens = list(wc.tokenize("[捂脸]这个真的不错 https://example.com/a?b=1 666666 好 ！！！"))
    assert "真的" in tokens
    assert "不错" in tokens
    assert "这个" not in tokens
    assert not any("[" in t or "]" in t for t in tokens)
    assert not any("http" in t or "example" in t for t in tokens)
    assert not any(t.isdigit() for t in tokens)
    assert "好" not in tokens


def test_tokenize_keeps_custom_words():
    # CUSTOM_WORDS 中的词在模块导入时已注册进 jieba
    assert "高频词" in list(wc.tokenize("这是一个高频词示例"))


def test_tokenize_filters_stop_words(monkeypatch):
    monkeypatch.setattr(wc, "_stop_words", frozenset({"真的"}))
    tokens = list(wc.tokenize("这个真的不错"))
    assert "真的" not in tokens
    assert "不错" in tokens


def test_parse_ts_variants():
    assert wc._parse_ts(1700000000000) == 1700000000.0
    assert wc._parse_ts("1700000000000") == 1700000000.0
    assert wc._parse_ts(1700000000) == 1700000000.0
    assert wc._parse_ts("2026-11-03T18:38:25") > 0
    assert wc._parse_ts("") is None
    assert wc._parse_ts(None) is None
    assert wc._parse_ts("not-a-date") is None


def test_collect_comments_filters_by_last_modify_ts(tmp_path):
    _write_comments(tmp_path, "dy", [
        _comment("第一批评论内容", comment_id="a", last_modify_ts=1700000000000),
        _comment("第二批评论内容", comment_id="b", last_modify_ts=1550000000000),
    ])
    records, counts = wc.collect_comments(data_dir=str(tmp_path), platform="dy", since=1600000000)
    assert counts == {"dy": 1}
    assert [r["id"] for r in records] == ["a"]

    records, _ = wc.collect_comments(data_dir=str(tmp_path), platform="dy", until=1560000000)
    assert [r["id"] for r in records] == ["b"]

    records, counts = wc.collect_comments(data_dir=str(tmp_path), platform="dy")
    assert counts == {"dy": 2}


def test_collect_comments_include_sub(tmp_path):
    _write_comments(tmp_path, "xhs", [
        _comment("一级评论甲", comment_id="a", parent_comment_id=""),
        _comment("一级评论乙", comment_id="b", parent_comment_id="0"),
        _comment("二级回复", comment_id="c", parent_comment_id="a"),
    ])
    records, _ = wc.collect_comments(data_dir=str(tmp_path))
    assert sorted(r["id"] for r in records) == ["a", "b"]

    records, _ = wc.collect_comments(data_dir=str(tmp_path), include_sub=True)
    assert sorted(r["id"] for r in records) == ["a", "b", "c"]


def test_collect_comments_platform_alias(tmp_path):
    _write_comments(tmp_path, "douyin", [_comment("抖音评论内容")])
    records, counts = wc.collect_comments(data_dir=str(tmp_path), platform="dy")
    assert counts == {"dy": 1}
    assert records[0]["platform"] == "dy"

    # 别名只做目录名 → 短码归一，短码之外的名字不命中
    records, counts = wc.collect_comments(data_dir=str(tmp_path), platform="douyin")
    assert counts == {}


def test_collect_comments_skips_bad_lines_and_empty_content(tmp_path):
    path = _write_comments(tmp_path, "dy", [_comment("正常评论内容")])
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("not-json\n")
        fh.write(json.dumps({"comment_id": "x", "content": ""}, ensure_ascii=False) + "\n")
    records, counts = wc.collect_comments(data_dir=str(tmp_path))
    assert len(records) == 1
    assert counts == {"dy": 1}


def test_wordcloud_stats_counts_and_dedups_works(tmp_path):
    _write_comments(tmp_path, "dy", [
        _comment("聊一聊高频词的话题", comment_id="a", note_id="n1"),
        _comment("高频词汇总", comment_id="b", note_id="n1"),
        _comment("高频词以及别的", comment_id="c", note_id="n2"),
        _comment("完全不相关的内容", comment_id="d", note_id="n3"),
    ])
    result = wc.wordcloud_stats(data_dir=str(tmp_path))
    assert result["total_comments"] == 4
    assert result["works"] == 3
    assert result["platform_counts"] == {"dy": 4}

    hot = next(w for w in result["words"] if w["word"] == "高频词")
    assert hot["count"] == 3
    assert hot["works"] == 2  # n1 两条 + n2 一条，去重后 2 个作品

    counts = [w["count"] for w in result["words"]]
    assert counts == sorted(counts, reverse=True)
    assert result["scope"]["platform"] == "all"
    assert result["scope"]["include_sub"] is False
    assert result["generated_at"] > 0


def test_related_comments_sorted_by_likes(tmp_path):
    _write_comments(tmp_path, "dy", [
        _comment("这个真的好用", comment_id="a", like_count=5),
        _comment("超级好用推荐", comment_id="b", like_count=100),
        _comment("这个不行", comment_id="c", like_count=99),
    ])
    result = wc.related_comments("好用", data_dir=str(tmp_path))
    assert result["total"] == 2
    assert result["items"][0]["id"] == "b"
    assert result["items"][0]["likes"] == 100

    limited = wc.related_comments("好用", data_dir=str(tmp_path), limit=1)
    assert len(limited["items"]) == 1


def test_window_from_run(monkeypatch):
    monkeypatch.setattr(wc, "find_run", lambda run_id: {
        "started_at": "2026-11-03T18:38:25",
        "finished_at": "2026-11-03T19:00:00",
        "platform": "dy",
    })
    assert wc.window_from_run("r1") == ("2026-11-03T18:38:25", "2026-11-03T19:00:00", "dy")

    monkeypatch.setattr(wc, "find_run", lambda run_id: {
        "started_at": "2026-11-03T18:38:25",
        "finished_at": "",
        "platform": "",
    })
    since, until, platform = wc.window_from_run("r1")
    assert since == "2026-11-03T18:38:25"
    assert until
    assert platform == ""

    monkeypatch.setattr(wc, "find_run", lambda run_id: None)
    assert wc.window_from_run("missing") is None

    monkeypatch.setattr(wc, "find_run", lambda run_id: {"started_at": "", "platform": "dy"})
    assert wc.window_from_run("r1") is None


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(wc, "DATA_DIR", tmp_path)
    monkeypatch.setattr(wc, "REPO_ROOT", tmp_path / "repo")
    return TestClient(app)


def test_api_stats_ok(client, tmp_path):
    _write_comments(tmp_path, "dy", [_comment("高频词讨论")])
    resp = client.get("/api/wordcloud/stats")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_comments"] == 1
    assert any(w["word"] == "高频词" for w in body["words"])
    assert body["platform_counts"] == {"dy": 1}


def test_api_stats_with_run_id_window(client, tmp_path, monkeypatch):
    _write_comments(tmp_path, "dy", [
        _comment("高频词讨论", last_modify_ts=1794000000000),
        _comment("窗口外评论", last_modify_ts=1700000000000),
    ])
    monkeypatch.setattr(wc, "find_run", lambda run_id: {
        "started_at": "2026-11-01T00:00:00",
        "finished_at": "2026-11-30T23:59:59",
        "platform": "dy",
    })
    resp = client.get("/api/wordcloud/stats", params={"run_id": "r1"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["scope"]["platform"] == "dy"
    assert body["total_comments"] == 1


def test_api_stats_run_not_found(client, monkeypatch):
    monkeypatch.setattr(wc, "find_run", lambda run_id: None)
    resp = client.get("/api/wordcloud/stats", params={"run_id": "nope"})
    assert resp.status_code == 404


def test_api_related_ok(client, tmp_path):
    _write_comments(tmp_path, "dy", [_comment("真的好用", comment_id="a", like_count=3)])
    resp = client.get("/api/wordcloud/related", params={"word": "好用"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["content"] == "真的好用"


def test_api_related_requires_word(client):
    resp = client.get("/api/wordcloud/related")
    assert resp.status_code == 422
