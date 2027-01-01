# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 语音晨报 / 双人播客合成（零新增依赖，复用已安装的 ``edge-tts``）。

支持两种形态：
- ``broadcast``：单人专业晨报播音
- ``podcast``：双人对话播客（默认晓晓 + 云希交替播报，直接拼接同格式 MP3 帧，无需 ffmpeg）
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any, Dict, List

from api.services import model_settings
from api.services.tts_providers import EDGE_TTS_VOICES

from . import store

DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_PARTNER_VOICE = "zh-CN-YunxiNeural"
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def list_voices() -> List[Dict[str, str]]:
    return list(EDGE_TTS_VOICES)


def _fallback_broadcast_script(briefing: Dict[str, Any]) -> str:
    parts = [
        f"早上好，欢迎收听拾流 AI 简报。{briefing.get('title') or ''}。",
    ]
    overview = str(briefing.get("overview") or "").strip()
    if overview:
        parts.append(f"先看今日速览：{overview}")
    for idx, item in enumerate((briefing.get("items") or [])[:8], start=1):
        headline = str(item.get("headline") or item.get("title") or "").strip()
        summary = str(item.get("summary") or "").strip()
        why = str(item.get("why_it_matters") or "").strip()
        seg = f"第 {idx} 条，{headline}。{summary}"
        if why:
            seg += f"值得关注的是，{why}"
        parts.append(seg)
    parts.append("以上就是本期 AI 简报的全部内容，祝你今天效率满满，我们下期见。")
    return "\n\n".join(parts)


def _fallback_podcast_turns(briefing: Dict[str, Any]) -> List[Dict[str, str]]:
    turns: List[Dict[str, str]] = [
        {"speaker": "host_a", "text": f"哈喽大家好，欢迎来到今天的拾流 AI 播客，我是晓晓。"},
        {"speaker": "host_b", "text": f"大家好，我是云希。今天这份简报叫《{briefing.get('title') or 'AI 简报'}》，有什么最值得聊的？"},
    ]
    overview = str(briefing.get("overview") or "").strip()
    if overview:
        turns.append({"speaker": "host_a", "text": overview})
    for idx, item in enumerate((briefing.get("items") or [])[:6], start=1):
        headline = str(item.get("headline") or item.get("title") or "").strip()
        summary = str(item.get("summary") or "").strip()
        angle = str(item.get("angle") or item.get("why_it_matters") or "").strip()
        turns.append({"speaker": "host_b", "text": f"先来看第 {idx} 个重点：{headline}。具体是怎么回事？"})
        turns.append({"speaker": "host_a", "text": summary or headline})
        if angle:
            turns.append({"speaker": "host_b", "text": f"我觉得挺有启发的是，{angle}"})
    turns.append({"speaker": "host_a", "text": "好了，今天的分享就到这里，完整原文和选题建议都可以回到工作台查看，我们下期见！"})
    return turns


def _parse_turns(raw: str) -> List[Dict[str, str]]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = _CODE_FENCE_RE.sub("", text).strip()
    data: Any = None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("[")
        end = text.rfind("]")
        if start != -1 and end > start:
            try:
                data = json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                return []
    items = data.get("turns") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    turns: List[Dict[str, str]] = []
    for row in items:
        if not isinstance(row, dict):
            continue
        content = str(row.get("text") or "").strip()
        if not content:
            continue
        speaker = "host_b" if str(row.get("speaker") or "").lower() in ("host_b", "b", "guest") else "host_a"
        turns.append({"speaker": speaker, "text": content})
    return turns


