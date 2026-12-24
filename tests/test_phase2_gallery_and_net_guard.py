# -*- coding: utf-8 -*-

import io
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import paths
from api.routers.gallery import router as gallery_router
from api.services import net_guard


def test_net_guard_ssrf_and_fake_ip_allowlist():
    assert net_guard.is_allowed_ip("8.8.8.8") is True
    assert net_guard.is_allowed_ip("198.18.0.15") is True
    assert net_guard.is_allowed_ip("2001:2::1") is True
    assert net_guard.is_allowed_ip("127.0.0.1") is False
    assert net_guard.is_allowed_ip("192.168.1.10") is False
    assert net_guard.is_allowed_ip("10.0.0.1") is False
    assert net_guard.is_allowed_ip("::ffff:127.0.0.1") is False

    try:
        net_guard.validate_external_url("http://127.0.0.1:8080/secret")
        assert False, "Should have blocked loopback"
    except net_guard.UnsafeNetworkTarget:
        pass

    assert net_guard.validate_external_url("https://198.18.1.2/media.jpg") == ["198.18.1.2"]


def test_gallery_progress_and_cbz_pdf_export(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    img1 = tmp_path / "p1.png"
    img2 = tmp_path / "p2.jpg"
    Image.new("RGB", (40, 60), color=(255, 0, 0)).save(img1)
    Image.new("RGB", (40, 60), color=(0, 255, 0)).save(img2)

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    put_resp = client.put(
        "/api/gallery/progress/bili:BV1test",
        json={"page": 3, "total_pages": 12, "mode": "webtoon"},
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["mode"] == "webtoon"

    get_resp = client.get("/api/gallery/progress/bili:BV1test")
    assert get_resp.status_code == 200
    assert get_resp.json()["page"] == 3

    cbz_resp = client.post(
        "/api/gallery/export",
        json={"title": "MyGallery", "image_paths": ["p1.png", "p2.jpg"], "format": "cbz"},
    )
    assert cbz_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(cbz_resp.content)) as zf:
        assert zf.namelist() == ["0001.png", "0002.jpg"]

    pdf_resp = client.post(
        "/api/gallery/export",
        json={"title": "MyGallery", "image_paths": ["p1.png", "p2.jpg"], "format": "pdf"},
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF")


def test_cbz_import_and_private_favorites_crud(tmp_path, monkeypatch):
    import base64

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        img_buf = io.BytesIO()
        Image.new("RGB", (20, 20), color=(10, 20, 30)).save(img_buf, format="PNG")
        zf.writestr("001.png", img_buf.getvalue())

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    imp = client.post(
        "/api/gallery/import-cbz",
        json={"title": "TestCBZ", "archive_b64": base64.b64encode(buf.getvalue()).decode("ascii")},
    )
    assert imp.status_code == 200
    assert imp.json()["item"]["page_count"] == 1

    lst = client.get("/api/gallery/offline")
    assert lst.status_code == 200
    assert len(lst.json()["items"]) == 1

    fav_add = client.post(
        "/api/gallery/favorites",
        json={"source_id": "danbooru", "item_id": "99", "title": "Fav Item", "tags": ["art"]},
    )
    assert fav_add.status_code == 200
    fav_list = client.get("/api/gallery/favorites")
    assert len(fav_list.json()["items"]) == 1

    fav_del = client.delete("/api/gallery/favorites/danbooru/99")
    assert fav_del.status_code == 200
    assert client.get("/api/gallery/favorites").json()["items"] == []


def test_private_favorites_check_updates_and_mark_read(tmp_path, monkeypatch):
    from api.services import source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    client.post(
        "/api/gallery/favorites",
        json={
            "source_id": "comic_src",
            "item_id": "c1",
            "title": "Series A",
            "pages": ["p1.jpg", "p2.jpg"],
        },
    )

    async def fake_list_plugins():
        return [{"id": "comic_src", "valid": True, "manifest": {"domains": ["example.com"]}}]

    async def fake_invoke(plugin_id, action, params=None, **kwargs):
        return {
            "episodes": [
                {"id": "1", "title": "Ch1"},
                {"id": "2", "title": "Ch2"},
                {"id": "3", "title": "Ch3"},
                {"id": "4", "title": "Ch4"},
                {"id": "5", "title": "Ch5"},
            ]
        }

    monkeypatch.setattr(source_runtime, "list_plugins", fake_list_plugins)
    monkeypatch.setattr(source_runtime, "invoke_plugin", fake_invoke)

    chk = client.post("/api/gallery/favorites/check-updates")
    assert chk.status_code == 200
    assert chk.json()["updated_count"] == 1
    item = chk.json()["items"][0]
    assert item["unread_updates"] == 3
    assert item["latest_chapter_title"] == "Ch5"

    mr = client.post("/api/gallery/favorites/comic_src/c1/mark-read")
    assert mr.status_code == 200
    assert client.get("/api/gallery/favorites").json()["items"][0]["unread_updates"] == 0


def test_favorite_groups_and_private_history(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    save_res = client.post(
        "/api/gallery/favorites",
        json={
            "source_id": "src_a",
            "item_id": "item_1",
            "title": "Sample Work",
            "media_type": "gallery",
            "group": "默认分组",
        },
    )
    assert save_res.status_code == 200
    assert save_res.json()["item"]["group"] == "默认分组"

    grp_res = client.patch(
        "/api/gallery/favorites/src_a/item_1/group",
        json={"group": "精选"},
    )
    assert grp_res.status_code == 200
    assert grp_res.json()["ok"] is True
    favs = client.get("/api/gallery/favorites").json()["items"]
    assert any(it["item_id"] == "item_1" and it["group"] == "精选" for it in favs)

    hist_post = client.post(
        "/api/gallery/history",
        json={"source_id": "src_a", "item_id": "item_1", "title": "Sample Work", "media_type": "gallery"},
    )
    assert hist_post.status_code == 200
    assert hist_post.json()["ok"] is True

    hist_get = client.get("/api/gallery/history")
    assert hist_get.status_code == 200
    assert len(hist_get.json()["items"]) == 1
    assert hist_get.json()["items"][0]["item_id"] == "item_1"

    hist_del = client.delete("/api/gallery/history")
    assert hist_del.status_code == 200
    assert client.get("/api/gallery/history").json()["items"] == []


def test_offline_gallery_download_uses_plugin_headers_proxy_and_delete(tmp_path, monkeypatch):
    from api.services import gallery_archive, source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    source_runtime.save_plugin_config(
        "src_dl",
        cookie="sid=secret",
        proxy_url="http://127.0.0.1:7890",
    )

    async def fake_list_plugins():
        return [
            {
                "id": "src_dl",
                "valid": True,
                "manifest": {
                    "homepage": "https://example.com/",
                    "imageHeaders": {"X-Custom": "1"},
                },
            }
        ]

    seen_calls = []
    img_buf = io.BytesIO()
    Image.new("RGB", (16, 16), color=(1, 2, 3)).save(img_buf, format="PNG")
    png_bytes = img_buf.getvalue()

    async def fake_fetch(url, *, headers=None, proxy_url=None, **kwargs):
        seen_calls.append({"url": url, "headers": headers or {}, "proxy_url": proxy_url})
        return png_bytes, 200, {"content-type": "image/png"}

    monkeypatch.setattr(source_runtime, "list_plugins", fake_list_plugins)
    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_fetch)

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    dl = client.post(
        "/api/gallery/download",
        json={
            "item_key": "src_dl:g1",
            "title": "Proxy Gallery",
            "urls": ["https://example.com/1.png"],
            "source_id": "src_dl",
        },
    )
    assert dl.status_code == 200
    item = dl.json()["item"]
    assert item["id"] == "src_dl:g1"
    assert len(seen_calls) == 1
    assert seen_calls[0]["proxy_url"] == "http://127.0.0.1:7890"
    assert seen_calls[0]["headers"]["Cookie"] == "sid=secret"
    assert seen_calls[0]["headers"]["Referer"] == "https://example.com/"
    assert seen_calls[0]["headers"]["X-Custom"] == "1"

    saved_file = tmp_path / item["image_paths"][0]
    assert saved_file.is_file()
    saved_dir = saved_file.parent

    del_res = client.delete("/api/gallery/offline/src_dl%3Ag1")
    assert del_res.status_code == 200
    assert not saved_file.exists()
    assert not saved_dir.exists()
    assert client.get("/api/gallery/offline").json()["items"] == []
    assert client.delete("/api/gallery/offline/src_dl%3Ag1").status_code == 404


def test_offline_hls_media_uses_ffmpeg_path_headers_and_delete(tmp_path, monkeypatch):
    from api.services import gallery_archive, source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    source_runtime.save_plugin_config(
        "vid_src",
        cookie="token=xyz",
        proxy_url="http://127.0.0.1:7891",
    )

    async def fake_list_plugins():
        return [
            {
                "id": "vid_src",
                "valid": True,
                "manifest": {"homepage": "https://video.example.com/"},
            }
        ]

    captured_cmd = []

    class _FakeProc:
        returncode = 0

        async def communicate(self):
            return b"", b""

        def kill(self):
            pass

        async def wait(self):
            return 0

    async def fake_create_subprocess_exec(*cmd, **kwargs):
        captured_cmd.extend(cmd)
        # Write dummy mp4 output file (last arg)
        from pathlib import Path

        Path(cmd[-1]).write_bytes(b"fake-mp4")
        return _FakeProc()

    monkeypatch.setattr(source_runtime, "list_plugins", fake_list_plugins)
    monkeypatch.setattr(net_guard, "validate_external_url", lambda url: ["93.184.216.34"])
    monkeypatch.setattr(gallery_archive, "ffmpeg_path", lambda: "/bundled/bin/ffmpeg")
    monkeypatch.setattr(gallery_archive.asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    res = client.post(
        "/api/gallery/download-media",
        json={
            "item_key": "vid_src:ep1",
            "title": "HLS Episode",
            "url": "https://video.example.com/live/index.m3u8",
            "media_kind": "video",
            "source_id": "vid_src",
        },
    )
    assert res.status_code == 200
    item = res.json()["item"]
    assert captured_cmd[0] == "/bundled/bin/ffmpeg"
    assert "-http_proxy" in captured_cmd
    assert "http://127.0.0.1:7891" in captured_cmd
    assert "-headers" in captured_cmd
    headers_arg = captured_cmd[captured_cmd.index("-headers") + 1]
    assert "Cookie: token=xyz\r\n" in headers_arg
    assert "Referer: https://video.example.com/\r\n" in headers_arg

    media_file = tmp_path / item["media_path"]
    assert media_file.is_file()

    del_res = client.delete("/api/gallery/offline/vid_src%3Aep1")
    assert del_res.status_code == 200
    assert not media_file.exists()


def test_gallery_file_restricts_to_private_subdirs(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    outside = tmp_path / "other_secret.txt"
    outside.write_text("secret", encoding="utf-8")

    inside = tmp_path / "private_galleries" / "album1" / "0001.jpg"
    inside.parent.mkdir(parents=True, exist_ok=True)
    inside.write_bytes(b"\xff\xd8\xff")

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    assert client.get("/api/gallery/file?path=other_secret.txt").status_code == 404
    assert client.get("/api/gallery/file?path=../other_secret.txt").status_code == 404
    ok = client.get("/api/gallery/file?path=private_galleries/album1/0001.jpg")
    assert ok.status_code == 200
    assert ok.content == b"\xff\xd8\xff"


def test_net_guard_blocks_redirect_ssrf_and_enforces_max_bytes(monkeypatch):
    import asyncio
    import httpx

    monkeypatch.setattr(
        net_guard,
        "validate_external_url",
        lambda u: (_ for _ in ()).throw(net_guard.UnsafeNetworkTarget("blocked"))
        if "127.0.0.1" in u
        else ["93.184.216.34"],
    )

    requested_urls = []

    class _FakeResp:
        def __init__(self, status_code, headers=None, chunks=None):
            self.status_code = status_code
            self.headers = headers or {}
            self._chunks = chunks or []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def aiter_bytes(self, chunk_size=65536):
            for c in self._chunks:
                yield c

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def stream(self, method, url, headers=None):
            requested_urls.append(url)
            if url.endswith("/redir"):
                return _FakeResp(302, {"location": "http://127.0.0.1:8080/secret"})
            return _FakeResp(200, {"content-type": "application/octet-stream"}, [b"a" * 64, b"b" * 64])

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    try:
        asyncio.run(net_guard.fetch_bytes_resilient("https://example.com/redir", max_retries=0))
        assert False, "Should have blocked redirect to loopback"
    except net_guard.UnsafeNetworkTarget:
        pass
    assert requested_urls == ["https://example.com/redir"]

    try:
        asyncio.run(net_guard.fetch_bytes_resilient("https://example.com/big", max_retries=0, max_bytes=100))
        assert False, "Should have rejected oversized response"
    except net_guard.ResponseTooLargeError:
        pass


def test_gallery_archive_concurrent_favorite_writes_do_not_clobber(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from api.services import gallery_archive

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    def _add(i: int) -> None:
        gallery_archive.save_private_favorite(
            {"source_id": "src", "item_id": f"id_{i}", "title": f"Item {i}"}
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_add, range(20)))

    saved = gallery_archive.load_private_favorites()
    assert len(saved) == 20
    assert {x["item_id"] for x in saved} == {f"id_{i}" for i in range(20)}


def test_download_offline_novel_and_read_file(tmp_path, monkeypatch):
    from api.services import source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    async def fake_invoke(plugin_id, action, params=None, **kwargs):
        if action == "__manifest__":
            return {"domains": ["example.com"]}
        if action == "detail":
            return {
                "title": "测试小说",
                "authors": ["作者甲"],
                "chapters": [{"id": "c1", "title": "第一章"}, {"id": "c2", "title": "第二章"}],
            }
        if action == "textChapter":
            cid = (params or {}).get("chapterId")
            return {"title": f"标题-{cid}", "paragraphs": [f"正文段落 {cid}"]}
        return {}

    monkeypatch.setattr(source_runtime, "invoke_plugin", fake_invoke)

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    res = client.post(
        "/api/gallery/download-novel",
        json={"source_id": "book18", "item_id": "1001", "title": "测试小说"},
    )
    assert res.status_code == 200
    item = res.json()["item"]
    assert item["media_kind"] == "novel"
    assert item["page_count"] == 2
    assert item["media_path"].endswith(".txt")

    listed = client.get("/api/gallery/offline").json()["items"]
    assert any(x["media_kind"] == "novel" and x["title"] == "测试小说" for x in listed)

    file_res = client.get(item["media_url"])
    assert file_res.status_code == 200
    assert "第一章" in file_res.text and "正文段落 c2" in file_res.text


def test_offline_download_task_queue_progress_and_clear(tmp_path, monkeypatch):
    import time
    from api.services import gallery_tasks

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    gallery_tasks._TASKS.clear()
    gallery_tasks._HANDLES.clear()

    async def _fake_fetch(url, **kwargs):
        return b"\xff\xd8\xff\xe0img", 200, {"content-type": "image/jpeg"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", _fake_fetch)

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    create_res = client.post(
        "/api/gallery/tasks",
        json={
            "kind": "gallery",
            "title": "队列测试漫画",
            "item_key": "demo:999",
            "urls": ["https://example.com/1.jpg", "https://example.com/2.jpg"],
        },
    )
    assert create_res.status_code == 200
    task_id = create_res.json()["task"]["task_id"]

    # Wait briefly for background task to complete
    final_task = None
    for _ in range(40):
        lst = client.get("/api/gallery/tasks").json()
        matched = [t for t in lst["tasks"] if t["task_id"] == task_id]
        if matched and matched[0]["status"] == "completed":
            final_task = matched[0]
            break
        time.sleep(0.05)

    assert final_task is not None
    assert final_task["percent"] == 100
    assert final_task["completed"] == 2
    assert final_task["total"] == 2

    offline_items = client.get("/api/gallery/offline").json()["items"]
    assert any(it["title"] == "队列测试漫画" and it["page_count"] == 2 for it in offline_items)

    cleared = client.post("/api/gallery/tasks/clear-finished")
    assert cleared.status_code == 200
    assert cleared.json()["removed"] >= 1
    assert client.get("/api/gallery/tasks").json()["tasks"] == []


def test_novel_progress_sync_persists_chapter_and_scroll_ratio(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)

    app = FastAPI()
    app.include_router(gallery_router, prefix="/api")
    client = TestClient(app)

    put_res = client.put(
        "/api/gallery/progress/online:book18:1001",
        json={"page": 3, "total_pages": 20, "mode": "single", "chapter_index": 3, "scroll_ratio": 0.625},
    )
    assert put_res.status_code == 200
    body = put_res.json()
    assert body["chapter_index"] == 3
    assert body["scroll_ratio"] == 0.625

    get_res = client.get("/api/gallery/progress/online:book18:1001")
    assert get_res.status_code == 200
    gbody = get_res.json()
    assert gbody["chapter_index"] == 3
    assert gbody["scroll_ratio"] == 0.625

