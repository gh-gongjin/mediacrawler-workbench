# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""链接下载的 gallery-dl 图集链路。

kwdict 夹具是从真实 gallery-dl 运行里抓下来的原样字典（danbooru 图集页与
twitter 单条推文），不是手写的简化结构：字段名和缺省情况都按真站点来。
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List

import gallery_dl
import pytest

from api.services import link_download

# gallery-dl 对 danbooru 图集页给出的 kwdict（原样）
DANBOORU_KWDICT: Dict[str, object] = {
    "extension": "jpg",
    "filename": "66135e5787e61d78f9d6f01cb26d1bc8",
    "category": "danbooru",
    "subcategory": "post",
    "file_size": 297626,
    "image_width": 1748,
    "image_height": 1748,
    "id": 12458697,
    "md5": "66135e5787e61d78f9d6f01cb26d1bc8",
    "file_ext": "jpg",
    "rating": "g",
}

# gallery-dl 对 twitter 单条推文给出的 kwdict（原样；没有 file_size）
TWITTER_KWDICT: Dict[str, object] = {
    "extension": "jpg",
    "filename": "HNpwAohbcAEJVwH",
    "category": "twitter",
    "subcategory": "tweet",
    "width": 1748,
    "height": 1748,
    "content": "のどのど",
    "description": None,
    "type": "photo",
    "author": {"id": 99984718, "name": "thief090"},
    "tweet_id": 2079098390168969254,
}


