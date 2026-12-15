# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""知识库接口：订阅博主、作品浏览、知识卡、分析、选题池（``/api/kb``）。

口径见 ``docs/15_知识库方案.md``：同步即成品（每条作品都有卡）；分析只读
知识库全量作品；平台不具备昵称搜索时由 ``capabilities`` 如实下发。
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse

from ..schemas.knowledge import (
    CreatorAddRequest,
    CreatorSearchRequest,
    CreatorSyncRequest,
    PoolCreateRequest,
    PoolPatchRequest,
    ScriptGenerateRequest,
    ScriptGenerateResponse,
)
from ..services import (
    cover_cache,
    knowledge_analysis,
    knowledge_card,
    knowledge_store,
    knowledge_sync,
    model_settings,
)

router = APIRouter(prefix="/kb", tags=["knowledge"])

_PLATFORM_META: List[Dict[str, Any]] = [
    {"key": "dy", "label": "抖音", "search": True, "link": True},
    {"key": "xhs", "label": "小红书", "search": False, "link": True},
    {"key": "bili", "label": "B站", "search": True, "link": True},
    {"key": "zhihu", "label": "知乎", "search": False, "link": True},
]
_KINDS = ("video", "image", "answer", "article")


def _raise(exc: knowledge_sync.SyncError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc))


def _capabilities(platform: str) -> Dict[str, bool]:
    for item in _PLATFORM_META:
        if item["key"] == platform:
            return {"link": bool(item["link"]), "search": bool(item["search"])}
    return {"link": True, "search": False}


def _creator_view(creator: Dict[str, Any]) -> Dict[str, Any]:
    platform = str(creator.get("platform") or "")
    creator_id = str(creator.get("creator_id") or "")
    payload = dict(creator)
    # 头像同样是签名地址，一样会过期；用独立 key 免得和作品封面撞文件名。
    payload["avatar"] = _cache_remote(
        platform, f"avatar_{creator_id}", str(creator.get("avatar") or "")
    )
    payload["capabilities"] = _capabilities(platform)
    payload["work_count"] = int(creator.get("work_count") or 0)
    payload["syncing"] = knowledge_sync.is_syncing(platform, str(creator.get("creator_id") or ""))
    return payload


def _require_creator(platform: str, creator_id: str) -> Dict[str, Any]:
    creator = knowledge_store.get_creator(platform, creator_id)
    if creator is None:
        raise HTTPException(status_code=404, detail="订阅博主不存在")
    return creator


def _rows_with_metrics(platform: str, creator_id: str) -> Any:
    works = list(knowledge_store.load_works(platform, creator_id).values())
    return knowledge_analysis._works_with_metrics(works)  # noqa: SLF001 - 同一服务内的口径


def _matches_query(row: Dict[str, Any], card: Dict[str, Any], query: str) -> bool:
    keyword = query.strip().casefold()
    if not keyword:
        return True
    fields = [
        row.get("title"),
        row.get("desc"),
        card.get("hook"),
        card.get("primary"),
        " ".join(str(tag) for tag in (row.get("tags") or [])),
        " ".join(str(tag) for tag in (card.get("tags") or [])),
    ]
    return any(keyword in str(value or "").casefold() for value in fields)


def _cover_dead(url: str, now: float) -> bool:
    """签名地址是不是已经过期（抖音封面带 ``x-expires``，单位秒）。

    过期的地址交回缓存端点只会换来一次 403，而且**每次渲染都会重打一遍**：
    一屏十张卡就是十次跨国请求，页面白等 8 秒超时。所以过期了就别把 ``u``
    带出去——端点直接回 404，前端立刻退到类型占位块。
    """
    try:
        query = parse_qs(urlsplit(url).query)
    except ValueError:
        return False
    raw = (query.get("x-expires") or [""])[0]
    if not raw:
        return False
    try:
        return int(raw) <= now
    except (TypeError, ValueError):
        return False


