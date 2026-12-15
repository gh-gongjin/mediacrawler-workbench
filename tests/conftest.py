# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""
Pytest configuration and shared fixtures
"""

import os
import pytest
import sys
from pathlib import Path

# 让测试按顶层包名导入服务端模块（server/ 是导入根）
server_dir = Path(__file__).parent.parent / "server"
sys.path.insert(0, str(server_dir))

# 后台巡检会真去打直播平台接口：测试里必须关掉（单测不联网，也不能被风控）。
# 需要验证巡检本身时直接构造 LivePatrol 并手动 tick，不走定时器。
os.environ.setdefault("MW_LIVE_PATROL", "0")
# 平台探针巡检同样会真去打平台接口（§25），测试里一并关掉后台调度。
os.environ.setdefault("MW_LIVE_PROBE_PATROL", "0")


@pytest.fixture(autouse=True)
def _reset_publish_catalog_cache():
    """发布列表目录缓存按 TTL 存活，测试之间必须清空，避免上一条用例的数据串进来。"""
    from api.services.publish import works

    works.reset_catalog_cache()
    yield
    works.reset_catalog_cache()


@pytest.fixture(scope="session")
def project_root_path():
    """Return the server code directory"""
    return server_dir


@pytest.fixture
def sample_xhs_note():
    """Sample Xiaohongshu note data for testing"""
    return {
        "note_id": "test_note_123",
        "type": "normal",
        "title": "Test Title",
        "desc": "This is a test description",
        "video_url": "",
        "time": 1700000000,
        "last_update_time": 1700000000,
        "user_id": "user_123",
        "nickname": "Test User",
        "avatar": "https://example.com/avatar.jpg",
        "liked_count": 100,
        "collected_count": 50,
        "comment_count": 25,
        "share_count": 10,
        "ip_location": "Shanghai",
        "image_list": "https://example.com/img1.jpg,https://example.com/img2.jpg",
        "tag_list": "test,programming,Python",
        "note_url": "https://www.xiaohongshu.com/explore/test_note_123",
        "source_keyword": "test keyword",
        "xsec_token": "test_token_123"
    }


@pytest.fixture
def sample_xhs_comment():
    """Sample Xiaohongshu comment data for testing"""
    return {
        "comment_id": "comment_123",
        "create_time": 1700000000,
        "ip_location": "Beijing",
        "note_id": "test_note_123",
        "content": "This is a test comment",
        "user_id": "user_456",
        "nickname": "Comment User",
        "avatar": "https://example.com/avatar2.jpg",
        "sub_comment_count": 5,
        "pictures": "",
        "parent_comment_id": 0,
        "like_count": 15
    }


@pytest.fixture
def sample_xhs_creator():
    """Sample Xiaohongshu creator data for testing"""
    return {
        "user_id": "creator_123",
        "nickname": "Creator Name",
        "gender": "Female",
        "avatar": "https://example.com/creator_avatar.jpg",
        "desc": "This is the creator bio",
        "ip_location": "Guangzhou",
        "follows": 500,
        "fans": 10000,
        "interaction": 50000,
        "tag_list": '{"profession": "Designer", "interest": "Photography"}'
    }
