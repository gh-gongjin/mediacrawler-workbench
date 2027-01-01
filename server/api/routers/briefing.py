# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI 简报接口（``/api/briefing``）：

- 简报阅读、导出 Markdown、推送飞书/钉钉/企业微信、一键入知识库选题池
- 反馈（点赞/点踩）反哺后续 AI 评分
- 6 阶段流水线触发、实时进度查询、审计明细与手动捞回
- 信源管理（国内社媒优先 + 海外源 + OPML 批量导入 + 单源测试）
- 主题档案（Profiles）与推送渠道（Channels）管理
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from ..services import knowledge_store
from ..services.briefing import (
    audio_briefing,
    delivery,
    digital_human,
    pipeline,
    poster,
    sources as src_mod,
    store,
    video_briefing,
    video_studio_config,
    video_tts,
)
from ..services.publish.base import PublishError

router = APIRouter(prefix="/briefing", tags=["briefing"])


# ------------------------------------------------------------------ schemas


class RunCreateRequest(BaseModel):
    profile_id: str = Field(..., min_length=1)
    force_ignore_seen: bool = False
    enable_enrich: Optional[bool] = None


class PushRequest(BaseModel):
    channel_ids: List[str] = Field(default_factory=list)


class ToPoolRequest(BaseModel):
    title: str = Field(..., min_length=1)
    summary: str = ""
    url: str = ""
    source_name: str = ""
    angle: str = ""
    tags: List[str] = Field(default_factory=list)
    fingerprint: str = ""


class FeedbackRequest(BaseModel):
    briefing_id: str = ""
    item_fingerprint: str = ""
    title: str = Field(..., min_length=1)
    action: str = Field(..., pattern="^(like|dislike)$")
    note: str = ""
    profile_id: str = ""
    source_name: str = ""


class WeeklyDigestRequest(BaseModel):
    profile_id: str = ""
    days: int = Field(default=7, ge=2, le=30)


class AudioGenerateRequest(BaseModel):
    style: str = Field(default="broadcast", pattern="^(broadcast|podcast)$")
    voice: str = audio_briefing.DEFAULT_VOICE
    partner_voice: str = audio_briefing.DEFAULT_PARTNER_VOICE
    rate: str = "+0%"


class SocialCopyRequest(BaseModel):
    platform: str = Field(default="xhs", pattern="^(xhs|wechat|weibo)$")


class VideoGenerateRequest(BaseModel):
    theme: str = Field(default="tech_dark", pattern="^(tech_dark|clean_light|finance_gold)$")
    voice: str = audio_briefing.DEFAULT_VOICE
    rate: str = "+10%"
    item_indices: Optional[List[int]] = None
    auto_publish_douyin: bool = False
    douyin_visibility: str = Field(default="private", pattern="^(private|public)$")
    enable_bgm: bool = True
    enable_bg_media: bool = True
    enable_avatar: bool = False
    script_mode: str = Field(default="single_deep", pattern="^(single_deep|multi_digest)$")
    bgm_style: str = Field(default="auto", pattern="^(auto|news_pulse|tech_drive|deep_focus|custom)$")


class VideoStudioConfigUpdateRequest(BaseModel):
    pexels_api_key: Optional[str] = None
    clear_pexels_key: bool = False
    pixabay_api_key: Optional[str] = None
    clear_pixabay_key: bool = False
    tts_provider: Optional[str] = Field(default=None, pattern="^(edge|volcengine|minimax|openai_compat)$")
    tts_api_key: Optional[str] = None
    clear_tts_key: bool = False
    tts_app_id: Optional[str] = None
    tts_endpoint: Optional[str] = None
    tts_voice_id: Optional[str] = None
    tts_model: Optional[str] = None
    bgm_style: Optional[str] = Field(default=None, pattern="^(auto|news_pulse|tech_drive|deep_focus|custom)$")
    custom_bgm_file: Optional[str] = None