def _cache_remote(platform: str, cache_id: str, url: str, now: Optional[float] = None) -> str:
    """把远端图床地址换成「本机封面缓存」端点，本地路径原样返回。

    抖音的封面是**带签名的临时地址**（``x-expires`` 只有几天），入库时存下来
    的那一份到期后 CDN 直接 403，卡片就变成破图。素材库/采集记录早就走这条
    本地缓存（``/api/data/cover-cache``，服务端抓一次落盘），知识库这里漏了。
    非 http(s) 的本地地址（``/api/data/media/...``）不能重写：缓存端点只按
    platform + id 找文件，改写反而会 404。
    """
    text = str(url or "").strip()
    if not text.startswith(("http://", "https://")):
        return text
    stamp = time.time() if now is None else now
    return cover_cache.cache_url(
        platform, cache_id, "" if _cover_dead(text, stamp) else text
    )


def _work_item(
    row: Dict[str, Any], card: Dict[str, Any], creator: Dict[str, Any]
) -> Dict[str, Any]:
    text = card.get("text") if isinstance(card.get("text"), dict) else {}
    platform = str(row.get("platform") or creator.get("platform") or "")
    content_id = str(row.get("content_id") or "")
    return {
        **row,
        "creator_id": creator.get("creator_id"),
        "platform": platform,
        "cover": _cache_remote(platform, content_id, str(row.get("cover") or "")),
        "hook": card.get("hook") or "",
        "hook_type": card.get("hook_type") or "",
        "card_tags": card.get("tags") or [],
        "audience": card.get("audience") or "",
        "card_origin": card.get("origin") or "",
        "has_card": isinstance(card.get("content_id"), str),
        "text_status": text.get("status") or "",
    }


@router.get("/creators")
def list_creators() -> Dict[str, Any]:
    creators = [_creator_view(item) for item in knowledge_store.list_creators()]
    recent = max(
        (str(item.get("last_sync_at") or "") for item in creators),
        default="",
    )
    return {
        "creators": creators,
        "platforms": _PLATFORM_META,
        "storage": knowledge_store.storage_stats(),
        "recent_sync_at": recent,
    }


@router.post("/creators")
async def add_creator(payload: CreatorAddRequest) -> Dict[str, Any]:
    platform = payload.platform
    creator_id = payload.creator_id.strip()
    profile_url = payload.url.strip()
    if not creator_id:
        if not profile_url:
            raise HTTPException(status_code=400, detail="请填写博主主页链接或选择候选博主")
        url = await knowledge_sync.expand_short_url(profile_url)
        try:
            platform, creator_id = knowledge_sync.parse_profile_url(url)
        except knowledge_sync.SyncError as exc:
            _raise(exc)
        profile_url = url
    if platform not in knowledge_sync.KB_PLATFORMS:
        raise HTTPException(status_code=400, detail="知识库暂只支持抖音 / 小红书 / B站 / 知乎")

    existing = knowledge_store.get_creator(platform, creator_id) or {}
    if payload.scope == "custom":
        # 参数不合法就在建订阅之前拒绝，避免留下一个拉不动数据的空记录
        try:
            knowledge_sync.normalize_custom_scope(
                payload.custom_days, payload.custom_count
            )
        except knowledge_sync.SyncError as exc:
            _raise(exc)
    creator = knowledge_store.upsert_creator(
        {
            "platform": platform,
            "creator_id": creator_id,
            "nickname": payload.nickname.strip() or existing.get("nickname") or "",
            "profile_url": profile_url or existing.get("profile_url") or "",
            "scope": payload.scope,
            "custom_days": payload.custom_days,
            "custom_count": payload.custom_count,
            "state": existing.get("state") or "idle",
        }
    )
    sync: Optional[Dict[str, Any]] = None
    try:
        sync = knowledge_sync.start_sync(
            platform,
            creator_id,
            payload.scope,
            fetch=True,
            custom_days=payload.custom_days,
            custom_count=payload.custom_count,
        )
    except knowledge_sync.SyncError as exc:
        if exc.status_code != 409:
            _raise(exc)
    return {"creator": _creator_view(creator), "sync": sync}


