# -*- coding: utf-8 -*-
"""Security and reliability regression tests for the private-content module.

Covers:
- Server-side access token gate for LAN / tunnel requests (and cookie exchange)
- Translate config API key redaction and preserve-on-empty save
- Proxy endpoint domain allowlist / credential scoping
- Plugin sandbox escape hardening & install-time hash pinning
- Multi-chapter offline gallery caching, download validation, failure accounting
- Re-cache cleanup of superseded files and persisted task recovery
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import paths
from api.routers import source_plugins as source_plugins_module
from api.routers.gallery import router as gallery_router
from api.routers.source_plugins import router as source_plugins_router
from api.services import gallery_archive, gallery_tasks, net_guard, private_access, source_runtime


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    app.include_router(source_plugins_router, prefix="/api")
    return TestClient(app)


def _png_bytes() -> bytes:
    buf = __import__("io").BytesIO()
    Image.new("RGB", (8, 8), color=(10, 20, 30)).save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# P0-1: private access token gate
# ---------------------------------------------------------------------------


def test_private_access_token_gate_lan_and_tunnel(tmp_path, monkeypatch):
    from api.main import app as main_app

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    client = TestClient(main_app)
    token = private_access.get_access_token()

    # Loopback desktop access stays frictionless
    ok_local = client.get("/api/gallery/offline")
    assert ok_local.status_code == 200

    # Direct LAN request (no tunnel / forwarded headers) stays frictionless
    assert client.get("/api/gallery/offline", headers={"host": "192.168.1.20:8080"}).status_code == 200
    assert client.get("/api/sources", headers={"host": "10.168.1.118:8080"}).status_code == 200

    # Public tunnel / forwarded requests require the access token
    ext_headers = {"cf-connecting-ip": "203.0.113.9"}
    denied = client.get("/api/gallery/offline", headers=ext_headers)
    assert denied.status_code == 401
    assert denied.json()["code"] == "PRIVATE_ACCESS_REQUIRED"
    assert client.get("/api/sources", headers=ext_headers).status_code == 401
    assert (
        client.get(
            "/api/gallery/offline",
            headers={"host": "demo-private.trycloudflare.com"},
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/gallery/offline",
            headers={**ext_headers, private_access.TOKEN_HEADER: "wrong-token"},
        ).status_code
        == 401
    )

    # Non-private APIs are not gated even over a tunnel
    assert client.get("/api/health", headers=ext_headers).status_code != 401

    # Valid header token is accepted
    ok_header = client.get(
        "/api/gallery/offline",
        headers={**ext_headers, private_access.TOKEN_HEADER: token},
    )
    assert ok_header.status_code == 200

    # ?pt=<token> exchanges for an HttpOnly cookie
    ok_query = client.get(f"/api/gallery/offline?pt={token}", headers=ext_headers)
    assert ok_query.status_code == 200
    set_cookie = ok_query.headers.get("set-cookie", "")
    assert private_access.COOKIE_NAME in set_cookie
    assert "HttpOnly" in set_cookie
    cookie_value = ok_query.cookies.get(private_access.COOKIE_NAME)
    assert cookie_value == token

    # Cookie alone authenticates subsequent tunnel requests
    ok_cookie = client.get(
        "/api/gallery/offline",
        headers=ext_headers,
        cookies={private_access.COOKIE_NAME: cookie_value},
    )
    assert ok_cookie.status_code == 200


def test_private_access_request_classification():
    from starlette.requests import Request

    def make(client_host: str, headers: dict[str, str] | None = None) -> Request:
        raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
        return Request(
            {
                "type": "http",
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/api/gallery/offline",
                "raw_path": b"/api/gallery/offline",
                "query_string": b"",
                "headers": raw_headers,
                "client": (client_host, 5555),
                "server": ("127.0.0.1", 8080),
            }
        )

    assert private_access.is_external_request(make("127.0.0.1")) is False
    assert private_access.is_external_request(make("::1")) is False
    assert private_access.is_external_request(make("192.168.1.20")) is True
    # cloudflared forwards from 127.0.0.1 but adds CF headers
    assert private_access.is_external_request(make("127.0.0.1", {"cf-connecting-ip": "1.2.3.4"})) is True
    assert private_access.is_external_request(make("127.0.0.1", {"x-forwarded-for": "1.2.3.4"})) is True

    # is_tunnel_request: loopback and direct LAN are False; tunnels/proxies are True
    assert private_access.is_tunnel_request(make("127.0.0.1")) is False
    assert private_access.is_tunnel_request(make("192.168.1.20")) is False
    assert private_access.is_tunnel_request(make("127.0.0.1", {"cf-connecting-ip": "1.2.3.4"})) is True
    assert private_access.is_tunnel_request(make("127.0.0.1", {"x-forwarded-for": "1.2.3.4"})) is True
    assert private_access.is_tunnel_request(make("127.0.0.1", {"host": "abc.trycloudflare.com"})) is True

    assert private_access.is_private_api_path("/api/gallery/offline") is True
    assert private_access.is_private_api_path("/api/sources/demo/image") is True
    assert private_access.is_private_api_path("/api/crawler/status") is False


# ---------------------------------------------------------------------------
# P0-4: translate config key redaction
# ---------------------------------------------------------------------------


def test_translate_config_redacts_api_key_and_keeps_key_on_empty_save(tmp_path, monkeypatch):
    from api.services import comic_translator

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    client = _make_client()

    put1 = client.put(
        "/api/gallery/translate-config",
        json={
            "use_custom_vision": True,
            "provider": "gemini",
            "base_url": "https://example.invalid/v1",
            "model": "gemini-2.5-flash",
            "api_key": "super-secret-key",
        },
    )
    assert put1.status_code == 200
    body1 = put1.json()
    assert body1["api_key"] == ""
    assert body1["api_key_configured"] is True
    assert "super-secret-key" not in json.dumps(body1)

    get1 = client.get("/api/gallery/translate-config").json()
    assert get1["api_key"] == ""
    assert get1["api_key_configured"] is True

    # Empty api_key on subsequent save keeps the stored key
    put2 = client.put(
        "/api/gallery/translate-config",
        json={"api_key": "", "model": "gemini-2.5-pro"},
    )
    assert put2.status_code == 200
    assert put2.json()["api_key"] == ""
    raw = comic_translator._load_translate_config_raw()
    assert raw["api_key"] == "super-secret-key"
    assert raw["model"] == "gemini-2.5-pro"

    # Saving a new key replaces it
    put3 = client.put("/api/gallery/translate-config", json={"api_key": "new-key-456"})
    assert put3.status_code == 200
    assert comic_translator._load_translate_config_raw()["api_key"] == "new-key-456"


# ---------------------------------------------------------------------------
# P0-3: proxy allowlist & credential scoping
# ---------------------------------------------------------------------------


def test_proxy_image_rejects_outside_domain_and_scopes_cookie(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'img_src',
  name: 'Image Source',
  type: 'comic',
  domains: ['example.com'],
  async search() { return { items: [] }; },
});
"""
    inst = client.post("/api/sources/install", json={"id": "img_src", "code": plugin_code})
    assert inst.status_code == 200, inst.text
    source_runtime.save_plugin_config("img_src", cookie="sid=secret-cookie")

    # Sandbox the network call
    monkeypatch.setattr(net_guard, "validate_external_url", lambda url: ["93.184.216.34"])
    captured: list[dict] = []

    async def fake_fetch(url, *, headers=None, proxy_url=None, **kwargs):
        captured.append({"url": url, "headers": dict(headers or {}), "validator": kwargs.get("url_validator")})
        return _png_bytes(), 200, {"content-type": "image/png"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_fetch)

    # Outside allowlist (dynamic image CDNs) is proxied as public image without plugin secrets
    outside = client.get("/api/sources/img_src/image", params={"url": "https://evil.example.net/a.png"})
    assert outside.status_code == 200, outside.text
    assert "Cookie" not in captured[-1]["headers"]
    assert "Authorization" not in captured[-1]["headers"]
    assert captured[-1]["validator"] is None

    # Allowlisted host gets plugin Cookie
    ok = client.get("/api/sources/img_src/image", params={"url": "https://example.com/a.png"})
    assert ok.status_code == 200, ok.text
    assert captured[-1]["headers"].get("Cookie") == "sid=secret-cookie"

    # Outside allowlist must be a real image (HTML error/challenge page rejected)
    async def fake_html_fetch(url, *, headers=None, proxy_url=None, **kwargs):
        return b"<html>challenge</html>", 200, {"content-type": "text/html"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_html_fetch)
    bad_body = client.get("/api/sources/img_src/image", params={"url": "https://evil.example.net/page.html"})
    assert bad_body.status_code == 502