class AvatarConfigUpdateRequest(BaseModel):
    provider: Optional[str] = Field(default=None, pattern="^(custom_webhook|heygen)$")
    endpoint_url: Optional[str] = None
    api_key: Optional[str] = None
    clear_api_key: bool = False
    avatar_id: Optional[str] = None
    layout: Optional[str] = Field(default=None, pattern="^(pip_circle|pip_rounded)$")
    timeout_sec: Optional[int] = Field(default=None, ge=30, le=600)


class VideoPublishRequest(BaseModel):
    title: str = ""
    description: str = ""
    tags: Optional[List[str]] = None
    visibility: str = Field(default="private", pattern="^(private|public)$")


class ProfileImportRequest(BaseModel):
    content: str = Field(..., min_length=1)


class MuteKeywordRequest(BaseModel):
    keyword: str = Field(..., min_length=1, max_length=40)


class SourceCreateRequest(BaseModel):
    name: str = Field(..., min_length=1)
    type: str = Field(..., min_length=1)
    region: str = "domestic"
    enabled: bool = True
    config: Dict[str, Any] = Field(default_factory=dict)


class SourcePatchRequest(BaseModel):
    name: Optional[str] = None
    region: Optional[str] = None
    enabled: Optional[bool] = None
    config: Optional[Dict[str, Any]] = None


class OpmlImportRequest(BaseModel):
    opml_text: str = Field(..., min_length=1)


class ProfileCreateRequest(BaseModel):
    name: str = Field(..., min_length=1)
    description: str = ""
    region: str = "domestic"
    source_ids: List[str] = Field(default_factory=list)
    editorial_prompt: str = ""
    blocked_keywords: List[str] = Field(default_factory=list)
    min_score: float = 6.5
    max_items: int = 12
    dedupe_window_hours: int = 48
    language: str = "zh"
    enable_enrich: bool = True
    score_model_id: str = ""
    compose_model_id: str = ""
    channel_ids: List[str] = Field(default_factory=list)
    schedule_enabled: bool = False
    schedule_time: str = "08:30"
    schedule_days: str = "daily"
    is_default: bool = False


class ProfilePatchRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    region: Optional[str] = None
    source_ids: Optional[List[str]] = None
    editorial_prompt: Optional[str] = None
    blocked_keywords: Optional[List[str]] = None
    min_score: Optional[float] = None
    max_items: Optional[int] = None
    dedupe_window_hours: Optional[int] = None
    language: Optional[str] = None
    enable_enrich: Optional[bool] = None
    score_model_id: Optional[str] = None
    compose_model_id: Optional[str] = None
    channel_ids: Optional[List[str]] = None
    schedule_enabled: Optional[bool] = None
    schedule_time: Optional[str] = None
    schedule_days: Optional[str] = None
    is_default: Optional[bool] = None


class ChannelCreateRequest(BaseModel):
    name: str = Field(..., min_length=1)
    type: str = Field(..., pattern="^(feishu|dingtalk|wecom)$")
    webhook_url: str = Field(..., min_length=8)
    secret: str = ""
    enabled: bool = True


class ChannelPatchRequest(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    webhook_url: Optional[str] = None
    secret: Optional[str] = None
    enabled: Optional[bool] = None


# ------------------------------------------------------------------ briefings


@router.get("/briefings")
def list_briefings(
    profile_id: str = Query(default=""),
    limit: int = Query(default=40, ge=1, le=200),
    summary_only: bool = Query(default=False),
    q: str = Query(default=""),
) -> Dict[str, Any]:
    return {
        "items": store.list_briefings(
            profile_id=profile_id,
            limit=limit,
            summary_only=summary_only,
            q=q,
        )
    }


@router.post("/briefings/weekly-digest")
async def create_weekly_digest(payload: WeeklyDigestRequest) -> Dict[str, Any]:
    try:
        briefing = await pipeline.generate_weekly_digest(
            profile_id=payload.profile_id,
            days=payload.days,
        )
        return {"ok": True, "briefing": briefing}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"周报生成失败：{exc}") from exc


@router.get("/briefings/{briefing_id}")
def get_briefing(briefing_id: str) -> Dict[str, Any]:
    briefing = store.get_briefing(briefing_id)
    if briefing is None:
        raise HTTPException(status_code=404, detail="简报不存在")
    return briefing