async def _build_script(briefing: Dict[str, Any], style: str) -> Dict[str, Any]:
    profile = store.get_profile(str(briefing.get("profile_id") or "")) or {}
    model_id = str(profile.get("compose_model_id") or "")
    compact = {
        "title": briefing.get("title", ""),
        "overview": briefing.get("overview", ""),
        "items": [
            {
                "headline": it.get("headline") or it.get("title", ""),
                "summary": str(it.get("summary") or "")[:220],
                "why_it_matters": str(it.get("why_it_matters") or "")[:120],
                "angle": str(it.get("angle") or "")[:120],
            }
            for it in (briefing.get("items") or [])[:8]
        ],
    }
    try:
        llm_cfg = (
            model_settings.resolve_model_by_id(model_id)
            if model_id and model_id != "default"
            else model_settings.resolve_settings()
        )
        if style == "podcast":
            raw = await model_settings.chat(
                llm_cfg,
                [
                    {
                        "role": "system",
                        "content": (
                            "你是双人科技播客编导。把简报改写成晓晓(host_a)和云希(host_b)的自然对话播客稿，"
                            "共 10 到 16 轮，像朋友聊天一样有来有往，不要念 URL 或 Markdown 符号。"
                            '只输出 JSON：{"turns": [{"speaker": "host_a", "text": "..."}, {"speaker": "host_b", "text": "..."}]}'
                        ),
                    },
                    {"role": "user", "content": json.dumps(compact, ensure_ascii=False)},
                ],
                temperature=0.5,
                json_mode=True,
            )
            turns = _parse_turns(raw)
            if turns:
                script = "\n".join(
                    f"{'晓晓' if t['speaker'] == 'host_a' else '云希'}：{t['text']}" for t in turns
                )
                return {"script": script, "turns": turns}
        else:
            raw = await model_settings.chat(
                llm_cfg,
                [
                    {
                        "role": "system",
                        "content": (
                            "你是专业晨报主播。把简报改写成适合口语朗读的中文语音晨报稿（600-1100字），"
                            "开场问候自然，分段衔接顺畅，禁止出现 Markdown 符号、URL、括号备注。"
                            "直接输出纯文本播报稿。"
                        ),
                    },
                    {"role": "user", "content": json.dumps(compact, ensure_ascii=False)},
                ],
                temperature=0.4,
                json_mode=False,
            )
            cleaned = re.sub(r"[#*_`]+", "", raw).strip()
            if cleaned:
                return {"script": cleaned, "turns": [{"speaker": "host_a", "text": cleaned}]}
    except Exception:  # noqa: BLE001 - 大模型不可用时自动退回模板播报稿
        pass

    if style == "podcast":
        turns = _fallback_podcast_turns(briefing)
        script = "\n".join(
            f"{'晓晓' if t['speaker'] == 'host_a' else '云希'}：{t['text']}" for t in turns
        )
        return {"script": script, "turns": turns}
    script = _fallback_broadcast_script(briefing)
    return {"script": script, "turns": [{"speaker": "host_a", "text": script}]}


async def _synthesize_chunk(text: str, voice: str, rate: str) -> bytes:
    import edge_tts

    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate or "+0%")
    chunks: List[bytes] = []
    async for msg in comm.stream():
        if msg.get("type") == "audio":
            data = msg.get("data")
            if data:
                chunks.append(bytes(data))
    return b"".join(chunks)


async def generate_audio_briefing(
    briefing_id: str,
    *,
    style: str = "broadcast",
    voice: str = DEFAULT_VOICE,
    partner_voice: str = DEFAULT_PARTNER_VOICE,
    rate: str = "+0%",
) -> Dict[str, Any]:
    briefing = store.get_briefing(briefing_id)
    if briefing is None:
        raise ValueError("简报不存在")
    norm_style = "podcast" if style == "podcast" else "broadcast"
    voice_a = str(voice or DEFAULT_VOICE).strip()
    voice_b = str(partner_voice or DEFAULT_PARTNER_VOICE).strip()

    built = await _build_script(briefing, norm_style)
    turns: List[Dict[str, str]] = built["turns"]
    script: str = built["script"]

    sem = asyncio.Semaphore(4)

    async def _synth_turn(turn: Dict[str, str]) -> bytes:
        use_voice = voice_b if (norm_style == "podcast" and turn["speaker"] == "host_b") else voice_a
        async with sem:
            return await _synthesize_chunk(turn["text"], use_voice, rate)

    chunk_results = await asyncio.gather(*[_synth_turn(t) for t in turns])
    audio_parts = [chunk for chunk in chunk_results if chunk]

    full_audio = b"".join(audio_parts)
    if not full_audio:
        raise RuntimeError("语音合成未返回音频数据，请稍后重试")

    out_path = store.audio_file_path(briefing_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    tmp_path.write_bytes(full_audio)
    os.replace(tmp_path, out_path)

    meta = {
        "style": norm_style,
        "voice": voice_a,
        "partner_voice": voice_b if norm_style == "podcast" else "",
        "rate": rate or "+0%",
        "script": script,
        "turns": turns,
        "bytes": len(full_audio),
        "created_at": store.now_iso(),
        "audio_url": f"/api/briefing/briefings/{briefing_id}/audio",
    }
    meta_path = store.audio_meta_path(briefing_id)
    meta_tmp = meta_path.with_name(meta_path.name + ".tmp")
    meta_tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(meta_tmp, meta_path)
    return meta
