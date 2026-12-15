# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘模块扩展能力单测：目录懒加载、解析历史、123 云盘适配器、Range 预览代理与队列批量控制。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.services import pan_download
from media_pan import registry
from media_pan.base import PanFile, PanShare
from media_pan.providers.pan123 import Pan123Provider, _pack_token, _unpack_token


@pytest.fixture()
def isolated_pan_env(tmp_path, monkeypatch):
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime_dir)
    pan_download._parses.clear()
    pan_download._preview_cache.clear()
    return runtime_dir


def test_pan123_match_and_token_pack():
    p = Pan123Provider()
    assert p.match("https://www.123pan.com/s/abc123-xyz") == "abc123-xyz"
    assert p.match("https://www.123684.com/s/k9988") == "k9988"
    assert p.match("https://pan.quark.cn/s/111") == ""

    packed = _pack_token("s3flag", "etag001", 2048)
    assert _unpack_token(packed) == ("s3flag", "etag001", 2048)

    link = registry.detect("https://www.123pan.com/s/testKey 提取码: 8899")
    assert link.provider == "pan123"
    assert link.pwd_id == "testKey"
    assert link.passcode == "8899"


def test_lazy_parse_children_and_history(isolated_pan_env):
    share = PanShare(
        provider="quark",
        provider_name="夸克网盘",
        pwd_id="q123",
        title="课程合集",
        stoken="stk1",
        files=[
            PanFile(fid="dir_1", name="第1章", is_dir=True, children=[], children_loaded=False),
            PanFile(fid="f_root", name="说明.txt", is_dir=False, size=100),
        ],
    )
    child_nodes = [
        PanFile(fid="f_sub1", name="01.mp4", is_dir=False, size=1024000, token="tk1"),
    ]

    with (
        patch("api.services.pan_download.registry.parse_share", AsyncMock(return_value=share)),
        patch.object(
            registry.get_provider("quark"),
            "resolve_children",
            AsyncMock(return_value=child_nodes),
        ),
    ):
        client = TestClient(app)
        res = client.post(
            "/api/pan/parse",
            json={"url": "https://pan.quark.cn/s/q123", "code": "", "lazy": True},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["files"][0]["children_loaded"] is False
        parse_id = body["parse_id"]

        hist = client.get("/api/pan/history")
        assert hist.status_code == 200
        assert len(hist.json()["items"]) == 1
        assert hist.json()["items"][0]["title"] == "课程合集"

        children_res = client.get("/api/pan/children", params={"parse_id": parse_id, "fid": "dir_1"})
        assert children_res.status_code == 200
        assert children_res.json()["children"][0]["name"] == "01.mp4"

        del_hist = client.delete("/api/pan/history")
        assert del_hist.status_code == 200
        assert client.get("/api/pan/history").json()["items"] == []


def test_pan_preview_range_proxy_and_batch_jobs(isolated_pan_env):
    share = PanShare(
        provider="quark",
        provider_name="夸克网盘",
        pwd_id="q999",
        title="预览测试",
        stoken="stk",
        files=[PanFile(fid="f1", name="demo.mp4", is_dir=False, size=10, token="t1")],
    )
    pan_download._parses["pan_test"] = {"share": share, "created_at": 9999999999.0}

    class FakeUpstream:
        status_code = 206
        headers = {
            "content-type": "video/mp4",
            "content-length": "5",
            "content-range": "bytes 0-4/10",
        }

        async def aiter_bytes(self, chunk_size=65536):
            yield b"01234"

        async def aclose(self):
            pass

    class FakeClient:
        def build_request(self, method, url, headers=None):
            return MagicMock()

        async def send(self, req, stream=True):
            return FakeUpstream()

        async def aclose(self):
            pass

    client = TestClient(app)
    with (
        patch(
            "api.services.pan_download.registry.sign_file",
            AsyncMock(return_value=("https://cdn.example.com/demo.mp4", "stk2")),
        ),
        patch("api.routers.pan.httpx.AsyncClient", return_value=FakeClient()),
    ):
        resp = client.get(
            "/api/pan/preview",
            params={"parse_id": "pan_test", "fid": "f1"},
            headers={"Range": "bytes=0-4"},
        )
        assert resp.status_code == 206
        assert resp.content == b"01234"
        assert resp.headers.get("accept-ranges") == "bytes"
        assert resp.headers.get("content-range") == "bytes 0-4/10"

    # 批量队列操作接口校验
    fake_job = MagicMock(id="dl_1", status="paused")
    with (
        patch("api.services.pan_download.link_download_manager.list_jobs") as mock_list,
        patch(
            "api.services.pan_download.link_download_manager.resume",
            AsyncMock(return_value=fake_job),
        ) as mock_resume,
    ):
        mock_list.return_value = MagicMock(jobs=[fake_job])
        b_res = client.post("/api/pan/jobs/batch", json={"action": "resume_all"})
        assert b_res.status_code == 200
        assert b_res.json()["affected"] == 1
        mock_resume.assert_awaited_once_with("dl_1")


def test_alipan_and_baidu_link_detection():
    from media_pan.providers.alipan import AlipanProvider
    from media_pan.providers.baidu import BaiduPanProvider

    ali = AlipanProvider()
    assert ali.match("https://www.alipan.com/s/AbC123xyz") == "AbC123xyz"
    assert ali.match("https://www.aliyundrive.com/s/XyZ999") == "XyZ999"
    assert registry.detect("https://www.alipan.com/s/AbC123xyz 提取码: 1234").provider == "alipan"

    bd = BaiduPanProvider()
    assert bd.match("https://pan.baidu.com/s/1abcDEF_99") == "1abcDEF_99"
    link = registry.detect("https://pan.baidu.com/s/1abcDEF_99?pwd=wxyz")
    assert link.provider == "baidu"
    assert link.passcode == "wxyz"


def test_pan_settings_and_custom_save_path(isolated_pan_env):
    from api.services.pan_settings import pan_settings

    pan_settings.reload()
    client = TestClient(app)
    r0 = client.get("/api/pan/settings")
    assert r0.status_code == 200
    assert r0.json()["include_date_dir"] is True

    r1 = client.patch(
        "/api/pan/settings",
        json={"include_date_dir": False, "custom_dir": "课程资料", "auto_extract_archive": True},
    )
    assert r1.status_code == 200
    assert r1.json()["include_date_dir"] is False
    assert r1.json()["custom_dir"] == "课程资料"
    assert r1.json()["auto_extract_archive"] is True


def test_drive_browse_save_and_subscriptions(isolated_pan_env):
    share = PanShare(
        provider="quark",
        provider_name="夸克网盘",
        pwd_id="q777",
        title="追更合集",
        stoken="stk",
        files=[
            PanFile(fid="f1", name="01.mp4", is_dir=False, size=100, token="t1"),
            PanFile(fid="f2", name="02.mp4", is_dir=False, size=200, token="t2"),
        ],
    )
    pan_download._parses["pan_sub"] = {"share": share, "created_at": 9999999999.0}

    client = TestClient(app)
    my_files = [PanFile(fid="my_d1", name="我的资料", is_dir=True, children_loaded=False)]
    with (
        patch.object(registry.get_provider("quark"), "list_my_dir", AsyncMock(return_value=my_files)),
        patch.object(registry.get_provider("quark"), "save_files", AsyncMock(return_value=2)),
    ):
        r_drive = client.get("/api/pan/drive/files", params={"provider": "quark", "pdir_fid": "0"})
        assert r_drive.status_code == 200
        assert r_drive.json()["files"][0]["name"] == "我的资料"

        r_save = client.post(
            "/api/pan/save",
            json={"parse_id": "pan_sub", "fids": ["f1", "f2"], "target_dir_fid": "my_d1"},
        )
        assert r_save.status_code == 200
        assert r_save.json()["saved"] == 2

    # 订阅与增量同步
    initial_share = PanShare(
        provider="quark",
        provider_name="夸克网盘",
        pwd_id="q777",
        title="追更合集",
        stoken="stk",
        files=[PanFile(fid="f1", name="01.mp4", is_dir=False, size=100, token="t1")],
    )
    updated_share = PanShare(
        provider="quark",
        provider_name="夸克网盘",
        pwd_id="q777",
        title="追更合集",
        stoken="stk",
        files=[
            PanFile(fid="f1", name="01.mp4", is_dir=False, size=100, token="t1"),
            PanFile(fid="f2", name="02.mp4", is_dir=False, size=200, token="t2"),
        ],
    )
    with patch("api.services.pan_download.registry.parse_share", AsyncMock(return_value=initial_share)):
        r_sub = client.post("/api/pan/subscriptions", json={"url": "https://pan.quark.cn/s/q777"})
        assert r_sub.status_code == 200
        sub_id = r_sub.json()["id"]
        assert r_sub.json()["known_count"] == 1

    with (
        patch("api.services.pan_download.registry.parse_share", AsyncMock(return_value=updated_share)),
        patch("api.services.pan_download.link_download_manager.start_pan_file", return_value={"id": "dl_new", "title": "02.mp4", "filename": "02.mp4", "path": "", "quality": "", "source": "夸克网盘", "entry": "pan", "status": "downloading", "size": 200, "downloaded": 0, "progress": 0, "error": None, "url": "https://pan.quark.cn/s/q777", "thumbnail": "", "created_at": "2026-12-11T09:00:00", "finished_at": None}) as mock_start,
    ):
        r_sync = client.post(f"/api/pan/subscriptions/{sub_id}/sync")
        assert r_sync.status_code == 200
        assert r_sync.json()["added"] == 1
        assert mock_start.call_count == 1

    assert client.delete(f"/api/pan/subscriptions/{sub_id}").status_code == 200


def test_extract_archive_with_traversal_guard(tmp_path):
    import zipfile
    from api.services.pan_postprocess import extract_archive

    zpath = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("ok/hello.txt", "world")
        zf.writestr("../evil.txt", "bad")

    res = extract_archive(zpath, clean_source=True)
    assert res["files"] == 1
    assert (tmp_path / "bundle" / "ok" / "hello.txt").read_text(encoding="utf-8") == "world"
    assert not (tmp_path / "evil.txt").exists()
    assert not zpath.exists()