@router.delete("/briefings/{briefing_id}")
def delete_briefing(briefing_id: str) -> Dict[str, Any]:
    ok = store.delete_briefing(briefing_id)
    if not ok:
        raise HTTPException(status_code=404, detail="简报不存在")
    return {"ok": True}


@router.get("/briefings/{briefing_id}/markdown", response_class=PlainTextResponse)
def export_briefing_markdown(briefing_id: str) -> str:
    briefing = store.get_briefing(briefing_id)
    if briefing is None:
        raise HTTPException(status_code=404, detail="简报不存在")
    return str(briefing.get("markdown") or "")


@router.post("/briefings/{briefing_id}/push")
async def push_briefing(briefing_id: str, payload: PushRequest) -> Dict[str, Any]:
    briefing = store.get_briefing(briefing_id)
    if briefing is None:
        raise HTTPException(status_code=404, detail="简报不存在")
    channel_ids = payload.channel_ids
    if not channel_ids:
        channel_ids = [c["id"] for c in store.list_channels() if c.get("enabled", True)]
    if not channel_ids:
        raise HTTPException(status_code=400, detail="请先在「推送渠道」配置飞书、钉钉或企业微信 Webhook")
    results = await delivery.push_briefing(briefing, channel_ids)
    return {"results": results}


@router.post("/briefings/{briefing_id}/to-pool")
def send_to_knowledge_pool(briefing_id: str, payload: ToPoolRequest) -> Dict[str, Any]:
    briefing = store.get_briefing(briefing_id)
    if briefing is None:
        raise HTTPException(status_code=404, detail="简报不存在")
    ref_id = payload.fingerprint or briefing_id
    note_lines = [payload.summary.strip()] if payload.summary.strip() else []
    if payload.angle.strip():
        note_lines.append(f"切入点：{payload.angle.strip()}")
    if payload.url.strip():
        note_lines.append(f"原文：{payload.url.strip()}")
    entry = knowledge_store.upsert_pool(
        {
            "title": payload.title.strip(),
            "creator": payload.source_name or "AI 简报",
            "note": "\n".join(note_lines),
            "tags": payload.tags[:6],
            "refs": [
                {
                    "content_id": ref_id,
                    "platform": "briefing",
                    "title": payload.title.strip(),
                    "url": payload.url.strip(),
                }
            ],
        }
    )
    return {"ok": True, "pool_item": entry}


@router.get("/voices")
def list_briefing_voices() -> Dict[str, Any]:
    return {
        "voices": audio_briefing.list_voices(),
        "styles": [
            {"id": "broadcast", "label": "单人晨报播音"},
            {"id": "podcast", "label": "双人播客对话"},
        ],
    }


@router.post("/briefings/{briefing_id}/audio")
async def generate_briefing_audio(briefing_id: str, payload: AudioGenerateRequest) -> Dict[str, Any]:
    try:
        meta = await audio_briefing.generate_audio_briefing(
            briefing_id,
            style=payload.style,
            voice=payload.voice,
            partner_voice=payload.partner_voice,
            rate=payload.rate,
        )
        return {"ok": True, "audio_meta": meta}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"语音生成失败：{exc}") from exc


@router.get("/briefings/{briefing_id}/audio")
def stream_briefing_audio(briefing_id: str) -> FileResponse:
    audio_path = store.audio_file_path(briefing_id)
    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="该期简报尚未生成语音晨报")
    return FileResponse(
        path=str(audio_path),
        media_type="audio/mpeg",
        filename=f"{briefing_id}.mp3",
    )


@router.post("/briefings/{briefing_id}/bilingual")
async def generate_briefing_bilingual(briefing_id: str) -> Dict[str, Any]:
    try:
        briefing = await pipeline.translate_briefing_bilingual(briefing_id)
        return {"ok": True, "briefing": briefing}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"双语翻译失败：{exc}") from exc


@router.post("/briefings/{briefing_id}/poster")
def generate_briefing_poster(briefing_id: str) -> Dict[str, Any]:
    try:
        meta = poster.generate_briefing_poster(briefing_id)
        return {"ok": True, **meta}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"长图生成失败：{exc}") from exc


