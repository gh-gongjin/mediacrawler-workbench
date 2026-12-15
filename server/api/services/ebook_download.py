# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""电子书异步下载（直链 / OPDS）与开放书库浏览服务。"""

from __future__ import annotations

import asyncio
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, quote_plus, unquote, urljoin, urlsplit
from xml.etree import ElementTree as ET

import httpx

from . import ebook_store
from .ebook_parser import detect_format

_MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024  # 500 MB
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_ACTIVE_TASKS: Dict[str, asyncio.Task[Any]] = {}


def validate_http_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("仅支持有效的 HTTP / HTTPS 链接")
    host = (parsed.hostname or "").lower()
    if host in ("169.254.169.254", "metadata.google.internal"):
        raise ValueError("不允许访问云主机元数据地址")
    return url


def _filename_from_response(url: str, headers: httpx.Headers) -> str:
    cd = headers.get("content-disposition", "")
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd, re.IGNORECASE)
    if m:
        return Path(unquote(m.group(1).strip().strip('"'))).name
    m = re.search(r'filename="?([^";]+)"?', cd, re.IGNORECASE)
    if m:
        return Path(m.group(1).strip()).name
    path_name = Path(unquote(urlsplit(url).path)).name
    if path_name:
        return path_name
    ct = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    ext_map = {
        "application/epub+zip": ".epub",
        "application/pdf": ".pdf",
        "text/plain": ".txt",
        "text/markdown": ".md",
    }
    return f"ebook{ext_map.get(ct, '.epub')}"


async def _fetch_cover_bytes(cover_url: Optional[str]) -> Optional[bytes]:
    if not cover_url:
        return None
    try:
        url = validate_http_url(cover_url)
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=15.0,
            headers={"User-Agent": _USER_AGENT},
        ) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("image/"):
                if 0 < len(resp.content) <= 5 * 1024 * 1024:
                    return resp.content
    except Exception:
        pass
    return None


async def resolve_effective_url(
    client: httpx.AsyncClient,
    url: str,
    fmt: str = "",
) -> str:
    """对 Internet Archive 占位直链自动查询 metadata 解析条目内真实文件名。"""
    m = re.match(
        r"^https?://archive\.org/download/([^/]+)/([^/]+)$",
        url.strip(),
        re.IGNORECASE,
    )
    if not m:
        return url
    ident, fname = m.group(1), unquote(m.group(2))
    ext = Path(fname).suffix.lower() or (f".{fmt.lower()}" if fmt else "")
    if not ext or Path(fname).stem != ident:
        return url
    try:
        meta_resp = await client.get(f"https://archive.org/metadata/{ident}/files")
        if meta_resp.status_code >= 400:
            return url
        files = meta_resp.json().get("result") or []
        candidates = [
            str(f.get("name") or "")
            for f in files
            if not f.get("private")
            and str(f.get("name") or "").lower().endswith(ext)
            and not str(f.get("name") or "").lower().endswith("_djvu.txt")
            and not str(f.get("name") or "").lower().endswith("_lcp.epub")
        ]
        if candidates:
            # 优先非 _text.pdf / 体积适中的标准文件，空格用 %20 编码
            candidates.sort(key=lambda n: ("_text." in n.lower(), len(n)))
            return f"https://archive.org/download/{ident}/{quote(candidates[0], safe='/._-()')}"
    except Exception:
        pass
    return url