class _ImageHandler(BaseHTTPRequestHandler):
    """按 User-Agent 决定放行与否的假 CDN。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        user_agents: List[str] = self.server.user_agents  # type: ignore[attr-defined]
        agent = self.headers.get("User-Agent") or ""
        user_agents.append(agent)
        body = b"\xff\xd8\xff\xe0fake-jpeg-bytes"
        allow = self.server.allow_ua  # type: ignore[attr-defined]
        if allow and agent != allow:
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _ImageServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _ImageHandler)
        self.user_agents: List[str] = []
        self.allow_ua = ""

    @property
    def base_url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


@pytest.fixture
def image_server():
    server = _ImageServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", tmp_path / "downloads")
    # 本机默认走系统代理，连不上测试用的本地服务器
    monkeypatch.setattr(link_download, "resolve_proxy", lambda *args, **kwargs: "")
    return link_download.LinkDownloadManager()


def test_gallery_items_follow_the_real_kwdict(manager):
    files = [
        {
            "url": "https://cdn.donmai.us/original/66/13/66135e5787e61d78f9d6f01cb26d1bc8.jpg",
            "kwdict": DANBOORU_KWDICT,
        },
        {
            "url": "https://pbs.twimg.com/media/HNpwAohbcAEJVwH?format=jpg&name=orig",
            "kwdict": TWITTER_KWDICT,
        },
    ]

    items = manager._build_gallery_items(files)

    assert [item.id for item in items] == ["g1", "g2"]
    assert items[0].name == "66135e5787e61d78f9d6f01cb26d1bc8.jpg"
    assert items[0].label == "图片 1/2 · 1748×1748"
    assert items[0].format == "JPG"
    assert items[0].size == 297626
    assert items[0].kind == "direct"
    assert items[0].merge is False
    # twitter 没有 file_size，尺寸在 width/height 上
    assert items[1].name == "HNpwAohbcAEJVwH.jpg"
    assert items[1].label == "图片 2/2 · 1748×1748"
    assert items[1].size is None


def test_gallery_items_skip_non_media_suffixes(manager):
    files = [
        {"url": "https://example.com/a.html", "kwdict": {"extension": "html"}},
        {"url": "https://example.com/b.png", "kwdict": {"extension": "png"}},
    ]

    items = manager._build_gallery_items(files)

    # 被过滤掉的条目不占编号，标签里的总数也是留下来的条数
    assert [item.name for item in items] == ["001.png"]
    assert items[0].label == "图片 1/1"


def test_gallery_job_stops_at_the_limit():
    job = link_download.GalleryJob("https://danbooru.donmai.us/posts/1", 2)

    job.handle_url("https://example.com/1.jpg", {"extension": "jpg", "filename": "1"})
    with pytest.raises(gallery_dl.exception.StopExtraction):
        job.handle_url(
            "https://example.com/2.jpg", {"extension": "jpg", "filename": "2"}
        )

    assert len(job.files) == 2


@pytest.mark.asyncio
async def test_parse_falls_back_to_gallery(manager, monkeypatch):
    def _boom(_url):
        raise RuntimeError("yt-dlp 失败")

    async def _gallery(_url):
        return (
            [
                link_download.SniffedMedia(
                    id="g1",
                    url="https://cdn.donmai.us/original/66/13/x.jpg",
                    name="x.jpg",
                    kind="direct",
                    label="图片 1/1",
                    format="JPG",
                    merge=False,
                    size=1234,
                )
            ],
            "图集标题",
        )

    monkeypatch.setattr(manager, "_extract", _boom)
    monkeypatch.setattr(manager, "_try_gallery", _gallery)

    result = await manager.parse("https://danbooru.donmai.us/posts/12458697")

    assert result.source == "gallery"
    assert result.title == "图集标题"
    assert result.notice == "已识别到 1 个图片或动图"
    assert [item.id for item in result.sniffed] == ["g1"]
    assert result.options == []


@pytest.mark.asyncio
async def test_start_uses_gallery_file_name_and_format(manager, monkeypatch):
    async def _gallery(_url):
        return (
            [
                link_download.SniffedMedia(
                    id="g1",
                    url="https://pbs.twimg.com/media/HNpwAohbcAEJVwH?format=jpg&name=orig",
                    name="HNpwAohbcAEJVwH.jpg",
                    kind="direct",
                    label="图片 1/1",
                    format="JPG",
                    merge=False,
                    size=None,
                )
            ],
            "のどのど",
        )

    monkeypatch.setattr(manager, "_extract", lambda _url: {})
    monkeypatch.setattr(manager, "_try_gallery", _gallery)
    monkeypatch.setattr(manager, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(link_download, "_login_cookie_dicts", lambda: [])

    result = await manager.parse("https://x.com/thief090/status/2079098390168969254")
    job = await manager.start(result.parse_id, "g1")

    assert job.filename.endswith("-HNpwAohbcAEJVwH.jpg")
    assert job.source == "gallery-dl"
    assert job.title == "のどのど"


def test_extension_from_maps_image_content_types():
    assert link_download._extension_from("https://x.test/a", "image/jpeg") == ".jpg"
    assert link_download._extension_from("https://x.test/a", "image/png") == ".png"
    assert link_download._extension_from("https://x.test/a", "image/gif") == ".gif"
    assert link_download._extension_from("https://x.test/a", "image/webp") == ".webp"
    assert link_download._extension_from("https://x.test/a", "image/avif") == ".avif"
    assert link_download._extension_from("https://x.test/a.jpg", "") == ".jpg"


@pytest.mark.asyncio
async def test_stream_direct_downloads_an_image(manager, tmp_path, image_server):
    job = {
        "_base": str(tmp_path / "pic"),
        "filename": "pic.jpg",
        "size": None,
        "downloaded": 0,
        "progress": 0,
    }
    request = {
        "media_url": f"{image_server.base_url}/photo",
        "headers": {"User-Agent": link_download._DEFAULT_UA, "Accept": "*/*"},
        "fallback_user_agent": "",
    }

    await manager._stream_direct(job, request)

    assert job["filename"] == "pic.jpg"
    assert job["downloaded"] > 0
    assert (tmp_path / "pic.jpg").read_bytes().startswith(b"\xff\xd8")


@pytest.mark.asyncio
async def test_stream_direct_retries_with_fallback_ua_on_403(manager, tmp_path, image_server):
    image_server.allow_ua = link_download._DEFAULT_UA
    job = {
        "_base": str(tmp_path / "pic"),
        "filename": "pic.jpg",
        "size": None,
        "downloaded": 0,
        "progress": 0,
    }
    request = {
        "media_url": f"{image_server.base_url}/photo",
        "headers": {
            "User-Agent": link_download.gallery_dl_util.USERAGENT_GALLERYDL,
            "Accept": "*/*",
        },
        "fallback_user_agent": link_download._DEFAULT_UA,
    }

    await manager._stream_direct(job, request)

    assert image_server.user_agents == [
        link_download.gallery_dl_util.USERAGENT_GALLERYDL,
        link_download._DEFAULT_UA,
    ]
    assert (tmp_path / "pic.jpg").exists()


@pytest.mark.asyncio
async def test_stream_direct_gives_up_after_the_fallback(manager, tmp_path, image_server):
    image_server.allow_ua = "never-matches"
    job = {
        "_base": str(tmp_path / "pic"),
        "filename": "pic.jpg",
        "size": None,
        "downloaded": 0,
        "progress": 0,
    }
    request = {
        "media_url": f"{image_server.base_url}/photo",
        "headers": {
            "User-Agent": link_download.gallery_dl_util.USERAGENT_GALLERYDL,
            "Accept": "*/*",
        },
        "fallback_user_agent": link_download._DEFAULT_UA,
    }

    with pytest.raises(RuntimeError, match="403"):
        await manager._stream_direct(job, request)

    assert len(image_server.user_agents) == 2
    assert not (tmp_path / "pic.jpg").exists()


def test_gallery_source_is_allowed_by_the_schema():
    from api.schemas.link_download import LinkParseResponse

    payload = {
        "parse_id": "p1",
        "url": "https://danbooru.donmai.us/posts/1",
        "source": "gallery",
        "title": "t",
        "site": "danbooru.donmai.us",
    }
    response = LinkParseResponse(**payload)
    assert response.source == "gallery"
    assert "gallery" in json.dumps(response.model_dump())