@router.get("/briefings/{briefing_id}/poster")
def stream_briefing_poster(briefing_id: str) -> FileResponse:
    poster_path = store.poster_file_path(briefing_id)
    if not poster_path.is_file():
        raise HTTPException(status_code=404, detail="该期简报尚未生成分享长图")
    return FileResponse(
        path=str(poster_path),
        media_type="image/png",
        filename=f"{briefing_id}.png",
    )


@router.post("/briefings/{briefing_id}/social-copy")
async def generate_social_copy(briefing_id: str, payload: SocialCopyRequest) -> Dict[str, Any]:
    try:
        result = await pipeline.generate_social_copy(briefing_id, platform=payload.platform)
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"文案生成失败：{exc}") from exc


@router.get("/video/themes")
def list_video_themes() -> Dict[str, Any]:
    return {"themes": video_briefing.list_themes()}


@router.get("/video/jobs")
def list_video_jobs() -> Dict[str, Any]:
    return {"items": video_briefing.video_manager.list_jobs()}


@router.get("/video/avatar-config")
def get_avatar_config() -> Dict[str, Any]:
    return digital_human.get_public_config()


@router.put("/video/avatar-config")
def update_avatar_config(payload: AvatarConfigUpdateRequest) -> Dict[str, Any]:
    try:
        return digital_human.save_config(payload.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/video/avatar-config/test")
async def test_avatar_config() -> Dict[str, Any]:
    return await digital_human.test_connection()


@router.get("/video/studio-config")
def get_video_studio_config() -> Dict[str, Any]:
    return video_studio_config.get_public_config()


@router.put("/video/studio-config")
def update_video_studio_config(payload: VideoStudioConfigUpdateRequest) -> Dict[str, Any]:
    try:
        return video_studio_config.save_config(payload.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/video/studio-config/test-tts")
async def test_video_studio_tts() -> Dict[str, Any]:
    return await video_tts.test_tts_connection()


@router.post("/video/bgm/upload")
async def upload_video_custom_bgm(
    request: Request,
    filename: str = Query(default="custom_bgm.mp3"),
) -> Dict[str, Any]:
    try:
        data = await request.body()
        saved_name = video_studio_config.save_custom_bgm(filename or "custom_bgm.mp3", data)
        return {"ok": True, "filename": saved_name, "config": video_studio_config.get_public_config()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"上传 BGM 失败：{exc}") from exc


@router.post("/briefings/{briefing_id}/video")
async def generate_briefing_video(briefing_id: str, payload: VideoGenerateRequest) -> Dict[str, Any]:
    try:
        status = video_briefing.video_manager.start_generate(
            briefing_id,
            theme=payload.theme,
            voice=payload.voice,
            rate=payload.rate,
            item_indices=payload.item_indices,
            auto_publish_douyin=payload.auto_publish_douyin,
            douyin_visibility=payload.douyin_visibility,
            enable_bgm=payload.enable_bgm,
            enable_bg_media=payload.enable_bg_media,
            enable_avatar=payload.enable_avatar,
            script_mode=payload.script_mode,
            bgm_style=payload.bgm_style,
        )
        return {"ok": True, **status}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"短视频任务启动失败：{exc}") from exc


@router.get("/briefings/{briefing_id}/video/status")
def get_briefing_video_status(briefing_id: str) -> Dict[str, Any]:
    return video_briefing.video_manager.get_status(briefing_id)


@router.post("/briefings/{briefing_id}/video/cancel")
def cancel_briefing_video(briefing_id: str) -> Dict[str, Any]:
    return {"ok": True, **video_briefing.video_manager.cancel(briefing_id)}


@router.get("/briefings/{briefing_id}/video/file")
def stream_briefing_video(briefing_id: str) -> FileResponse:
    video_path = video_briefing.video_file_path(briefing_id)
    if not video_path.is_file():
        raise HTTPException(status_code=404, detail="该期简报尚未生成短视频")
    return FileResponse(
        path=str(video_path),
        media_type="video/mp4",
        filename=f"{briefing_id}.mp4",
    )


@router.get("/briefings/{briefing_id}/video/cover")
def stream_briefing_video_cover(briefing_id: str) -> FileResponse:
    cover_path = video_briefing.cover_file_path(briefing_id)
    if not cover_path.is_file():
        raise HTTPException(status_code=404, detail="该期简报尚未生成视频封面")
    return FileResponse(
        path=str(cover_path),
        media_type="image/png",
        filename=f"{briefing_id}.cover.png",
    )


@router.post("/briefings/{briefing_id}/video/publish")
def publish_briefing_video(briefing_id: str, payload: VideoPublishRequest) -> Dict[str, Any]:
    try:
        result = video_briefing.publish_briefing_video_to_douyin(
            briefing_id,
            title=payload.title,
            description=payload.description,
            tags=payload.tags,
            visibility=payload.visibility,
        )
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PublishError as exc:
        detail = f"{exc.message}：{exc.detail}" if exc.detail else exc.message
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"提交抖音发布失败：{exc}") from exc