async def _run_download_task(task_id: str, auth: Optional[tuple[str, str]] = None) -> None:
    task = ebook_store.get_download_task(task_id)
    if not task:
        return
    url = task["url"]
    ebook_store.update_download_task(task_id, status="downloading", error="")
    tmp_path: Optional[Path] = None
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(connect=20.0, read=60.0, write=30.0, pool=10.0),
            headers={"User-Agent": _USER_AGENT},
            auth=auth,
        ) as client:
            effective_url = await resolve_effective_url(client, url)
            async with client.stream("GET", effective_url) as resp:
                if resp.status_code >= 400:
                    raise RuntimeError(f"远端返回 HTTP {resp.status_code}")

                total = int(resp.headers.get("content-length") or 0)
                if total > _MAX_DOWNLOAD_BYTES:
                    raise RuntimeError("文件体积超过 500MB 上限")

                filename = _filename_from_response(str(resp.url), resp.headers)
                fmt = detect_format(filename, resp.headers.get("content-type"))
                if not fmt:
                    raise ValueError(f"无法识别为支持的电子书格式 (EPUB/PDF/TXT/MD): {filename}")
                if not Path(filename).suffix:
                    filename = f"{filename}.{fmt}"

                ebook_store.update_download_task(task_id, total_bytes=total)

                with tempfile.NamedTemporaryFile(
                    delete=False,
                    suffix=Path(filename).suffix,
                    dir=str(ebook_store.ebooks_root_dir()),
                ) as tmp:
                    tmp_path = Path(tmp.name)
                    downloaded = 0
                    last_reported = 0
                    async for chunk in resp.aiter_bytes(65536):
                        if not chunk:
                            continue
                        downloaded += len(chunk)
                        if downloaded > _MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("文件体积超过 500MB 上限")
                        tmp.write(chunk)
                        if downloaded - last_reported >= 262144:
                            last_reported = downloaded
                            ebook_store.update_download_task(task_id, downloaded_bytes=downloaded)

                ebook_store.update_download_task(task_id, downloaded_bytes=downloaded)

        cover_bytes = await _fetch_cover_bytes(task.get("cover_url"))
        book, _ = await asyncio.to_thread(
            ebook_store.ingest_file,
            tmp_path,
            original_filename=filename,
            source_type=task.get("source_type") or "url",
            source_url=url,
            title_override=task.get("title") or None,
            author_override=task.get("author") or None,
            cover_bytes_override=cover_bytes,
            copy_mode=False,
        )
        tmp_path = None
        ebook_store.update_download_task(
            task_id,
            status="completed",
            book_id=book["id"],
            title=book["title"],
            author=book["author"],
        )
    except asyncio.CancelledError:
        ebook_store.update_download_task(task_id, status="failed", error="下载已取消")
        raise
    except Exception as exc:
        ebook_store.update_download_task(task_id, status="failed", error=str(exc)[:500])
    finally:
        _ACTIVE_TASKS.pop(task_id, None)
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def enqueue_download(
    url: str,
    *,
    title: str = "",
    author: str = "",
    cover_url: str = "",
    source_type: str = "url",
) -> Dict[str, Any]:
    clean_url = validate_http_url(url)
    task = ebook_store.create_download_task(
        clean_url,
        title=title or "",
        author=author or "",
        cover_url=cover_url or "",
        source_type=source_type,
    )
    bg = asyncio.create_task(_run_download_task(task["id"]))
    _ACTIVE_TASKS[task["id"]] = bg
    return task


def retry_download(task_id: str) -> Optional[Dict[str, Any]]:
    task = ebook_store.get_download_task(task_id)
    if not task:
        return None
    if task_id in _ACTIVE_TASKS and not _ACTIVE_TASKS[task_id].done():
        return task
    ebook_store.update_download_task(
        task_id, status="queued", downloaded_bytes=0, error="", book_id=None
    )
    bg = asyncio.create_task(_run_download_task(task_id))
    _ACTIVE_TASKS[task_id] = bg
    return ebook_store.get_download_task(task_id)


def cancel_download(task_id: str) -> bool:
    running = _ACTIVE_TASKS.pop(task_id, None)
    if running and not running.done():
        running.cancel()
    return ebook_store.delete_download_task(task_id)


# ---------- OPDS & Gutendex 浏览 ----------

def _local(tag: str) -> str:
    return tag.split("}", 1)[1].lower() if "}" in tag else tag.lower()


def _format_from_mime(mime: str, href: str) -> Optional[str]:
    m = mime.split(";", 1)[0].strip().lower()
    if m == "application/epub+zip" or href.lower().endswith(".epub"):
        return "epub"
    if m == "application/pdf" or href.lower().endswith(".pdf"):
        return "pdf"
    if m == "text/plain" or href.lower().endswith(".txt"):
        return "txt"
    return None


