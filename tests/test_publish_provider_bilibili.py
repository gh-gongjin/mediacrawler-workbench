# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2 · B站投稿通道：preupload/upos / 草稿提交 / 读回 / 失败文案区分。

本机 ThreadingHTTPServer 冒充创作中心与 upos CDN，真发 httpx 请求。
重点守卫网页同款协议、上传完整性抽验、草稿 cid=biz_id、失败文案区分。
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from api.services.publish import credentials
from api.services.publish.base import PublishError
from api.services.publish.channels import bilibili_studio
from api.services.publish.channels.base import UploadRequest

CID = 43614339807


class FakeBiliHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _empty(self, status: int = 200, etag: str = ""):
        self.send_response(status)
        self.send_header("ETag", etag or '"etag-1"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _bytes(self, status: int, body: bytes, headers: dict | None = None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self, method: str, parsed, body: bytes = b""):
        state = self.server.state
        state["requests"].append(
            {
                "method": method,
                "path": parsed.path,
                "query": urllib.parse.parse_qs(parsed.query, keep_blank_values=True),
                "cookie": self.headers.get("Cookie") or "",
                "referer": self.headers.get("Referer") or "",
                "auth": self.headers.get("X-Upos-Auth") or "",
                "range": self.headers.get("Range") or "",
                "body": body,
            }
        )

    def do_GET(self):  # noqa: N802
        state = self.server.state
        parsed = urllib.parse.urlparse(self.path)
        self._record("GET", parsed)
        if parsed.path.endswith("/x/web-interface/nav"):
            self._json(200, {"code": 0, "data": {"isLogin": state["login"]}})
        elif parsed.path.endswith("/preupload"):
            self._json(200, {
                "code": 0,
                "data": {
                    "OK": 1,
                    "auth": "upos-auth-token",
                    "biz_id": CID,
                    "chunk_size": 1024 * 1024,
                    "endpoint": state["base"],
                    "upos_uri": "upos://ugcfxever/n220101abc.mp4",
                },
            })
        elif parsed.path.startswith("/ugcfxever/"):
            if state.get("range_error"):
                self._empty(403)
                return
            uploaded = bytearray(state["uploaded"])
            if state.get("corrupt_upload") and uploaded:
                uploaded[0] ^= 0xFF
            range_header = self.headers.get("Range") or ""
            if range_header:
                bounds = range_header.removeprefix("bytes=").split("-", 1)
                start, end = int(bounds[0]), int(bounds[1])
                body = bytes(uploaded[start:end + 1])
                self._bytes(206, body, {
                    "Content-Range": f"bytes {start}-{end}/{len(uploaded)}",
                    "Accept-Ranges": "bytes",
                })
            else:
                self._bytes(200, bytes(uploaded))
        elif parsed.path.endswith("/x/vupre/web/draft/list"):
            items = [{"id": 4122262, "cid": CID}] if state["draft_visible"] else []
            self._json(200, {"code": 0, "data": items})
        elif parsed.path.endswith("/x/web/archives"):
            items = (
                [{"aid": 77000001, "bvid": state["bvid"], "title": "测试稿件",
                  "state": 120, "state_desc": "审核中"}]
                if state["archive_visible"] else []
            )
            self._json(200, {"code": 0, "data": {"archives": items}})
        else:
            self._empty(404)

    def do_POST(self):  # noqa: N802
        state = self.server.state
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        parsed = urllib.parse.urlparse(self.path)
        self._record("POST", parsed, body)
        if parsed.path.startswith("/ugcfxever/"):
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if "uploads" in query:
                state["register_query"] = query
                self._json(200, {
                    "OK": 1,
                    "bucket": "ugcfxever",
                    "key": "/n220101abc.mp4",
                    "upload_id": "upload-id",
                })
            else:
                state["end_query"] = query
                state["end_body"] = json.loads(body or b"{}")
                self._json(200, state["end_upload_payload"])
        elif parsed.path.endswith("/x/vupre/web/draft/add"):
            state["draft_body"] = json.loads(body or b"{}")
            self._json(200, {"code": state["draft_code"], "message": state["draft_message"]})
        elif parsed.path.endswith("/x/vu/web/cover/up"):
            state["cover_body"] = urllib.parse.parse_qs(body.decode("utf-8"))
            self._json(200, {
                "code": 0,
                "data": {"url": f"{state['base']}/cover/uploaded.jpg"},
            })
        elif parsed.path.endswith("/x/vu/web/add/v3"):
            state["archive_body"] = json.loads(body or b"{}")
            if state["archive_code"] != 0:
                self._json(200, {
                    "code": state["archive_code"],
                    "message": state["archive_message"],
                })
            else:
                payload = {"aid": 77000001, "bvid": state["bvid"]}
                if not state["archive_has_ids"]:
                    payload = {}
                self._json(200, {"code": 0, "data": payload})
        else:
            self._empty(404)

    def do_PUT(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        parsed = urllib.parse.urlparse(self.path)
        self._record("PUT", parsed, body)
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        part_number = int(query["partNumber"][0])
        self.server.state["parts"].append(
            {"query": query, "size": length, "auth": self.headers.get("X-Upos-Auth") or ""}
        )
        self.server.state["uploaded"].extend(body)
        self._empty(200, f'"etag-{part_number}"')


@pytest.fixture
def fake_bili(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeBiliHandler)
    server.daemon_threads = True
    base = f"http://127.0.0.1:{server.server_address[1]}"
    server.state = {
        "requests": [],
        "parts": [],
        "uploaded": bytearray(),
        "register_query": {},
        "end_query": {},
        "end_body": {},
        "end_upload_payload": {
            "OK": 1,
            "location": "ugcfxever/n220101abc.mp4",
            "bucket": "ugcfxever",
            "key": "/n220101abc.mp4",
        },
        "corrupt_upload": False,
        "range_error": False,
        "login": True,
        "draft_visible": True,
        "draft_code": 0,
        "draft_message": "OK",
        "draft_body": {},
        "archive_visible": True,
        "archive_code": 0,
        "archive_message": "OK",
        "archive_has_ids": True,
        "archive_body": {},
        "cover_body": {},
        "bvid": "BV1xx411c7mD",
        "base": base,
    }
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(bilibili_studio, "API_BASE", base)
    monkeypatch.setattr(bilibili_studio, "MEMBER_BASE", base)
    monkeypatch.setattr(bilibili_studio, "NAV_URL", f"{base}/x/web-interface/nav")
    monkeypatch.setattr(bilibili_studio, "PREUPLOAD_URL", f"{base}/preupload")
    monkeypatch.setattr(bilibili_studio, "DRAFT_ADD_URL", f"{base}/x/vupre/web/draft/add")
    monkeypatch.setattr(bilibili_studio, "DRAFT_LIST_URL", f"{base}/x/vupre/web/draft/list")
    monkeypatch.setattr(bilibili_studio, "ARCHIVE_ADD_URL", f"{base}/x/vu/web/add/v3")
    monkeypatch.setattr(bilibili_studio, "ARCHIVES_URL", f"{base}/x/web/archives")
    monkeypatch.setattr(bilibili_studio, "COVER_UP_URL", f"{base}/x/vu/web/cover/up")
    yield server
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    target = tmp_path / ".runtime" / "publish_credentials.json"
    monkeypatch.setattr(credentials, "store_path", lambda: target)
    credentials.save_bilibili_cookies("SESSDATA=abc; bili_jct=xyz; DedeUserID=7")


def _request(path: Path, **kwargs) -> UploadRequest:
    kwargs.setdefault("requested_visibility", "draft")
    return UploadRequest(
        platform="bilibili",
        channel="bili_studio",
        work_id="work:1",
        file_path=str(path),
        title="测试稿件",
        **kwargs,
    )


def _make_file(tmp_path: Path, size: int) -> Path:
    path = tmp_path / "clip.mp4"
    with path.open("wb") as handle:
        handle.truncate(size)
    return path


def test_draft_payload_uses_cover_upload_url(tmp_path, fake_bili, monkeypatch):
    path = _make_file(tmp_path, 1024)
    cover_dir = tmp_path / "cover"
    cover_dir.mkdir()
    image = cover_dir / "cover.jpg"
    image.write_bytes(b"\xff\xd8\xff\xd9")
    # 抽帧依赖 ffmpeg，单测只验证封面链路：生成好的图直接交给上传
    monkeypatch.setattr(bilibili_studio, "prepare_cover", lambda _video: image)

    result = bilibili_studio.BilibiliStudioProvider().run(
        _request(path, platform_fields={"tid": 21})
    )

    uploaded = fake_bili.state["cover_body"]
    assert uploaded["csrf"][0] == "xyz"
    assert uploaded["cover"][0].startswith("data:image/jpeg;base64,")
    expected = f"{fake_bili.state['base']}/cover/uploaded.jpg"
    assert fake_bili.state["draft_body"]["cover"] == expected
    assert result.platform_fields["cover"] == expected
    assert not result.warnings
    assert not cover_dir.exists()  # 临时封面目录用完即删


def test_draft_cover_failure_only_warns(tmp_path, fake_bili, monkeypatch):
    path = _make_file(tmp_path, 1024)

    def boom(_video):
        raise PublishError("封面生成失败", "视频里抽不出可用画面")

    monkeypatch.setattr(bilibili_studio, "prepare_cover", boom)

    result = bilibili_studio.BilibiliStudioProvider().run(
        _request(path, platform_fields={"tid": 21})
    )

    assert fake_bili.state["draft_body"]["cover"] == ""
    assert result.platform_fields["cover"] == ""
    assert any("封面没有设置成功" in item for item in result.warnings)
    assert result.verified is True  # 封面失败不影响稿件


def test_draft_submit_reads_back_cid(tmp_path, fake_bili):
    path = _make_file(tmp_path, 2 * 1024 * 1024 + 512)
    progress = []

    result = bilibili_studio.BilibiliStudioProvider().run(
        _request(path, tags=("测试", "Vlog"), platform_fields={"tid": 21},
                 progress=lambda r, m: progress.append(r))
    )

    assert len(fake_bili.state["parts"]) == 3
    assert result.platform_item_id == str(CID)
    assert result.actual_visibility == "draft"
    assert result.verified is True
    assert result.platform_fields["cid"] == str(CID)
    assert result.platform_fields["biz_id"] == str(CID)
    assert result.platform_fields["upload_verified"] is True
    assert result.platform_fields["upload_verified_ranges"] == 2
    assert result.platform_fields["draft_readback"] is True
    assert result.platform_fields["draft_id"] == "4122262"
    # 草稿没有 BV 链接，发布记录的「查看」落到草稿箱页
    assert result.platform_url == bilibili_studio.DRAFT_BOX_URL
    assert progress[-1] == 1.0

    draft = fake_bili.state["draft_body"]
    assert draft["csrf"] == "xyz"
    # 草稿接口要 filename（去掉 upos://、bucket 与扩展名）与 cid，缺了回 -500
    assert draft["videos"][0]["filename"] == "n220101abc"
    assert draft["videos"][0]["cid"] == CID
    assert draft["tid"] == 21
    assert draft["title"] == "测试稿件"
    assert draft["tag"] == "测试,Vlog"
    assert draft["watermark"] == {"state": 1}
    assert draft["recreate"] == -1

    submitted = next(
        item for item in fake_bili.state["requests"]
        if item["method"] == "POST" and item["path"].endswith("/draft/add")
    )
    assert submitted["query"].get("csrf") == ["xyz"]
    assert "SESSDATA=abc" in submitted["cookie"]
    assert "bili_jct=xyz" in submitted["cookie"]
    preupload = next(
        item for item in fake_bili.state["requests"]
        if item["method"] == "GET" and item["path"].endswith("/preupload")
    )
    assert preupload["query"]["name"] == ["clip.mp4"]
    assert preupload["query"]["r"] == ["upos"]
    assert preupload["query"]["profile"] == [bilibili_studio.PROFILE]

    register = fake_bili.state["register_query"]
    assert register["uploads"] == [""]
    assert register["output"] == ["json"]
    assert register["profile"] == [bilibili_studio.PROFILE]
    assert register["filesize"] == [str(path.stat().st_size)]
    assert register["partsize"] == [str(1024 * 1024)]
    assert register["biz_id"] == [str(CID)]

    for index, part in enumerate(fake_bili.state["parts"]):
        query = part["query"]
        size = 1024 * 1024 if index < 2 else 512
        start = index * 1024 * 1024
        assert query["partNumber"] == [str(index + 1)]
        assert query["uploadId"] == ["upload-id"]
        assert query["chunk"] == [str(index)]
        assert query["chunks"] == ["3"]
        assert query["size"] == [str(size)]
        assert query["start"] == [str(start)]
        assert query["end"] == [str(start + size)]
        assert query["total"] == [str(path.stat().st_size)]
        assert part["auth"] == "upos-auth-token"

    end = fake_bili.state["end_body"]
    assert end["parts"] == [
        {"partNumber": 1, "eTag": '"etag-1"'},
        {"partNumber": 2, "eTag": '"etag-2"'},
        {"partNumber": 3, "eTag": '"etag-3"'},
    ]
    assert fake_bili.state["end_query"]["name"] == ["clip.mp4"]
    assert fake_bili.state["end_query"]["uploadId"] == ["upload-id"]
    assert fake_bili.state["end_query"]["biz_id"] == [str(CID)]

    upos_requests = [
        item for item in fake_bili.state["requests"]
        if item["path"].startswith("/ugcfxever/")
    ]
    assert upos_requests
    assert all("SESSDATA" not in item["cookie"] for item in upos_requests)
    assert all("bili_jct" not in item["cookie"] for item in upos_requests)
    assert all(item["auth"] == "upos-auth-token" for item in upos_requests)


@pytest.mark.parametrize(
    "payload",
    [{}, {"code": 0}, {"OK": None}, {"OK": "bad"}, {"OK": True}, {"OK": 0}, []],
)
def test_upos_response_requires_ok_one(payload):
    response = httpx.Response(200, json=payload)

    with pytest.raises(PublishError) as error:
        bilibili_studio._upos_data(response, "测试")

    assert "upos" in error.value.message + error.value.detail


def test_end_upload_without_ok_stops_before_draft(tmp_path, fake_bili):
    path = _make_file(tmp_path, 1024)
    fake_bili.state["end_upload_payload"] = {"location": "ugcfxever/n220101abc.mp4"}

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().run(_request(path))

    assert "OK=1" in error.value.message + error.value.detail
    assert fake_bili.state["draft_body"] == {}


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://upload.example.com",
        "http://localhost.example.com",
        "ftp://upload.example.com",
    ],
)
def test_upos_url_rejects_insecure_endpoint(endpoint):
    with pytest.raises(PublishError) as error:
        bilibili_studio.upos_url({
            "endpoint": endpoint,
            "upos_uri": "upos://ugcfxever/n220101abc.mp4",
        })

    assert "HTTPS" in error.value.message + error.value.detail


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        ("https://upload.example.com", "https://upload.example.com"),
        ("//upload.example.com", "https://upload.example.com"),
        ("upload.example.com", "https://upload.example.com"),
        ("http://127.0.0.1:9000", "http://127.0.0.1:9000"),
        ("http://localhost:9000", "http://localhost:9000"),
        ("http://[::1]:9000", "http://[::1]:9000"),
    ],
)
def test_upos_url_accepts_https_and_loopback_http(endpoint, expected):
    url = bilibili_studio.upos_url({
        "endpoint": endpoint,
        "upos_uri": "upos://ugcfxever/n220101abc.mp4",
    })

    assert url == f"{expected}/ugcfxever/n220101abc.mp4"