@router.get("/feedback")
def list_feedback(limit: int = Query(default=50, ge=1, le=200)) -> Dict[str, Any]:
    return {"items": store.list_feedback_items(limit=limit)}


@router.delete("/feedback/{feedback_id}")
def delete_feedback(feedback_id: str) -> Dict[str, Any]:
    if not store.delete_feedback(feedback_id):
        raise HTTPException(status_code=404, detail="偏好记录不存在")
    return {"ok": True}


@router.post("/feedback")
def submit_feedback(payload: FeedbackRequest) -> Dict[str, Any]:
    try:
        item = store.add_feedback(
            briefing_id=payload.briefing_id,
            item_fingerprint=payload.item_fingerprint,
            title=payload.title,
            action=payload.action,
            note=payload.note,
            profile_id=payload.profile_id,
            source_name=payload.source_name,
        )
        return {"ok": True, "item": item}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ------------------------------------------------------------------ runs & audit


@router.post("/runs")
async def trigger_run(payload: RunCreateRequest) -> Dict[str, Any]:
    try:
        run = pipeline.pipeline_manager.start_run(
            payload.profile_id,
            force_ignore_seen=payload.force_ignore_seen,
            enable_enrich=payload.enable_enrich,
            trigger="manual",
        )
        return {"run": run}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/runs")
def list_runs(limit: int = Query(default=30, ge=1, le=200)) -> Dict[str, Any]:
    return {"items": store.list_runs(limit=limit)}


@router.get("/runs/{run_id}")
def get_run(run_id: str, include_audit: bool = Query(default=True)) -> Dict[str, Any]:
    run = store.get_run(run_id, include_audit=include_audit)
    if run is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return run


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str) -> Dict[str, Any]:
    run = pipeline.pipeline_manager.cancel_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return {"ok": True, "run": run}


@router.post("/runs/{run_id}/items/{item_id}/rescue")
async def rescue_item(
    run_id: str,
    item_id: str,
    ai_compose: bool = Query(default=False),
) -> Dict[str, Any]:
    try:
        if ai_compose:
            briefing = await pipeline.rescue_audit_item_with_ai(run_id, item_id)
        else:
            briefing = pipeline.rescue_audit_item(run_id, item_id)
        return {"ok": True, "briefing": briefing}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ------------------------------------------------------------------ sources


@router.get("/sources")
def list_sources(region: str = Query(default="all")) -> Dict[str, Any]:
    items = store.list_sources()
    if region in ("domestic", "overseas"):
        items = [s for s in items if s.get("region") == region]
    return {"items": items}