def test_cross_host_redirect_strips_credentials(monkeypatch):
    monkeypatch.setattr(net_guard, "validate_external_url", lambda url: ["93.184.216.34"])

    class _Resp:
        def __init__(self, status_code, headers):
            self.status_code = status_code
            self.headers = headers
            self.content = b""

    calls: list[dict] = []

    class _FakeClient:
        def __init__(self, redirect_to: str):
            self.redirect_to = redirect_to

        async def request(self, method, url, headers=None, **kwargs):
            calls.append({"url": url, "headers": dict(headers or {})})
            if len(calls) == 1:
                return _Resp(302, {"location": self.redirect_to})
            return _Resp(200, {})

    # Cross-host redirect within the allowlist succeeds but drops Cookie
    asyncio.run(
        source_runtime._send_with_safe_redirects(
            _FakeClient("https://cdn.a.com/final"),
            "GET",
            "https://a.com/start",
            allowed_domains=["a.com", "cdn.a.com"],
            headers={"Cookie": "sid=1", "Referer": "https://a.com/"},
        )
    )
    assert calls[0]["headers"].get("Cookie") == "sid=1"
    assert calls[1]["url"] == "https://cdn.a.com/final"
    assert "Cookie" not in calls[1]["headers"]

    # Redirect to a host outside the allowlist is rejected
    calls.clear()
    with pytest.raises((source_runtime.SourcePluginError, net_guard.UnsafeNetworkTarget)):
        asyncio.run(
            source_runtime._send_with_safe_redirects(
                _FakeClient("https://evil.net/final"),
                "GET",
                "https://a.com/start",
                allowed_domains=["a.com"],
                headers={"Cookie": "sid=1"},
            )
        )


