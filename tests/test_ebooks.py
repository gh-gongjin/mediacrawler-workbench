# -*- coding: utf-8 -*-
"""电子书书架、解析器、OPDS 与路由测试。"""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SERVER_DIR = Path(__file__).resolve().parent.parent / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import paths  # noqa: E402
from api.routers.ebooks import router as ebooks_router  # noqa: E402
from api.services import ebook_download, ebook_store  # noqa: E402


def _make_sample_epub(target: Path, title: str = "测试电子书", author: str = "测试作者") -> Path:
    cover_png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00\x00\x04\x00\x01"
        b"\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    container_xml = (
        '<?xml version="1.0"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    opf_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{title}</dc:title>
    <dc:creator>{author}</dc:creator>
    <dc:language>zh-CN</dc:language>
    <meta name="cover" content="cover-img"/>
  </metadata>
  <manifest>
    <item id="cover-img" href="images/cover.png" media-type="image/png" properties="cover-image"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch1"/></spine>
</package>"""
    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("OEBPS/content.opf", opf_xml)
        zf.writestr("OEBPS/images/cover.png", cover_png)
        zf.writestr("OEBPS/ch1.xhtml", "<html><body><p>Hello Ebook</p></body></html>")
    return target


@pytest.fixture()
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "DATA_DIR", data_dir)
    ebook_store.ensure_schema()
    return data_dir


def test_ingest_epub_dedup_progress_bookmarks_and_delete(isolated_data_dir: Path, tmp_path: Path):
    sample = _make_sample_epub(tmp_path / "sample.epub")

    book, created = ebook_store.ingest_file(sample, original_filename="sample.epub", copy_mode=True)
    assert created is True
    assert book["title"] == "测试电子书"
    assert book["author"] == "测试作者"
    assert book["format"] == "epub"
    assert book["has_cover"] is True

    # SHA-256 去重
    dup_book, dup_created = ebook_store.ingest_file(sample, original_filename="copy.epub", copy_mode=True)
    assert dup_created is False
    assert dup_book["id"] == book["id"]

    # 进度保存
    updated = ebook_store.save_progress(book["id"], cfi="epubcfi(/6/2!/4/2)", percent=42.5)
    assert updated is not None
    assert updated["progress"]["percent"] == 42.5
    assert updated["progress"]["cfi"] == "epubcfi(/6/2!/4/2)"

    # 书签增删查
    bm = ebook_store.add_bookmark(book["id"], location="epubcfi(/6/2!/4/2)", label="第1章")
    assert bm is not None
    assert len(ebook_store.list_bookmarks(book["id"])) == 1
    assert ebook_store.delete_bookmark(book["id"], bm["id"]) is True
    assert ebook_store.list_bookmarks(book["id"]) == []

    # 删除书籍同步清理文件与封面
    resolved = ebook_store.resolve_book_file(book["id"])
    cover = ebook_store.resolve_cover_file(book["id"])
    assert resolved is not None and resolved[0].exists()
    assert cover is not None and cover.exists()
    assert ebook_store.delete_book(book["id"]) is True
    assert not resolved[0].exists()
    assert not cover.exists()


def test_reject_spoofed_pdf_magic_bytes(isolated_data_dir: Path, tmp_path: Path):
    fake_pdf = tmp_path / "fake.pdf"
    fake_pdf.write_text("not really a pdf", encoding="utf-8")
    with pytest.raises(ValueError, match="不匹配"):
        ebook_store.ingest_file(fake_pdf, original_filename="fake.pdf", copy_mode=True)


def test_validate_url_and_parse_opds():
    assert ebook_download.validate_http_url("https://standardebooks.org/feeds/opds").startswith("https://")
    with pytest.raises(ValueError):
        ebook_download.validate_http_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        ebook_download.validate_http_url("http://169.254.169.254/latest/meta-data/")

    opds_xml = b"""<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Demo OPDS</title>
      <link rel="next" href="/opds?page=2"/>
      <entry>
        <title>Pride and Prejudice</title>
        <author><name>Jane Austen</name></author>
        <link rel="http://opds-spec.org/image/thumbnail" href="/covers/1.jpg" type="image/jpeg"/>
        <link rel="http://opds-spec.org/acquisition" href="/books/1.epub" type="application/epub+zip"/>
      </entry>
    </feed>"""
    parsed = ebook_download.parse_opds_xml(opds_xml, "https://example.com/opds")
    assert parsed["title"] == "Demo OPDS"
    assert parsed["links"]["next"] == "https://example.com/opds?page=2"
    assert len(parsed["entries"]) == 1
    entry = parsed["entries"][0]
    assert entry["title"] == "Pride and Prejudice"
    assert entry["author"] == "Jane Austen"
    assert entry["cover_url"] == "https://example.com/covers/1.jpg"
    assert entry["downloads"][0]["format"] == "epub"
    assert entry["downloads"][0]["url"] == "https://example.com/books/1.epub"


def test_ebooks_router_upload_range_download_and_delete(isolated_data_dir: Path, tmp_path: Path):
    app = FastAPI()
    app.include_router(ebooks_router, prefix="/api")
    client = TestClient(app)

    sample = _make_sample_epub(tmp_path / "api_book.epub", title="接口测试书")
    raw_bytes = sample.read_bytes()

    resp = client.post(
        "/api/ebooks/upload",
        params={"filename": "api_book.epub"},
        content=raw_bytes,
        headers={"Content-Type": "application/epub+zip"},
    )
    assert resp.status_code == 200
    book_id = resp.json()["book"]["id"]

    # 列表查询
    list_resp = client.get("/api/ebooks", params={"q": "接口测试"})
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    # Range 分片读取
    range_resp = client.get(f"/api/ebooks/{book_id}/file", headers={"Range": "bytes=0-15"})
    assert range_resp.status_code == 206
    assert range_resp.content == raw_bytes[:16]
    assert range_resp.headers["content-range"].startswith("bytes 0-15/")

    # 附件下载
    dl_resp = client.get(f"/api/ebooks/{book_id}/file", params={"download": 1})
    assert dl_resp.status_code == 200
    assert "attachment;" in dl_resp.headers["content-disposition"]

    # 封面接口
    cover_resp = client.get(f"/api/ebooks/{book_id}/cover")
    assert cover_resp.status_code == 200

    # 删除
    del_resp = client.delete(f"/api/ebooks/{book_id}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/ebooks/{book_id}").status_code == 404


def test_opensearch_openlibrary_archive_and_aggregated_search(
    isolated_data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    # OpenSearch 模板解析与 URL 构造
    os_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">
      <Url type="application/atom+xml;profile=opds-catalog"
           template="https://example.org/opds/search?q={searchTerms}&amp;page={startPage?}"/>
    </OpenSearchDescription>"""
    tmpl = ebook_download.parse_opensearch_template(os_xml, "https://example.org/opds")
    assert tmpl == "https://example.org/opds/search?q={searchTerms}&page={startPage?}"
    built = ebook_download.build_opensearch_url(tmpl, "三体")
    assert "q=%E4%B8%89%E4%BD%93" in built
    assert "{startPage?}" not in built

    # Open Library 解析
    ol = ebook_download._parse_openlibrary_json(
        {
            "docs": [
                {
                    "title": "The Art of War",
                    "author_name": ["Sun Tzu"],
                    "cover_i": 12345,
                    "ia": ["artofwar00sun"],
                    "ebook_access": "public",
                    "first_publish_year": 1910,
                    "language": ["eng"],
                },
                {
                    "title": "Borrow Only Book",
                    "ia": ["borrowonly"],
                    "ebook_access": "borrowable",
                },
            ]
        },
        "https://openlibrary.org/search.json",
    )
    assert len(ol["entries"]) == 1
    assert ol["entries"][0]["title"] == "The Art of War"
    assert ol["entries"][0]["downloads"][0]["url"] == "https://archive.org/download/artofwar00sun/artofwar00sun.epub"

    # Internet Archive 解析
    ia = ebook_download._parse_archive_json(
        {
            "response": {
                "docs": [
                    {
                        "identifier": "demo_item_1",
                        "title": "Demo Archive Book",
                        "creator": ["Alice"],
                        "format": ["EPUB", "Text PDF"],
                    }
                ]
            }
        },
        "https://archive.org/advancedsearch.php",
    )
    assert len(ia["entries"]) == 1
    assert {d["format"] for d in ia["entries"][0]["downloads"]} == {"epub", "pdf"}

    # 预先入库一本，验证聚合搜书能标出 existing_book_id 并按格式过滤
    sample = _make_sample_epub(tmp_path / "existing.epub", title="Existing Classic")
    book, _ = ebook_store.ingest_file(sample, original_filename="existing.epub", copy_mode=True)

    async def fake_search_single(source, query, lang):
        return {
            "source_id": source["id"],
            "source_name": source["name"],
            "ok": True,
            "count": 2,
            "elapsed_ms": 12,
            "error": "",
            "entries": [
                {
                    "title": "Existing Classic",
                    "author": "Author A",
                    "summary": "",
                    "cover_url": "",
                    "downloads": [{"format": "epub", "url": "https://example.org/a.epub", "type": "application/epub+zip"}],
                },
                {
                    "title": "New PDF Book",
                    "author": "Author B",
                    "summary": "",
                    "cover_url": "",
                    "downloads": [{"format": "pdf", "url": "https://example.org/b.pdf", "type": "application/pdf"}],
                },
            ],
        }

    monkeypatch.setattr(ebook_download, "_search_single_source", fake_search_single)

    app = FastAPI()
    app.include_router(ebooks_router, prefix="/api")
    client = TestClient(app)

    r_all = client.get("/api/ebooks/search", params={"q": "Classic", "sources": "builtin-gutendex"})
    assert r_all.status_code == 200
    payload = r_all.json()
    assert payload["total"] == 2
    assert payload["items"][0]["existing_book_id"] == book["id"]
    assert payload["items"][1]["existing_book_id"] is None

    r_pdf = client.get("/api/ebooks/search", params={"q": "Classic", "sources": "builtin-gutendex", "format": "pdf"})
    assert r_pdf.status_code == 200
    assert r_pdf.json()["total"] == 1
    assert r_pdf.json()["items"][0]["title"] == "New PDF Book"


