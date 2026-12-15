# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网页内容提取：正文裁剪与编码兜底。"""

import json
import re

from api.services import content_extract

BODY_ONE = "城市更新正在从增量建设转向存量提质，老旧小区的日常烟火成为观察窗口。"
BODY_TWO = "多地推进适老化改造，加装电梯、无障碍坡道落地，补齐便民健身空间。"

ARTICLE_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>示例新闻</title></head><body>
<div class="main-content">
  <div class="article-content-left">
    <div id="article" class="article">
      <h1>宜居提质</h1>
      <p>{BODY_ONE}</p>
      <img src="https://example.com/body.gif" />
      <p>{BODY_TWO}</p>
    </div>
    <div class="fengniao-container">
      <a href="https://example.com/a"><img src="https://example.com/tile.png" alt="赛博对话" /></a>
      <div>赛博对话</div>
    </div>
  </div>
  <div class="article-content-right">
    <div class="read-comment"><p>网友评论：这里不该出现在正文里。</p></div>
    <div class="new-media-lab"><img src="https://example.com/lab.png" /></div>
    <div class="copy-right">Copyright © 1996-2026 SINA Corporation</div>
  </div>
</div>
<footer><p>网站页脚</p></footer>
</body></html>"""


def test_strip_page_noise_drops_sidebar_recommendation_and_footer():
    cleaned = content_extract._strip_page_noise(ARTICLE_HTML)

    assert BODY_ONE in cleaned
    assert BODY_TWO in cleaned
    assert "赛博对话" not in cleaned
    assert "网友评论" not in cleaned
    assert "new-media-lab" not in cleaned
    assert "Copyright" not in cleaned
    assert "网站页脚" not in cleaned


def test_strip_page_noise_drops_trailing_sibling_without_paragraphs():
    body = (BODY_ONE * 4) + (BODY_TWO * 4)
    html = f"""<html><body><div class="wrap">
      <div id="article" class="article"><p>{body}</p></div>
      <div class="unknown-chrome"><a href="/x"><img src="https://example.com/ad.png" /></a></div>
    </div></body></html>"""

    cleaned = content_extract._strip_page_noise(html)

    assert body in cleaned
    assert "ad.png" not in cleaned


def test_strip_page_noise_keeps_trailing_sibling_with_paragraphs():
    html = f"""<html><body><div class="wrap">
      <div id="article" class="article"><p>{BODY_ONE}</p></div>
      <div class="page-two"><p>{BODY_TWO}</p></div>
    </div></body></html>"""

    cleaned = content_extract._strip_page_noise(html)

    assert BODY_ONE in cleaned
    assert BODY_TWO in cleaned


def test_trim_trailing_noise_cuts_editor_and_following_media():
    blocks = [BODY_ONE] * 10 + ["编辑:徐钡儿", "![](https://example.com/qr.png) 关注"]
    markdown = "\n\n".join(blocks)

    trimmed = content_extract._trim_trailing_noise(markdown)

    assert BODY_ONE in trimmed
    assert "编辑:徐钡儿" not in trimmed
    assert "qr.png" not in trimmed


def test_trim_trailing_noise_keeps_body_when_marker_is_early():
    markdown = "\n\n".join(
        ["编辑：本文由作者提供"] + [BODY_ONE, BODY_TWO] + ["后续段落"] * 10
    )

    trimmed = content_extract._trim_trailing_noise(markdown)

    assert "编辑：本文由作者提供" in trimmed
    assert len(trimmed) >= len(markdown) - 20


def test_trim_trailing_noise_keeps_prose_starting_with_editor_word():
    markdown = "\n\n".join(
        [BODY_ONE] * 10 + ["编辑工作并不轻松，需要反复核对事实与措辞。", BODY_TWO]
    )

    trimmed = content_extract._trim_trailing_noise(markdown)

    assert "编辑工作并不轻松" in trimmed
    assert BODY_TWO in trimmed


def test_trim_trailing_noise_ignores_short_markdown():
    markdown = "第一段\n\n责任编辑：张三"

    assert content_extract._trim_trailing_noise(markdown) == markdown


SPAN_TAIL = "推进适老化改造、补齐便民空间，让老年人在熟悉的社区里安享便利生活，也留住城市温度。"

HASHED_VIDEO_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>视频新闻标题</title></head><body><div id="app"><div id="ssr-content">
  <div class="_navx"><a href="/">首页</a><div>登录</div></div>
  <div class="_postx">
    <div class="_toolx"><a>分享</a></div>
    <div class="_bodyx">
      <div class="_headerx"><div class="_titlex">视频新闻标题</div></div>
      <div class="_videox">
        <div><div><video src="https://cdn.example.com/clip.mp4"></video><div>01:27</div></div></div>
        <div class="_textx"><span>{BODY_ONE}{BODY_TWO}{SPAN_TAIL}</span></div>
        <div class="_reportx">举报/反馈</div>
      </div>
    </div>
  </div>
  <div class="_sharex">收藏 分享 微信好友</div>
  <div class="_footerx"><p>设为首页</p><p>京ICP证030173号</p></div>
</div></div></body></html>"""