# ---------------------------------------------------------------------------
# P0-2: plugin sandbox hardening & integrity pinning
# ---------------------------------------------------------------------------


def test_plugin_sandbox_escape_is_contained(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    plugin_code = r"""
Park.register({
  key: 'escape_demo',
  name: 'Escape Demo',
  type: 'comic',
  domains: ['example.com'],
  async search() {
    const report = [];
    try {
      const proc = host.httpGet.constructor.constructor('return process')();
      report.push('process:' + typeof proc);
      try {
        const fs = proc.getBuiltinModule('node:fs');
        fs.readFileSync('C:/Windows/win.ini', 'utf-8');
        report.push('fs:READ');
      } catch (e) { report.push('fs:blocked'); }
      try { proc.binding('fs'); report.push('binding:ok'); } catch (e) { report.push('binding:blocked'); }
      try { proc.kill(proc.ppid); report.push('kill:ok'); } catch (e) { report.push('kill:blocked'); }
      try {
        const cp = proc.getBuiltinModule('node:child_process');
        cp.execSync('whoami');
        report.push('cp:ok');
      } catch (e) { report.push('cp:blocked'); }
    } catch (e) { report.push('escape-failed'); }
    return { items: report.map((t, i) => ({ id: String(i), title: t })) };
  },
});
"""
    inst = client.post("/api/sources/install", json={"id": "escape_demo", "code": plugin_code})
    assert inst.status_code == 200, inst.text
    res = client.post("/api/sources/escape_demo/invoke", json={"action": "search", "params": {"query": "x"}})
    assert res.status_code == 200, res.text
    titles = [it["title"] for it in res.json()["result"]["items"]]
    assert "fs:READ" not in titles
    assert "binding:ok" not in titles
    assert "kill:ok" not in titles
    assert "cp:ok" not in titles
    # Escape to process object still happens at the language level, but every
    # gateway from process back to Node capabilities must be blocked.
    assert "fs:blocked" in titles
    assert "binding:blocked" in titles
    assert "kill:blocked" in titles
    assert "cp:blocked" in titles


def test_plugin_file_tampering_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'tamper_demo',
  name: 'Tamper Demo',
  type: 'comic',
  domains: ['example.com'],
  async search() { return { items: [] }; },
});
"""
    inst = client.post("/api/sources/install", json={"id": "tamper_demo", "code": plugin_code})
    assert inst.status_code == 200, inst.text
    ok = client.post("/api/sources/tamper_demo/invoke", json={"action": "search", "params": {}})
    assert ok.status_code == 200

    # Simulate on-disk tampering (expanded domains)
    plugin_file = tmp_path / "source_plugins" / "tamper_demo.js"
    plugin_file.write_text(plugin_code.replace("['example.com']", "['example.com', 'evil.net']"), encoding="utf-8")

    lst = client.get("/api/sources").json()["plugins"]
    row = next(p for p in lst if p["id"] == "tamper_demo")
    assert row["valid"] is False
    assert "哈希" in row.get("error", "") or "修改" in row.get("error", "")

    inv = client.post("/api/sources/tamper_demo/invoke", json={"action": "search", "params": {}})
    assert inv.status_code == 400


# ---------------------------------------------------------------------------
# P1-6: multi-chapter offline caching
# ---------------------------------------------------------------------------


def test_offline_gallery_task_caches_all_chapters(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    gallery_tasks._TASKS.clear()
    gallery_tasks._HANDLES.clear()
    gallery_tasks._LOOPS.clear()
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'multi_ch_demo',
  name: 'Multi Chapter',
  type: 'comic',
  domains: ['example.com'],
  async search() { return { items: [] }; },
  async detail(id) {
    return {
      id, title: 'Three Chapters',
      hasChapter: true,
      chapters: [
        { id: 'c1', title: '第1话' },
        { id: 'c2', title: '第2话' },
        { id: 'c3', title: '第3话' },
      ],
    };
  },
  async chapter(id, cid) {
    return { pages: [
      { url: 'https://example.com/' + cid + '-1.jpg' },
      { url: 'https://example.com/' + cid + '-2.jpg' },
    ] };
  },
});
"""
    inst = client.post("/api/sources/install", json={"id": "multi_ch_demo", "code": plugin_code})
    assert inst.status_code == 200, inst.text

    async def fake_fetch(url, **kwargs):
        return b"\xff\xd8\xff\xe0" + b"img-bytes", 200, {"content-type": "image/jpeg"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_fetch)

    with client:
        created = client.post(
            "/api/gallery/tasks",
            json={
                "kind": "gallery",
                "title": "多章测试漫画",
                "item_key": "multi_ch_demo:g1",
                "source_id": "multi_ch_demo",
                "item_id": "g1",
            },
        )
        assert created.status_code == 200
        task_id = created.json()["task"]["task_id"]

        final_task = None
        for _ in range(80):
            lst = client.get("/api/gallery/tasks").json()
            matched = [t for t in lst["tasks"] if t["task_id"] == task_id]
            if matched and matched[0]["status"] in ("completed", "failed", "cancelled"):
                final_task = matched[0]
                break
            time.sleep(0.05)

        assert final_task is not None
        assert final_task["status"] == "completed", final_task
        assert final_task["completed"] == 6
        assert final_task["total"] == 6
        items = client.get("/api/gallery/offline").json()["items"]
    entry = next(it for it in items if it["id"] == "multi_ch_demo:g1")
    assert entry["page_count"] == 6
    assert len(entry["image_paths"]) == 6