@router.post("/sources")
def create_source(payload: SourceCreateRequest) -> Dict[str, Any]:
    try:
        return {"item": store.create_source(payload.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/sources/{source_id}")
def update_source(source_id: str, payload: SourcePatchRequest) -> Dict[str, Any]:
    updated = store.update_source(source_id, payload.model_dump(exclude_none=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="信源不存在")
    return {"item": updated}


@router.delete("/sources/{source_id}")
def delete_source(source_id: str) -> Dict[str, Any]:
    if not store.delete_source(source_id):
        raise HTTPException(status_code=404, detail="信源不存在")
    return {"ok": True}


@router.post("/sources/{source_id}/test")
async def test_source(source_id: str) -> Dict[str, Any]:
    source = store.get_source(source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="信源不存在")
    items, err = await src_mod.fetch_source(source)
    ok = not err or bool(items)
    store.record_source_health(source_id, ok=ok, count=len(items), error=err)
    return {
        "ok": ok,
        "count": len(items),
        "error": err,
        "samples": [
            {"title": it.get("title", ""), "url": it.get("url", ""), "summary": it.get("summary", "")}
            for it in items[:5]
        ],
    }


@router.post("/sources/import-opml")
def import_opml(payload: OpmlImportRequest) -> Dict[str, Any]:
    try:
        parsed = src_mod.parse_opml(payload.opml_text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    existing_urls = {
        str((s.get("config") or {}).get("url") or "").strip()
        for s in store.list_sources()
        if s.get("type") == "rss"
    }
    created: List[Dict[str, Any]] = []
    skipped = 0
    for row in parsed:
        url = str((row.get("config") or {}).get("url") or "").strip()
        if url in existing_urls:
            skipped += 1
            continue
        existing_urls.add(url)
        created.append(store.create_source(row))
    return {"imported": len(created), "skipped": skipped, "items": created}


# ------------------------------------------------------------------ profiles


@router.get("/profiles")
def list_profiles() -> Dict[str, Any]:
    return {"items": store.list_profiles()}


@router.post("/profiles")
def create_profile(payload: ProfileCreateRequest) -> Dict[str, Any]:
    try:
        return {"item": store.create_profile(payload.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/profiles/{profile_id}")
def update_profile(profile_id: str, payload: ProfilePatchRequest) -> Dict[str, Any]:
    updated = store.update_profile(profile_id, payload.model_dump(exclude_none=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="主题档案不存在")
    return {"item": updated}


@router.post("/profiles/{profile_id}/mute-keyword")
def mute_profile_keyword(profile_id: str, payload: MuteKeywordRequest) -> Dict[str, Any]:
    try:
        updated = store.add_profile_blocked_keyword(profile_id, payload.keyword)
        return {"ok": True, "profile": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/profiles/{profile_id}/export")
def export_profile(profile_id: str) -> Dict[str, Any]:
    profile = store.get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="主题档案不存在")
    keys = (
        "name",
        "description",
        "region",
        "source_ids",
        "editorial_prompt",
        "blocked_keywords",
        "min_score",
        "max_items",
        "language",
        "enable_enrich",
        "schedule_time",
        "schedule_days",
    )
    return {k: profile.get(k) for k in keys}


@router.post("/profiles/import")
def import_profile(payload: ProfileImportRequest) -> Dict[str, Any]:
    try:
        parsed = store.parse_imported_profile(payload.content)
        created = store.create_profile(parsed)
        return {"ok": True, "item": created}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/profiles/{profile_id}")
def delete_profile(profile_id: str) -> Dict[str, Any]:
    if not store.delete_profile(profile_id):
        raise HTTPException(status_code=404, detail="主题档案不存在")
    return {"ok": True}


# ------------------------------------------------------------------ channels


@router.get("/channels")
def list_channels() -> Dict[str, Any]:
    return {"items": [store.public_channel(c) for c in store.list_channels()]}


@router.post("/channels")
def create_channel(payload: ChannelCreateRequest) -> Dict[str, Any]:
    try:
        item = store.create_channel(payload.model_dump())
        return {"item": store.public_channel(item)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/channels/{channel_id}")
def update_channel(channel_id: str, payload: ChannelPatchRequest) -> Dict[str, Any]:
    try:
        updated = store.update_channel(channel_id, payload.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="推送渠道不存在")
    return {"item": store.public_channel(updated)}


@router.delete("/channels/{channel_id}")
def delete_channel(channel_id: str) -> Dict[str, Any]:
    if not store.delete_channel(channel_id):
        raise HTTPException(status_code=404, detail="推送渠道不存在")
    return {"ok": True}


@router.post("/channels/{channel_id}/test")
async def test_channel(channel_id: str) -> Dict[str, Any]:
    channel = store.get_channel(channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="推送渠道不存在")
    return await delivery.test_channel(channel)