def parse_opds_xml(xml_bytes: bytes, base_url: str) -> Dict[str, Any]:
    root = ET.fromstring(xml_bytes)
    feed_title = "OPDS 书库"
    feed_links: Dict[str, str] = {}
    entries: List[Dict[str, Any]] = []

    for child in root:
        tag = _local(child.tag)
        if tag == "title" and child.text:
            feed_title = child.text.strip()
        elif tag == "link":
            rel = (child.attrib.get("rel") or "").lower()
            href = child.attrib.get("href") or ""
            if not href:
                continue
            abs_href = urljoin(base_url, href)
            if rel in ("next", "previous", "prev", "self", "start"):
                key = "prev" if rel == "previous" else rel
                feed_links[key] = abs_href
            elif rel == "search":
                feed_links["search"] = abs_href
                if child.attrib.get("type"):
                    feed_links["search_type"] = child.attrib["type"]
        elif tag == "entry":
            title = ""
            authors: List[str] = []
            summary = ""
            cover_url = ""
            nav_url = ""
            downloads: List[Dict[str, str]] = []

            for sub in child:
                stag = _local(sub.tag)
                if stag == "title" and sub.text:
                    title = sub.text.strip()
                elif stag == "author":
                    for a_child in sub:
                        if _local(a_child.tag) == "name" and a_child.text:
                            authors.append(a_child.text.strip())
                elif stag in ("summary", "content") and sub.text and not summary:
                    summary = re.sub(r"<[^>]+>", "", sub.text).strip()[:400]
                elif stag == "link":
                    rel = (sub.attrib.get("rel") or "").lower()
                    mime = (sub.attrib.get("type") or "").lower()
                    href = sub.attrib.get("href") or ""
                    if not href:
                        continue
                    abs_href = urljoin(base_url, href)
                    if "image" in rel or "thumbnail" in rel or mime.startswith("image/"):
                        if not cover_url or "image" in rel:
                            cover_url = abs_href
                    elif "acquisition" in rel or _format_from_mime(mime, abs_href):
                        fmt = _format_from_mime(mime, abs_href)
                        if fmt:
                            downloads.append({"format": fmt, "url": abs_href, "type": mime})
                    elif "atom+xml" in mime and not nav_url:
                        nav_url = abs_href

            entries.append(
                {
                    "title": title or "未命名条目",
                    "author": ", ".join(authors),
                    "summary": summary,
                    "cover_url": cover_url,
                    "is_navigation": bool(nav_url and not downloads),
                    "nav_url": nav_url,
                    "downloads": downloads,
                }
            )

    return {
        "title": feed_title,
        "url": base_url,
        "entries": entries,
        "links": feed_links,
    }