def test_corrupt_upload_is_rejected_before_draft(tmp_path, fake_bili):
    path = _make_file(tmp_path, 2 * 1024 * 1024 + 512)
    fake_bili.state["corrupt_upload"] = True

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().run(_request(path))

    text = error.value.message + error.value.detail
    assert "校验不一致" in text
    assert "无法转码" in text
    assert fake_bili.state["draft_body"] == {}


def test_upload_verification_http_failure_is_reported(tmp_path, fake_bili):
    path = _make_file(tmp_path, 1024)
    fake_bili.state["range_error"] = True

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().run(_request(path))

    text = error.value.message + error.value.detail
    assert "完整性校验失败" in text
    assert "403" in text
    assert fake_bili.state["draft_body"] == {}


def test_missing_bili_jct_asks_for_rescan(tmp_path):
    credentials.save_bilibili_cookies("SESSDATA=abc")
    path = _make_file(tmp_path, 1024)

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().precheck(_request(path))
    text = error.value.message + error.value.detail
    assert "bili_jct" in text
    assert "重新扫码" in text
    assert "等冷却" not in text


def test_expired_credentials_never_say_cooldown(tmp_path, fake_bili):
    path = _make_file(tmp_path, 1024)
    fake_bili.state["draft_code"] = -101

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().run(_request(path))
    text = error.value.message + error.value.detail
    assert "凭据已失效" in text
    assert "重新扫码" in text
    assert "等冷却" not in text