# ---------------------------------------------------------------------------
# P1-7/8: download validation, failure accounting, re-cache cleanup
# ---------------------------------------------------------------------------


def test_gallery_download_validates_images_and_reports_partial_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 32
    html = b"<!doctype html><html><body>blocked</body></html>"

    async def fake_fetch(url, **kwargs):
        if "bad" in url:
            return html, 200, {"content-type": "text/html"}
        return jpeg, 200, {"content-type": "image/jpeg"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_fetch)

    stats: dict = {}
    entry = asyncio.run(
        gallery_archive.download_gallery_to_local(
            "src:partial",
            "Partial Gallery",
            ["https://example.com/a.jpg", "https://example.com/bad.jpg"],
            stats=stats,
        )
    )
    assert entry["page_count"] == 1
    assert stats["downloaded"] == 1
    assert stats["failed"] == 1

    # All-fail raises and leaves no empty directory behind
    stats2: dict = {}
    with pytest.raises(ValueError):
        asyncio.run(
            gallery_archive.download_gallery_to_local(
                "src:allfail",
                "All Fail",
                ["https://example.com/bad1.jpg", "https://example.com/bad2.jpg"],
                stats=stats2,
            )
        )
    assert stats2["failed"] == 2


def test_gallery_recache_removes_superseded_files(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    jpeg = b"\xff\xd8\xff\xe0" + b"1" * 32

    async def fake_fetch(url, **kwargs):
        return jpeg, 200, {"content-type": "image/jpeg"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_fetch)

    entry1 = asyncio.run(
        gallery_archive.download_gallery_to_local("src:recache", "Recache", ["https://example.com/1.jpg"])
    )
    old_file = paths.DATA_DIR / entry1["image_paths"][0]
    assert old_file.is_file()

    entry2 = asyncio.run(
        gallery_archive.download_gallery_to_local("src:recache", "Recache", ["https://example.com/1.jpg"])
    )
    new_file = paths.DATA_DIR / entry2["image_paths"][0]
    assert new_file.is_file()
    assert not old_file.exists()
    assert entry1["image_paths"][0] != entry2["image_paths"][0]
    assert len(gallery_archive.list_offline_galleries()) == 1


# ---------------------------------------------------------------------------
# P1-9: persisted task recovery
# ---------------------------------------------------------------------------


def test_persisted_task_history_marks_interrupted_tasks_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    tasks_file = tmp_path / "private_offline_tasks.json"
    tasks_file.write_text(
        json.dumps(
            [
                {
                    "task_id": "dl_interrupted",
                    "item_key": "src:1",
                    "title": "被中断的任务",
                    "kind": "gallery",
                    "status": "running",
                    "stage": "正在下载图片",
                    "completed": 1,
                    "total": 5,
                    "percent": 50,
                    "error": "",
                    "created_at": "2026-12-20T00:00:00+00:00",
                    "updated_at": "2026-12-20T00:00:00+00:00",
                    "finished_at": "",
                    "_seq": 1,
                },
                {
                    "task_id": "dl_done",
                    "item_key": "src:2",
                    "title": "已完成的任务",
                    "kind": "novel",
                    "status": "completed",
                    "stage": "离线缓存已完成",
                    "completed": 2,
                    "total": 2,
                    "percent": 100,
                    "error": "",
                    "created_at": "2026-12-20T00:00:00+00:00",
                    "updated_at": "2026-12-20T00:00:01+00:00",
                    "finished_at": "2026-12-20T00:00:01+00:00",
                    "_seq": 0,
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(gallery_tasks, "_LOADED_KEY", "")
    gallery_tasks._TASKS.clear()
    gallery_tasks._HANDLES.clear()

    listing = gallery_tasks.list_tasks()
    by_id = {t["task_id"]: t for t in listing["tasks"]}
    assert by_id["dl_interrupted"]["status"] == "failed"
    assert "中断" in by_id["dl_interrupted"]["error"]
    assert by_id["dl_done"]["status"] == "completed"
    assert listing["failed_count"] == 1


def test_media_task_resolves_stream_url_when_not_supplied(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    calls: dict = {}

    async def fake_invoke(plugin_id, action, params=None, **kwargs):
        calls["invoke"] = (plugin_id, action, params)
        return {
            "streams": [
                {"label": "原画", "url": "https://cdn.example.net/video.mp4", "kind": "video", "headers": {"Referer": "https://example.com/view/1"}}
            ]
        }

    async def fake_download(item_key, title, url, **kwargs):
        calls["download"] = (item_key, title, url, kwargs)
        return {"id": item_key}

    monkeypatch.setattr(source_runtime, "invoke_plugin", fake_invoke)
    async def fake_headers(plugin_id, target_url=None):
        return {"User-Agent": "UA", "Cookie": "c=1"} if target_url and "example.com" in target_url else {"User-Agent": "UA"}
    monkeypatch.setattr(source_runtime, "build_plugin_request_headers", fake_headers)
    async def fake_allowed(plugin_id):
        return ["example.com"]
    monkeypatch.setattr(source_runtime, "get_plugin_allowed_domains", fake_allowed)
    monkeypatch.setattr(gallery_archive, "download_media_to_local", fake_download)

    warning = asyncio.run(
        gallery_tasks._run_media_task(
            "",
            item_key="src1:item1",
            title="Video",
            url="",
            media_kind="video",
            source_id="src1",
        )
    )
    assert warning is None
    assert calls["invoke"] == ("src1", "media", {"id": "item1"})
    key, _title, url, kwargs = calls["download"]
    assert key == "src1:item1"
    assert url == "https://cdn.example.net/video.mp4"
    # Cross-host stream keeps plugin-provided Referer, never carries plugin Cookie
    assert kwargs["headers"]["Referer"] == "https://example.com/view/1"
    assert "Cookie" not in kwargs["headers"]


def test_retry_task_requeues_failed_task_and_drops_stale_stream_url(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    gallery_tasks._TASKS.clear()
    gallery_tasks._HANDLES.clear()
    gallery_tasks._LOOPS.clear()
    gallery_tasks._ensure_loaded()
    with gallery_tasks._LOCK:
        gallery_tasks._TASKS["dl_old"] = {
            "task_id": "dl_old",
            "item_key": "src1:item1",
            "source_id": "src1",
            "source_name": "Source",
            "item_id": "item1",
            "title": "Video",
            "kind": "video",
            "status": "failed",
            "stage": "下载失败",
            "error": "boom",
            "_seq": 1,
            "_launch": {
                "urls": [],
                "media_url": "https://cdn.example.net/expired.mp4",
                "stream_headers": {"Referer": "https://example.com/"},
                "max_pages": 80,
                "max_chapters": 50,
            },
        }
    captured: dict = {}

    def fake_enqueue(**kwargs):
        captured.update(kwargs)
        return {"task_id": "dl_new", "status": "queued"}

    monkeypatch.setattr(gallery_tasks, "enqueue_task", fake_enqueue)

    with _make_client() as client:
        resp = client.post("/api/gallery/tasks/dl_old/retry")
        assert resp.status_code == 200, resp.text
        assert resp.json()["task"]["task_id"] == "dl_new"
        # retrying an unknown or active task is rejected
        assert client.post("/api/gallery/tasks/nope/retry").status_code == 404

    assert captured["kind"] == "video"
    assert captured["source_id"] == "src1"
    assert captured["item_id"] == "item1"
    assert captured["media_url"] == ""
    assert captured["stream_headers"] == {"Referer": "https://example.com/"}
    assert "dl_old" not in gallery_tasks._TASKS


def test_offline_task_cancel_endpoint_is_async_and_persists(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    gallery_tasks._TASKS.clear()
    gallery_tasks._HANDLES.clear()
    gallery_tasks._LOOPS.clear()
    client = _make_client()

    async def slow_fetch(url, **kwargs):
        await asyncio.sleep(0.8)
        return b"\xff\xd8\xff\xe0" + b"1" * 32, 200, {"content-type": "image/jpeg"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", slow_fetch)

    with client:
        created = client.post(
            "/api/gallery/tasks",
            json={
                "kind": "gallery",
                "title": "可取消任务",
                "item_key": "src:cancel-me",
                "urls": ["https://example.com/1.jpg", "https://example.com/2.jpg"],
            },
        )
        assert created.status_code == 200
        task_id = created.json()["task"]["task_id"]

        cancelled = client.post(f"/api/gallery/tasks/{task_id}/cancel")
        assert cancelled.status_code == 200

        row = None
        for _ in range(40):
            lst = client.get("/api/gallery/tasks").json()
            matched = [t for t in lst["tasks"] if t["task_id"] == task_id]
            if matched and matched[0]["status"] == "cancelled":
                row = matched[0]
                break
            time.sleep(0.05)
        assert row is not None
        persisted = json.loads((tmp_path / "private_offline_tasks.json").read_text(encoding="utf-8"))
        assert any(t["task_id"] == task_id and t["status"] == "cancelled" for t in persisted)


def test_hls_proxy_allows_dynamic_cdn_direct_with_allowlisted_referer(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'hls_src',
  name: 'HLS Source',
  type: 'video',
  domains: ['example.com'],
  async search() { return { items: [] }; },
});
"""
    inst = client.post("/api/sources/install", json={"id": "hls_src", "code": plugin_code})
    assert inst.status_code == 200, inst.text
    source_runtime.save_plugin_config("hls_src", cookie="sid=secret-cookie")

    monkeypatch.setattr(net_guard, "validate_external_url", lambda url: ["93.184.216.34"])
    monkeypatch.setattr(
        source_runtime,
        "detect_system_proxy",
        lambda: {"proxy_url": "http://127.0.0.1:7897", "source": "local_port"},
    )
    captured: list[dict] = []

    async def fake_fetch(url, *, headers=None, proxy_url=None, **kwargs):
        captured.append({"url": url, "headers": dict(headers or {}), "proxy_url": proxy_url})
        body = b"#EXTM3U\n#EXTINF:5.0,\nseg-1.ts\n"
        return body, 200, {"content-type": "application/vnd.apple.mpegurl"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_fetch)

    ok = client.get(
        "/api/sources/hls_src/hls",
        params={
            "url": "https://hls-cdn.example.net/show/playlist.m3u8",
            "referer": "https://example.com/video/1",
        },
    )
    assert ok.status_code == 200, ok.text
    assert "#EXTM3U" in ok.text
    assert "/api/sources/hls_src/hls?" in ok.text
    assert captured[-1]["proxy_url"] is None
    assert "Cookie" not in captured[-1]["headers"]

    denied = client.get(
        "/api/sources/hls_src/hls",
        params={"url": "https://hls-cdn.example.net/show/playlist.m3u8"},
    )
    assert denied.status_code == 403


def test_source_browser_pool_recovers_closed_context(tmp_path, monkeypatch):
    from api.services import source_browser_fetch

    pool = source_browser_fetch._BrowserFetchPool()
    profile = tmp_path / "profile"
    profile.mkdir()

    class _DeadContext:
        async def cookies(self, *args, **kwargs):
            raise RuntimeError("Target page, context or browser has been closed")

    pool._context = _DeadContext()
    pool._proxy_key = None
    pool._profile_key = str(profile)
    closed: list[bool] = []

    async def _fake_close_locked():
        closed.append(True)
        pool._context = None
        pool._playwright = None

    monkeypatch.setattr(pool, "_close_locked", _fake_close_locked)

    class _Chromium:
        @staticmethod
        async def launch_persistent_context(**kwargs):
            raise RuntimeError("LAUNCH_ATTEMPTED")

    class _Playwright:
        chromium = _Chromium()

        async def stop(self):
            pass

    class _Starter:
        async def start(self):
            return _Playwright()

    monkeypatch.setattr("playwright.async_api.async_playwright", lambda: _Starter())
    try:
        asyncio.run(pool._ensure_context(None, profile_dir=profile))
    except RuntimeError as exc:
        assert "LAUNCH_ATTEMPTED" in str(exc)
    else:
        raise AssertionError("closed context should have been rebuilt")
    assert closed


def test_media_proxy_allows_public_cdn_with_allowlisted_referer_only(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'media_src',
  name: 'Media Source',
  type: 'video',
  domains: ['example.com'],
  async search() { return { items: [] }; },
});
"""
    inst = client.post("/api/sources/install", json={"id": "media_src", "code": plugin_code})
    assert inst.status_code == 200, inst.text
    source_runtime.save_plugin_config("media_src", cookie="sid=secret-cookie")

    monkeypatch.setattr(net_guard, "validate_external_url", lambda url: ["93.184.216.34"])
    # Auto-detected local system proxy must not be used for public media CDNs.
    monkeypatch.setattr(
        source_runtime,
        "detect_system_proxy",
        lambda: {"proxy_url": "http://127.0.0.1:7897", "source": "local_port"},
    )
    assert source_runtime.configured_proxy_url("media_src") is None
    created_proxies: list[object] = []
    _orig_async_client = source_plugins_module.httpx.AsyncClient

    def _capture_async_client(*args, **kwargs):
        created_proxies.append(kwargs.get("proxy"))
        return _orig_async_client(*args, **kwargs)

    monkeypatch.setattr(source_plugins_module.httpx, "AsyncClient", _capture_async_client)

    class _Upstream:
        status_code = 206
        headers = {
            "content-type": "video/mp4",
            "content-range": "bytes 0-3/100",
            "accept-ranges": "bytes",
        }

        async def aiter_bytes(self, chunk_size=65536):
            yield b"data"

        async def aclose(self):
            pass

    captured: list[dict] = []

    async def fake_open(client_obj, method, url, *, headers=None, allowed_domains=None, **kwargs):
        captured.append({
            "url": url,
            "headers": dict(headers or {}),
            "allowed_domains": list(allowed_domains or []),
            "allow_any_public": bool(kwargs.get("allow_any_public")),
        })
        return _Upstream(), url

    monkeypatch.setattr(source_plugins_module, "_open_stream_safe_redirects", fake_open)

    # Dynamic video CDN outside allowlist is streamed without plugin Cookie,
    # as long as the page Referer belongs to the allowlisted site.
    ok = client.get(
        "/api/sources/media_src/media",
        params={
            "url": "https://cdn.example.net/v.mp4",
            "referer": "https://example.com/view_video.php?viewkey=v1",
        },
        headers={"Range": "bytes=0-3"},
    )
    assert ok.status_code == 206, ok.text
    assert ok.content == b"data"
    assert captured[-1]["allow_any_public"] is True
    assert captured[-1]["headers"].get("Range") == "bytes=0-3"
    assert "Cookie" not in captured[-1]["headers"]
    assert created_proxies and created_proxies[-1] is None

    # Missing/foreign Referer or non-media suffix must be rejected.
    no_ref = client.get("/api/sources/media_src/media", params={"url": "https://cdn.example.net/v.mp4"})
    assert no_ref.status_code == 403
    foreign_ref = client.get(
        "/api/sources/media_src/media",
        params={"url": "https://cdn.example.net/v.mp4", "referer": "https://evil.net/view"},
    )
    assert foreign_ref.status_code == 403
    bad_ext = client.get(
        "/api/sources/media_src/media",
        params={"url": "https://cdn.example.net/page.html", "referer": "https://example.com/"},
    )
    assert bad_ext.status_code == 403


def test_download_file_resilient_resumes_after_disconnect(tmp_path):
    import re
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    payload = bytes(range(256)) * 800  # 204800 bytes
    requests: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            range_header = self.headers.get("Range", "")
            match = re.match(r"bytes=(\d+)-", range_header)
            start = int(match.group(1)) if match else 0
            requests.append({
                "range": range_header,
                "accept": self.headers.get("Accept"),
                "accept_encoding": self.headers.get("Accept-Encoding"),
                "referer": self.headers.get("Referer"),
            })
            end = len(payload) - 1
            self.send_response(206 if match else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            if match:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            if len(requests) == 1:
                self.wfile.write(payload[:65536])
                self.wfile.flush()
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            else:
                self.wfile.write(payload[start:])
                self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    dest = tmp_path / "video.mp4"
    progress: list[tuple[int, int]] = []
    try:
        size, headers = asyncio.run(
            net_guard.download_file_resilient(
                f"http://127.0.0.1:{server.server_port}/media.mp4",
                dest,
                headers={"Referer": "https://example.com/view/1"},
                idle_timeout=5.0,
                max_retries=3,
                validate_ssrf=False,
                progress_callback=lambda downloaded, total: progress.append((downloaded, total)),
            )
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    assert size == len(payload)
    assert dest.read_bytes() == payload
    assert not (tmp_path / "video.mp4.part").exists()
    assert headers.get("content-type") == "video/mp4"
    assert len(requests) == 2
    assert requests[0]["range"] == "bytes=0-"
    assert requests[1]["range"] == "bytes=65536-"
    assert requests[0]["accept"] == "*/*"
    assert requests[0]["accept_encoding"] == "identity"
    assert requests[0]["referer"] == "https://example.com/view/1"
    assert progress
    assert progress[-1][1] == len(payload)


def test_download_file_resilient_keeps_part_for_retry_and_resumes(tmp_path):
    import re
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    payload = bytes(range(256)) * 800
    state = {"phase": 1, "sent_partial": False, "ranges": []}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            range_header = self.headers.get("Range", "")
            match = re.match(r"bytes=(\d+)-", range_header)
            start = int(match.group(1)) if match else 0
            state["ranges"].append(range_header)
            if state["phase"] == 1:
                if not state["sent_partial"]:
                    state["sent_partial"] = True
                    self.send_response(206)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Range", f"bytes 0-{len(payload) - 1}/{len(payload)}")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload[:65536])
                    self.wfile.flush()
                # Drop without sending any response (or after partial bytes).
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return
            end = len(payload) - 1
            self.send_response(206 if match else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            if match:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            self.wfile.write(payload[start:])
            self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    dest = tmp_path / "video.mp4"
    url = f"http://127.0.0.1:{server.server_port}/media.mp4"
    try:
        with pytest.raises(ValueError, match="已保留"):
            asyncio.run(
                net_guard.download_file_resilient(
                    url,
                    dest,
                    idle_timeout=1.0,
                    max_retries=1,
                    validate_ssrf=False,
                )
            )
        part = tmp_path / "video.mp4.part"
        assert part.is_file()
        assert part.stat().st_size == 65536

        state["phase"] = 2
        size, _headers = asyncio.run(
            net_guard.download_file_resilient(
                url,
                dest,
                idle_timeout=2.0,
                max_retries=1,
                validate_ssrf=False,
            )
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    assert size == len(payload)
    assert dest.read_bytes() == payload
    assert not (tmp_path / "video.mp4.part").exists()
    assert state["ranges"][-1] == "bytes=65536-"


def test_download_file_resilient_falls_back_to_direct_when_proxy_dead(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    payload = bytes(range(256)) * 200
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            hits.append(self.headers.get("Range", ""))
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    dest = tmp_path / "video.mp4"
    try:
        size, _headers = asyncio.run(
            net_guard.download_file_resilient(
                f"http://127.0.0.1:{server.server_port}/media.mp4",
                dest,
                idle_timeout=2.0,
                max_retries=2,
                validate_ssrf=False,
                proxy_url="http://127.0.0.1:1",
            )
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    assert size == len(payload)
    assert dest.read_bytes() == payload
    assert len(hits) == 1