def _parse_gutendex_json(data: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    for item in data.get("results") or []:
        formats_dict = item.get("formats") or {}
        by_fmt: Dict[str, Dict[str, str]] = {}
        cover_url = str(formats_dict.get("image/jpeg") or "")
        for mime, dl_url in formats_dict.items():
            if not isinstance(dl_url, str) or dl_url.endswith(".zip"):
                continue
            fmt = _format_from_mime(mime, dl_url)
            if not fmt:
                continue
            # 同一格式只保留最优一条（优先 utf-8）
            existing = by_fmt.get(fmt)
            if existing is None or ("utf-8" in mime.lower() and "utf-8" not in existing["type"].lower()):
                by_fmt[fmt] = {"format": fmt, "url": dl_url, "type": mime}
        downloads = list(by_fmt.values())
        authors = [a.get("name", "") for a in (item.get("authors") or []) if a.get("name")]
        subjects = (item.get("subjects") or [])[:3]
        entries.append(
            {
                "title": str(item.get("title") or "Untitled"),
                "author": ", ".join(authors),
                "summary": " / ".join(subjects),
                "cover_url": cover_url,
                "is_navigation": False,
                "nav_url": "",
                "downloads": downloads,
            }
        )
    links: Dict[str, str] = {}
    if data.get("next"):
        links["next"] = str(data["next"])
    if data.get("previous"):
        links["prev"] = str(data["previous"])
    return {
        "title": "Project Gutenberg（古腾堡公版书库）",
        "url": base_url,
        "entries": entries,
        "links": links,
    }


def _parse_openlibrary_json(data: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    for doc in data.get("docs") or []:
        ia_list = doc.get("ia") or []
        access = str(doc.get("ebook_access") or "")
        if not ia_list or access != "public":
            continue
        ia_id = str(ia_list[0])
        title = str(doc.get("title") or "Untitled")
        authors = [str(a) for a in (doc.get("author_name") or []) if a]
        cover_i = doc.get("cover_i")
        cover_url = f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg" if cover_i else ""
        year = doc.get("first_publish_year")
        langs = doc.get("language") or []
        summary_parts = []
        if year:
            summary_parts.append(f"出版年: {year}")
        if langs:
            summary_parts.append(f"语言: {', '.join(langs[:2])}")
        downloads = [
            {
                "format": "epub",
                "url": f"https://archive.org/download/{ia_id}/{ia_id}.epub",
                "type": "application/epub+zip",
            },
            {
                "format": "pdf",
                "url": f"https://archive.org/download/{ia_id}/{ia_id}.pdf",
                "type": "application/pdf",
            },
        ]
        entries.append(
            {
                "title": title,
                "author": ", ".join(authors[:3]),
                "summary": " · ".join(summary_parts),
                "cover_url": cover_url,
                "is_navigation": False,
                "nav_url": "",
                "downloads": downloads,
            }
        )
    return {
        "title": "Open Library（开放图书馆）",
        "url": base_url,
        "entries": entries,
        "links": {},
    }


def _parse_archive_json(data: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    docs = (data.get("response") or {}).get("docs") or []
    for doc in docs:
        ident = str(doc.get("identifier") or "").strip()
        if not ident:
            continue
        raw_fmt = doc.get("format") or []
        fmt_list = [str(f).lower() for f in (raw_fmt if isinstance(raw_fmt, list) else [raw_fmt])]
        downloads: List[Dict[str, str]] = []
        if any("epub" in f for f in fmt_list):
            downloads.append(
                {
                    "format": "epub",
                    "url": f"https://archive.org/download/{ident}/{ident}.epub",
                    "type": "application/epub+zip",
                }
            )
        if any("pdf" in f for f in fmt_list):
            downloads.append(
                {
                    "format": "pdf",
                    "url": f"https://archive.org/download/{ident}/{ident}.pdf",
                    "type": "application/pdf",
                }
            )
        if not downloads:
            continue
        creator = doc.get("creator") or ""
        if isinstance(creator, list):
            creator = ", ".join(str(c) for c in creator[:2])
        desc = doc.get("description") or ""
        if isinstance(desc, list):
            desc = " ".join(str(d) for d in desc)
        entries.append(
            {
                "title": str(doc.get("title") or ident),
                "author": str(creator),
                "summary": re.sub(r"<[^>]+>", "", str(desc)).strip()[:300],
                "cover_url": f"https://archive.org/services/img/{ident}",
                "is_navigation": False,
                "nav_url": "",
                "downloads": downloads,
            }
        )
    return {
        "title": "Internet Archive（互联网档案馆）",
        "url": base_url,
        "entries": entries,
        "links": {},
    }


def parse_opensearch_template(xml_bytes: bytes, base_url: str) -> str:
    root = ET.fromstring(xml_bytes)
    fallback = ""
    for elem in root.iter():
        if _local(elem.tag) == "url":
            tmpl = elem.attrib.get("template") or ""
            utype = (elem.attrib.get("type") or "").lower()
            if "{searchterms}" not in tmpl.lower():
                continue
            abs_tmpl = urljoin(base_url, tmpl)
            if "atom+xml" in utype:
                return abs_tmpl
            if not fallback:
                fallback = abs_tmpl
    return fallback


def build_opensearch_url(template: str, query: str) -> str:
    q_enc = quote_plus(query.strip())
    url = re.sub(r"\{searchTerms\}", q_enc, template, flags=re.IGNORECASE)
    # 清理其余可选占位符如 {startPage?}、{count?}
    url = re.sub(r"[&?][a-zA-Z0-9_]+=\{[^}]*\?\}", "", url)
    url = re.sub(r"\{[^}]*\}", "", url)
    return url


async def _resolve_opds_search_url(
    client: httpx.AsyncClient,
    feed: Dict[str, Any],
    query: str,
) -> Optional[str]:
    links = feed.get("links") or {}
    search_href = links.get("search") or ""
    if not search_href:
        return None
    search_type = (links.get("search_type") or "").lower()
    if "{searchterms}" in search_href.lower():
        return build_opensearch_url(search_href, query)
    if "opensearch" in search_type or search_href.lower().endswith(".xml") or "opensearch" in search_href.lower():
        try:
            os_resp = await client.get(search_href)
            if os_resp.status_code < 400:
                tmpl = parse_opensearch_template(os_resp.content, str(os_resp.url))
                if tmpl:
                    return build_opensearch_url(tmpl, query)
        except Exception:
            return None
    sep = "&" if "?" in search_href else "?"
    return f"{search_href}{sep}q={quote_plus(query.strip())}"


def _build_source_query_url(source: Dict[str, Any], query: str, lang: str = "") -> str:
    kind = source.get("kind") or "opds"
    base = source["url"]
    q = query.strip()
    if kind == "gutendex":
        params = []
        if q:
            params.append(f"search={quote_plus(q)}")
        if lang in ("zh", "en", "fr", "de", "ja"):
            params.append(f"languages={lang}")
        if not params:
            return base
        sep = "&" if "?" in base else "?"
        return f"{base}{sep}{'&'.join(params)}"
    if kind == "openlibrary":
        q_str = q or "classic literature"
        if lang == "zh":
            q_str = f"{q_str} language:chi"
        elif lang == "en":
            q_str = f"{q_str} language:eng"
        return (
            f"{base}?q={quote_plus(q_str)}"
            "&fields=key,title,author_name,cover_i,ia,first_publish_year,language,ebook_access&limit=24"
        )
    if kind == "archive":
        q_str = (q or "classic").replace('"', "").strip()
        lang_clause = ""
        if lang == "zh":
            lang_clause = " AND language:(chi OR zho OR chinese)"
        elif lang == "en":
            lang_clause = " AND language:(eng OR english)"
        # 优先按书名/作者精准匹配，排除报纸全文 OCR 噪声，并按下载量排序
        full_q = (
            f'(title:("{q_str}") OR creator:("{q_str}")) '
            f"AND mediatype:texts AND (format:EPUB OR format:PDF) "
            f"-collection:(newspapers OR chinese_newspapers) -access-restricted-item:true{lang_clause}"
        )
        return (
            f"{base}?q={quote_plus(full_q)}"
            "&fl[]=identifier,title,creator,description,year,language,format"
            "&sort[]=downloads+desc&rows=20&page=1&output=json"
        )
    return base


async def browse_opds(
    source_id: str,
    target_url: Optional[str] = None,
    query: str = "",
) -> Dict[str, Any]:
    source = ebook_store.get_opds_source(source_id)
    if not source:
        raise ValueError("OPDS 书源不存在")

    kind = source.get("kind") or "opds"
    raw_url = target_url or _build_source_query_url(source, query)
    url = validate_http_url(raw_url)

    auth = None
    if source.get("username"):
        auth = (source["username"], source.get("password") or "")

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=25.0,
        headers={"User-Agent": _USER_AGENT},
        auth=auth,
    ) as client:
        resp = await client.get(url)
        if resp.status_code >= 400:
            raise RuntimeError(f"书源返回 HTTP {resp.status_code}")

        ct = resp.headers.get("content-type", "").lower()
        if kind == "gutendex":
            return _parse_gutendex_json(resp.json(), str(resp.url))
        if kind == "openlibrary":
            return _parse_openlibrary_json(resp.json(), str(resp.url))
        if kind == "archive":
            return _parse_archive_json(resp.json(), str(resp.url))
        if "application/json" in ct:
            return _parse_gutendex_json(resp.json(), str(resp.url))

        feed = parse_opds_xml(resp.content, str(resp.url))
        if kind == "opds" and query.strip() and not target_url:
            search_url = await _resolve_opds_search_url(client, feed, query)
            if search_url:
                s_resp = await client.get(validate_http_url(search_url))
                if s_resp.status_code < 400:
                    return parse_opds_xml(s_resp.content, str(s_resp.url))
            # 无 OpenSearch 模板时在当前目录做关键词过滤
            kw = query.strip().lower()
            feed["entries"] = [
                e
                for e in feed["entries"]
                if kw in e["title"].lower()
                or kw in e["author"].lower()
                or kw in e["summary"].lower()
            ]
        return feed


async def _search_single_source(
    source: Dict[str, Any],
    query: str,
    lang: str,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    sid = source["id"]
    sname = source["name"]
    kind = source.get("kind") or "opds"
    try:
        url = validate_http_url(_build_source_query_url(source, query, lang))
        auth = (source["username"], source.get("password") or "") if source.get("username") else None
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=25.0,
            headers={"User-Agent": _USER_AGENT},
            auth=auth,
        ) as client:
            resp = await client.get(url)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}")

            if kind == "gutendex":
                feed = _parse_gutendex_json(resp.json(), str(resp.url))
            elif kind == "openlibrary":
                feed = _parse_openlibrary_json(resp.json(), str(resp.url))
            elif kind == "archive":
                feed = _parse_archive_json(resp.json(), str(resp.url))
            else:
                feed = parse_opds_xml(resp.content, str(resp.url))
                search_url = await _resolve_opds_search_url(client, feed, query)
                if search_url:
                    s_resp = await client.get(validate_http_url(search_url))
                    if s_resp.status_code < 400:
                        feed = parse_opds_xml(s_resp.content, str(s_resp.url))
                else:
                    kw = query.strip().lower()
                    feed["entries"] = [
                        e
                        for e in feed["entries"]
                        if kw in e["title"].lower()
                        or kw in e["author"].lower()
                        or kw in e["summary"].lower()
                    ]

        entries = [e for e in (feed.get("entries") or []) if e.get("downloads")]
        return {
            "source_id": sid,
            "source_name": sname,
            "ok": True,
            "count": len(entries),
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            "error": "",
            "entries": entries,
        }
    except Exception as exc:
        return {
            "source_id": sid,
            "source_name": sname,
            "ok": False,
            "count": 0,
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            "error": str(exc)[:180],
            "entries": [],
        }


def _relevance_score(query: str, title: str, author: str) -> int:
    q = query.strip().lower()
    t = title.strip().lower()
    a = author.strip().lower()
    if not q:
        return 0
    if t == q:
        return 100
    if t.startswith(q):
        return 80
    if q in t:
        return 60
    if q in a:
        return 40
    tokens = [tok for tok in re.split(r"\s+", q) if tok]
    if tokens and all(tok in t for tok in tokens):
        return 50
    if tokens and any(tok in t for tok in tokens):
        return 25
    return 0


async def search_books_aggregated(
    query: str,
    *,
    source_ids: Optional[List[str]] = None,
    fmt: str = "",
    lang: str = "",
) -> Dict[str, Any]:
    q = (query or "").strip()
    if not q:
        raise ValueError("请输入书名、作者或关键词")

    all_sources = ebook_store.list_opds_sources()
    if source_ids:
        wanted = set(source_ids)
        targets = [s for s in all_sources if s["id"] in wanted]
    else:
        targets = [s for s in all_sources if s.get("enabled", 1)]

    if not targets:
        return {"query": q, "items": [], "total": 0, "sources_status": []}

    full_sources = [ebook_store.get_opds_source(s["id"]) or s for s in targets]
    results = await asyncio.gather(*(_search_single_source(s, q, lang) for s in full_sources))

    by_url, by_title = await asyncio.to_thread(ebook_store.find_existing_book_index)
    fmt_filter = (fmt or "").strip().lower()

    items: List[Dict[str, Any]] = []
    sources_status: List[Dict[str, Any]] = []

    for res in results:
        sources_status.append(
            {
                "source_id": res["source_id"],
                "source_name": res["source_name"],
                "ok": res["ok"],
                "count": res["count"],
                "elapsed_ms": res["elapsed_ms"],
                "error": res["error"],
            }
        )
        for entry in res["entries"]:
            downloads = entry.get("downloads") or []
            if fmt_filter:
                downloads = [d for d in downloads if d.get("format") == fmt_filter]
            if not downloads:
                continue

            existing_id = by_title.get(str(entry.get("title") or "").strip().lower(), "")
            if not existing_id:
                for d in downloads:
                    if d.get("url") in by_url:
                        existing_id = by_url[d["url"]]
                        break

            items.append(
                {
                    "title": entry["title"],
                    "author": entry.get("author") or "",
                    "summary": entry.get("summary") or "",
                    "cover_url": entry.get("cover_url") or "",
                    "downloads": downloads,
                    "source_id": res["source_id"],
                    "source_name": res["source_name"],
                    "existing_book_id": existing_id or None,
                    "_score": _relevance_score(q, entry["title"], entry.get("author") or ""),
                }
            )

    items.sort(key=lambda x: (-int(x.pop("_score", 0)), str(x.get("title") or "")))

    return {
        "query": q,
        "items": items,
        "total": len(items),
        "sources_status": sources_status,
    }


async def enrich_book_metadata(book_id: str) -> Dict[str, Any]:
    """根据书名联网检索 Open Library 补全缺失的作者、出版社与封面图。"""
    book = await asyncio.to_thread(ebook_store.get_book, book_id)
    if not book:
        raise ValueError("电子书不存在")

    query = str(book.get("title") or "").strip()
    if not query:
        return {"book": book, "updated": False}

    # 去掉常见括号后缀（如 "(zh双语)"）提高匹配率
    clean_query = re.sub(r"\s*[\(（][^\)）]{1,24}[\)）]\s*$", "", query).strip() or query

    headers = {
        "User-Agent": "MediaWorkbench/2.0 (ebook-enricher)",
        "Accept": "application/json",
    }
    docs: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
        resp = await client.get(
            "https://openlibrary.org/search.json",
            params={"title": clean_query, "limit": 5},
            headers=headers,
        )
        if resp.status_code == 200:
            payload = resp.json()
            if isinstance(payload, dict) and isinstance(payload.get("docs"), list):
                docs = payload["docs"]

    if not docs:
        return {"book": book, "updated": False}

    best = docs[0]
    for d in docs:
        if d.get("cover_i"):
            best = d
            break

    updates: Dict[str, Any] = {}
    if not book.get("author") and isinstance(best.get("author_name"), list) and best["author_name"]:
        updates["author"] = str(best["author_name"][0]).strip()[:200]
    if not book.get("publisher") and isinstance(best.get("publisher"), list) and best["publisher"]:
        updates["publisher"] = str(best["publisher"][0]).strip()[:200]

    if not book.get("has_cover") and best.get("cover_i"):
        cover_url = f"https://covers.openlibrary.org/b/id/{best['cover_i']}-L.jpg"
        cover_bytes = await _fetch_cover_bytes(cover_url)
        if cover_bytes and len(cover_bytes) > 512:
            cover_name = f"{book_id}.jpg"
            cover_file = ebook_store.covers_dir() / cover_name
            await asyncio.to_thread(cover_file.write_bytes, cover_bytes)
            updates["cover_path"] = f"covers/{cover_name}"

    if not updates:
        return {"book": book, "updated": False}

    updated_book = await asyncio.to_thread(ebook_store.update_book, book_id, updates)
    return {"book": updated_book or book, "updated": True}