def test_interface_change_is_not_reported_as_rate_limit(tmp_path, fake_bili):
    """真机 2026-11-15 的 -500 服务器错误：字段不对，不是频控。"""
    path = _make_file(tmp_path, 1024)
    fake_bili.state["draft_code"] = -500
    fake_bili.state["draft_message"] = "服务器错误"

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().run(_request(path))
    text = error.value.message + error.value.detail
    assert "接口变更" in text
    assert "不是频控" in text
    assert "等冷却" not in text


def test_draft_readback_failure_is_unknown(tmp_path, fake_bili):
    path = _make_file(tmp_path, 1024)
    fake_bili.state["draft_visible"] = False

    result = bilibili_studio.BilibiliStudioProvider().run(_request(path))

    assert result.platform_item_id == str(CID)
    assert result.actual_visibility == "unknown"
    assert result.verified is False
    assert any("手动确认" in item for item in result.warnings)


def test_nav_login_false_precheck(tmp_path, fake_bili):
    path = _make_file(tmp_path, 1024)
    fake_bili.state["login"] = False

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().precheck(_request(path))
    assert "失效" in error.value.message
    assert "冷却" not in error.value.message + error.value.detail


def test_bilibili_error_classifier():
    for code in (-101, -111, -403):
        error = bilibili_studio.bilibili_error(code)
        assert "重新扫码" in error.message + error.detail
    for code in (21025, 21070):
        error = bilibili_studio.bilibili_error(code)
        assert "接口变更" in error.message
        assert "等冷却" not in error.message + error.detail


