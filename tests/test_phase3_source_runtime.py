# -*- coding: utf-8 -*-

from fastapi import FastAPI
from fastapi.testclient import TestClient

import paths
from api.routers.source_plugins import router as source_plugins_router


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(source_plugins_router, prefix="/api")
    return TestClient(app)


def test_source_plugin_install_invoke_and_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
module.exports = {
  manifest: {
    id: 'demo_source',
    name: 'Demo Source',
    version: '1.0.0',
    kind: 'gallery',
    domains: ['example.com'],
  },
  async search(params) {
    return {
      query: params.query || '',
      items: [{ id: 'g1', title: 'Sample Gallery', tags: ['art'] }],
    };
  },
  async detail(params) {
    return { id: params.id, pages: ['https://example.com/1.jpg'] };
  },
};
"""
    inst = client.post("/api/sources/install", json={"id": "demo_source", "code": plugin_code})
    assert inst.status_code == 200
    assert inst.json()["manifest"]["name"] == "Demo Source"

    lst = client.get("/api/sources")
    assert lst.status_code == 200
    assert len(lst.json()["plugins"]) == 1
    assert lst.json()["plugins"][0]["valid"] is True

    inv = client.post("/api/sources/demo_source/invoke", json={"action": "search", "params": {"query": "cat"}})
    assert inv.status_code == 200
    assert inv.json()["result"]["query"] == "cat"
    assert inv.json()["result"]["items"][0]["id"] == "g1"

    dele = client.delete("/api/sources/demo_source")
    assert dele.status_code == 200


def test_source_plugin_sandbox_blocks_fs_and_ssrf(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    # Path traversal ID rejected
    bad_id = client.post("/api/sources/install", json={"id": "../evil", "code": "module.exports = {}"})
    assert bad_id.status_code == 400

    # Sandbox has no require/fs
    fs_plugin = """
module.exports = {
  manifest: { id: 'fs_probe', domains: ['example.com'] },
  async search() {
    return typeof require;
  },
};
"""
    assert client.post("/api/sources/install", json={"id": "fs_probe", "code": fs_plugin}).status_code == 200
    res = client.post("/api/sources/fs_probe/invoke", json={"action": "search", "params": {}})
    assert res.status_code == 200
    assert res.json()["result"] == "undefined"

    # SSRF & undeclared domain blocked by Python host bridge
    ssrf_plugin = """