def test_strip_page_noise_handles_span_body_with_hashed_class_chrome():
    """百家号这类站点正文没有 <p>、外壳类名又是哈希，也要能剥掉整页外壳。"""
    cleaned = content_extract._strip_page_noise(HASHED_VIDEO_HTML)

    assert BODY_ONE in cleaned
    assert BODY_TWO in cleaned
    assert "<video" in cleaned
    assert "首页" not in cleaned
    assert "分享" not in cleaned
    assert "举报/反馈" not in cleaned
    assert "设为首页" not in cleaned
    assert "京ICP证030173号" not in cleaned


def test_extract_page_returns_only_span_body_for_hashed_video_page(monkeypatch):
    class _Resp:
        status = 200
        body = HASHED_VIDEO_HTML.encode("utf-8")
        html_content = HASHED_VIDEO_HTML

    monkeypatch.setattr(content_extract.Fetcher, "get", lambda *args, **kwargs: _Resp())
    monkeypatch.setattr(content_extract, "_localize_media", lambda result: None)
    content_extract._EXTRACT_CACHE.clear()

    result = content_extract.extract_page("https://baijiahao.example.com/s?id=1")

    # 视频保留在正文原位（页面上在文字之前），不再统一追加到末尾
    assert result.markdown.strip() == (
        f"[视频](https://cdn.example.com/clip.mp4)\n\n{BODY_ONE}{BODY_TWO}{SPAN_TAIL}"
    )
    assert result.videos == ["https://cdn.example.com/clip.mp4"]


def test_strip_duration_lines_removes_standalone_timestamps():
    markdown = "01:27\n\n第一段正文内容。\n\n00:45\n\n第二段正文内容。"

    cleaned = content_extract._strip_duration_lines(markdown)

    assert cleaned == "第一段正文内容。\n\n第二段正文内容。"


def test_strip_duration_lines_keeps_timestamps_inside_prose():
    markdown = "会议从 01:27 开始，开了一整个上午。"

    assert content_extract._strip_duration_lines(markdown) == markdown


def test_decode_html_falls_back_to_gb18030_when_scrapling_fails():
    class _Resp:
        body = '<html><head><meta charset="gb2312"></head><body>央广网广州消息</body></html>'.encode(
            "gb18030"
        )

        @property
        def html_content(self):
            raise UnicodeDecodeError("utf-8", b"\xd0", 0, 1, "invalid start byte")

    html = content_extract._decode_html(_Resp())

    assert "央广网广州消息" in html


SAVED_NEW = {
    "article_id": "web-new",
    "title": "新文章",
    "author": "作者乙",
    "url": "https://news.example.com/b",
    "content_markdown": (
        "正文一句话\n\n"
        "![](/api/data/media/cover.png)\n\n"
        "[视频](/api/data/media/video.mp4)\n\n"
        "[视频2](https://cdn.example.com/clip.MP4)"
    ),
    "image_list": ["/api/data/media/cover.png", "/api/data/media/02.png"],
    "last_modify_ts": 1793100000000,
    "publish_time": 1792900000,
}
SAVED_OLD = {
    "article_id": "web-old",
    "title": "旧文章",
    "author": "作者甲",
    "url": "https://www.news.example.com/a",
    "content_markdown": "旧正文",
    "image_list": [],
    "last_modify_ts": 1793000000000,
    "publish_time": 1792800000,
}


