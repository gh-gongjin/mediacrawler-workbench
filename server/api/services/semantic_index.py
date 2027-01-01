# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""本地语义向量索引（sqlite-vec + 离线特征哈希向量）。

设计目标：
- 零外部数据库进程，直接复用 SQLite（``RUNTIME_DIR/semantic_index.sqlite3``）。
- 优先加载 ``sqlite-vec`` C 扩展执行 ``vec0`` KNN 检索；当扩展不可用时自动退化为
  纯 Python 余弦相似度检索，不影响功能可用性。
- 默认使用 **离线 256 维 L2 归一化特征哈希向量**（中文单字 + 双字 + 英文小写词），
  不下载任何外部权重，遵守桌面端「不含模型权重」规范；若显式配置
  ``MW_EMBEDDING_MODEL`` 且 ``model_settings`` 已填 API Key，可切换至远端 OpenAI 兼容
  ``/embeddings`` 接口（失败自动回退到本地哈希向量）。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import paths

_LOCK = threading.RLock()
EMBEDDING_DIM = 256
_MAX_TRANSCRIPT_CHARS = 4000
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[a-z0-9_]{2,}")
_FASTEMBED_MODELS: Dict[str, Any] = {}

try:
    import sqlite_vec as _sqlite_vec  # type: ignore[import-untyped]
except Exception:  # noqa: BLE001 - 可选扩展缺失时退化为纯 Python 余弦检索
    _sqlite_vec = None


def fastembed_available() -> bool:
    try:
        import fastembed  # noqa: F401

        return True
    except Exception:
        return False


def _get_fastembed_model(model_name: str) -> Any:
    cached = _FASTEMBED_MODELS.get(model_name)
    if cached is not None:
        return cached
    from fastembed import TextEmbedding  # type: ignore[import-untyped]

    cache_dir = paths.MODELS_DIR / "fastembed"
    cache_dir.mkdir(parents=True, exist_ok=True)
    model = TextEmbedding(model_name=model_name, cache_dir=str(cache_dir))
    _FASTEMBED_MODELS[model_name] = model
    return model


def _db_path() -> Path:
    return paths.RUNTIME_DIR / "semantic_index.sqlite3"


def _pack_vector(vec: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack_vector(blob: bytes) -> List[float]:
    if not blob:
        return []
    count = len(blob) // 4
    return list(struct.unpack(f"<{count}f", blob[: count * 4]))


def _tokenize(text: str) -> List[str]:
    """提取用于本地语义哈希与关键词打分的 token（中文单/双字 + 英文小写词）。"""
    cleaned = (text or "").strip().lower()
    if not cleaned:
        return []
    tokens: List[str] = []
    for run in _CJK_RE.findall(cleaned):
        for ch in run:
            tokens.append(ch)
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])
    tokens.extend(_WORD_RE.findall(cleaned))
    return tokens


def hash_embed(text: str, dim: int = EMBEDDING_DIM) -> List[float]:
    """离线 256 维 L2 归一化特征哈希向量（100% 本地、无外部权重）。"""
    vec = [0.0] * dim
    tokens = _tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest[:4], "little")
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        # 中文双字与英文完整词权重略高，提升短语区分度
        weight = 1.5 if len(tok) >= 2 else 0.8
        vec[h % dim] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        inv = 1.0 / norm
        vec = [v * inv for v in vec]
    return vec


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _keyword_score(query: str, text: str) -> float:
    """关键词重叠得分（0..1），与向量相似度融合做混合检索。"""
    q = (query or "").strip().lower()
    t = (text or "").lower()
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    q_tokens = list(dict.fromkeys(_tokenize(q)))
    if not q_tokens:
        return 0.0
    hits = sum(1 for tok in q_tokens if tok in t)
    return hits / len(q_tokens)


def _embedding_mode() -> str:
    if os.environ.get("MW_EMBEDDING_MODEL", "").strip():
        return "remote"
    try:
        from . import engine_settings

        mode = str(engine_settings.get_settings().get("semantic_embedding_mode") or "auto")
        if mode == "auto":
            return "fastembed" if fastembed_available() else "local_hash"
        if mode == "fastembed" and not fastembed_available():
            return "local_hash"
        return mode
    except Exception:
        return "local_hash"