@router.post("/creators/search")
async def search_creators(payload: CreatorSearchRequest) -> Dict[str, Any]:
    try:
        candidates = await knowledge_sync.resolve_nickname(payload.platform, payload.q)
    except knowledge_sync.SyncError as exc:
        _raise(exc)
    return {"platform": payload.platform, "query": payload.q, "candidates": candidates}


@router.delete("/creators/{platform}/{creator_id}")
def delete_creator(platform: str, creator_id: str) -> Dict[str, Any]:
    knowledge_sync.cancel_sync(platform, creator_id)
    removed = knowledge_store.delete_creator(platform, creator_id)
    if not removed:
        raise HTTPException(status_code=404, detail="订阅博主不存在")
    return {"deleted": True}


@router.post("/creators/{platform}/{creator_id}/sync")
async def sync_creator(
    platform: str, creator_id: str, payload: Optional[CreatorSyncRequest] = None
) -> Dict[str, Any]:
    creator = _require_creator(platform, creator_id)
    scope = (payload.scope if payload else None) or str(creator.get("scope") or "all")
    custom_days = payload.custom_days if payload else None
    custom_count = payload.custom_count if payload else None
    if scope == "custom" and not (custom_days or custom_count):
        # 未显式改窗口时沿用订阅时记住的天数 / 条数
        custom_days = creator.get("custom_days")
        custom_count = creator.get("custom_count")
    try:
        result = knowledge_sync.start_sync(
            platform,
            creator_id,
            scope,
            fetch=True,
            custom_days=custom_days,
            custom_count=custom_count,
        )
    except knowledge_sync.SyncError as exc:
        _raise(exc)
    return {**result, "creator": _creator_view(_require_creator(platform, creator_id))}


@router.post("/creators/{platform}/{creator_id}/cancel")
def cancel_sync(platform: str, creator_id: str) -> Dict[str, Any]:
    _require_creator(platform, creator_id)
    return {"cancelled": knowledge_sync.cancel_sync(platform, creator_id)}


@router.get("/creators/{platform}/{creator_id}/works")
def list_works(
    platform: str,
    creator_id: str,
    kind: str = Query("all", pattern="^(all|video|image|answer|article)$"),
    hot: bool = False,
    q: str = "",
    cursor: int = Query(0, ge=0),
    limit: int = Query(60, ge=1, le=200),
) -> Dict[str, Any]:
    creator = _require_creator(platform, creator_id)
    rows, _median = _rows_with_metrics(platform, creator_id)
    cards = knowledge_store.load_cards(platform, creator_id)
    rows.sort(
        key=lambda item: knowledge_analysis.published_seconds(item.get("published_at")),
        reverse=True,
    )
    selected: List[Dict[str, Any]] = []
    for row in rows:
        card = cards.get(str(row.get("content_id") or "")) or {}
        if kind == "video" and str(row.get("kind") or "") != "video":
            continue
        if kind == "image" and str(row.get("kind") or "") not in ("image", "answer", "article"):
            continue
        if kind in ("answer", "article") and str(row.get("kind") or "") != kind:
            continue
        if hot and float(row.get("vs") or 0) < knowledge_analysis.HOT_MULTIPLE:
            continue
        if not _matches_query(row, card, q):
            continue
        selected.append(_work_item(row, card, creator))
    start = max(int(cursor or 0), 0)
    page = selected[start : start + limit]
    next_cursor = start + limit if start + limit < len(selected) else None
    return {
        "creator": _creator_view(creator),
        "summary": knowledge_analysis.summarize(platform, creator_id),
        "items": page,
        "total": len(selected),
        "next_cursor": next_cursor,
    }