def _write_records(tmp_path, records):
    path = tmp_path / "web_content.jsonl"
    lines = "\n".join(json.dumps(item, ensure_ascii=False) for item in records)
    path.write_text(lines + "\n", encoding="utf-8")
    return path


def test_list_saved_returns_only_saved_articles_newest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(
        content_extract, "_record_path", lambda: _write_records(tmp_path, [SAVED_OLD, SAVED_NEW])
    )

    data = content_extract.list_saved(limit=5)

    assert data["total"] == 2
    assert [item["article_id"] for item in data["items"]] == ["web-new", "web-old"]
    newest = data["items"][0]
    assert newest["host"] == "news.example.com"
    assert newest["saved_at"] == 1793100000
    # 字数只算可见文字，图片语法与自动补的视频链接不计入
    assert newest["word_count"] == len("正文一句话")
    assert newest["image_count"] == 2
    assert newest["video_count"] == 2
    assert newest["cover"] == "/api/data/media/cover.png"


def test_list_saved_respects_limit_and_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(
        content_extract, "_record_path", lambda: _write_records(tmp_path, [SAVED_OLD, SAVED_NEW])
    )
    assert len(content_extract.list_saved(limit=1)["items"]) == 1

    missing = tmp_path / "missing.jsonl"
    monkeypatch.setattr(content_extract, "_record_path", lambda: missing)
    assert content_extract.list_saved(limit=5) == {"items": [], "total": 0}


