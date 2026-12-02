# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘适配器：链接识别、三步接口、错误分类与直链重签。

不联网：HTTP 一律走 MockTransport，只验证请求形态与解析结果。
"""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from api.services import link_download
from api.services.download_settings import DEFAULTS
from media_pan import registry
from media_pan.base import PanError, file_dir_parts, flat_files
from media_pan.providers import clouddrive


def _ok(data: dict) -> httpx.Response:
    return httpx.Response(200, json={"status": 200, "code": 0, "data": data})


def _fail(message: str, code: int = 41008) -> httpx.Response:
    return httpx.Response(200, json={"status": 400, "code": code, "message": message})


def make_handler(calls, *, sign_failures=0):
    state = {"sign_failures": sign_failures}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path.endswith("/sharepage/token"):
            return _ok({"stoken": "st_" + str(len(calls))})
        if path.endswith("/sharepage/detail"):
            pdir = request.url.params.get("pdir_fid")
            if pdir == "0":
                return _ok(
                    {
                        "share": {"title": "第一季合集"},
                        "list": [
                            {
                                "fid": "d1",
                                "file_name": "第一季",
                                "dir": True,
                                "size": 0,
                                "share_fid_token": "t-d1",
                            },
                            {
                                "fid": "f1",
                                "file_name": "01.mp4",
                                "dir": False,
                                "size": 1024,
                                "share_fid_token": "t-f1",
                            },
                        ],
                    }
                )
            if pdir == "d1":
                return _ok(
                    {
                        "list": [
                            {
                                "fid": "f2",
                                "file_name": "花絮.zip",
                                "dir": False,
                                "size": 2048,
                                "share_fid_token": "t-f2",
                            }
                        ]
                    }
                )
            return _ok({"list": []})
        if path.endswith("/sharepage/download"):
            if state["sign_failures"] > 0:
                state["sign_failures"] -= 1
                return _fail("分享已过期，请重新获取")
            return _ok({"download_url": "https://cdn.example.com/file?sign=1"})
        return httpx.Response(404)

    return handler


@pytest.fixture
def mock_http(monkeypatch):
    calls = []
    holders = {}

    def install(**kwargs):
        handler = make_handler(calls, **kwargs)
        holders["handler"] = handler
        monkeypatch.setattr(
            clouddrive,
            "_new_client",
            lambda timeout: httpx.AsyncClient(
                transport=httpx.MockTransport(handler),
                timeout=httpx.Timeout(timeout, connect=5.0),
            ),
        )
        return calls

    return install


def test_detect_quark_share_with_passcode_in_text():
    link = registry.detect("复制打开夸克网盘，链接：https://pan.quark.cn/s/abc123 提取码: z9k2")
    assert link.provider == "quark"
    assert link.pwd_id == "abc123"
    assert link.passcode == "z9k2"


def test_detect_uc_share_with_pwd_query():
    link = registry.detect("https://drive.uc.cn/s/xyz789?pwd=ab12")
    assert link.provider == "uc"
    assert link.pwd_id == "xyz789"
    assert link.passcode == "ab12"


def test_detect_rejects_unknown_link():
    with pytest.raises(PanError) as info:
        registry.detect("https://example.com/s/abc")
    assert info.value.code == "unsupported"


def test_quark_resolve_walks_directory_tree(mock_http):
    calls = mock_http()
    share = asyncio.run(
        registry.parse_share("https://pan.quark.cn/s/pwd001", "z9k2", "buserid=1; __puus=x")
    )

    assert share.title == "第一季合集"
    assert share.stoken
    assert share.file_count == 2
    assert share.total_size == 3072
    assert [node.name for node in share.files] == ["第一季", "01.mp4"]
    assert [node.name for node in share.files[0].children] == ["花絮.zip"]

    token_call = next(item for item in calls if item.url.path.endswith("/token"))
    assert token_call.method == "POST"
    assert token_call.url.host == "drive-pc.quark.cn"
    assert token_call.url.params.get("pr") == "ucpro"
    token_body = json.loads(token_call.content)
    assert token_body == {"pwd_id": "pwd001", "passcode": "z9k2"}
    assert token_call.headers.get("cookie") == "buserid=1; __puus=x"

    detail_call = next(item for item in calls if item.url.path.endswith("/detail"))
    assert detail_call.url.params.get("pdir_fid") == "0"
    assert detail_call.headers.get("referer") == "https://pan.quark.cn/s/pwd001"


def test_uc_resolve_uses_uc_host_and_pr(mock_http):
    calls = mock_http()
    asyncio.run(registry.parse_share("https://drive.uc.cn/s/uc001", "", ""))
    token_call = next(item for item in calls if item.url.path.endswith("/token"))
    assert token_call.url.host == "pc-api.uc.cn"
    assert token_call.url.params.get("pr") == "UCBrowser"
    assert token_call.headers.get("referer") == "https://drive.uc.cn/s/uc001"


def test_missing_passcode_is_classified_for_frontend(mock_http):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return _fail("分享提取码不正确", code=41010)
        return httpx.Response(404)

    import media_pan.providers.clouddrive as module

    original = module._new_client
    module._new_client = lambda timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        timeout=httpx.Timeout(timeout, connect=5.0),
    )
    try:
        with pytest.raises(PanError) as info:
            asyncio.run(registry.parse_share("https://pan.quark.cn/s/x", "", ""))
    finally:
        module._new_client = original
    assert info.value.code == "need_code"


def test_not_found_share_is_classified_share_invalid(monkeypatch):
    # 夸克/UC 实测：分享不存在时 HTTP 404，业务码 41006 放在 JSON body 里
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404, json={"status": 404, "code": 41006, "message": "分享不存在"}
        )

    monkeypatch.setattr(
        clouddrive,
        "_new_client",
        lambda timeout: httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=httpx.Timeout(timeout, connect=5.0),
        ),
    )
    with pytest.raises(PanError) as info:
        asyncio.run(registry.parse_share("https://pan.quark.cn/s/gone0000", "", ""))
    assert info.value.code == "share_invalid"
    assert "分享不存在" in info.value.message
    assert "HTTP 404" not in info.value.message


def test_4xx_without_json_body_stays_network(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>bad gateway</html>")

    monkeypatch.setattr(
        clouddrive,
        "_new_client",
        lambda timeout: httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=httpx.Timeout(timeout, connect=5.0),
        ),
    )
    with pytest.raises(PanError) as info:
        asyncio.run(registry.parse_share("https://pan.quark.cn/s/pwd001", "", ""))
    assert info.value.code == "network"
    assert "HTTP 502" in info.value.message


def test_sign_file_retokenizes_once_when_share_token_expired(mock_http):
    calls = mock_http(sign_failures=1)
    url, stoken = asyncio.run(
        registry.sign_file(
            "quark",
            pwd_id="pwd001",
            stoken="stale",
            fid="f1",
            share_token="t-f1",
            passcode="z9k2",
            cookies="",
        )
    )
    assert url == "https://cdn.example.com/file?sign=1"
    assert stoken == "st_2"
    token_calls = [item for item in calls if item.url.path.endswith("/token")]
    sign_calls = [item for item in calls if item.url.path.endswith("/download")]
    assert len(token_calls) == 1  # 签发失败 → 重新换 stoken 再签
    assert len(sign_calls) == 2
    assert json.loads(sign_calls[-1].content)["share_fid_tokens"] == ["t-f1"]


def test_flat_files_expands_directory_and_finds_path():
    from media_pan.base import PanFile

    tree = [
        PanFile(
            fid="d1",
            name="第一季",
            is_dir=True,
            children=[PanFile(fid="f2", name="花絮.zip", is_dir=False)],
        ),
        PanFile(fid="f1", name="01.mp4", is_dir=False),
    ]
    picked = flat_files(tree, ["d1", "f1"])
    assert [item.fid for item in picked] == ["f2", "f1"]
    assert file_dir_parts(tree, "f2") == ["第一季"]
    assert file_dir_parts(tree, "f1") == []


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(link_download, "SEED_VIDEO_PLATFORM_GROUPS", False)
    settings = link_download.download_settings
    monkeypatch.setattr(settings, "_data", dict(DEFAULTS))
    monkeypatch.setattr(settings, "_loaded", True)
    monkeypatch.setattr(settings, "_paused", True)
    monkeypatch.setattr(settings, "_save", lambda: None)
    return link_download.LinkDownloadManager()


def _pan_job(manager, name="花絮.zip", rel_parts=None):
    return manager.start_pan_file(
        page_url="https://pan.quark.cn/s/pwd001",
        provider="quark",
        provider_name="夸克网盘",
        pwd_id="pwd001",
        stoken="st1",
        passcode="z9k2",
        share_token="t-f2",
        fid="f2",
        filename=name,
        size=2048,
        share_title="第一季合集",
        rel_parts=rel_parts if rel_parts is not None else ["第一季"],
    )


def test_pan_job_uses_own_entry_and_year_drive_layout(manager):
    job = _pan_job(manager)
    assert job.entry == "pan"
    assert job.catalog == "pan"
    assert job.filename == "花絮.zip"

    stored = manager._jobs[job.id]
    parts = Path(stored["base"]).parts
    assert parts[1] == "网盘"
    assert parts[2] == "夸克网盘"
    assert parts[3] == "第一季合集"
    assert parts[4] == "第一季"
    assert (link_download.DOWNLOAD_DIR / Path(*parts)).parent.is_dir()

    assert [item.id for item in manager.list_jobs("pan").jobs] == [job.id]
    assert manager.list_jobs("web").jobs == []


def test_pan_job_reuses_active_job_for_same_file(manager):
    first = _pan_job(manager)
    second = _pan_job(manager)
    assert first.id == second.id


def test_pan_refresh_signs_url_and_headers(manager, monkeypatch):
    job = _pan_job(manager)
    stored = manager._jobs[job.id]
    from api.services import platform_auth

    monkeypatch.setattr(platform_auth, "get_cookies", lambda platform: "buserid=1; __puus=x")

    signed = {}

    async def fake_sign(provider_key, **kwargs):
        signed["provider"] = provider_key
        signed.update(kwargs)
        return "https://cdn.example.com/fresh?sign=2", "st_fresh"

    monkeypatch.setattr(registry, "sign_file", fake_sign)
    ok = asyncio.run(manager._refresh_request(stored))
    assert ok is True
    request = stored["request"]
    assert request["media_url"] == "https://cdn.example.com/fresh?sign=2"
    assert request["stoken"] == "st_fresh"
    assert request["headers"]["Cookie"] == "buserid=1; __puus=x"
    assert request["headers"]["Referer"] == "https://pan.quark.cn/s/pwd001"
    assert signed["fid"] == "f2"
    assert signed["cookies"] == "buserid=1; __puus=x"


def test_pan_refresh_reports_sign_error(manager, monkeypatch):
    job = _pan_job(manager)
    stored = manager._jobs[job.id]

    async def boom(*args, **kwargs):
        raise PanError("分享已失效", "share_invalid")

    monkeypatch.setattr(registry, "sign_file", boom)
    assert asyncio.run(manager._refresh_request(stored)) is False
    assert stored["request"]["_sign_error"] == "分享已失效"