def test_filename_of_strips_scheme_bucket_and_extension():
    assert bilibili_studio.filename_of("upos://ugcfxever/n261115abc.mp4") == "n261115abc"
    assert bilibili_studio.filename_of("upos://ugcfx/bup/n261115abc") == "n261115abc"


def test_public_visibility_submits_archive(tmp_path, fake_bili):
    """选「公开」走正式投稿：回 bvid、给 BV 链接、按 bvid 读回稿件。"""
    path = _make_file(tmp_path, 1024)

    result = bilibili_studio.BilibiliStudioProvider().run(
        _request(path, tags=("测试",), requested_visibility="public",
                 platform_fields={"tid": 21})
    )

    assert result.platform_item_id == "BV1xx411c7mD"
    assert result.platform_url == "https://www.bilibili.com/video/BV1xx411c7mD"
    assert result.actual_visibility == "public"
    assert result.verified is True
    assert result.platform_fields["visibility"] == "public"
    assert result.platform_fields["aid"] == "77000001"
    assert result.platform_fields["archive_state_desc"] == "审核中"

    archive = fake_bili.state["archive_body"]
    # 正式投稿同样要带 cid，且 cid 就是 preupload 的 biz_id
    assert archive["videos"] == [
        {"filename": "n220101abc", "title": "测试稿件", "desc": "", "cid": CID}
    ]
    assert archive["desc_format_id"] == 9999
    assert archive["interactive"] == 0
    assert archive["act_reserve_create"] == 0
    assert archive["no_disturbance"] == 0
    assert archive["web_os"] == 3
    assert archive["tid"] == 21
    assert archive["tag"] == "测试"
    assert archive["title"] == "测试稿件"
    assert archive["csrf"] == "xyz"
    # 没有往草稿接口提交
    assert fake_bili.state["draft_body"] == {}