def _locate(platform: str, content_id: str) -> Dict[str, Any]:
    for creator in knowledge_store.list_creators():
        if str(creator.get("platform") or "") != platform:
            continue
        creator_id = str(creator.get("creator_id") or "")
        card = knowledge_store.get_card(platform, creator_id, content_id)
        work = knowledge_store.get_work(platform, creator_id, content_id)
        if card is not None or work is not None:
            return {"creator": creator, "work": work, "card": card}
    raise HTTPException(status_code=404, detail="作品不在任何订阅博主的知识库里")


async def _ensure_card(located: Dict[str, Any], platform: str, content_id: str) -> Dict[str, Any]:
    card = located.get("card")
    work = located.get("work")
    if isinstance(card, dict):
        return card
    if not isinstance(work, dict):
        raise HTTPException(status_code=404, detail="作品与知识卡都不存在")
    creator_id = str((located.get("creator") or {}).get("creator_id") or "")
    median = knowledge_analysis.summarize(platform, creator_id).get("median_rate") or 0
    # 缺失时按该作品自身数据现算一张卡（不用模板卡回填）
    stored, _origin = await knowledge_card.build_card(
        platform, creator_id, work, float(median), use_llm=False, transcribe=False
    )
    located["card"] = stored
    return stored


@router.get("/works/{platform}/{content_id}/card")
async def get_card(platform: str, content_id: str) -> Dict[str, Any]:
    located = _locate(platform, content_id)
    card = await _ensure_card(located, platform, content_id)
    creator = located.get("creator") or {}
    return {
        "card": card,
        "work": located.get("work") or {},
        "creator": _creator_view(creator),
    }


def _card_markdown(
    creator: Dict[str, Any], work: Dict[str, Any], card: Dict[str, Any]
) -> str:
    lines: List[str] = []
    title = str(work.get("title") or card.get("hook") or work.get("content_id") or "知识卡")
    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"- 平台：{creator.get('platform') or ''}")
    lines.append(f"- 博主：{creator.get('nickname') or ''}")
    lines.append(f"- 类型：{work.get('kind') or ''}")
    if work.get("url"):
        lines.append(f"- 原作品：{work.get('url')}")
    if knowledge_analysis.published_seconds(work.get("published_at")):
        stamp = datetime.fromtimestamp(
            knowledge_analysis.published_seconds(work["published_at"])
        ).strftime("%Y-%m-%d %H:%M")
        lines.append(f"- 发布时间：{stamp}")
    lines.append("")
    lines.append("## 开场钩子")
    lines.append(str(card.get("hook") or ""))
    tags = card.get("tags") or []
    if tags:
        lines.append("")
        lines.append("## 标签")
        lines.append(" ".join(f"#{tag}" for tag in tags))
    compare = card.get("compare") or {}
    lines.append("")
    lines.append("## 表现数据")
    lines.append(
        f"- 深度互动占比：{compare.get('current')}%（账号中位数 {compare.get('median')}%，"
        f"倍数 {compare.get('multiple')}x；收藏/评论/分享 在全部互动中的占比）"
    )
    lines.append(
        f"- 点赞 {int(work.get('likes') or 0)} · 收藏 {int(work.get('collects') or 0)} · "
        f"评论 {int(work.get('comments') or 0)} · 分享 {int(work.get('shares') or 0)}"
    )
    points = card.get("points") or []
    if points:
        lines.append("")
        lines.append("## 核心观点")
        lines.extend(f"{index}. {point}" for index, point in enumerate(points, start=1))
    quotes = card.get("quotes") or []
    if quotes:
        lines.append("")
        lines.append("## 可复用金句")
        lines.extend(f"- {quote}" for quote in quotes)
    text = card.get("text") or {}
    lines.append("")
    lines.append("## 原文全文")
    platform_text = str(text.get("platform") or "").strip()
    lines.append(platform_text or "（无平台文案）")
    segments = text.get("segments") or []
    if segments:
        lines.append("")
        lines.append("### 口播转写")
        for segment in segments:
            lines.append(f"- [{segment.get('start')}s] {segment.get('text')}")
    struct = card.get("struct") or []
    if struct:
        lines.append("")
        lines.append("## 内容结构")
        lines.extend(f"{item.get('step')}. {item.get('text')}" for item in struct)
    lines.append("")
    lines.append(
        f"> 生成方式：{'模型抽取' if card.get('origin') == 'llm' else '规则抽取'}"
        f"（互动数据来自平台公开字段）"
    )
    return "\n".join(lines) + "\n"