def test_ebook_translate_cache_and_endpoints(
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    from api.services import ebook_translate

    app = FastAPI()
    app.include_router(ebooks_router, prefix="/api")
    client = TestClient(app)

    assert ebook_translate.detect_text_language("Hello world, this is a test.") == "en"
    assert ebook_translate.detect_text_language("你好，这是一段中文测试文本。") == "zh"
    assert ebook_translate.detect_text_language("こんにちは、世界") == "ja"
    assert ebook_translate.detect_text_language("안녕하세요 세계") == "ko"

    r_caps = client.get("/api/ebooks/translate/capabilities")
    assert r_caps.status_code == 200
    caps = r_caps.json()
    assert "m2m100_ready" in caps
    assert "llm_ready" in caps
    assert "default_engine" in caps
    assert isinstance(caps.get("languages"), list) and len(caps["languages"]) >= 4

    monkeypatch.setattr(
        ebook_translate,
        "get_capabilities",
        lambda: {
            "m2m100_ready": False,
            "llm_ready": True,
            "default_engine": "llm",
            "languages": [{"code": "zh", "label": "简体中文"}],
        },
    )

    llm_calls = 0

    async def fake_llm(texts, source_lang, target_lang):
        nonlocal llm_calls
        llm_calls += 1
        return [f"[{source_lang}->{target_lang}]{t}" for t in texts]

    monkeypatch.setattr(ebook_translate, "_translate_batch_llm", fake_llm)

    r_tr1 = client.post(
        "/api/ebooks/translate",
        json={
            "texts": ["Call me Ishmael."],
            "source_lang": "auto",
            "target_lang": "zh",
            "engine": "auto",
        },
    )
    assert r_tr1.status_code == 200
    d1 = r_tr1.json()
    assert d1["translations"] == ["[en->zh]Call me Ishmael."]
    assert d1["engine_used"] == "llm"
    assert d1["source_lang"] == "en"
    assert d1["target_lang"] == "zh"
    assert d1["cached_hits"] == 0
    assert llm_calls == 1

    # Second identical request hits SQLite ebook_translations cache
    r_tr2 = client.post(
        "/api/ebooks/translate",
        json={
            "texts": ["Call me Ishmael."],
            "source_lang": "auto",
            "target_lang": "zh",
            "engine": "auto",
        },
    )
    assert r_tr2.status_code == 200
    d2 = r_tr2.json()
    assert d2["translations"] == ["[en->zh]Call me Ishmael."]
    assert d2["cached_hits"] == 1
    assert llm_calls == 1

    # Neither engine ready -> 409
    monkeypatch.setattr(
        ebook_translate,
        "get_capabilities",
        lambda: {
            "m2m100_ready": False,
            "llm_ready": False,
            "default_engine": "none",
            "languages": [],
        },
    )
    r_err = client.post(
        "/api/ebooks/translate",
        json={
            "texts": ["Uncached sentence."],
            "source_lang": "en",
            "target_lang": "zh",
            "engine": "auto",
        },
    )
    assert r_err.status_code == 409


def test_bilingual_epub_export_and_endpoints(
    isolated_data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    import time
    from api.services import ebook_translate

    app = FastAPI()
    app.include_router(ebooks_router, prefix="/api")

    monkeypatch.setattr(
        ebook_translate,
        "get_capabilities",
        lambda: {
            "m2m100_ready": False,
            "llm_ready": True,
            "default_engine": "llm",
            "languages": [{"code": "zh", "label": "简体中文"}],
        },
    )

    seen_glossaries = []

    async def fake_llm(texts, source_lang, target_lang, glossary=None):
        seen_glossaries.append(glossary)
        return [f"[译]{t}" for t in texts]

    monkeypatch.setattr(ebook_translate, "_translate_batch_llm", fake_llm)

    sample = _make_sample_epub(tmp_path / "export_src.epub", title="Moby Dick")
    with TestClient(app) as client:
        up = client.post(
            "/api/ebooks/upload",
            params={"filename": "export_src.epub"},
            content=sample.read_bytes(),
            headers={"Content-Type": "application/epub+zip"},
        )
        assert up.status_code == 200
        book_id = up.json()["book"]["id"]

        r_404 = client.post(
            "/api/ebooks/nonexistent-book/export-bilingual",
            json={"source_lang": "auto", "target_lang": "zh", "engine": "auto"},
        )
        assert r_404.status_code == 404

        r_start = client.post(
            f"/api/ebooks/{book_id}/export-bilingual",
            json={
                "source_lang": "auto",
                "target_lang": "zh",
                "engine": "auto",
                "auto_ingest": True,
                "glossary": {"Ishmael": "以实玛利"},
            },
        )
        assert r_start.status_code == 200, r_start.text
        job = r_start.json()["job"]
        job_id = job["id"]

        for _ in range(60):
            r_poll = client.get(f"/api/ebooks/bilingual-exports/{job_id}")
            assert r_poll.status_code == 200
            job = r_poll.json()["job"]
            if job["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.05)

        assert job["status"] == "completed"
        assert job["progress"] == 100.0
        assert job["glossary"] == {"Ishmael": "以实玛利"}
        assert any(g == {"Ishmael": "以实玛利"} for g in seen_glossaries)
        assert job["output_book_id"]
        r_ingested = client.get(f"/api/ebooks/{job['output_book_id']}")
        assert r_ingested.status_code == 200
        assert "(zh双语)" in r_ingested.json()["book"]["title"]

        r_list = client.get("/api/ebooks/bilingual-exports", params={"book_id": book_id})
        assert r_list.status_code == 200
        assert len(r_list.json()["items"]) == 1

        r_dl = client.get(f"/api/ebooks/bilingual-exports/{job_id}/download")
        assert r_dl.status_code == 200
        assert r_dl.headers["content-type"] == "application/epub+zip"

        out_epub = tmp_path / "out_bilingual.epub"
        out_epub.write_bytes(r_dl.content)
        with zipfile.ZipFile(out_epub, "r") as zf:
            names = zf.namelist()
            assert names[0] == "mimetype"
            assert zf.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
            xhtml_names = [n for n in names if n.endswith((".xhtml", ".html"))]
            assert xhtml_names
            combined = "\n".join(zf.read(n).decode("utf-8") for n in xhtml_names)
            assert "mw-bilingual-tr" in combined
            assert "[译]" in combined

        r_del = client.delete(f"/api/ebooks/bilingual-exports/{job_id}")
        assert r_del.status_code == 200
        assert client.get(f"/api/ebooks/bilingual-exports/{job_id}").status_code == 404


def test_ebook_ai_summary_and_rag_qa(
    isolated_data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    from api.services import model_settings

    app = FastAPI()
    app.include_router(ebooks_router, prefix="/api")

    sample = _make_sample_epub(tmp_path / "ai_book.epub", title="AI Test Book")
    with TestClient(app) as client:
        up = client.post(
            "/api/ebooks/upload",
            params={"filename": "ai_book.epub"},
            content=sample.read_bytes(),
            headers={"Content-Type": "application/epub+zip"},
        )
        assert up.status_code == 200
        book_id = up.json()["book"]["id"]

        # 未配置大模型 -> 409
        def _raise_missing():
            raise model_settings.ModelSettingsError("missing", status_code=409)

        monkeypatch.setattr(model_settings, "resolve_settings", _raise_missing)
        r_unconf = client.post(
            f"/api/ebooks/{book_id}/ai/ask",
            json={"question": "Who is Ishmael?"},
        )
        assert r_unconf.status_code == 409

        # Mock 大模型配置与对话响应
        monkeypatch.setattr(
            model_settings,
            "resolve_settings",
            lambda: {"model": "mock", "api_key": "k", "base_url": "http://localhost"},
        )

        async def fake_chat(config, messages, temperature=0.2):
            user_msg = messages[-1]["content"]
            if "全书导读" in user_msg:
                return "## 全书导读\n这是一本关于航海与鲸鱼的经典小说。"
            if "当前阅读页面" in user_msg:
                return "## 本页总结\n主角自称 Ishmael。"
            return "主角名为 Ishmael。[片段 1]"

        monkeypatch.setattr(model_settings, "chat", fake_chat)

        r_page = client.post(
            f"/api/ebooks/{book_id}/ai/summary",
            json={"mode": "page", "content": "Call me Ishmael. Some years ago..."},
        )
        assert r_page.status_code == 200
        assert "Ishmael" in r_page.json()["summary"]

        r_book = client.post(
            f"/api/ebooks/{book_id}/ai/summary",
            json={"mode": "book"},
        )
        assert r_book.status_code == 200
        assert "全书导读" in r_book.json()["summary"]

        r_ask = client.post(
            f"/api/ebooks/{book_id}/ai/ask",
            json={"question": "Ishmael是谁？"},
        )
        assert r_ask.status_code == 200
        ask_data = r_ask.json()
        assert "Ishmael" in ask_data["answer"]
        assert ask_data["total_chunks"] >= 1
        assert len(ask_data["citations"]) >= 1
        assert ask_data["citations"][0]["index"] == 1


def test_read_status_filter_and_metadata_enrich(
    isolated_data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    import httpx

    app = FastAPI()
    app.include_router(ebooks_router, prefix="/api")

    txt_file = tmp_path / "Pride and Prejudice.txt"
    txt_file.write_text("It is a truth universally acknowledged.", encoding="utf-8")

    with TestClient(app) as client:
        up = client.post(
            "/api/ebooks/upload",
            params={"filename": "Pride and Prejudice.txt"},
            content=txt_file.read_bytes(),
            headers={"Content-Type": "text/plain"},
        )
        assert up.status_code == 200
        book_id = up.json()["book"]["id"]
        assert up.json()["book"]["has_cover"] is False

        # 未读 -> 命中
        assert client.get("/api/ebooks", params={"read_status": "unread"}).json()["total"] == 1
        assert client.get("/api/ebooks", params={"read_status": "reading"}).json()["total"] == 0
        assert client.get("/api/ebooks", params={"read_status": "finished"}).json()["total"] == 0

        # 更新为在读 (45%)
        r_p1 = client.put(f"/api/ebooks/{book_id}/progress", json={"percent": 45})
        assert r_p1.status_code == 200
        assert client.get("/api/ebooks", params={"read_status": "reading"}).json()["total"] == 1
        assert client.get("/api/ebooks", params={"read_status": "unread"}).json()["total"] == 0

        # 更新为已读完 (100%)
        r_p2 = client.put(f"/api/ebooks/{book_id}/progress", json={"percent": 100})
        assert r_p2.status_code == 200
        assert client.get("/api/ebooks", params={"read_status": "finished"}).json()["total"] == 1
        assert client.get("/api/ebooks", params={"read_status": "reading"}).json()["total"] == 0

        # Mock Open Library 搜索与封面下载
        class FakeResp:
            def __init__(self, status_code, json_data=None, content=b""):
                self.status_code = status_code
                self._json = json_data
                self.content = content

            def json(self):
                return self._json

        class FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, **kwargs):
                return FakeResp(
                    200,
                    json_data={
                        "docs": [
                            {
                                "title": "Pride and Prejudice",
                                "author_name": ["Jane Austen"],
                                "publisher": ["T. Egerton"],
                                "cover_i": 999,
                            }
                        ]
                    },
                )

        async def fake_cover(url):
            return b"\xff\xd8\xff\xe0" + b"0" * 600

        monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
        monkeypatch.setattr(ebook_download, "_fetch_cover_bytes", fake_cover)

        r_en = client.post(f"/api/ebooks/{book_id}/enrich")
        assert r_en.status_code == 200
        en_data = r_en.json()
        assert en_data["updated"] is True
        assert en_data["book"]["author"] == "Jane Austen"
        assert en_data["book"]["publisher"] == "T. Egerton"
        assert en_data["book"]["has_cover"] is True