module.exports = {
  manifest: { id: 'ssrf_probe', domains: ['example.com'] },
  async search(params, host) {
    return await host.httpGet(params.url);
  },
};
"""
    assert client.post("/api/sources/install", json={"id": "ssrf_probe", "code": ssrf_plugin}).status_code == 200
    blocked_local = client.post(
        "/api/sources/ssrf_probe/invoke",
        json={"action": "search", "params": {"url": "http://127.0.0.1:8080/secret"}},
    )
    assert blocked_local.status_code == 400

    blocked_domain = client.post(
        "/api/sources/ssrf_probe/invoke",
        json={"action": "search", "params": {"url": "https://evil.org/data"}},
    )
    assert blocked_domain.status_code == 400


def test_park_register_compatibility_adapter(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    park_plugin = """
Park.register({
  key: 'park_demo',
  name: 'Park Demo',
  version: '0.1.0',
  type: 'comic',
  domains: ['example.com'],
  defaultFeed: 'latest',
  async feed(key, req) {
    return {
      items: [
        { id: '101', title: 'Park Feed Item', authors: ['AuthorA'], cover: 'https://example.com/c.jpg' }
      ]
    };
  },
  async search(req) {
    return {
      items: [
        { id: '102', title: 'Searched: ' + req.keyword, authors: ['AuthorB'], tags: ['tag1'] }
      ]
    };
  },
  async detail(id) {
    return { id, pages: ['https://example.com/1.jpg', 'https://example.com/2.jpg'] };
  }
});
"""
    inst = client.post("/api/sources/install", json={"id": "park_demo", "code": park_plugin})
    assert inst.status_code == 200
    assert inst.json()["manifest"]["format"] == "park"
    assert inst.json()["manifest"]["kind"] == "gallery"

    feed_res = client.post("/api/sources/park_demo/invoke", json={"action": "search", "params": {"query": ""}})
    assert feed_res.status_code == 200
    assert feed_res.json()["result"]["items"][0]["id"] == "101"

    search_res = client.post("/api/sources/park_demo/invoke", json={"action": "search", "params": {"query": "cat"}})
    assert search_res.status_code == 200
    assert search_res.json()["result"]["items"][0]["title"] == "Searched: cat"

    detail_res = client.post("/api/sources/park_demo/invoke", json={"action": "detail", "params": {"id": "102"}})
    assert detail_res.status_code == 200
    assert detail_res.json()["result"]["pages"] == ["https://example.com/1.jpg", "https://example.com/2.jpg"]


def test_park_reverse_search_action(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    rev_plugin = """
Park.register({
  key: 'rev_demo',
  name: 'Rev Demo',
  type: 'image',
  domains: ['example.com'],
  async reverseSearch(image) {
    return {
      items: [{ title: 'Matched: ' + image.fileName, similarity: '98%' }]
    };
  }
});
"""
    inst = client.post("/api/sources/install", json={"id": "rev_demo", "code": rev_plugin})
    assert inst.status_code == 200
    assert inst.json()["manifest"]["hasReverseSearch"] is True

    res = client.post(
        "/api/sources/rev_demo/invoke",
        json={"action": "reverseSearch", "params": {"base64": "AQID", "mimeType": "image/png", "fileName": "snap.png"}},
    )
    assert res.status_code == 200
    assert res.json()["result"]["items"][0]["title"] == "Matched: snap.png"


def test_link_resolve_comments_and_plugin_config(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'link_demo',
  name: 'Link Demo',
  type: 'comic',
  domains: ['example.com'],
  linkPatterns: ['example\\\\.com/posts/(\\\\d+)'],
  async detail(id) {
    return { id, title: 'Detail ' + id, pages: ['https://example.com/1.jpg'] };
  },
  async comments(id, req) {
    return { items: [{ id: 'c1', author: { name: 'User1' }, body: 'Nice ' + id }], hasNext: false };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "link_demo", "code": plugin_code}).status_code == 200

    res = client.post("/api/sources/resolve-link", json={"input": "https://example.com/posts/45678"})
    assert res.status_code == 200
    assert res.json()["matched"] is True
    assert res.json()["plugin_id"] == "link_demo"
    assert res.json()["item_id"] == "45678"

    cmt = client.post("/api/sources/link_demo/invoke", json={"action": "comments", "params": {"id": "45678"}})
    assert cmt.status_code == 200
    assert cmt.json()["result"]["items"][0]["body"] == "Nice 45678"

    put_cfg = client.put(
        "/api/sources/link_demo/config",
        json={"cookie": "sid=abc", "proxy_url": "http://127.0.0.1:7890"},
    )
    assert put_cfg.status_code == 200
    get_cfg = client.get("/api/sources/link_demo/config")
    assert get_cfg.status_code == 200
    assert get_cfg.json()["cookie"] == "sid=abc"
    assert get_cfg.json()["proxy_url"] == "http://127.0.0.1:7890"


def test_park_media_and_game_detail_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    media_plugin = """
Park.register({
  key: 'media_game_demo',
  name: 'Media Game Demo',
  type: 'video',
  domains: ['example.com'],
  async detail(id) {
    return {
      id,
      title: 'Video ' + id,
      videoUrl: 'https://example.com/stream.m3u8',
      episodes: [{ id: 'ep1', title: 'Episode 1' }, { id: 'ep2', title: 'Episode 2' }],
      gameUrl: 'https://example.com/game/index.html',
    };
  },
  async media(epId) {
    return { url: 'https://example.com/' + epId + '.mp4' };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "media_game_demo", "code": media_plugin}).status_code == 200

    det = client.post("/api/sources/media_game_demo/invoke", json={"action": "detail", "params": {"id": "v1"}})
    assert det.status_code == 200
    data = det.json()["result"]
    assert data["mediaStreams"][0]["kind"] == "hls"
    assert len(data["episodes"]) == 2
    assert data["gameUrl"] == "https://example.com/game/index.html"

    med = client.post("/api/sources/media_game_demo/invoke", json={"action": "media", "params": {"id": "ep2"}})
    assert med.status_code == 200
    assert med.json()["result"]["url"] == "https://example.com/ep2.mp4"


def test_global_config_plugin_enabled_and_proxy_endpoints(tmp_path, monkeypatch):
    from api.services import source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'proxy_demo',
  name: 'Proxy Demo',
  type: 'comic',
  domains: ['example.com'],
  homepage: 'https://example.com',
  imageHeaders: { 'User-Agent': 'TestUA' },
  async search() { return { items: [] }; }
});
"""
    assert client.post("/api/sources/install", json={"id": "proxy_demo", "code": plugin_code}).status_code == 200

    # Global proxy config
    put_global = client.put("/api/sources/global-config", json={"default_proxy_url": "http://127.0.0.1:7890"})
    assert put_global.status_code == 200
    assert client.get("/api/sources/global-config").json()["default_proxy_url"] == "http://127.0.0.1:7890"

    # Toggle enabled without wiping cookie
    assert client.put("/api/sources/proxy_demo/config", json={"cookie": "c=1"}).status_code == 200
    assert client.put("/api/sources/proxy_demo/config", json={"enabled": False}).status_code == 200
    cfg = client.get("/api/sources/proxy_demo/config").json()
    assert cfg["cookie"] == "c=1"
    assert cfg["enabled"] is False
    listed = client.get("/api/sources").json()["plugins"]
    assert listed[0]["enabled"] is False

    # Image proxy rejects loopback SSRF
    bad_img = client.get("/api/sources/proxy_demo/image?url=http://127.0.0.1/secret.jpg")
    assert bad_img.status_code == 400

    # M3U8 playlist rewriting
    m3u8 = '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\nseg1.ts\n'
    rewritten = source_runtime.rewrite_m3u8_playlist(
        m3u8, "https://cdn.example.com/v/index.m3u8", "/api/sources/proxy_demo/hls?url="
    )
    assert 'URI="/api/sources/proxy_demo/hls?url=https%3A%2F%2Fcdn.example.com%2Fv%2Fkey.bin"' in rewritten
    assert "/api/sources/proxy_demo/hls?url=https%3A%2F%2Fcdn.example.com%2Fv%2Fseg1.ts" in rewritten


def test_plugin_health_check_and_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    ok_code = """
Park.register({
  key: 'ok_src',
  name: 'OK Src',
  type: 'comic',
  domains: ['example.com'],
  async search() { return { items: [] }; }
});
"""
    bad_code = """
