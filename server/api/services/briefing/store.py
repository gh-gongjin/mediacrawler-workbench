# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 简报存储层（跟随 ``paths.RUNTIME_DIR / 'briefing'``）。

- ``sources.json``：信源清单（国内社媒优先 + 海外源），原子写入
- ``profiles.json``：主题档案（评分规则、阈值、配额、定时计划）
- ``channels.json``：推送渠道（飞书 / 钉钉 / 企业微信 Webhook）
- ``briefing.db``：SQLite (WAL) 存储流水线运行记录、审计明细、历史简报、
  去重指纹与用户反馈。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import paths

_LOCK = threading.RLock()
_DB_INITIALIZED_PATH: Optional[str] = None

VALID_SOURCE_TYPES = {
    "shiliu_hot",
    "shiliu_kb",
    "shiliu_radar",
    "rss",
    "hackernews",
    "github",
    "telegram",
    "reddit",
}
VALID_CHANNEL_TYPES = {"feishu", "dingtalk", "wecom"}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today_str() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d")


def briefing_dir() -> Path:
    return paths.RUNTIME_DIR / "briefing"


def briefings_md_dir() -> Path:
    return briefing_dir() / "briefings"


def briefings_audio_dir() -> Path:
    return briefing_dir() / "audio"


def audio_file_path(briefing_id: str) -> Path:
    return briefings_audio_dir() / f"{briefing_id}.mp3"


def audio_meta_path(briefing_id: str) -> Path:
    return briefings_audio_dir() / f"{briefing_id}.json"


def briefings_poster_dir() -> Path:
    return briefing_dir() / "posters"


def poster_file_path(briefing_id: str) -> Path:
    return briefings_poster_dir() / f"{briefing_id}.png"


def briefings_video_dir() -> Path:
    return Path(paths.DATA_DIR) / "briefing_videos"


def video_file_path(briefing_id: str) -> Path:
    return briefings_video_dir() / f"{briefing_id}.mp4"


def cover_file_path(briefing_id: str) -> Path:
    return briefings_video_dir() / f"{briefing_id}.cover.png"


def video_meta_path(briefing_id: str) -> Path:
    return briefings_video_dir() / f"{briefing_id}.json"


def _sources_path() -> Path:
    return briefing_dir() / "sources.json"


def _profiles_path() -> Path:
    return briefing_dir() / "profiles.json"


def _channels_path() -> Path:
    return briefing_dir() / "channels.json"


def _db_path() -> Path:
    return briefing_dir() / "briefing.db"


# ------------------------------------------------------------------ defaults