@router.get("/works/{platform}/{content_id}/card.md", response_class=PlainTextResponse)
async def export_card(platform: str, content_id: str) -> PlainTextResponse:
    located = _locate(platform, content_id)
    card = await _ensure_card(located, platform, content_id)
    creator = located.get("creator") or {}
    work = located.get("work") or {}
    markdown = _card_markdown(creator, work, card)
    filename = f"{content_id}.md".replace("/", "_")
    return PlainTextResponse(
        markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/creators/{platform}/{creator_id}/analysis")
def get_analysis(
    platform: str, creator_id: str, refresh: bool = False
) -> Dict[str, Any]:
    _require_creator(platform, creator_id)
    return knowledge_analysis.get_analysis(platform, creator_id, force=refresh)


@router.get("/pool")
def list_pool() -> Dict[str, Any]:
    return {"items": knowledge_store.list_pool()}


@router.post("/pool")
def create_pool_item(payload: PoolCreateRequest) -> Dict[str, Any]:
    item = knowledge_store.upsert_pool(payload.model_dump(exclude_none=True))
    return {"item": item}


@router.patch("/pool/{pool_id}")
def patch_pool_item(pool_id: str, payload: PoolPatchRequest) -> Dict[str, Any]:
    item = knowledge_store.update_pool(pool_id, **payload.model_dump(exclude_none=True))
    if item is None:
        raise HTTPException(status_code=404, detail="选题不存在")
    return {"item": item}


@router.delete("/pool/{pool_id}")
def delete_pool_item(pool_id: str) -> Dict[str, Any]:
    if not knowledge_store.delete_pool(pool_id):
        raise HTTPException(status_code=404, detail="选题不存在")
    return {"deleted": True}


@router.post("/script", response_model=ScriptGenerateResponse)
async def generate_script(payload: ScriptGenerateRequest) -> ScriptGenerateResponse:
    """根据知识库选题大纲生成可直接用于口播配音的短视频脚本文案。"""
    try:
        config = model_settings.resolve_settings()
    except model_settings.ModelSettingsError as exc:
        raise HTTPException(
            status_code=400,
            detail="请先在「模型设置」中配置大模型后再生成口播脚本",
        ) from exc

    steps_text = "\n".join(
        f"{idx + 1}. {step}" for idx, step in enumerate(payload.steps) if str(step).strip()
    )
    prompt = (
        f"你是一位专业短视频编导。请把下面选题写成一篇约 {payload.duration_sec} 秒、可直接开口朗读的口播脚本：\n"
        "要求：\n"
        "1. 第一句话必须抓人眼球，适合口语表达；\n"
        "2. 不要出现【画面】【镜头】【字幕】等舞台提示词或 Markdown 符号，只输出纯口播正文；\n"
        "3. 句式短促有节奏，方便直接导入 TTS 语音合成。\n\n"
        f"选题标题：{payload.title}\n"
        f"开场钩子：{payload.hook or '（无）'}\n"
        f"结构大纲：\n{steps_text or '（自由展开）'}"
    )
    reply = await model_settings.chat(
        config,
        [{"role": "user", "content": prompt}],
        temperature=0.6,
    )
    return ScriptGenerateResponse(script=str(reply or "").strip())