def _embedding_model_name() -> str:
    env_model = os.environ.get("MW_EMBEDDING_MODEL", "").strip()
    if env_model:
        return env_model
    try:
        from . import engine_settings

        return str(
            engine_settings.get_settings().get("semantic_embedding_model")
            or "BAAI/bge-small-zh-v1.5"
        )
    except Exception:
        return "BAAI/bge-small-zh-v1.5"


def _embed_text(text: str) -> List[float]:
    """根据配置生成向量；fastembed/远端未配置或调用失败时自动回退到本地哈希向量。"""
    mode = _embedding_mode()
    if mode == "fastembed":
        try:
            model = _get_fastembed_model(_embedding_model_name())
            vectors = list(model.embed([(text or "")[:2000]]))
            if vectors:
                raw = [float(x) for x in vectors[0]]
                norm = math.sqrt(sum(v * v for v in raw)) or 1.0
                return [v / norm for v in raw]
        except Exception:  # noqa: BLE001 - FastEmbed 异常自动回退离线哈希
            pass
    if mode == "remote":
        model_name = _embedding_model_name()
        try:
            import httpx

            from . import model_settings

            cfg = model_settings.get_settings() if hasattr(model_settings, "get_settings") else {}
            base_url = str(cfg.get("base_url") or os.environ.get("OPENAI_BASE_URL") or "").rstrip("/")
            api_key = str(cfg.get("api_key") or os.environ.get("OPENAI_API_KEY") or "").strip()
            if base_url and api_key:
                resp = httpx.post(
                    f"{base_url}/embeddings",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": model_name, "input": (text or "")[:6000]},
                    timeout=15.0,
                )
                if resp.status_code == 200:
                    data = resp.json().get("data") or []
                    if data and isinstance(data[0].get("embedding"), list):
                        raw = [float(x) for x in data[0]["embedding"]]
                        norm = math.sqrt(sum(v * v for v in raw)) or 1.0
                        return [v / norm for v in raw]
        except Exception:  # noqa: BLE001 - 远端向量失败自动回退离线哈希
            pass
    return hash_embed(text, EMBEDDING_DIM)


def _connect() -> Tuple[sqlite3.Connection, bool]:
    """打开语义索引数据库并尝试加载 sqlite-vec 扩展。"""
    db_file = _db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=15.0)
    conn.row_factory = sqlite3.Row
    vec_loaded = False
    if _sqlite_vec is not None and hasattr(conn, "enable_load_extension"):
        try:
            conn.enable_load_extension(True)
            _sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            vec_loaded = True
        except Exception:  # noqa: BLE001 - 平台无法加载原生扩展时自动降级
            try:
                conn.enable_load_extension(False)
            except Exception:
                pass
            vec_loaded = False
    _ensure_schema(conn, vec_loaded)
    return conn, vec_loaded


def _ensure_schema(conn: sqlite3.Connection, vec_loaded: bool) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS docs (
            doc_id TEXT PRIMARY KEY,
            source TEXT NOT NULL DEFAULT '',
            platform TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            author TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            text_content TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]',
            file_path TEXT NOT NULL DEFAULT '',
            fingerprint TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_docs_source ON docs(source)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_docs_platform ON docs(platform)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    if vec_loaded:
        conn.execute(
            f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS doc_vectors
            USING vec0(doc_id TEXT PRIMARY KEY, embedding float[{EMBEDDING_DIM}])
            """
        )
    else:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS doc_vectors_json (
                doc_id TEXT PRIMARY KEY,
                embedding TEXT NOT NULL
            )
            """
        )
    conn.commit()