def default_sources() -> List[Dict[str, Any]]:
    now = now_iso()
    return [
        # ---- 国内社媒优先 ----
        {
            "id": "shiliu_hot_wb",
            "name": "微博热搜榜",
            "type": "shiliu_hot",
            "region": "domestic",
            "enabled": True,
            "config": {"platform": "wb", "limit": 25},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "shiliu_hot_dy",
            "name": "抖音热点榜",
            "type": "shiliu_hot",
            "region": "domestic",
            "enabled": True,
            "config": {"platform": "dy", "limit": 25},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "shiliu_hot_zhihu",
            "name": "知乎热榜",
            "type": "shiliu_hot",
            "region": "domestic",
            "enabled": True,
            "config": {"platform": "zhihu", "limit": 25},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "shiliu_hot_bili",
            "name": "B站热门榜",
            "type": "shiliu_hot",
            "region": "domestic",
            "enabled": True,
            "config": {"platform": "bili", "limit": 25},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "shiliu_hot_tt",
            "name": "今日头条热榜",
            "type": "shiliu_hot",
            "region": "domestic",
            "enabled": True,
            "config": {"platform": "tt", "limit": 25},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "shiliu_hot_tieba",
            "name": "百度贴吧热议",
            "type": "shiliu_hot",
            "region": "domestic",
            "enabled": False,
            "config": {"platform": "tieba", "limit": 20},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "shiliu_kb_works",
            "name": "知识库订阅博主动态",
            "type": "shiliu_kb",
            "region": "domestic",
            "enabled": True,
            "config": {"limit": 30},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "shiliu_radar_feed",
            "name": "拾流关键词雷达命中",
            "type": "shiliu_radar",
            "region": "domestic",
            "enabled": True,
            "config": {"limit": 30},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "rss_36kr",
            "name": "36氪快讯",
            "type": "rss",
            "region": "domestic",
            "enabled": True,
            "config": {"url": "https://36kr.com/feed", "limit": 20},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "rss_sspai",
            "name": "少数派",
            "type": "rss",
            "region": "domestic",
            "enabled": True,
            "config": {"url": "https://sspai.com/feed", "limit": 15},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        # ---- 海外扩展源 ----
        {
            "id": "hn_top",
            "name": "Hacker News 热门",
            "type": "hackernews",
            "region": "overseas",
            "enabled": True,
            "config": {"limit": 20},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "shiliu_hot_rdt",
            "name": "Reddit 热门",
            "type": "shiliu_hot",
            "region": "overseas",
            "enabled": False,
            "config": {"platform": "rdt", "limit": 20},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "gh_releases_example",
            "name": "GitHub Releases 示例",
            "type": "github",
            "region": "overseas",
            "enabled": False,
            "config": {"repo": "anthropics/claude-code", "limit": 5},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "reddit_localllama",
            "name": "Reddit r/LocalLLaMA",
            "type": "reddit",
            "region": "overseas",
            "enabled": False,
            "config": {"subreddit": "LocalLLaMA", "limit": 15},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
        {
            "id": "tg_example",
            "name": "Telegram 频道示例 (durov)",
            "type": "telegram",
            "region": "overseas",
            "enabled": False,
            "config": {"channel": "durov", "limit": 15},
            "last_status": "idle",
            "last_count": 0,
            "last_error": "",
            "last_fetched_at": "",
            "created_at": now,
        },
    ]


def default_profiles() -> List[Dict[str, Any]]:
    now = now_iso()
    return [
        {
            "id": "domestic_hot",
            "name": "全网热点与自媒体选题",
            "description": "聚合微博、抖音、知乎、B站、头条与知识库博主最新动态，提炼高传播价值热点与选题切入点。",
            "region": "domestic",
            "source_ids": [
                "shiliu_hot_wb",
                "shiliu_hot_dy",
                "shiliu_hot_zhihu",
                "shiliu_hot_bili",
                "shiliu_hot_tt",
                "shiliu_kb_works",
                "rss_36kr",
                "rss_sspai",
            ],
            "editorial_prompt": (
                "你是资深中文内容主编。重点筛选具有讨论热度、情绪共鸣、行业趋势或知识增量的话题，"
                "过滤纯娱乐八卦、低质标题党和无信息增量的口水新闻。"
                "对每条入选热点给出可落地的「自媒体选题/内容切入角度」。"
            ),
            "blocked_keywords": ["抽奖", "互关", "代购", "广告"],
            "min_score": 6.5,
            "max_items": 12,
            "dedupe_window_hours": 48,
            "language": "zh",
            "enable_enrich": True,
            "score_model_id": "",
            "compose_model_id": "",
            "channel_ids": [],
            "schedule_enabled": False,
            "schedule_time": "08:30",
            "schedule_days": "daily",
            "last_scheduled_date": "",
            "is_default": True,
            "created_at": now,
            "updated_at": now,
        },
        {
            "id": "ai_tech",
            "name": "AI 与前沿科技雷达",
            "description": "融合知乎、B站、36氪、少数派与 Hacker News，关注大模型、工具链与工程实践。",
            "region": "all",
            "source_ids": [
                "shiliu_hot_zhihu",
                "shiliu_hot_bili",
                "rss_36kr",
                "rss_sspai",
                "hn_top",
            ],
            "editorial_prompt": (
                "你是科技与 AI 领域技术编辑。优先关注模型发布、开源项目、工程实践、效率工具、"
                "算力与产品商业化突破，过滤泛泛而谈的焦虑营销。"
                "总结要突出技术要点、实际影响与可复用的行动建议。"
            ),
            "blocked_keywords": [],
            "min_score": 7.0,
            "max_items": 10,
            "dedupe_window_hours": 48,
            "language": "zh",
            "enable_enrich": True,
            "score_model_id": "",
            "compose_model_id": "",
            "channel_ids": [],
            "schedule_enabled": False,
            "schedule_time": "09:00",
            "schedule_days": "daily",
            "last_scheduled_date": "",
            "is_default": False,
            "created_at": now,
            "updated_at": now,
        },
        {
            "id": "biz_finance",
            "name": "商业与财经快报",
            "description": "聚焦微博、头条、知乎、36氪中的商业趋势、产业政策与消费洞察。",
            "region": "domestic",
            "source_ids": [
                "shiliu_hot_wb",
                "shiliu_hot_tt",
                "shiliu_hot_zhihu",
                "rss_36kr",
            ],
            "editorial_prompt": (
                "你是商业财经观察员。重点筛选宏观政策、上市公司动态、行业洗牌、消费趋势与投融资事件，"
                "给出客观影响评估与值得关注的后续信号。"
            ),
            "blocked_keywords": [],
            "min_score": 7.0,
            "max_items": 10,
            "dedupe_window_hours": 48,
            "language": "zh",
            "enable_enrich": True,
            "score_model_id": "",
            "compose_model_id": "",
            "channel_ids": [],
            "schedule_enabled": False,
            "schedule_time": "08:00",
            "schedule_days": "daily",
            "last_scheduled_date": "",
            "is_default": False,
            "created_at": now,
            "updated_at": now,
        },
    ]


# ------------------------------------------------------------------ JSON IO


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ------------------------------------------------------------------ SQLite


def _connect() -> sqlite3.Connection:
    global _DB_INITIALIZED_PATH
    db_file = _db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    db_key = str(db_file.resolve())
    if _DB_INITIALIZED_PATH != db_key:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                profile_name TEXT NOT NULL,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0,
                stage_detail TEXT NOT NULL DEFAULT '',
                stats_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS audit_items (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                region TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '',
                published_at TEXT NOT NULL DEFAULT '',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                fingerprint TEXT NOT NULL,
                score REAL,
                decision TEXT NOT NULL DEFAULT 'pending',
                reason TEXT NOT NULL DEFAULT '',
                cluster_key TEXT NOT NULL DEFAULT '',
                merged_sources_json TEXT NOT NULL DEFAULT '[]',
                enriched_text TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_items(run_id);
            CREATE INDEX IF NOT EXISTS idx_audit_decision ON audit_items(run_id, decision);

            CREATE TABLE IF NOT EXISTS briefings (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                profile_name TEXT NOT NULL,
                date_str TEXT NOT NULL,
                title TEXT NOT NULL,
                overview TEXT NOT NULL DEFAULT '',
                items_json TEXT NOT NULL DEFAULT '[]',
                markdown TEXT NOT NULL DEFAULT '',
                language TEXT NOT NULL DEFAULT 'zh',
                item_count INTEGER NOT NULL DEFAULT 0,
                pushed_channels_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_briefings_created ON briefings(created_at DESC);

            CREATE TABLE IF NOT EXISTS seen_fingerprints (
                fingerprint TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS feedback (
                id TEXT PRIMARY KEY,
                briefing_id TEXT NOT NULL DEFAULT '',
                item_fingerprint TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback(created_at DESC);
            """
        )
        # 安全增量迁移：为旧版 feedback 表补充 profile_id 与 source_name 字段
        fb_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(feedback)").fetchall()}
        if "profile_id" not in fb_cols:
            conn.execute("ALTER TABLE feedback ADD COLUMN profile_id TEXT NOT NULL DEFAULT ''")
        if "source_name" not in fb_cols:
            conn.execute("ALTER TABLE feedback ADD COLUMN source_name TEXT NOT NULL DEFAULT ''")
        conn.commit()
        _DB_INITIALIZED_PATH = db_key
    return conn


def _loads(raw: Any, default: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(str(raw or ""))
    except (TypeError, ValueError, json.JSONDecodeError):
        return default


# ------------------------------------------------------------------ sources


def list_sources() -> List[Dict[str, Any]]:
    with _LOCK:
        path = _sources_path()
        if not path.exists():
            items = default_sources()
            _write_json(path, items)
            return items
        data = _read_json(path, [])
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict) and item.get("id")]


def get_source(source_id: str) -> Optional[Dict[str, Any]]:
    return next((s for s in list_sources() if s.get("id") == source_id), None)


def create_source(payload: Dict[str, Any]) -> Dict[str, Any]:
    stype = str(payload.get("type") or "").strip().lower()
    if stype not in VALID_SOURCE_TYPES:
        raise ValueError(f"不支持的信源类型：{stype}")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("信源名称不能为空")
    region = str(payload.get("region") or ("overseas" if stype in ("hackernews", "github") else "domestic")).strip().lower()
    if region not in ("domestic", "overseas"):
        region = "domestic"
    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    if stype == "rss" and not str(config.get("url") or "").strip():
        raise ValueError("RSS 信源必须提供 url")
    if stype == "shiliu_hot" and not str(config.get("platform") or "").strip():
        raise ValueError("拾流热榜信源必须指定 platform")
    if stype == "github" and not str(config.get("repo") or "").strip():
        raise ValueError("GitHub Releases 信源必须指定 repo（如 owner/name）")
    if stype == "telegram" and not str(config.get("channel") or "").strip():
        raise ValueError("Telegram 频道信源必须指定 channel 用户名")
    if stype == "reddit" and not str(config.get("subreddit") or "").strip():
        raise ValueError("Reddit 信源必须指定 subreddit 名称")

    source_id = str(payload.get("id") or f"src_{uuid.uuid4().hex[:10]}").strip()
    item: Dict[str, Any] = {
        "id": source_id,
        "name": name[:80],
        "type": stype,
        "region": region,
        "enabled": bool(payload.get("enabled", True)),
        "config": dict(config),
        "last_status": "idle",
        "last_count": 0,
        "last_error": "",
        "last_fetched_at": "",
        "created_at": now_iso(),
    }
    with _LOCK:
        items = list_sources()
        if any(s.get("id") == source_id for s in items):
            item["id"] = f"src_{uuid.uuid4().hex[:10]}"
        items.append(item)
        _write_json(_sources_path(), items)
    return item


def update_source(source_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with _LOCK:
        items = list_sources()
        for item in items:
            if item.get("id") != source_id:
                continue
            if "name" in patch and str(patch["name"] or "").strip():
                item["name"] = str(patch["name"]).strip()[:80]
            if "region" in patch and patch["region"] in ("domestic", "overseas"):
                item["region"] = patch["region"]
            if "enabled" in patch and patch["enabled"] is not None:
                item["enabled"] = bool(patch["enabled"])
            if "config" in patch and isinstance(patch["config"], dict):
                item["config"] = {**(item.get("config") or {}), **patch["config"]}
            for health_key in ("last_status", "last_count", "last_error", "last_fetched_at"):
                if health_key in patch and patch[health_key] is not None:
                    item[health_key] = patch[health_key]
            _write_json(_sources_path(), items)
            return dict(item)
    return None


def delete_source(source_id: str) -> bool:
    with _LOCK:
        items = list_sources()
        remaining = [s for s in items if s.get("id") != source_id]
        if len(remaining) == len(items):
            return False
        _write_json(_sources_path(), remaining)
    return True


def record_source_health(source_id: str, ok: bool, count: int, error: str = "") -> None:
    update_source(
        source_id,
        {
            "last_status": "ok" if ok else "error",
            "last_count": max(0, int(count)),
            "last_error": str(error or "")[:300],
            "last_fetched_at": now_iso(),
        },
    )


# ------------------------------------------------------------------ profiles


def list_profiles() -> List[Dict[str, Any]]:
    with _LOCK:
        path = _profiles_path()
        if not path.exists():
            items = default_profiles()
            _write_json(path, items)
            return items
        data = _read_json(path, [])
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict) and item.get("id")]


def get_profile(profile_id: str) -> Optional[Dict[str, Any]]:
    return next((p for p in list_profiles() if p.get("id") == profile_id), None)


VALID_SCHEDULE_DAYS = {"daily", "weekdays", "weekly_mon"}


def _norm_schedule_days(value: Any) -> str:
    val = str(value or "daily").strip().lower()
    return val if val in VALID_SCHEDULE_DAYS else "daily"


def create_profile(payload: Dict[str, Any]) -> Dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("档案名称不能为空")
    profile_id = str(payload.get("id") or f"prof_{uuid.uuid4().hex[:8]}").strip()
    now = now_iso()
    item: Dict[str, Any] = {
        "id": profile_id,
        "name": name[:60],
        "description": str(payload.get("description") or "").strip()[:240],
        "region": str(payload.get("region") or "domestic"),
        "source_ids": [str(s) for s in (payload.get("source_ids") or []) if str(s).strip()],
        "editorial_prompt": str(payload.get("editorial_prompt") or "").strip()[:2000],
        "blocked_keywords": [str(k).strip() for k in (payload.get("blocked_keywords") or []) if str(k).strip()],
        "min_score": max(0.0, min(10.0, float(payload.get("min_score", 6.5)))),
        "max_items": max(1, min(40, int(payload.get("max_items", 12)))),
        "dedupe_window_hours": max(0, min(720, int(payload.get("dedupe_window_hours", 48)))),
        "language": payload.get("language") if payload.get("language") in ("zh", "en", "bilingual") else "zh",
        "enable_enrich": bool(payload.get("enable_enrich", True)),
        "score_model_id": str(payload.get("score_model_id") or "").strip(),
        "compose_model_id": str(payload.get("compose_model_id") or "").strip(),
        "channel_ids": [str(c) for c in (payload.get("channel_ids") or []) if str(c).strip()],
        "schedule_enabled": bool(payload.get("schedule_enabled", False)),
        "schedule_time": str(payload.get("schedule_time") or "08:30").strip()[:5],
        "schedule_days": _norm_schedule_days(payload.get("schedule_days")),
        "last_scheduled_date": "",
        "is_default": bool(payload.get("is_default", False)),
        "created_at": now,
        "updated_at": now,
    }
    with _LOCK:
        items = list_profiles()
        if any(p.get("id") == profile_id for p in items):
            item["id"] = f"prof_{uuid.uuid4().hex[:8]}"
        if item["is_default"]:
            for existing in items:
                existing["is_default"] = False
        items.append(item)
        _write_json(_profiles_path(), items)
    return item


def update_profile(profile_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with _LOCK:
        items = list_profiles()
        for item in items:
            if item.get("id") != profile_id:
                continue
            if "name" in patch and str(patch["name"] or "").strip():
                item["name"] = str(patch["name"]).strip()[:60]
            if "description" in patch and patch["description"] is not None:
                item["description"] = str(patch["description"]).strip()[:240]
            if "region" in patch and patch["region"] in ("domestic", "overseas", "all"):
                item["region"] = patch["region"]
            if "source_ids" in patch and isinstance(patch["source_ids"], list):
                item["source_ids"] = [str(s) for s in patch["source_ids"] if str(s).strip()]
            if "editorial_prompt" in patch and patch["editorial_prompt"] is not None:
                item["editorial_prompt"] = str(patch["editorial_prompt"]).strip()[:2000]
            if "blocked_keywords" in patch and isinstance(patch["blocked_keywords"], list):
                item["blocked_keywords"] = [str(k).strip() for k in patch["blocked_keywords"] if str(k).strip()]
            if "min_score" in patch and patch["min_score"] is not None:
                item["min_score"] = max(0.0, min(10.0, float(patch["min_score"])))
            if "max_items" in patch and patch["max_items"] is not None:
                item["max_items"] = max(1, min(40, int(patch["max_items"])))
            if "dedupe_window_hours" in patch and patch["dedupe_window_hours"] is not None:
                item["dedupe_window_hours"] = max(0, min(720, int(patch["dedupe_window_hours"])))
            if "language" in patch and patch["language"] in ("zh", "en", "bilingual"):
                item["language"] = patch["language"]
            if "enable_enrich" in patch and patch["enable_enrich"] is not None:
                item["enable_enrich"] = bool(patch["enable_enrich"])
            if "score_model_id" in patch and patch["score_model_id"] is not None:
                val = str(patch["score_model_id"]).strip()
                item["score_model_id"] = "" if val == "default" else val
            if "compose_model_id" in patch and patch["compose_model_id"] is not None:
                val = str(patch["compose_model_id"]).strip()
                item["compose_model_id"] = "" if val == "default" else val
            if "channel_ids" in patch and isinstance(patch["channel_ids"], list):
                item["channel_ids"] = [str(c) for c in patch["channel_ids"] if str(c).strip()]
            if "schedule_enabled" in patch and patch["schedule_enabled"] is not None:
                item["schedule_enabled"] = bool(patch["schedule_enabled"])
            if "schedule_time" in patch and patch["schedule_time"] is not None:
                item["schedule_time"] = str(patch["schedule_time"]).strip()[:5]
            if "schedule_days" in patch and patch["schedule_days"] is not None:
                item["schedule_days"] = _norm_schedule_days(patch["schedule_days"])
            if "last_scheduled_date" in patch and patch["last_scheduled_date"] is not None:
                item["last_scheduled_date"] = str(patch["last_scheduled_date"]).strip()
            if patch.get("is_default") is True:
                for other in items:
                    other["is_default"] = other.get("id") == profile_id
            item["updated_at"] = now_iso()
            _write_json(_profiles_path(), items)
            return dict(item)
    return None


def delete_profile(profile_id: str) -> bool:
    with _LOCK:
        items = list_profiles()
        remaining = [p for p in items if p.get("id") != profile_id]
        if len(remaining) == len(items):
            return False
        _write_json(_profiles_path(), remaining)
    return True


def parse_imported_profile(raw_text: str) -> Dict[str, Any]:
    """兼容导入 JSON 档案或 Horizon 风格 Markdown 档案。"""
    import re

    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("导入内容不能为空")

    # 1. JSON 格式
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON 格式错误：{exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON 必须是一个对象")
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("JSON 档案缺少 name 字段")
        return {
            "name": name[:60],
            "description": str(data.get("description") or "")[:240],
            "region": data.get("region") if data.get("region") in ("domestic", "overseas", "all") else "domestic",
            "source_ids": list(data.get("source_ids") or []),
            "editorial_prompt": str(data.get("editorial_prompt") or "")[:2000],
            "blocked_keywords": list(data.get("blocked_keywords") or []),
            "min_score": float(data.get("min_score", 6.5)),
            "max_items": int(data.get("max_items", 12)),
            "language": data.get("language") if data.get("language") in ("zh", "en", "bilingual") else "zh",
            "enable_enrich": bool(data.get("enable_enrich", True)),
            "schedule_time": str(data.get("schedule_time") or "08:30")[:5],
            "schedule_days": _norm_schedule_days(data.get("schedule_days")),
        }

    # 2. Horizon 风格 Markdown 档案
    lines = text.splitlines()
    name = "导入主题档案"
    description = ""
    min_score = 6.5
    max_items = 12
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# ") and name == "导入主题档案":
            name = stripped[2:].strip()[:60]
        elif not description and stripped and not stripped.startswith(("#", "-", "*", ">", "---")):
            if ":" not in stripped[:16]:
                description = stripped[:200]
        m_score = re.search(r"min_score\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)", stripped, re.IGNORECASE)
        if m_score:
            min_score = max(0.0, min(10.0, float(m_score.group(1))))
        m_max = re.search(r"max_items\s*[:：]\s*([0-9]+)", stripped, re.IGNORECASE)
        if m_max:
            max_items = max(1, min(40, int(m_max.group(1))))

    return {
        "name": name,
        "description": description or "从 Markdown 档案导入",
        "region": "all",
        "source_ids": [s["id"] for s in list_sources() if s.get("enabled", True)],
        "editorial_prompt": text[:2000],
        "blocked_keywords": [],
        "min_score": min_score,
        "max_items": max_items,
        "language": "zh",
        "enable_enrich": True,
    }


# ------------------------------------------------------------------ channels


def list_channels() -> List[Dict[str, Any]]:
    with _LOCK:
        path = _channels_path()
        if not path.exists():
            return []
        data = _read_json(path, [])
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict) and item.get("id")]


def get_channel(channel_id: str) -> Optional[Dict[str, Any]]:
    return next((c for c in list_channels() if c.get("id") == channel_id), None)


def create_channel(payload: Dict[str, Any]) -> Dict[str, Any]:
    ctype = str(payload.get("type") or "").strip().lower()
    if ctype not in VALID_CHANNEL_TYPES:
        raise ValueError("推送渠道类型仅支持 feishu / dingtalk / wecom")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("渠道名称不能为空")
    webhook_url = str(payload.get("webhook_url") or "").strip()
    if not webhook_url.startswith(("http://", "https://")):
        raise ValueError("Webhook 地址必须以 http:// 或 https:// 开头")

    item: Dict[str, Any] = {
        "id": f"ch_{uuid.uuid4().hex[:10]}",
        "name": name[:60],
        "type": ctype,
        "webhook_url": webhook_url,
        "secret": str(payload.get("secret") or "").strip(),
        "enabled": bool(payload.get("enabled", True)),
        "last_status": "idle",
        "last_error": "",
        "last_pushed_at": "",
        "created_at": now_iso(),
    }
    with _LOCK:
        items = list_channels()
        items.append(item)
        _write_json(_channels_path(), items)
    return item


def update_channel(channel_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with _LOCK:
        items = list_channels()
        for item in items:
            if item.get("id") != channel_id:
                continue
            if "name" in patch and str(patch["name"] or "").strip():
                item["name"] = str(patch["name"]).strip()[:60]
            if "type" in patch and patch["type"] in VALID_CHANNEL_TYPES:
                item["type"] = patch["type"]
            if "webhook_url" in patch and str(patch["webhook_url"] or "").strip():
                url = str(patch["webhook_url"]).strip()
                if not url.startswith(("http://", "https://")):
                    raise ValueError("Webhook 地址必须以 http:// 或 https:// 开头")
                item["webhook_url"] = url
            if "secret" in patch and patch["secret"] is not None:
                item["secret"] = str(patch["secret"]).strip()
            if "enabled" in patch and patch["enabled"] is not None:
                item["enabled"] = bool(patch["enabled"])
            for health_key in ("last_status", "last_error", "last_pushed_at"):
                if health_key in patch and patch[health_key] is not None:
                    item[health_key] = patch[health_key]
            _write_json(_channels_path(), items)
            return dict(item)
    return None


def delete_channel(channel_id: str) -> bool:
    with _LOCK:
        items = list_channels()
        remaining = [c for c in items if c.get("id") != channel_id]
        if len(remaining) == len(items):
            return False
        _write_json(_channels_path(), remaining)
    return True


def public_channel(channel: Dict[str, Any]) -> Dict[str, Any]:
    """返回前端展示用渠道对象，隐藏完整密钥。"""
    out = dict(channel)
    secret = str(out.pop("secret", "") or "")
    out["has_secret"] = bool(secret)
    return out


# ------------------------------------------------------------------ runs


def create_run(profile_id: str, profile_name: str) -> Dict[str, Any]:
    run_id = f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    started = now_iso()
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO runs (id, profile_id, profile_name, status, stage, progress, stage_detail, stats_json, error, started_at, finished_at)
                VALUES (?, ?, ?, 'running', 'ingest', 0, '准备抓取信源', '{}', '', ?, '')
                """,
                (run_id, profile_id, profile_name, started),
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "id": run_id,
        "profile_id": profile_id,
        "profile_name": profile_name,
        "status": "running",
        "stage": "ingest",
        "progress": 0,
        "stage_detail": "准备抓取信源",
        "stats": {},
        "error": "",
        "started_at": started,
        "finished_at": "",
    }


def update_run(
    run_id: str,
    *,
    status: Optional[str] = None,
    stage: Optional[str] = None,
    progress: Optional[int] = None,
    stage_detail: Optional[str] = None,
    stats: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
    finished_at: Optional[str] = None,
) -> None:
    fields: List[str] = []
    values: List[Any] = []
    if status is not None:
        fields.append("status = ?")
        values.append(status)
    if stage is not None:
        fields.append("stage = ?")
        values.append(stage)
    if progress is not None:
        fields.append("progress = ?")
        values.append(max(0, min(100, int(progress))))
    if stage_detail is not None:
        fields.append("stage_detail = ?")
        values.append(str(stage_detail)[:300])
    if stats is not None:
        fields.append("stats_json = ?")
        values.append(json.dumps(stats, ensure_ascii=False))
    if error is not None:
        fields.append("error = ?")
        values.append(str(error)[:500])
    if finished_at is not None:
        fields.append("finished_at = ?")
        values.append(finished_at)
    if not fields:
        return
    values.append(run_id)
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(f"UPDATE runs SET {', '.join(fields)} WHERE id = ?", values)
            conn.commit()
        finally:
            conn.close()


def _row_to_run(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "profile_id": row["profile_id"],
        "profile_name": row["profile_name"],
        "status": row["status"],
        "stage": row["stage"],
        "progress": row["progress"],
        "stage_detail": row["stage_detail"],
        "stats": _loads(row["stats_json"], {}),
        "error": row["error"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def recover_stale_runs() -> int:
    """将服务重启后遗留的 running 状态任务标记为 failed，避免前端永久轮询。"""
    now = now_iso()
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """
                UPDATE runs
                SET status = 'failed',
                    stage = 'failed',
                    stage_detail = '服务重启中断',
                    error = '服务重启导致任务中断，请重新生成',
                    finished_at = ?
                WHERE status = 'running'
                """,
                (now,),
            )
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()


def list_runs(limit: int = 30) -> List[Dict[str, Any]]:
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?",
                (max(1, min(200, int(limit))),),
            ).fetchall()
            return [_row_to_run(r) for r in rows]
        finally:
            conn.close()


def get_run(run_id: str, include_audit: bool = False) -> Optional[Dict[str, Any]]:
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            data = _row_to_run(row)
            if include_audit:
                audit_rows = conn.execute(
                    "SELECT * FROM audit_items WHERE run_id = ? ORDER BY COALESCE(score, -1) DESC, created_at ASC",
                    (run_id,),
                ).fetchall()
                data["audit_items"] = [_row_to_audit(r) for r in audit_rows]
            return data
        finally:
            conn.close()


# ------------------------------------------------------------------ audit items


def _row_to_audit(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "source_id": row["source_id"],
        "source_name": row["source_name"],
        "source_type": row["source_type"],
        "region": row["region"],
        "title": row["title"],
        "url": row["url"],
        "summary": row["summary"],
        "author": row["author"],
        "published_at": row["published_at"],
        "metrics": _loads(row["metrics_json"], {}),
        "fingerprint": row["fingerprint"],
        "score": row["score"],
        "decision": row["decision"],
        "reason": row["reason"],
        "cluster_key": row["cluster_key"],
        "merged_sources": _loads(row["merged_sources_json"], []),
        "enriched_text": row["enriched_text"],
        "created_at": row["created_at"],
    }


def save_audit_items(run_id: str, items: List[Dict[str, Any]]) -> None:
    if not items:
        return
    with _LOCK:
        conn = _connect()
        try:
            conn.executemany(
                """
                INSERT OR REPLACE INTO audit_items (
                    id, run_id, source_id, source_name, source_type, region,
                    title, url, summary, author, published_at, metrics_json,
                    fingerprint, score, decision, reason, cluster_key,
                    merged_sources_json, enriched_text, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        item["id"],
                        run_id,
                        str(item.get("source_id") or ""),
                        str(item.get("source_name") or ""),
                        str(item.get("source_type") or ""),
                        str(item.get("region") or "domestic"),
                        str(item.get("title") or ""),
                        str(item.get("url") or ""),
                        str(item.get("summary") or ""),
                        str(item.get("author") or ""),
                        str(item.get("published_at") or ""),
                        json.dumps(item.get("metrics") or {}, ensure_ascii=False),
                        str(item.get("fingerprint") or ""),
                        item.get("score"),
                        str(item.get("decision") or "pending"),
                        str(item.get("reason") or ""),
                        str(item.get("cluster_key") or ""),
                        json.dumps(item.get("merged_sources") or [], ensure_ascii=False),
                        str(item.get("enriched_text") or ""),
                        str(item.get("created_at") or now_iso()),
                    )
                    for item in items
                ],
            )
            conn.commit()
        finally:
            conn.close()


def get_audit_item(run_id: str, item_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT * FROM audit_items WHERE run_id = ? AND id = ?",
                (run_id, item_id),
            ).fetchone()
            return _row_to_audit(row) if row else None
        finally:
            conn.close()


def update_audit_decision(run_id: str, item_id: str, decision: str, reason: str = "") -> None:
    with _LOCK:
        conn = _connect()
        try:
            if reason:
                conn.execute(
                    "UPDATE audit_items SET decision = ?, reason = ? WHERE run_id = ? AND id = ?",
                    (decision, reason, run_id, item_id),
                )
            else:
                conn.execute(
                    "UPDATE audit_items SET decision = ? WHERE run_id = ? AND id = ?",
                    (decision, run_id, item_id),
                )
            conn.commit()
        finally:
            conn.close()


# ------------------------------------------------------------------ briefings


def _row_to_briefing(row: sqlite3.Row, summary_only: bool = False) -> Dict[str, Any]:
    bid = str(row["id"])
    audio_path = audio_file_path(bid)
    meta_path = audio_meta_path(bid)
    has_audio = audio_path.is_file()
    audio_meta = _read_json(meta_path, None) if (has_audio and meta_path.is_file() and not summary_only) else None
    overview = str(row["overview"] or "")
    overview_en = ""
    title_en = ""
    if summary_only:
        items: List[Dict[str, Any]] = []
        markdown = ""
    else:
        raw_items = _loads(row["items_json"], [])
        # 从 meta 字段里读取双语标题/速览（零 schema 迁移）
        if isinstance(raw_items, dict):
            overview_en = str(raw_items.get("overview_en") or "")
            title_en = str(raw_items.get("title_en") or "")
            items = list(raw_items.get("items") or [])
        else:
            items = list(raw_items) if isinstance(raw_items, list) else []
        markdown = row["markdown"]
    return {
        "id": bid,
        "run_id": row["run_id"],
        "profile_id": row["profile_id"],
        "profile_name": row["profile_name"],
        "date_str": row["date_str"],
        "title": row["title"],
        "title_en": title_en,
        "overview": overview,
        "overview_en": overview_en,
        "items": items,
        "markdown": markdown,
        "language": row["language"],
        "item_count": row["item_count"],
        "pushed_channels": _loads(row["pushed_channels_json"], []),
        "has_audio": has_audio,
        "audio_meta": audio_meta,
        "has_poster": poster_file_path(bid).is_file(),
        "has_video": video_file_path(bid).is_file(),
        "created_at": row["created_at"],
    }


def save_briefing(payload: Dict[str, Any]) -> Dict[str, Any]:
    briefing_id = str(payload.get("id") or f"brf_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:5]}")
    date_str = str(payload.get("date_str") or today_str())
    items = list(payload.get("items") or [])
    title_en = str(payload.get("title_en") or "")
    overview_en = str(payload.get("overview_en") or "")
    markdown = str(payload.get("markdown") or "")
    created_at = str(payload.get("created_at") or now_iso())
    pushed = list(payload.get("pushed_channels") or [])

    # 兼容原有 list 结构；有双语总览时用 dict 包裹，零 SQL 表结构迁移
    items_payload: Any = (
        {"items": items, "title_en": title_en, "overview_en": overview_en}
        if (title_en or overview_en)
        else items
    )

    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO briefings (
                    id, run_id, profile_id, profile_name, date_str, title,
                    overview, items_json, markdown, language, item_count,
                    pushed_channels_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    briefing_id,
                    str(payload.get("run_id") or ""),
                    str(payload.get("profile_id") or ""),
                    str(payload.get("profile_name") or ""),
                    date_str,
                    str(payload.get("title") or ""),
                    str(payload.get("overview") or ""),
                    json.dumps(items_payload, ensure_ascii=False),
                    markdown,
                    str(payload.get("language") or "zh"),
                    len(items),
                    json.dumps(pushed, ensure_ascii=False),
                    created_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    # 同步导出 Markdown 文件便于外部阅读/归档
    md_dir = briefings_md_dir()
    md_dir.mkdir(parents=True, exist_ok=True)
    md_file = md_dir / f"{date_str}_{briefing_id}.md"
    try:
        md_file.write_text(markdown, encoding="utf-8")
    except OSError:
        pass

    audio_path = audio_file_path(briefing_id)
    meta_path = audio_meta_path(briefing_id)
    has_audio = audio_path.is_file()
    audio_meta = _read_json(meta_path, None) if has_audio and meta_path.is_file() else None

    return {
        "id": briefing_id,
        "run_id": str(payload.get("run_id") or ""),
        "profile_id": str(payload.get("profile_id") or ""),
        "profile_name": str(payload.get("profile_name") or ""),
        "date_str": date_str,
        "title": str(payload.get("title") or ""),
        "title_en": title_en,
        "overview": str(payload.get("overview") or ""),
        "overview_en": overview_en,
        "items": items,
        "markdown": markdown,
        "language": str(payload.get("language") or "zh"),
        "item_count": len(items),
        "pushed_channels": pushed,
        "has_audio": has_audio,
        "audio_meta": audio_meta,
        "has_poster": poster_file_path(briefing_id).is_file(),
        "created_at": created_at,
    }


def list_briefings(
    profile_id: str = "",
    limit: int = 40,
    summary_only: bool = False,
    q: str = "",
) -> List[Dict[str, Any]]:
    clauses: List[str] = []
    params: List[Any] = []
    if profile_id:
        clauses.append("profile_id = ?")
        params.append(profile_id)
    query = str(q or "").strip()
    if query:
        like_val = f"%{query}%"
        clauses.append("(title LIKE ? OR overview LIKE ? OR markdown LIKE ?)")
        params.extend([like_val, like_val, like_val])
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    cols = (
        "id, run_id, profile_id, profile_name, date_str, title, overview, "
        "language, item_count, pushed_channels_json, created_at"
        if summary_only
        else "*"
    )
    params.append(max(1, min(200, int(limit))))
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                f"SELECT {cols} FROM briefings {where_sql} ORDER BY created_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
            return [_row_to_briefing(r, summary_only=summary_only) for r in rows]
        finally:
            conn.close()


def list_briefings_since(days: int = 7, profile_id: str = "", limit: int = 60) -> List[Dict[str, Any]]:
    cutoff = (datetime.now().astimezone() - timedelta(days=max(1, int(days)))).isoformat(timespec="seconds")
    clauses = ["created_at >= ?"]
    params: List[Any] = [cutoff]
    if profile_id:
        clauses.append("profile_id = ?")
        params.append(profile_id)
    params.append(max(1, min(200, int(limit))))
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM briefings WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
            return [_row_to_briefing(r, summary_only=False) for r in rows]
        finally:
            conn.close()


def get_briefing(briefing_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM briefings WHERE id = ?", (briefing_id,)).fetchone()
            return _row_to_briefing(row) if row else None
        finally:
            conn.close()


def get_briefing_by_run(run_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM briefings WHERE run_id = ? ORDER BY created_at DESC LIMIT 1", (run_id,)).fetchone()
            return _row_to_briefing(row) if row else None
        finally:
            conn.close()


def update_briefing_pushed(briefing_id: str, pushed_channels: List[Dict[str, Any]]) -> None:
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE briefings SET pushed_channels_json = ? WHERE id = ?",
                (json.dumps(pushed_channels, ensure_ascii=False), briefing_id),
            )
            conn.commit()
        finally:
            conn.close()


def delete_briefing(briefing_id: str) -> bool:
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute("DELETE FROM briefings WHERE id = ?", (briefing_id,))
            conn.commit()
            deleted = cur.rowcount > 0
        finally:
            conn.close()
    if deleted:
        for path in (
            briefings_md_dir() / f"{briefing_id}.md",
            audio_file_path(briefing_id),
            audio_meta_path(briefing_id),
            poster_file_path(briefing_id),
            video_file_path(briefing_id),
            cover_file_path(briefing_id),
            video_meta_path(briefing_id),
        ):
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                pass
    return deleted


# ------------------------------------------------------------------ dedupe & feedback


def load_recent_seen_fingerprints(window_hours: int) -> set[str]:
    if window_hours <= 0:
        return set()
    cutoff = (datetime.now().astimezone() - timedelta(hours=window_hours)).isoformat(timespec="seconds")
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT fingerprint FROM seen_fingerprints WHERE first_seen_at >= ?",
                (cutoff,),
            ).fetchall()
            return {str(r["fingerprint"]) for r in rows}
        finally:
            conn.close()


def load_recent_seen_titles(window_hours: int, limit: int = 400) -> List[str]:
    if window_hours <= 0:
        return []
    cutoff = (datetime.now().astimezone() - timedelta(hours=window_hours)).isoformat(timespec="seconds")
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT title FROM seen_fingerprints WHERE first_seen_at >= ? AND title != '' ORDER BY first_seen_at DESC LIMIT ?",
                (cutoff, max(1, min(1000, int(limit)))),
            ).fetchall()
            return [str(r["title"]).strip() for r in rows if str(r["title"]).strip()]
        finally:
            conn.close()


def add_profile_blocked_keyword(profile_id: str, keyword: str) -> Dict[str, Any]:
    kw = str(keyword or "").strip()
    if not kw:
        raise ValueError("屏蔽关键词不能为空")
    profile = get_profile(profile_id)
    if profile is None:
        raise ValueError("主题档案不存在")
    existing = list(profile.get("blocked_keywords") or [])
    if not any(str(x).strip().lower() == kw.lower() for x in existing):
        existing.append(kw)
        updated = update_profile(profile_id, {"blocked_keywords": existing})
        return updated or profile
    return profile


def mark_fingerprints_seen(items: List[Dict[str, Any]]) -> None:
    if not items:
        return
    now = now_iso()
    with _LOCK:
        conn = _connect()
        try:
            conn.executemany(
                """
                INSERT OR REPLACE INTO seen_fingerprints (fingerprint, title, url, first_seen_at)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        str(it.get("fingerprint") or ""),
                        str(it.get("title") or "")[:200],
                        str(it.get("url") or "")[:500],
                        now,
                    )
                    for it in items
                    if it.get("fingerprint")
                ],
            )
            conn.commit()
        finally:
            conn.close()


def add_feedback(
    *,
    briefing_id: str,
    item_fingerprint: str,
    title: str,
    action: str,
    note: str = "",
    profile_id: str = "",
    source_name: str = "",
) -> Dict[str, Any]:
    if action not in ("like", "dislike"):
        raise ValueError("feedback action 仅支持 like / dislike")
    fb_id = f"fb_{uuid.uuid4().hex[:10]}"
    now = now_iso()
    eff_profile_id = str(profile_id or "").strip()
    eff_source_name = str(source_name or "").strip()[:80]
    with _LOCK:
        conn = _connect()
        try:
            if not eff_profile_id and briefing_id:
                row = conn.execute(
                    "SELECT profile_id FROM briefings WHERE id = ?", (briefing_id,)
                ).fetchone()
                if row and row["profile_id"]:
                    eff_profile_id = str(row["profile_id"])
            conn.execute(
                """
                INSERT INTO feedback (id, briefing_id, item_fingerprint, title, action, note, profile_id, source_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fb_id,
                    briefing_id,
                    item_fingerprint,
                    title[:200],
                    action,
                    note[:300],
                    eff_profile_id,
                    eff_source_name,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "id": fb_id,
        "briefing_id": briefing_id,
        "item_fingerprint": item_fingerprint,
        "title": title[:200],
        "action": action,
        "note": note[:300],
        "profile_id": eff_profile_id,
        "source_name": eff_source_name,
        "created_at": now,
    }


def list_recent_feedback(limit: int = 30, profile_id: str = "") -> Dict[str, List[str]]:
    eff_limit = max(1, min(100, int(limit)))
    pid = str(profile_id or "").strip()
    with _LOCK:
        conn = _connect()
        try:
            if pid:
                rows = conn.execute(
                    """
                    SELECT title, action, source_name
                    FROM feedback
                    WHERE profile_id = ? OR profile_id = ''
                    ORDER BY (profile_id = ?) DESC, created_at DESC
                    LIMIT ?
                    """,
                    (pid, pid, eff_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT title, action, source_name FROM feedback ORDER BY created_at DESC LIMIT ?",
                    (eff_limit,),
                ).fetchall()
        finally:
            conn.close()
    likes: List[str] = []
    dislikes: List[str] = []
    src_counts: Dict[str, Dict[str, int]] = {}
    for row in rows:
        t = str(row["title"] or "").strip()
        act = str(row["action"] or "")
        if t:
            if act == "like" and t not in likes:
                likes.append(t)
            elif act == "dislike" and t not in dislikes:
                dislikes.append(t)
        sname = str(row["source_name"] or "").strip()
        if sname and act in ("like", "dislike"):
            bucket = src_counts.setdefault(sname, {"like": 0, "dislike": 0})
            bucket[act] += 1
    preferred_sources = [
        name for name, c in src_counts.items() if c["like"] >= 2 and c["like"] > c["dislike"]
    ]
    muted_sources = [
        name for name, c in src_counts.items() if c["dislike"] >= 2 and c["dislike"] > c["like"]
    ]
    return {
        "likes": likes[:10],
        "dislikes": dislikes[:10],
        "preferred_sources": preferred_sources[:6],
        "muted_sources": muted_sources[:6],
    }


def list_feedback_items(limit: int = 50) -> List[Dict[str, Any]]:
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT id, briefing_id, item_fingerprint, title, action, note, profile_id, source_name, created_at FROM feedback ORDER BY created_at DESC LIMIT ?",
                (max(1, min(200, int(limit))),),
            ).fetchall()
        finally:
            conn.close()
    return [dict(r) for r in rows]


def delete_feedback(feedback_id: str) -> bool:
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute("DELETE FROM feedback WHERE id = ?", (feedback_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()