Park.register({
  key: 'bad_src',
  name: 'Bad Src',
  type: 'comic',
  domains: ['example.com'],
  async search() { throw new Error('upstream timeout'); }
});
"""
    assert client.post("/api/sources/install", json={"id": "ok_src", "code": ok_code}).status_code == 200
    assert client.post("/api/sources/install", json={"id": "bad_src", "code": bad_code}).status_code == 200

    chk = client.post("/api/sources/health-check", json={"only_enabled": True})
    assert chk.status_code == 200
    body = chk.json()
    assert body["checked"] == 2
    assert body["ok_count"] == 1
    assert body["fail_count"] == 1

    listed = {p["id"]: p for p in client.get("/api/sources").json()["plugins"]}
    assert listed["ok_src"]["health"]["status"] == "ok"
    assert listed["bad_src"]["health"]["status"] == "fail"
    assert "upstream timeout" in listed["bad_src"]["health"]["error"]

    st = client.get("/api/sources/health-status")
    assert st.status_code == 200
    st_body = st.json()
    assert "interval_sec" in st_body
    assert st_body["total"] == 2
    assert st_body["completed"] == 2
    assert st_body["ok_count"] == 1
    assert st_body["fail_count"] == 1
    assert st_body["checking_now"] is False
    assert st_body["active_ids"] == []


def test_global_health_interval_and_proxy_test_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    put_res = client.put(
        "/api/sources/global-config",
        json={"default_proxy_url": "", "health_interval_sec": 900},
    )
    assert put_res.status_code == 200
    body = put_res.json()
    assert body["health_interval_sec"] == 900

    st = client.get("/api/sources/health-status")
    assert st.status_code == 200
    assert st.json()["interval_sec"] == 900

    proxy_res = client.post(
        "/api/sources/test-proxy",
        json={"proxy_url": "http://127.0.0.1:1"},
    )
    assert proxy_res.status_code == 200
    pbody = proxy_res.json()
    assert pbody["ok"] is False
    assert "latency_ms" in pbody


def test_detect_system_proxy_and_fallback(tmp_path, monkeypatch):
    from api.services import source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(
        source_runtime,
        "getproxies",
        lambda: {"http": "http://127.0.0.1:7890"},
    )
    client = _make_client()

    det = client.get("/api/sources/detect-proxy")
    assert det.status_code == 200
    assert det.json()["proxy_url"] == "http://127.0.0.1:7890"

    gcfg = client.get("/api/sources/global-config")
    assert gcfg.status_code == 200
    assert gcfg.json()["detected_system_proxy"] == "http://127.0.0.1:7890"

    assert source_runtime.effective_proxy_url("any_plugin") == "http://127.0.0.1:7890"


def test_import_remote_manifest_uses_proxy_and_validates_syntax(tmp_path, monkeypatch):
    import json
    from api.services import net_guard, source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    source_runtime.save_global_config(default_proxy_url="http://127.0.0.1:7899")

    manifest_json = json.dumps(
        {
            "sources": [
                {"key": "good_one", "file": "good_one.js"},
                {"key": "bad_syntax", "file": "bad_syntax.js"},
            ]
        }
    ).encode("utf-8")
    good_js = b"module.exports = { manifest: { id: 'good_one', name: 'Good' }, async search() { return { items: [] }; } };"
    bad_js = b"module.exports = {{{ syntax error"

    seen_proxies = []

    async def fake_fetch(url, *, proxy_url=None, **kwargs):
        seen_proxies.append((url, proxy_url))
        if url.endswith("index.json"):
            return manifest_json, 200, {}
        if url.endswith("good_one.js"):
            return good_js, 200, {}
        if url.endswith("bad_syntax.js"):
            return bad_js, 200, {}
        return b"", 404, {}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_fetch)

    client = _make_client()
    res = client.post(
        "/api/sources/import-remote-manifest",
        json={"manifest_url": "https://example.com/sources/index.json"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["imported_count"] == 1
    assert body["failed_count"] == 1
    assert body["failed"][0]["id"] == "bad_syntax"
    assert all(p == "http://127.0.0.1:7899" for _, p in seen_proxies)
    assert (tmp_path / "source_plugins" / "good_one.js").is_file()
    assert not (tmp_path / "source_plugins" / "bad_syntax.js").exists()


def test_native_http_get_passes_proxy_url(tmp_path, monkeypatch):
    import asyncio
    from api.services import net_guard, source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(net_guard, "validate_external_url", lambda url: ["93.184.216.34"])

    captured = {}

    async def fake_fetch(url, *, proxy_url=None, **kwargs):
        captured["url"] = url
        captured["proxy_url"] = proxy_url
        return b"ok", 200, {}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", fake_fetch)

    res = asyncio.run(
        source_runtime._handle_rpc(
            "http_get",
            {"url": "https://example.com/page"},
            ["example.com"],
            plugin_cfg={"proxy_url": "http://127.0.0.1:7892"},
        )
    )
    assert res["status"] == 200
    assert captured["proxy_url"] == "http://127.0.0.1:7892"


def test_proxy_endpoints_require_installed_plugin(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    assert client.get("/api/sources/missing_plugin/image?url=https://example.com/a.jpg").status_code == 404
    assert client.get("/api/sources/missing_plugin/hls?url=https://example.com/a.m3u8").status_code == 404


def test_rpc_post_blocks_redirect_to_undeclared_domain(tmp_path, monkeypatch):
    import asyncio
    import httpx
    from api.services import net_guard, source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(net_guard, "validate_external_url", lambda url: ["93.184.216.34"])

    requested = []

    class _FakeResp:
        status_code = 302
        headers = {"location": "https://evil.org/steal"}
        content = b""
        text = ""
        url = "https://example.com/post"

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def request(self, method, url, **kwargs):
            requested.append((method, url))
            return _FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    try:
        asyncio.run(
            source_runtime._handle_rpc(
                "http_post",
                {"url": "https://example.com/post", "body": {"k": "v"}},
                ["example.com"],
            )
        )
        assert False, "Should have blocked redirect to undeclared domain"
    except source_runtime.SourcePluginError:
        pass
    assert requested == [("POST", "https://example.com/post")]


def test_park_html_dom_css_selector_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    dom_plugin = """
Park.register({
  key: 'dom_demo',
  name: 'DOM Demo',
  type: 'comic',
  domains: ['example.com'],
  async search() {
    const html = `
      <div id="main">
        <div class="card featured" data-id="a1">
          <a href="/work/101" class="title-link">Work One</a>
          <img data-src="https://example.com/1.jpg" />
        </div>
        <div class="card" data-id="a2">
          <a href="/work/102" class="title-link">Work Two</a>
          <img data-src="https://example.com/2.jpg" />
        </div>
        <ul class="tags"><li>tagA</li><li>tagB</li></ul>
      </div>
    `;
    const doc = Park.html.parse(html);
    const cards = doc.querySelectorAll('#main > div.card[data-id]');
    const firstTag = doc.querySelector('ul.tags > li:first-child');
    const items = cards.map((card) => {
      const link = card.querySelector('a.title-link[href*="/work/"]');
      const img = card.querySelector('img[data-src]');
      return {
        id: card.getAttribute('data-id'),
        title: link ? link.textContent : '',
        cover: img ? img.getAttribute('data-src') : '',
        tags: firstTag ? [firstTag.textContent] : [],
      };
    });
    return { items };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "dom_demo", "code": dom_plugin}).status_code == 200
    res = client.post("/api/sources/dom_demo/invoke", json={"action": "search", "params": {"query": "x"}})
    assert res.status_code == 200
    items = res.json()["result"]["items"]
    assert len(items) == 2
    assert items[0]["id"] == "a1"
    assert items[0]["title"] == "Work One"
    assert items[0]["cover"] == "https://example.com/1.jpg"
    assert items[0]["tags"] == ["tagA"]
    assert items[1]["id"] == "a2"
    assert items[1]["title"] == "Work Two"


def test_real_sandbox_novel_chapter_game_tavern_and_voice_actions(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    multi_plugin = """
Park.register({
  key: 'all_actions_demo',
  name: 'All Actions Demo',
  type: 'novel',
  domains: ['example.com'],
  async detail(id) {
    return { id, title: 'Demo Work', mediaKind: 'novel', chapters: [{ id: 'c1', title: 'Ch1' }] };
  },
  async textChapter(id, cid) {
    const doc = Park.html.parse('<article><div class="body"><p>第一段</p><div class="ad">广告</div><p>第二段<br>第三行</p></div></article>');
    const body = doc.querySelector('.body');
    for (const ad of body.querySelectorAll('.ad')) ad.remove();
    return { title: 'Ch1', paragraphs: Park.html.paragraphs(body) };
  },
  async chapter(id, cid) {
    return { pages: [{ url: 'https://example.com/p1.jpg' }, { url: 'https://example.com/p2.jpg' }] };
  },
  async onlineGame(id) {
    return { kind: 'html', url: 'https://example.com/play/' + id };
  },
  async tavernAsset(id) {
    return { kind: 'character', format: 'json', data: { name: 'Hero', id } };
  },
  async voiceDirectory(id, dir) {
    return { items: [{ id: 't1', name: 'Track 1', type: 'audio' }] };
  },
  async voiceResource(id, tid) {
    return { url: 'https://example.com/audio/' + tid + '.mp3' };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "all_actions_demo", "code": multi_plugin}).status_code == 200

    tc = client.post("/api/sources/all_actions_demo/invoke", json={"action": "textChapter", "params": {"id": "1", "chapterId": "c1"}})
    assert tc.status_code == 200
    assert tc.json()["result"]["paragraphs"] == ["第一段", "第二段", "第三行"]

    ch = client.post("/api/sources/all_actions_demo/invoke", json={"action": "chapter", "params": {"id": "1", "chapterId": "c1"}})
    assert ch.status_code == 200
    assert ch.json()["result"]["pages"] == ["https://example.com/p1.jpg", "https://example.com/p2.jpg"]

    gm = client.post("/api/sources/all_actions_demo/invoke", json={"action": "onlineGame", "params": {"id": "g1"}})
    assert gm.status_code == 200
    assert gm.json()["result"]["url"] == "https://example.com/play/g1"

    tv = client.post("/api/sources/all_actions_demo/invoke", json={"action": "tavernAsset", "params": {"id": "t1"}})
    assert tv.status_code == 200
    assert tv.json()["result"]["data"]["name"] == "Hero"

    vc = client.post("/api/sources/all_actions_demo/invoke", json={"action": "media", "params": {"id": "v1"}})
    assert vc.status_code == 200
    assert vc.json()["result"]["streams"][0]["url"] == "https://example.com/audio/t1.mp3"


def test_lan_access_endpoint_returns_private_content_url(tmp_path, monkeypatch):
    from api.services import private_access

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()
    res = client.get("/api/sources/lan-access")
    assert res.status_code == 200
    body = res.json()
    token = private_access.get_access_token()
    assert body["primary_url"].endswith(f"/?pt={token}#private-content")
    assert body["token_required"] is True
    assert isinstance(body["urls"], list)


def test_park_comic_lazy_chapter_and_resolve_image(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    lazy_comic_plugin = """
Park.register({
  key: 'lazy_comic_demo',
  name: 'Lazy Comic Demo',
  type: 'comic',
  domains: ['example.com'],
  async detail(id) {
    return { id, title: 'Lazy Comic ' + id, thumbnails: ['https://example.com/thumb_sheet.jpg'] };
  },
  async chapter(id, cid) {
    return {
      pages: [
        { token: 'tok-0', width: 1280, height: 1800 },
        { token: 'tok-1', width: 1280, height: 1800 },
      ]
    };
  },
  async resolveImage(req) {
    return {
      url: 'https://cdn.example.com/full/' + req.id + '/' + req.token + '.webp',
      headers: { Referer: 'https://example.com/' }
    };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "lazy_comic_demo", "code": lazy_comic_plugin}).status_code == 200

    det = client.post("/api/sources/lazy_comic_demo/invoke", json={"action": "detail", "params": {"id": "g42"}})
    assert det.status_code == 200
    assert det.json()["result"]["hasChapter"] is True
    assert det.json()["result"]["hasResolveImage"] is True

    ch = client.post("/api/sources/lazy_comic_demo/invoke", json={"action": "chapter", "params": {"id": "g42"}})
    assert ch.status_code == 200
    ch_res = ch.json()["result"]
    assert ch_res["hasResolveImage"] is True
    assert ch_res["totalPages"] == 2
    assert len(ch_res["pageItems"]) == 2
    assert ch_res["pageItems"][0]["token"] == "tok-0"
    assert ch_res["pageItems"][0]["width"] == 1280

    img = client.post(
        "/api/sources/lazy_comic_demo/invoke",
        json={"action": "resolveImage", "params": {"id": "g42", "index": 0, "token": "tok-0"}},
    )
    assert img.status_code == 200
    assert img.json()["result"]["url"] == "https://cdn.example.com/full/g42/tok-0.webp"
    assert img.json()["result"]["headers"]["Referer"] == "https://example.com/"


def test_park_browser_mode_escalates_on_403(tmp_path, monkeypatch):
    from api.services import net_guard, source_browser_fetch

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    browser_plugin = """
Park.register({
  key: 'browser_mode_demo',
  name: 'Browser Mode Demo',
  type: 'video',
  domains: ['example.com'],
  network: { mode: 'browser', origin: 'https://example.com' },
  async search(req) {
    const res = await this.http.get('https://example.com/list');
    return {
      items: [{ id: 'v1', title: 'Status:' + res.status + ':' + res.body }]
    };
  }
});
"""
    inst = client.post("/api/sources/install", json={"id": "browser_mode_demo", "code": browser_plugin})
    assert inst.status_code == 200
    assert inst.json()["manifest"]["networkMode"] == "browser"

    calls = {"native": 0, "browser": 0}

    async def _fake_native(url, **kwargs):
        calls["native"] += 1
        return b"Forbidden", 403, {"content-type": "text/html"}

    async def _fake_browser(url, **kwargs):
        calls["browser"] += 1
        return {
            "status": 200,
            "headers": {"content-type": "text/html"},
            "body": "BROWSER_OK",
            "url": url,
        }

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", _fake_native)
    monkeypatch.setattr(source_browser_fetch, "fetch_via_browser", _fake_browser)

    res = client.post(
        "/api/sources/browser_mode_demo/invoke",
        json={"action": "search", "params": {"query": "test", "page": 1}},
    )
    assert res.status_code == 200
    assert calls["native"] == 1
    assert calls["browser"] == 1
    assert res.json()["result"]["items"][0]["title"] == "Status:200:BROWSER_OK"


def test_park_crypto_array_md5_and_media_stream_headers(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'headers_md5_demo',
  name: 'Headers MD5 Demo',
  type: 'video',
  domains: ['example.com'],
  async search() {
    const hashes = await Park.crypto.md5Hex(['abc', 'def']);
    return {
      items: [
        { id: '1', title: hashes[0].slice(0, 4) + ':' + hashes[1].slice(0, 4) }
      ]
    };
  },
  async videos(id) {
    return [{
      url: 'https://cdn.example.com/v/' + id + '/video.m3u8',
      label: '原画',
      format: 'hls',
      headers: { Referer: 'https://embed.example.com/e/' + id, Origin: 'https://embed.example.com' }
    }];
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "headers_md5_demo", "code": plugin_code}).status_code == 200

    sr = client.post("/api/sources/headers_md5_demo/invoke", json={"action": "search", "params": {"query": "", "page": 1}})
    assert sr.status_code == 200
    assert sr.json()["result"]["items"][0]["title"] == "9001:4ed9"

    med = client.post("/api/sources/headers_md5_demo/invoke", json={"action": "media", "params": {"id": "42"}})
    assert med.status_code == 200
    st = med.json()["result"]["streams"][0]
    assert st["headers"]["Referer"] == "https://embed.example.com/e/42"
    assert st["headers"]["Origin"] == "https://embed.example.com"


def test_aes_cbc_image_decrypt_returns_real_jpeg():
    from cryptography.hazmat.primitives import padding as crypto_padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from api.services import source_runtime

    fake_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 32
    key = "f5d965df75336270"
    iv = "97b60394abc2fbe1"
    padder = crypto_padding.PKCS7(128).padder()
    padded = padder.update(fake_jpeg) + padder.finalize()
    enc = Cipher(algorithms.AES(key.encode()), modes.CBC(iv.encode())).encryptor()
    cipher_bytes = enc.update(padded) + enc.finalize()

    plain, mime = source_runtime.decrypt_image_bytes(
        cipher_bytes,
        {"type": "aes-cbc", "key": key, "iv": iv},
    )
    assert mime == "image/jpeg"
    assert plain == fake_jpeg


def test_game_resources_and_browser_login_endpoints(tmp_path, monkeypatch):
    from api.services import source_browser_fetch

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    game_plugin = """
Park.register({
  key: 'gal_res_demo',
  name: 'Gal Res Demo',
  type: 'game',
  homepage: 'https://example.com',
  domains: ['example.com'],
  async detail(id) {
    return { id, title: 'Demo Galgame', mediaKind: 'game' };
  },
  async gameResources(id) {
    return [
      {
        id: 'r1',
        title: '汉化硬盘版',
        version: 'v1.2',
        size: '2.4GB',
        channels: [{ id: 'links', label: '百度网盘', kind: 'external' }],
      },
    ];
  },
  async resolveGameResource(id, resId, chId) {
    return {
      url: 'https://pan.example.com/s/abc',
      urls: ['https://pan.example.com/s/abc'],
      extractionCode: '1234',
      archivePassword: 'pwd',
    };
  },
});
"""
    assert client.post("/api/sources/install", json={"id": "gal_res_demo", "code": game_plugin}).status_code == 200

    gr = client.post("/api/sources/gal_res_demo/invoke", json={"action": "gameResources", "params": {"id": "g1"}})
    assert gr.status_code == 200
    assert gr.json()["result"]["items"][0]["title"] == "汉化硬盘版"

    rr = client.post(
        "/api/sources/gal_res_demo/invoke",
        json={"action": "resolveGameResource", "params": {"id": "g1", "resourceId": "r1", "channelId": "links"}},
    )
    assert rr.status_code == 200
    assert rr.json()["result"]["extractionCode"] == "1234"
    assert rr.json()["result"]["urls"] == ["https://pan.example.com/s/abc"]

    async def fake_login(url, *, domains=None, proxy_url=None, timeout_sec=180.0, link_patterns=None):
        return {"cookie": "sid=abc123; uid=42", "cookie_count": 2, "url": url}

    monkeypatch.setattr(source_browser_fetch, "interactive_login_and_capture_cookies", fake_login)
    login_res = client.post("/api/sources/gal_res_demo/browser-login")
    assert login_res.status_code == 200
    assert login_res.json()["ok"] is True
    assert login_res.json()["cookie_count"] == 2

    cfg = client.get("/api/sources/gal_res_demo/config").json()
    assert cfg["cookie"] == "sid=abc123; uid=42"


def test_manifest_feeds_feedkey_and_work_code_resolution(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    feed_plugin = """
Park.register({
  key: 'multi_feed_demo',
  name: 'Multi Feed Demo',
  type: 'novel',
  domains: ['example.com'],
  defaultFeed: 'hot',
  feeds: [
    { key: 'hot', label: '热门' },
    { key: 'latest', label: '最新' },
  ],
  async feed(feedKey, { page }) {
    return { items: [{ id: feedKey + '-' + page, title: 'Feed:' + feedKey }] };
  },
});
"""
    assert client.post("/api/sources/install", json={"id": "multi_feed_demo", "code": feed_plugin}).status_code == 200

    plugins = client.get("/api/sources").json()["plugins"]
    demo = next(p for p in plugins if p["id"] == "multi_feed_demo")
    assert demo["manifest"]["defaultFeed"] == "hot"
    assert demo["manifest"]["feeds"] == [
        {"key": "hot", "label": "热门"},
        {"key": "latest", "label": "最新"},
    ]

    r_default = client.post("/api/sources/multi_feed_demo/invoke", json={"action": "search", "params": {"query": "", "page": 1}})
    assert r_default.status_code == 200
    assert r_default.json()["result"]["items"][0]["title"] == "Feed:hot"

    r_latest = client.post(
        "/api/sources/multi_feed_demo/invoke",
        json={"action": "search", "params": {"query": "", "page": 1, "feedKey": "latest"}},
    )
    assert r_latest.status_code == 200
    assert r_latest.json()["result"]["items"][0]["title"] == "Feed:latest"

    r_jav = client.post("/api/sources/resolve-link", json={"input": "ssis-001"}).json()
    assert r_jav["matched"] is True
    assert r_jav["match_type"] == "code"
    assert r_jav["code"] == "SSIS-001"
    assert r_jav["preferred_kind"] == "video"

    r_fc2 = client.post("/api/sources/resolve-link", json={"input": "fc2 1234567"}).json()
    assert r_fc2["matched"] is True
    assert r_fc2["code"] == "FC2-PPV-1234567"
    assert r_fc2["preferred_kind"] == "video"

    r_rj = client.post("/api/sources/resolve-link", json={"input": "rj01234567"}).json()
    assert r_rj["matched"] is True
    assert r_rj["code"] == "RJ01234567"
    assert r_rj["preferred_kind"] == "audio"

    r_plain = client.post("/api/sources/resolve-link", json={"input": "普通搜索关键词"}).json()
    assert r_plain["matched"] is False


def test_mobile_tunnel_start_status_and_stop(tmp_path, monkeypatch):
    import io
    from api.services import mobile_tunnel

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    fake_bin = tmp_path / "cloudflared.exe"
    fake_bin.write_bytes(b"x" * 1024)

    async def fake_ensure():
        return fake_bin

    class FakeProc:
        def __init__(self):
            self.stdout = io.StringIO(
                "INF +------------------------------------------------------------+\n"
                "INF |  https://demo-mobile-test.trycloudflare.com                |\n"
                "INF +------------------------------------------------------------+\n"
            )
            self._terminated = False

        def poll(self):
            return 0 if self._terminated else None

        def terminate(self):
            self._terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self._terminated = True

    monkeypatch.setattr(mobile_tunnel, "ensure_cloudflared_binary", fake_ensure)
    monkeypatch.setattr(mobile_tunnel.subprocess, "Popen", lambda *a, **kw: FakeProc())

    try:
        st0 = client.get("/api/sources/mobile-tunnel").json()
        assert st0["status"] == "stopped"

        st1 = client.post("/api/sources/mobile-tunnel/start")
        assert st1.status_code == 200
        body = st1.json()
        assert body["status"] == "running"
        from api.services import private_access

        token = private_access.get_access_token()
        assert body["public_url"] == (
            f"https://demo-mobile-test.trycloudflare.com/?pt={token}#private-content"
        )

        st2 = client.post("/api/sources/mobile-tunnel/stop").json()
        assert st2["status"] == "stopped"
        assert st2["public_url"] == ""
    finally:
        mobile_tunnel.stop_tunnel()


def test_silent_health_check_skips_browser_even_with_cf_clearance(tmp_path, monkeypatch):
    import asyncio
    from api.services import net_guard, source_browser_fetch, source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    plugin_code = """
Park.register({
  key: 'cf_auto_demo',
  name: 'CF Auto Demo',
  type: 'video',
  domains: ['example.com'],
  network: { mode: 'auto', origin: 'https://example.com' },
  async search() {
    const res = await this.http.get('https://example.com/list');
    return { items: [{ id: '1', title: 'S:' + res.status }] };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "cf_auto_demo", "code": plugin_code}).status_code == 200
    assert (
        client.put(
            "/api/sources/cf_auto_demo/config",
            json={"cookie": "cf_clearance=fake_token; sid=abc"},
        ).status_code
        == 200
    )

    calls = {"native": 0, "browser": 0}

    async def _fake_native(url, **kwargs):
        calls["native"] += 1
        return b"ok", 200, {"content-type": "text/html"}

    async def _fake_browser(url, **kwargs):
        calls["browser"] += 1
        raise AssertionError("background health check must not launch browser")

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", _fake_native)
    monkeypatch.setattr(source_browser_fetch, "fetch_via_browser", _fake_browser)

    res = asyncio.run(source_runtime.check_plugin_health("cf_auto_demo"))
    assert res["status"] == "ok"
    assert calls["native"] == 1
    assert calls["browser"] == 0


def test_sandbox_store_flush_and_health_check_improvements(tmp_path, monkeypatch):
    import asyncio
    from api.services import net_guard, source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    # 1) store.flush / delete / has / keys / clear compatibility
    store_plugin = """
Park.register({
  key: 'store_flush_demo',
  name: 'Store Flush Demo',
  type: 'comic',
  domains: ['example.com'],
  async search() {
    this.store.set('tok', 'abc');
    const hasKey = this.store.has('tok');
    const keys = this.store.keys();
    await this.store.flush().catch(() => {});
    this.log('ok');
    return { items: [{ id: '1', title: hasKey + ':' + keys.join(',') + ':' + this.store.get('tok') }] };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "store_flush_demo", "code": store_plugin}).status_code == 200
    r_store = client.post("/api/sources/store_flush_demo/invoke", json={"action": "search", "params": {"query": ""}})
    assert r_store.status_code == 200
    assert r_store.json()["result"]["items"][0]["title"] == "true:tok:abc"

    # 2) Link-only plugin without search/feed probes homepage instead of failing
    link_only_plugin = """
Park.register({
  key: 'link_only_demo',
  name: 'Link Only Demo',
  type: 'creator',
  homepage: 'https://example.com',
  domains: ['example.com'],
  async detail(id) {
    return { id, title: 'Creator ' + id };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "link_only_demo", "code": link_only_plugin}).status_code == 200
    probe_calls = []

    async def _fake_probe(url, **kwargs):
        probe_calls.append(url)
        return b"ok", 200, {"content-type": "text/html"}

    monkeypatch.setattr(net_guard, "fetch_bytes_resilient", _fake_probe)
    r_link = asyncio.run(source_runtime.check_plugin_health("link_only_demo"))
    assert r_link["status"] == "ok", r_link
    assert probe_calls == ["https://example.com"]

    # 3) Plugin returning HTTP 422 on empty query retries with keyword "a"
    nonempty_plugin = """
Park.register({
  key: 'nonempty_demo',
  name: 'Nonempty Demo',
  type: 'audio',
  domains: ['example.com'],
  async search({ keyword }) {
    if (!keyword) {
      throw new Error('HTTP 422');
    }
    return { items: [{ id: '1', title: 'Found:' + keyword }] };
  }
});
"""
    assert client.post("/api/sources/install", json={"id": "nonempty_demo", "code": nonempty_plugin}).status_code == 200
    r_nonempty = asyncio.run(source_runtime.check_plugin_health("nonempty_demo"))
    assert r_nonempty["status"] == "ok", r_nonempty


def test_plugin_popularity_scoring_pinning_and_sorting(tmp_path, monkeypatch):
    from api.services import gallery_archive

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    client = _make_client()

    def _make_code(key: str, name: str, metadata_only: bool = False) -> str:
        meta = "metadataOnly: true," if metadata_only else ""
        return f"""
Park.register({{
  key: '{key}',
  name: '{name}',
  type: 'gallery',
  {meta}
  domains: ['example.com'],
  async search() {{ return {{ items: [] }}; }}
}});
"""

    assert client.post("/api/sources/install", json={"id": "aaa_unknown", "code": _make_code("aaa_unknown", "AAA Unknown")}).status_code == 200
    assert client.post("/api/sources/install", json={"id": "pixiv", "code": _make_code("pixiv", "Pixiv")}).status_code == 200
    assert client.post("/api/sources/install", json={"id": "cat_meta", "code": _make_code("cat_meta", "Cat Meta", True)}).status_code == 200

    # Popular tier (pixiv) ranks ahead of unknown and metadata-only catalog
    plugins = client.get("/api/sources").json()["plugins"]
    ids = [p["id"] for p in plugins]
    assert ids[0] == "pixiv"
    pixiv = plugins[0]
    assert pixiv["is_popular"] is True
    assert pixiv["pinned"] is False
    cat = next(p for p in plugins if p["id"] == "cat_meta")
    assert cat["popularity_score"] < next(p for p in plugins if p["id"] == "aaa_unknown")["popularity_score"]

    # Local favorite marks a source as frequent (+3)
    gallery_archive.save_private_favorite({"source_id": "aaa_unknown", "item_id": "1", "title": "Fav"})
    plugins2 = client.get("/api/sources").json()["plugins"]
    unk = next(p for p in plugins2 if p["id"] == "aaa_unknown")
    assert unk["is_frequent"] is True

    # Pinning overrides ranking and persists in config
    put_res = client.put("/api/sources/aaa_unknown/config", json={"pinned": True})
    assert put_res.status_code == 200
    assert put_res.json()["pinned"] is True

    plugins3 = client.get("/api/sources").json()["plugins"]
    assert plugins3[0]["id"] == "aaa_unknown"
    assert plugins3[0]["pinned"] is True
    assert plugins3[0]["popularity_score"] >= 1000

    # Description and Chinese category label propagation
    desc_code = """
Park.register({
  key: 'rev_desc_demo',
  name: 'Rev Desc Demo',
  type: 'comic',
  category: 'other',
  description: '通用图片反搜示例站点',
  domains: ['example.com'],
  async reverseSearch() { return { items: [] }; }
});
"""
    assert client.post("/api/sources/install", json={"id": "rev_desc_demo", "code": desc_code}).status_code == 200
    plugins4 = client.get("/api/sources").json()["plugins"]
    rev = next(p for p in plugins4 if p["id"] == "rev_desc_demo")
    assert rev["description"] == "通用图片反搜示例站点"
    assert rev["category_label"] == "以图反搜"