def _get_meta_dim(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'dim'").fetchone()
        if row:
            val = int(row[0])
            if val > 0:
                return val
    except Exception:
        pass
    return EMBEDDING_DIM


def _ensure_vec_dim(conn: sqlite3.Connection, dim: int) -> None:
    """当向量维度变化（如 256 哈希 → 512 FastEmbed）时自动重建 vec0 虚拟表。"""
    current = _get_meta_dim(conn)
    if current == dim:
        return
    conn.execute("DROP TABLE IF EXISTS doc_vectors")
    conn.execute(
        f"""
        CREATE VIRTUAL TABLE doc_vectors
        USING vec0(doc_id TEXT PRIMARY KEY, embedding float[{dim}])
        """
    )
    conn.execute(
        "INSERT INTO meta (key, value) VALUES ('dim', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(dim),),
    )


def _read_adjacent_transcript(file_path_str: str) -> str:
    """读取媒体文件旁挂的 .txt / .srt 逐字稿（最多 4000 字）。"""
    if not file_path_str:
        return ""
    try:
        media_path = Path(file_path_str)
    except Exception:
        return ""
    candidates = [media_path.with_suffix(".txt")]
    for lang in ("zh", "en", ""):
        suffix = f".{lang}.srt" if lang else ".srt"
        candidates.append(media_path.with_name(media_path.stem + suffix))
    for cand in candidates:
        try:
            if cand.is_file():
                text = cand.read_text(encoding="utf-8", errors="ignore").strip()
                if text:
                    return text[:_MAX_TRANSCRIPT_CHARS]
        except OSError:
            continue
    return ""


def _normalize_doc(item: Dict[str, Any], *, include_ocr: bool = False) -> Optional[Dict[str, Any]]:
    source = str(item.get("source") or "material").strip().lower()
    platform = str(item.get("platform") or "").strip().lower()
    raw_id = str(item.get("id") or item.get("doc_id") or "").strip()
    if not raw_id:
        return None
    doc_id = raw_id if ":" in raw_id else f"{source}:{platform}:{raw_id}"
    title = str(item.get("title") or "").strip()
    author = str(item.get("author") or item.get("nickname") or "").strip()
    url = str(item.get("url") or "").strip()
    raw_tags = item.get("tags") or []
    if isinstance(raw_tags, str):
        tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    elif isinstance(raw_tags, Iterable):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        tags = []

    file_path = str(item.get("file_path") or item.get("local_path") or "").strip()
    parts: List[str] = []
    for field in ("title", "desc", "content", "hook", "primary", "text_content", "transcript"):
        val = str(item.get(field) or "").strip()
        if val:
            parts.append(val)
    if tags:
        parts.append(" ".join(tags))
    if file_path and not item.get("transcript"):
        adj = _read_adjacent_transcript(file_path)
        if adj:
            parts.append(adj)
    if include_ocr:
        from . import image_ocr

        if image_ocr.ocr_available():
            image_candidates: List[str] = []
            raw_images = item.get("image_paths")
            if isinstance(raw_images, list):
                image_candidates.extend(str(p) for p in raw_images if p)
            if file_path and Path(file_path).suffix.lower() in image_ocr.IMAGE_SUFFIXES:
                image_candidates.append(file_path)
            if image_candidates:
                ocr_text = image_ocr.extract_images_text(image_candidates)
                if ocr_text:
                    parts.append(ocr_text)
    text_content = "\n".join(dict.fromkeys(parts))[:8000]
    fingerprint = hashlib.sha1(
        f"{source}|{platform}|{title}|{author}|{url}|{','.join(tags)}|{text_content}".encode("utf-8")
    ).hexdigest()
    return {
        "doc_id": doc_id,
        "source": source,
        "platform": platform,
        "title": title,
        "author": author,
        "url": url,
        "text_content": text_content,
        "tags": json.dumps(tags, ensure_ascii=False),
        "file_path": file_path,
        "fingerprint": fingerprint,
    }


def _collect_default_items() -> List[Dict[str, Any]]:
    """从素材库与知识库收集待索引条目。"""
    collected: List[Dict[str, Any]] = []
    try:
        from ..routers.library import collect_materials

        raw = collect_materials()
        materials = raw.get("items") if isinstance(raw, dict) else raw
        if isinstance(materials, list):
            for row in materials:
                if isinstance(row, dict):
                    collected.append(row)
    except Exception:  # noqa: BLE001 - 收集素材库异常时继续索引知识库
        pass

    try:
        from . import knowledge_store

        for creator in knowledge_store.list_creators():
            platform = str(creator.get("platform") or "")
            creator_id = str(creator.get("creator_id") or "")
            author = str(creator.get("nickname") or creator.get("name") or creator_id)
            cards = knowledge_store.load_cards(platform, creator_id) or {}
            works = knowledge_store.load_works(platform, creator_id) or {}
            for cid, card in cards.items():
                if not isinstance(card, dict):
                    continue
                work = works.get(cid) if isinstance(works, dict) else {}
                work = work if isinstance(work, dict) else {}
                collected.append(
                    {
                        "id": f"kb:{platform}:{creator_id}:{cid}",
                        "source": "knowledge",
                        "platform": platform,
                        "title": work.get("title") or card.get("title") or "",
                        "author": author,
                        "url": work.get("url") or "",
                        "desc": work.get("desc") or "",
                        "hook": card.get("hook") or "",
                        "primary": card.get("primary") or "",
                        "tags": list(card.get("tags") or []) + list(work.get("tags") or []),
                    }
                )
    except Exception:  # noqa: BLE001 - 知识库为空或异常时跳过
        pass
    return collected


def sync_index(
    items: Optional[List[Dict[str, Any]]] = None,
    *,
    force: bool = False,
    include_ocr: bool = False,
) -> Dict[str, Any]:
    """增量同步本地语义向量索引。"""
    source_items = _collect_default_items() if items is None else items
    normalized: Dict[str, Dict[str, Any]] = {}
    for item in source_items:
        doc = _normalize_doc(item, include_ocr=include_ocr)
        if doc is not None:
            normalized[doc["doc_id"]] = doc

    with _LOCK:
        conn, vec_loaded = _connect()
        try:
            existing: Dict[str, str] = {}
            if not force:
                for row in conn.execute("SELECT doc_id, fingerprint FROM docs"):
                    existing[row["doc_id"]] = row["fingerprint"]

            now = time.time()
            added_or_updated = 0
            for doc_id, doc in normalized.items():
                if not force and existing.get(doc_id) == doc["fingerprint"]:
                    continue
                vec = _embed_text(f"{doc['title']}\n{doc['author']}\n{doc['text_content']}")
                conn.execute(
                    """
                    INSERT INTO docs (
                        doc_id, source, platform, title, author, url,
                        text_content, tags, file_path, fingerprint, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(doc_id) DO UPDATE SET
                        source=excluded.source,
                        platform=excluded.platform,
                        title=excluded.title,
                        author=excluded.author,
                        url=excluded.url,
                        text_content=excluded.text_content,
                        tags=excluded.tags,
                        file_path=excluded.file_path,
                        fingerprint=excluded.fingerprint,
                        updated_at=excluded.updated_at
                    """,
                    (
                        doc["doc_id"],
                        doc["source"],
                        doc["platform"],
                        doc["title"],
                        doc["author"],
                        doc["url"],
                        doc["text_content"],
                        doc["tags"],
                        doc["file_path"],
                        doc["fingerprint"],
                        now,
                    ),
                )
                if vec_loaded:
                    _ensure_vec_dim(conn, len(vec))
                    conn.execute("DELETE FROM doc_vectors WHERE doc_id = ?", (doc_id,))
                    conn.execute(
                        "INSERT INTO doc_vectors (doc_id, embedding) VALUES (?, ?)",
                        (doc_id, _pack_vector(vec)),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO doc_vectors_json (doc_id, embedding) VALUES (?, ?)
                        ON CONFLICT(doc_id) DO UPDATE SET embedding=excluded.embedding
                        """,
                        (doc_id, json.dumps(vec)),
                    )
                added_or_updated += 1

            stale_ids = [
                row["doc_id"]
                for row in conn.execute("SELECT doc_id FROM docs")
                if row["doc_id"] not in normalized
            ]
            for stale in stale_ids:
                conn.execute("DELETE FROM docs WHERE doc_id = ?", (stale,))
                if vec_loaded:
                    conn.execute("DELETE FROM doc_vectors WHERE doc_id = ?", (stale,))
                else:
                    conn.execute("DELETE FROM doc_vectors_json WHERE doc_id = ?", (stale,))

            conn.commit()
            total = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            try:
                from .event_bus import event_bus

                event_bus.publish(
                    "semantic.updated",
                    {"indexed_count": int(total), "updated_count": added_or_updated},
                )
            except Exception:
                pass
            return {
                "sqlite_vec_available": vec_loaded,
                "embedding_mode": _embedding_mode(),
                "indexed_count": int(total),
                "updated_count": added_or_updated,
                "deleted_count": len(stale_ids),
            }
        finally:
            conn.close()


def _make_snippet(text: str, query: str, max_len: int = 180) -> str:
    body = " ".join((text or "").split())
    if len(body) <= max_len:
        return body
    q = (query or "").strip().lower()
    idx = body.lower().find(q) if q else -1
    if idx < 0:
        return body[:max_len] + "…"
    start = max(0, idx - 40)
    end = min(len(body), idx + len(q) + 120)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(body) else ""
    return f"{prefix}{body[start:end]}{suffix}"


def search(
    query: str,
    *,
    source: str = "",
    platform: str = "",
    limit: int = 20,
    auto_sync: bool = True,
) -> List[Dict[str, Any]]:
    """混合检索：向量相似度（0.65）+ 关键词重叠（0.35）。"""
    q = (query or "").strip()
    if not q:
        return []
    limit = max(1, min(int(limit or 20), 100))
    source_filter = (source or "").strip().lower()
    platform_filter = (platform or "").strip().lower()

    if auto_sync:
        st = status()
        if st["indexed_count"] == 0:
            sync_index()

    q_vec = _embed_text(q)
    with _LOCK:
        conn, vec_loaded = _connect()
        try:
            doc_count = int(conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0])
            if doc_count == 0:
                return []

            vec_scores: Dict[str, float] = {}
            if vec_loaded:
                stored_dim = _get_meta_dim(conn)
                if len(q_vec) == stored_dim:
                    k = min(doc_count, max(limit * 4, 64))
                    rows = conn.execute(
                        """
                        SELECT doc_id, distance
                        FROM doc_vectors
                        WHERE embedding MATCH ? AND k = ?
                        ORDER BY distance
                        """,
                        (_pack_vector(q_vec), k),
                    ).fetchall()
                    for row in rows:
                        dist = float(row["distance"])
                        # vec0 默认 L2 距离；对单位向量 sim ≈ 1 - d² / 2
                        sim = max(0.0, min(1.0, 1.0 - (dist * dist) / 2.0))
                        vec_scores[str(row["doc_id"])] = sim
            else:
                for row in conn.execute("SELECT doc_id, embedding FROM doc_vectors_json"):
                    try:
                        vec = json.loads(row["embedding"])
                    except Exception:
                        continue
                    sim = max(0.0, _cosine_similarity(q_vec, vec))
                    vec_scores[str(row["doc_id"])] = sim

            where_clauses: List[str] = []
            params: List[Any] = []
            if source_filter and source_filter != "all":
                where_clauses.append("source = ?")
                params.append(source_filter)
            if platform_filter and platform_filter != "all":
                where_clauses.append("platform = ?")
                params.append(platform_filter)
            sql = "SELECT * FROM docs"
            if where_clauses:
                sql += " WHERE " + " AND ".join(where_clauses)

            ranked: List[Dict[str, Any]] = []
            for row in conn.execute(sql, params):
                doc_id = str(row["doc_id"])
                haystack = f"{row['title']}\n{row['author']}\n{row['text_content']}"
                v_score = vec_scores.get(doc_id, 0.0)
                k_score = _keyword_score(q, haystack)
                score = round(0.65 * v_score + 0.35 * k_score, 4)
                if score <= 0.0:
                    continue
                try:
                    tags = json.loads(row["tags"] or "[]")
                except Exception:
                    tags = []
                ranked.append(
                    {
                        "doc_id": doc_id,
                        "source": row["source"],
                        "platform": row["platform"],
                        "title": row["title"],
                        "author": row["author"],
                        "url": row["url"],
                        "tags": tags,
                        "file_path": row["file_path"],
                        "score": score,
                        "vec_score": round(v_score, 4),
                        "keyword_score": round(k_score, 4),
                        "snippet": _make_snippet(row["text_content"], q),
                    }
                )
            ranked.sort(key=lambda item: item["score"], reverse=True)
            return ranked[:limit]
        finally:
            conn.close()


def status() -> Dict[str, Any]:
    from . import image_ocr

    with _LOCK:
        conn, vec_loaded = _connect()
        try:
            count = int(conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0])
            active_dim = _get_meta_dim(conn)
        finally:
            conn.close()
    return {
        "sqlite_vec_available": vec_loaded,
        "fastembed_available": fastembed_available(),
        "ocr_available": image_ocr.ocr_available(),
        "indexed_count": count,
        "embedding_mode": _embedding_mode(),
        "embedding_model": _embedding_model_name(),
        "dim": active_dim,
        "db_path": str(_db_path()),
    }