def test_public_readback_missing_is_unknown(tmp_path, fake_bili, monkeypatch):
    path = _make_file(tmp_path, 1024)
    fake_bili.state["archive_visible"] = False
    monkeypatch.setattr(bilibili_studio.time, "sleep", lambda *_a, **_k: None)

    result = bilibili_studio.BilibiliStudioProvider().run(
        _request(path, requested_visibility="public")
    )

    assert result.platform_item_id == "BV1xx411c7mD"
    assert result.actual_visibility == "unknown"
    assert result.verified is False
    assert any("手动确认" in item for item in result.warnings)


def test_archive_without_bvid_is_interface_change(tmp_path, fake_bili):
    path = _make_file(tmp_path, 1024)
    fake_bili.state["archive_has_ids"] = False

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().run(
            _request(path, requested_visibility="public")
        )
    text = error.value.message + error.value.detail
    assert "bvid" in text
    assert "待适配" in text


def test_archive_failure_uses_bilibili_error_classifier(tmp_path, fake_bili):
    path = _make_file(tmp_path, 1024)
    fake_bili.state["archive_code"] = -101

    with pytest.raises(PublishError) as error:
        bilibili_studio.BilibiliStudioProvider().run(
            _request(path, requested_visibility="public")
        )
    assert "重新扫码" in error.value.message + error.value.detail