def test_list_saved_skips_broken_lines(tmp_path, monkeypatch):
    path = tmp_path / "web_content.jsonl"
    path.write_text(
        "\n".join(
            [
                "not json",
                json.dumps(SAVED_OLD, ensure_ascii=False),
                json.dumps({"title": "没有 article_id"}, ensure_ascii=False),
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(content_extract, "_record_path", lambda: path)

    data = content_extract.list_saved(limit=5)

    assert data["total"] == 1
    assert data["items"][0]["article_id"] == "web-old"


def test_get_saved_returns_detail_and_none_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        content_extract, "_record_path", lambda: _write_records(tmp_path, [SAVED_NEW])
    )

    detail = content_extract.get_saved("web-new")

    assert detail is not None
    assert detail["markdown"] == SAVED_NEW["content_markdown"]
    assert detail["images"] == ["/api/data/media/cover.png"]
    assert detail["videos"] == [
        "/api/data/media/video.mp4",
        "https://cdn.example.com/clip.MP4",
    ]
    assert detail["published_at"] == 1792900000
    assert content_extract.get_saved("web-unknown") is None


def test_extract_page_removes_trailing_recommendation_images(monkeypatch):
    class _Resp:
        status = 200
        body = ARTICLE_HTML.encode("utf-8")
        html_content = ARTICLE_HTML

    monkeypatch.setattr(content_extract.Fetcher, "get", lambda *args, **kwargs: _Resp())
    monkeypatch.setattr(content_extract, "_localize_media", lambda result: None)
    content_extract._EXTRACT_CACHE.clear()

    result = content_extract.extract_page("https://example.com/news/1")

    assert BODY_ONE in result.markdown
    assert "赛博对话" not in result.markdown
    assert "网友评论" not in result.markdown
    assert result.images == ["https://example.com/body.gif"]


CDN_ARTICLE_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>冷链里的生意</title></head><body>
<div class="content"><div id="article-content" class="article-content">
  <div class="rich_media_content">
    <p>{BODY_ONE}</p>
    <p><span><img class="qnt-img-img" src="https://cdn.example.com/a/641" /></span></p>
    <p>图注一：门店货架上的自有品牌饮品。</p>
    <p>{BODY_TWO}</p>
    <p><img class="qnt-img-img" src="https://cdn.example.com/b/641?w=640" /></p>
    <p>图注二：顾客在门店挑选水果。</p>
  </div>
</div></div>
</body></html>"""


def test_open_extensionless_images_marks_only_urls_without_extension():
    html = (
        '<div><img src="https://cdn.example.com/a/641" />'
        '<img src="https://cdn.example.com/b/641?w=640" />'
        '<img src="https://cdn.example.com/c/641.jpg" />'
        '<img src="https://cdn.example.com/d.webp?x=1" /></div>'
    )

    marked = content_extract._open_extensionless_images(html, "https://example.com/")

    assert "https://cdn.example.com/a/641?__imgext=.jpg" in marked
    assert "https://cdn.example.com/b/641?w=640&amp;__imgext=.jpg" in marked
    assert "https://cdn.example.com/c/641.jpg" in marked
    assert "https://cdn.example.com/d.webp?x=1" in marked
    assert marked.count("__imgext") == 2


def test_image_mark_cleanup_restores_query_and_escaped_ampersand():
    marked = (
        "![](https://cdn.example.com/a/641?__imgext=.jpg)\n"
        "![](https://cdn.example.com/b/641?w=640&__imgext=.jpg)\n"
        "![](https://cdn.example.com/c/641?w=640&amp;__imgext=.jpg)"
    )

    cleaned = content_extract._IMAGE_MARK_CLEANUP.sub("", marked)

    assert "__imgext" not in cleaned
    assert "https://cdn.example.com/a/641)" in cleaned
    assert "https://cdn.example.com/b/641?w=640)" in cleaned
    assert "https://cdn.example.com/c/641?w=640)" in cleaned


def test_extract_page_keeps_extensionless_cdn_images_at_their_position(monkeypatch):
    class _Resp:
        status = 200
        body = CDN_ARTICLE_HTML.encode("utf-8")
        html_content = CDN_ARTICLE_HTML

    monkeypatch.setattr(content_extract.Fetcher, "get", lambda *args, **kwargs: _Resp())
    monkeypatch.setattr(content_extract, "_localize_media", lambda result: None)
    content_extract._EXTRACT_CACHE.clear()

    result = content_extract.extract_page("https://example.com/news/2")

    assert result.images == [
        "https://cdn.example.com/a/641",
        "https://cdn.example.com/b/641?w=640",
    ]
    assert "__imgext" not in result.markdown
    first = result.markdown.index("![](https://cdn.example.com/a/641)")
    second = result.markdown.index("![](https://cdn.example.com/b/641?w=640)")
    assert result.markdown.index(BODY_ONE) < first < result.markdown.index("图注一")
    assert result.markdown.index(BODY_TWO) < second < result.markdown.index("图注二")


def _fake_curl(content: bytes):
    calls = []

    class _Resp:
        status_code = 200
        def __init__(self):
            self.content = content

    class _Curl:
        def get(self, url, **kwargs):
            calls.append(url)
            return _Resp()

    return _Curl(), calls


def test_download_image_reuses_only_mapped_url(tmp_path, monkeypatch):
    """media_map 清单是复用唯一依据：同名旧文件属于别的 URL 时必须重新下载覆盖。"""
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "cover.webp").write_bytes(b"stale-bytes")

    curl, calls = _fake_curl(b"fresh-jpeg-bytes")
    monkeypatch.setattr(content_extract, "curl_requests", curl)
    name = content_extract._download_image(
        "https://img.example.com/new.jpg", media_dir, "cover", "https://example.com", {}
    )

    assert name == "cover.jpg"
    assert calls == ["https://img.example.com/new.jpg"]
    assert (media_dir / "cover.jpg").read_bytes() == b"fresh-jpeg-bytes"

    curl2, calls2 = _fake_curl(b"should-not-download")
    monkeypatch.setattr(content_extract, "curl_requests", curl2)
    name = content_extract._download_image(
        "https://img.example.com/new.jpg", media_dir, "cover", "https://example.com",
        {"https://img.example.com/new.jpg": "cover.jpg"},
    )

    assert name == "cover.jpg"
    assert calls2 == []
    assert (media_dir / "cover.jpg").read_bytes() == b"fresh-jpeg-bytes"


def test_localize_media_writes_media_map(tmp_path, monkeypatch):
    """本地化完成后把 URL→文件名落进 media_map.json，作为下次复用的唯一依据。"""
    data_dir = tmp_path / "data"
    media_dir = data_dir / "web" / "media" / "art1"
    monkeypatch.setattr(content_extract, "DATA_DIR", data_dir)
    monkeypatch.setattr(content_extract, "_media_dir_for", lambda url: media_dir)
    monkeypatch.setattr(
        content_extract, "_download_image",
        lambda url, media_dir, name, referer, url_map: f"{name}.jpg",
    )
    result = content_extract.ExtractResult(
        url="https://example.com/news/1",
        title="t",
        author="",
        published_at=0,
        markdown="![a](https://img.example.com/a.jpg)\n\n![b](https://img.example.com/b.jpg)",
        excerpt="",
        images=["https://img.example.com/a.jpg", "https://img.example.com/b.jpg"],
    )

    content_extract._localize_media(result)

    saved = json.loads((media_dir / "media_map.json").read_text(encoding="utf-8"))
    assert saved == {
        "https://img.example.com/a.jpg": "cover.jpg",
        "https://img.example.com/b.jpg": "01.jpg",
    }
    assert result.images == [
        f"/api/data/media/web/media/art1/cover.jpg",
        f"/api/data/media/web/media/art1/01.jpg",
    ]
    assert result.images_saved == 2


def test_extract_page_is_lazy_and_save_article_localizes_media(tmp_path, monkeypatch):
    """预览阶段不提前下载媒体；点击保存时才执行 _localize_media 且不污染缓存。"""
    class _Resp:
        status = 200
        body = ARTICLE_HTML.encode("utf-8")
        html_content = ARTICLE_HTML

    monkeypatch.setattr(content_extract.Fetcher, "get", lambda *args, **kwargs: _Resp())
    monkeypatch.setattr(content_extract, "DATA_DIR", tmp_path)
    localize_calls = []

    def _fake_localize(res):
        localize_calls.append(res.url)
        res.markdown = res.markdown.replace("https://example.com/body.gif", "/api/data/media/local.gif")
        res.images = ["/api/data/media/local.gif"]
        res.images_saved = 1

    monkeypatch.setattr(content_extract, "_localize_media", _fake_localize)
    content_extract._EXTRACT_CACHE.clear()

    preview = content_extract.extract_page("https://example.com/lazy")
    assert localize_calls == []
    assert preview.images == ["https://example.com/body.gif"]

    saved = content_extract.save_article("https://example.com/lazy")
    assert localize_calls == ["https://example.com/lazy"]
    assert saved["images_saved"] == 1
    # 缓存里的预览对象仍保持原始远程链接
    assert preview.images == ["https://example.com/body.gif"]


def test_extract_page_falls_back_to_browser_on_spa_shell(monkeypatch):
    """静态 HTML 为空壳时，render_js='auto' 自动回退到浏览器渲染；'never' 则直接报错。"""
    spa_html = "<html><head><title>SPA</title></head><body><div id='root'></div></body></html>"

    class _Resp:
        status = 200
        body = spa_html.encode("utf-8")
        html_content = spa_html

    monkeypatch.setattr(content_extract.Fetcher, "get", lambda *args, **kwargs: _Resp())
    monkeypatch.setattr(content_extract, "_fetch_html_browser", lambda url: ARTICLE_HTML)
    content_extract._EXTRACT_CACHE.clear()

    try:
        content_extract.extract_page("https://example.com/spa", render_js="never")
        assert False, "render_js='never' should raise ContentExtractError"
    except content_extract.ContentExtractError:
        pass

    result = content_extract.extract_page("https://example.com/spa", render_js="auto")
    assert result.rendered_by == "browser"
    assert BODY_ONE in result.markdown
    assert "浏览器渲染" in result.notice


def test_delete_saved_removes_record_and_media_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(content_extract, "DATA_DIR", tmp_path)
    rec_path = tmp_path / "web" / "web_content.jsonl"
    rec_path.parent.mkdir(parents=True, exist_ok=True)
    rec_path.write_text(
        json.dumps(SAVED_NEW, ensure_ascii=False) + "\n" + json.dumps(SAVED_OLD, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    media_dir = tmp_path / "web" / "media" / "web-new"
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "cover.png").write_bytes(b"img")

    assert content_extract.delete_saved("web-new") is True
    assert not media_dir.exists()
    remaining = content_extract.list_saved(10)
    assert [item["article_id"] for item in remaining["items"]] == ["web-old"]
    assert content_extract.delete_saved("web-missing") is False


def test_discover_links_filters_and_prioritizes_same_host(monkeypatch):
    index_html = """<!DOCTYPE html><html><head><title>技术专栏目录</title></head><body>
      <a href="/posts/article-1">深入理解异步编程</a>
      <a href="/posts/article-2">前端状态管理实践</a>
      <a href="/logo.png">Logo</a>
      <a href="#top">返回顶部</a>
      <a href="https://other.example.org/about">友情链接</a>
    </body></html>"""

    class _Resp:
        status = 200
        body = index_html.encode("utf-8")
        html_content = index_html

    monkeypatch.setattr(content_extract.Fetcher, "get", lambda *args, **kwargs: _Resp())
    data = content_extract.discover_links("https://blog.example.com/posts/", render_js="never")

    assert data["title"] == "技术专栏目录"
    urls = [item["url"] for item in data["items"]]
    assert "https://blog.example.com/posts/article-1" in urls
    assert "https://blog.example.com/posts/article-2" in urls
    assert all("logo.png" not in u for u in urls)
    assert data["items"][0]["path_match"] is True


def test_batch_save_continues_on_individual_failure(monkeypatch):
    monkeypatch.setattr(content_extract, "assert_public_url", lambda u: u)

    def _fake_save(u, render_js="auto"):
        if "bad" in u:
            raise content_extract.ContentExtractError("抓不到")
        return {"article_id": "web-ok", "title": "OK", "images_saved": 1, "videos_saved": 0}

    monkeypatch.setattr(content_extract, "save_article", _fake_save)
    res = content_extract.batch_save(
        ["https://a.example.com/ok", "https://a.example.com/bad", "https://a.example.com/ok"]
    )
    assert res["total"] == 2
    assert res["succeeded"] == 1
    assert res["failed"] == 1


def test_export_saved_markdown_and_zip(tmp_path, monkeypatch):
    import zipfile, io

    monkeypatch.setattr(content_extract, "DATA_DIR", tmp_path)
    art_id = "web-exp1"
    media_dir = tmp_path / "web" / "media" / art_id
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "cover.jpg").write_bytes(b"jpg-data")
    rec = {
        "article_id": art_id,
        "title": "导出测试文章",
        "author": "作者",
        "url": "https://example.com/exp",
        "content_markdown": f"你好\n\n![图](/api/data/media/web/media/{art_id}/cover.jpg)",
        "image_list": [f"/api/data/media/web/media/{art_id}/cover.jpg"],
        "last_modify_ts": 1793100000000,
    }
    rec_path = tmp_path / "web" / "web_content.jsonl"
    rec_path.parent.mkdir(parents=True, exist_ok=True)
    rec_path.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")

    md_name, md_bytes = content_extract.export_saved_markdown(art_id)
    assert md_name == "导出测试文章.md"
    assert "# 导出测试文章" in md_bytes.decode("utf-8")

    zip_name, zip_bytes = content_extract.export_saved_zip(art_id)
    assert zip_name == "导出测试文章.zip"
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = set(zf.namelist())
        assert "导出测试文章.md" in names
        assert "assets/cover.jpg" in names
        md_in_zip = zf.read("导出测试文章.md").decode("utf-8")
        assert "assets/cover.jpg" in md_in_zip
