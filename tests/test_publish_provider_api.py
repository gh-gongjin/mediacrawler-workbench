# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2 · api_v3 通道：resumable 分块 / 断点 / 读回 / 前置检查。

用本机 ThreadingHTTPServer 冒充 googleapis.com，把 URL 常量指过去后真发
httpx 请求、真读响应头与 JSON。全程不访问 Google 域名，也不需要 OAuth 凭据。
"""

from __future__ import annotations

import json
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from api.services.publish import credentials
from api.services.publish.base import PublishError
from api.services.publish.channels import youtube_api
from api.services.publish.channels.base import UploadRequest


class FakeGoogleHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _json(self, status: int, payload: dict, extra: dict | None = None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _empty(self, status: int, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def do_POST(self):  # noqa: N802
        state = self.server.state
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        parsed = urllib.parse.urlparse(self.path)
        state["requests"].append(("POST", parsed.path, dict(self.headers)))
        if parsed.path.endswith("/videos"):
            try:
                state["insert_meta"] = json.loads(body or b"{}")
            except ValueError:
                state["insert_meta"] = {}
            session = f"http://127.0.0.1:{self.server.server_address[1]}/session/1"
            self._empty(200, {"Location": session})
        elif parsed.path.endswith("/captions"):
            if state["caption_status"] == 200:
                self._json(200, {"kind": "youtube#caption"})
            else:
                self._empty(state["caption_status"])
        elif parsed.path.endswith("/thumbnails/set"):
            # thumbnails.set：uploadType=media，body 就是图片字节
            if state["thumbnail_status"] == 200:
                state["thumbnail_bytes"] = len(body)
                self._json(200, {"kind": "youtube#thumbnailSetResponse"})
            else:
                self._empty(state["thumbnail_status"])
        else:
            self._empty(404)

    def do_PUT(self):  # noqa: N802
        state = self.server.state
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        content_range = self.headers.get("Content-Range") or ""
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.endswith("/videos") and not content_range:
            # videos.update：放开可见性
            payload = json.loads(body or b"{}")
            privacy = str((payload.get("status") or {}).get("privacyStatus") or "")
            state["updates"].append(privacy)
            if privacy:
                state["readback"] = privacy
            self._json(200, {"id": payload.get("id") or "vid-abcdefghij"})
            return
        state["puts"].append({"range": content_range, "bytes": len(body)})

        if content_range.endswith("/*" + str(state["total"])) or "bytes */" in content_range:
            received = state["received"]
            extra = {"Range": f"bytes=0-{received - 1}"} if received else {}
            self._empty(308, extra)
            return
        # bytes start-end/total
        span = content_range.replace("bytes ", "").split("/", 1)[0]
        start, end = (int(part) for part in span.split("-"))
        state["received"] = max(state["received"], end + 1)
        if end + 1 >= state["total"]:
            self._json(200, {"id": "vid-abcdefghij", "status": {"privacyStatus": "private"}})
        else:
            self._empty(308, {"Range": f"bytes=0-{end}"})

    def do_GET(self):  # noqa: N802
        state = self.server.state
        parsed = urllib.parse.urlparse(self.path)
        state["requests"].append(("GET", parsed.path, dict(self.headers)))
        if parsed.path.endswith("/videos"):
            if state["readback_status"] != 200:
                self._empty(state["readback_status"])
            else:
                status = {"privacyStatus": state["readback"]}
                if state["upload_status"]:
                    status["uploadStatus"] = state["upload_status"]
                if state["rejection_reason"]:
                    status["rejectionReason"] = state["rejection_reason"]
                self._json(200, {"items": [{"status": status}]})
        elif parsed.path.endswith("/channels"):
            self._json(200, {"items": [{"status": {"longUploadsStatus": state["long_uploads"]}}]})
        else:
            self._empty(404)


@pytest.fixture
def fake_google(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGoogleHandler)
    server.daemon_threads = True
    server.state = {
        "requests": [],
        "puts": [],
        "updates": [],
        "insert_meta": {},
        "received": 0,
        "total": 0,
        "readback": "private",
        "readback_status": 200,
        "long_uploads": "allowed",
        "caption_status": 200,
        "thumbnail_status": 200,
        "thumbnail_bytes": 0,
        # 审核闸门：默认「已处理完成、没有违规」
        "upload_status": "processed",
        "rejection_reason": "",
    }
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(youtube_api, "UPLOAD_ENDPOINT", f"{base}/upload/youtube/v3/videos")
    monkeypatch.setattr(youtube_api, "API_BASE", f"{base}/youtube/v3")
    monkeypatch.setattr(youtube_api, "CAPTIONS_ENDPOINT", f"{base}/upload/youtube/v3/captions")
    monkeypatch.setattr(
        youtube_api, "THUMBNAIL_ENDPOINT", f"{base}/upload/youtube/v3/thumbnails/set"
    )
    monkeypatch.setattr(youtube_api, "get_access_token", lambda: "test-access-token")

    # 封面转码要起 ffmpeg：测试里换成「已经转好的一张图」，只验上传与降级逻辑
    def _fake_prepare(video_path, cover=None):
        directory = Path(tempfile.mkdtemp(prefix="fake-thumb-"))
        image = directory / "cover.jpg"
        image.write_bytes(b"\xff\xd8\xff\xe0" + b"jpeg-bytes" * 16)
        return image

    monkeypatch.setattr(youtube_api, "prepare_thumbnail", _fake_prepare)
    # 轮询窗口压到 0：每个用例只读一次 status，不真的 sleep
    monkeypatch.setattr(youtube_api, "PROCESS_WAIT_MS", 0)
    yield server
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    target = tmp_path / ".runtime" / "publish_credentials.json"
    monkeypatch.setattr(credentials, "store_path", lambda: target)
    credentials.save_youtube_client("client-id-123456", "secret-abcdefgh")
    credentials.save_youtube_tokens(
        {"refresh_token": "rt", "access_token": "at", "expires_in": 3600}
    )


def _request(path: Path, **kwargs) -> UploadRequest:
    return UploadRequest(
        platform="youtube",
        channel="api_v3",
        work_id="work:1",
        file_path=str(path),
        title="测试视频",
        **kwargs,
    )


def _make_file(tmp_path: Path, size: int) -> Path:
    path = tmp_path / "clip.mp4"
    with path.open("wb") as handle:
        handle.truncate(size)
    return path


def test_resumable_upload_chunks_and_readback(tmp_path, fake_google):
    size = youtube_api.CHUNK_SIZE + 123
    path = _make_file(tmp_path, size)
    fake_google.state["total"] = size
    progress = []
    request = _request(path, requested_visibility="private", progress=lambda r, m: progress.append(r))

    result = youtube_api.YoutubeApiProvider().run(request)

    data_puts = [item for item in fake_google.state["puts"] if "bytes */" not in item["range"]]
    assert len(data_puts) == 2
    assert data_puts[0]["range"] == f"bytes 0-{youtube_api.CHUNK_SIZE - 1}/{size}"
    assert data_puts[1]["range"] == f"bytes {youtube_api.CHUNK_SIZE}-{size - 1}/{size}"
    assert data_puts[0]["bytes"] == youtube_api.CHUNK_SIZE
    assert data_puts[1]["bytes"] == 123
    assert result.platform_item_id == "vid-abcdefghij"
    assert result.platform_url.endswith("vid-abcdefghij")
    assert result.actual_visibility == "private"
    assert result.requested_visibility == "private"
    assert result.verified is True
    assert result.warnings == []
    assert result.quota["used"] == 1
    assert result.quota["limit"] == 100
    assert progress and progress[-1] == 1.0
    # 元数据必须显式写 privacyStatus，不能靠平台默认
    assert any(url.endswith("/videos") for method, url, _ in fake_google.state["requests"] if method == "POST")
    # 儿童内容声明也必须显式落库，否则 Studio 会后提示「你需要回答此问题」
    assert fake_google.state["insert_meta"]["status"]["selfDeclaredMadeForKids"] is False


def test_made_for_kids_field_is_honored(tmp_path, fake_google):
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024

    youtube_api.YoutubeApiProvider().run(
        _request(path, platform_fields={"made_for_kids": True})
    )

    assert fake_google.state["insert_meta"]["status"]["selfDeclaredMadeForKids"] is True


def test_readback_mismatch_warns_instead_of_silent_success(tmp_path, fake_google):
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024
    fake_google.state["readback"] = "private"
    # 读不到终态 → 闸门不放开，请求的不公开最终停在私密，必须如实警示
    fake_google.state["upload_status"] = ""

    result = youtube_api.YoutubeApiProvider().run(_request(path, requested_visibility="unlisted"))

    assert result.actual_visibility == "private"
    assert any("以平台结果为准" in item for item in result.warnings)
    assert result.platform_fields["privacy_status"] == "private"


def test_readback_failure_is_unknown_and_not_success(tmp_path, fake_google):
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024
    fake_google.state["readback_status"] = 500

    result = youtube_api.YoutubeApiProvider().run(_request(path))

    assert result.platform_item_id == "vid-abcdefghij"
    assert result.actual_visibility == "unknown"
    assert result.verified is False
    assert any("手动确认" in item for item in result.warnings)


def test_resume_skips_already_received_chunks(tmp_path, fake_google):
    size = youtube_api.CHUNK_SIZE + 123
    path = _make_file(tmp_path, size)
    fake_google.state["total"] = size
    fake_google.state["received"] = youtube_api.CHUNK_SIZE
    session = f"http://127.0.0.1:{fake_google.server_address[1]}/session/1"

    result = youtube_api.YoutubeApiProvider().run(_request(path, upload_session_uri=session))

    puts = fake_google.state["puts"]
    assert any("bytes */" in item["range"] for item in puts), puts
    data_puts = [item for item in puts if "bytes */" not in item["range"]]
    assert len(data_puts) == 1, data_puts
    assert data_puts[0]["range"] == f"bytes {youtube_api.CHUNK_SIZE}-{size - 1}/{size}"
    assert result.upload_session_uri == session
    assert any(url.endswith("/videos") for m, url, _ in fake_google.state["requests"] if m == "POST") is False


def test_long_video_requires_phone_verification(tmp_path, fake_google):
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024
    fake_google.state["long_uploads"] = "eligible"

    with pytest.raises(PublishError) as error:
        youtube_api.YoutubeApiProvider().precheck(_request(path, duration=16 * 60))
    assert "手机验证" in error.value.detail
    assert "功能资格" in error.value.detail

    fake_google.state["long_uploads"] = "allowed"
    youtube_api.YoutubeApiProvider().precheck(_request(path, duration=16 * 60))


def test_quota_exhausted_precheck(tmp_path, monkeypatch):
    path = _make_file(tmp_path, 1024)
    store = credentials._read()
    store["youtube"]["quota_used"] = 100
    credentials._write(store)

    with pytest.raises(PublishError) as error:
        youtube_api.YoutubeApiProvider().precheck(_request(path))
    assert "配额已用满" in error.value.message


def test_unauthorized_and_missing_file_precheck(tmp_path, monkeypatch, fake_google):
    with pytest.raises(PublishError) as missing:
        youtube_api.YoutubeApiProvider().precheck(_request(tmp_path / "gone.mp4"))
    assert missing.value.status_code == 404

    credentials.revoke_youtube()
    path = _make_file(tmp_path, 1024)
    with pytest.raises(PublishError) as unauthorized:
        youtube_api.YoutubeApiProvider().precheck(_request(path))
    assert "OAuth 授权" in unauthorized.value.message


def test_caption_failure_is_warning_not_failure(tmp_path, fake_google):
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024
    subtitle = tmp_path / "zh.srt"
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
    fake_google.state["caption_status"] = 200
    broken = str(tmp_path / "missing-en.srt")

    result = youtube_api.YoutubeApiProvider().run(
        _request(
            path,
            options={"subtitles": True},
            subtitle_paths={"zh": str(subtitle), "en": broken},
        )
    )

    assert result.verified is True
    assert any("en 字幕上传失败" in item and "视频已发布成功" in item for item in result.warnings)
    assert not any("zh 字幕上传失败" in item for item in result.warnings)


# --- 审核闸门（2026-11：违规不放开可见性 + 通知由队列层发出）----------------


def test_public_request_uploads_private_then_opens_after_processing(tmp_path, fake_google):
    """要公开时先按私密落地，确认 processed 之后再放开。"""
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024
    fake_google.state["upload_status"] = "processed"

    result = youtube_api.YoutubeApiProvider().run(
        _request(path, requested_visibility="public")
    )

    # insert 阶段必须是私密，避免「先公开、后被判违规」的窗口期
    assert fake_google.state["insert_meta"]["status"]["privacyStatus"] == "private"
    assert fake_google.state["updates"] == ["public"]
    assert result.actual_visibility == "public"
    assert result.verified is True
    assert result.platform_fields["upload_status"] == "processed"


def test_rejected_video_blocks_visibility_and_reports_reason(tmp_path, fake_google):
    """平台判违规：不放开可见性、抛错并带上原因（队列据此发通知）。"""
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024
    fake_google.state["upload_status"] = "rejected"
    fake_google.state["rejection_reason"] = "copyright"

    with pytest.raises(PublishError) as error:
        youtube_api.YoutubeApiProvider().run(_request(path, requested_visibility="public"))

    assert "不能发布" in error.value.message
    assert "版权" in error.value.detail
    assert fake_google.state["updates"] == []  # 一次都没放开
    assert fake_google.state["readback"] == "private"  # 视频留在私密


def test_unconfirmed_status_keeps_private_instead_of_guessing(tmp_path, fake_google):
    """读不到 uploadStatus 时不能赌它没违规：保持私密并留警示。"""
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024
    fake_google.state["upload_status"] = ""

    result = youtube_api.YoutubeApiProvider().run(
        _request(path, requested_visibility="public")
    )

    assert fake_google.state["updates"] == []
    assert result.actual_visibility == "private"
    assert any("已保持私密" in item for item in result.warnings)


def test_rejected_private_upload_is_reported_as_warning(tmp_path, fake_google):
    """私密上传被平台判违规虽然不对外可见，也必须告诉用户，别让人以为发好了。"""
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024
    fake_google.state["upload_status"] = "rejected"
    fake_google.state["rejection_reason"] = "inappropriate"

    result = youtube_api.YoutubeApiProvider().run(_request(path))

    assert result.actual_visibility == "private"
    assert result.platform_fields["rejection_reason"] == "inappropriate"
    assert any("存在违规" in item and "内容不当" in item for item in result.warnings)


# --- 封面：优先用下载目录自带的那张，没有才抽首帧 ------------------------


def test_find_cover_file_picks_the_downloaded_cover(tmp_path):
    video = _make_file(tmp_path, 1024)
    cover = tmp_path / "cover.jpeg"
    cover.write_bytes(b"cover-bytes")
    # 同目录里的无关图片不能顶替封面
    (tmp_path / "screenshot-2026.png").write_bytes(b"other")
    (tmp_path / "qr.png").write_bytes(b"other")

    assert youtube_api.find_cover_file(video) == cover


def test_find_cover_file_returns_none_without_cover(tmp_path):
    video = _make_file(tmp_path, 1024)
    (tmp_path / "qr.png").write_bytes(b"other")

    assert youtube_api.find_cover_file(video) is None


def test_downloaded_cover_is_set_as_custom_thumbnail(tmp_path, fake_google):
    path = _make_file(tmp_path, 1024)
    (tmp_path / "cover.jpg").write_bytes(b"cover-bytes")
    fake_google.state["total"] = 1024

    result = youtube_api.YoutubeApiProvider().run(_request(path))

    assert result.platform_fields["thumbnail"] == "custom_cover"
    assert fake_google.state["thumbnail_bytes"] > 0
    assert result.warnings == []


def test_missing_cover_falls_back_to_first_frame(tmp_path, fake_google):
    path = _make_file(tmp_path, 1024)
    fake_google.state["total"] = 1024

    result = youtube_api.YoutubeApiProvider().run(_request(path))

    assert result.platform_fields["thumbnail"] == "first_frame"
    assert fake_google.state["thumbnail_bytes"] > 0


def test_thumbnail_rejection_degrades_to_warning(tmp_path, fake_google):
    """频道没做手机号验证时 thumbnails.set 会 403：只警示，视频照样发。"""
    path = _make_file(tmp_path, 1024)
    (tmp_path / "cover.jpg").write_bytes(b"cover-bytes")
    fake_google.state["total"] = 1024
    fake_google.state["thumbnail_status"] = 403

    result = youtube_api.YoutubeApiProvider().run(_request(path))

    assert result.platform_fields["thumbnail"] == "skipped"
    assert result.verified is True
    assert any("封面没有设置成功" in item for item in result.warnings)



