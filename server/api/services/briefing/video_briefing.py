# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 简报 → 抖音 9:16 竖屏短视频生成引擎（V2）。

核心升级（纯 CPU 可运行）：
1. 创作模式：默认「单条热点深度解读（single_deep）」5 镜强节奏结构，兼容「多条资讯速览（multi_digest）」
2. 图层分离：纯动态底层（Pexels/Pixabay 真实竖屏 B-roll 或满屏洁净实拍图运镜）+ 静止 RGBA 前景 UI 叠加层，
   彻底消灭「文字随底图晃动」和「下半屏 45% 死黑」
3. 爆款字幕：Noto Sans SC Bold 64px、粗描边、6~11 字短句快切、弹入动效与关键词双色高亮
4. 真实律动 BGM：支持自定义 MP3/WAV/M4A 或多轨合成律动配乐（新闻鼓点/科技脉冲/深度氛围）+ sidechaincompress 人声闪避
5. 拟真配音：支持火山引擎 / MiniMax / OpenAI 兼容网关，失败自动降级 Edge-TTS
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import paths
from media_downloader.ffmpeg import (
    encoder_args,
    ffmpeg_path,
    ffprobe_path,
    video_encoder,
)
from tools import utils

from api.services import model_settings
from api.services.notifications import notification_store

from . import digital_human, store, video_media, video_studio_config, video_tts
from .audio_briefing import DEFAULT_VOICE

WIDTH = 1080
HEIGHT = 1920
FPS = 30
XFADE_SEC = 0.28

_ASSETS_FONTS_DIR = Path(__file__).resolve().parents[2] / "assets" / "watermark_fonts"
FONT_PATH = _ASSETS_FONTS_DIR / "NotoSansSC-Regular.otf"
FONT_BOLD_PATH = _ASSETS_FONTS_DIR / "NotoSansSC-Bold.otf"

_FONT_CANDIDATES_REGULAR = (
    str(FONT_PATH),
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)
_FONT_CANDIDATES_BOLD = (
    str(FONT_BOLD_PATH),
    "C:/Windows/Fonts/msyhbd.ttc",
    str(FONT_PATH),
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
)

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")
_BVID_RE = re.compile(r"\b(BV[0-9A-Za-z]{10})\b")
_STAT_RE = re.compile(
    r"(?:最高|高达|超|约|破|涨|跌|补|降|增|省)?\s*\d+(?:\.\d+)?\s*(?:%|％|万亿|亿|万|元|美元|倍|天|小时|分钟|年|个|家|款|次|比\d+)"
)
_ASS_HIGHLIGHT_RE = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:%|％|万亿|亿|万|元|美元|倍|天|小时|年|个|家|款|次)|「[^」]{1,12}」|《[^》]{1,12}》)"
)

THEMES: Dict[str, Dict[str, str]] = {
    "tech_dark": {
        "label": "深色科技",
        "bg": "#0B1020",
        "bg_top": "#121B33",
        "card_bg": "#151D31",
        "card_border": "#2A3654",
        "accent": "#38BDF8",
        "accent_text": "#07111F",
        "text": "#F8FAFC",
        "muted": "#CBD5E1",
        "badge_bg": "#0F172A",
        "progress_bg": "#1E293B",
        "sub_primary": "&H00FFFFFF",
        "sub_outline": "&H0005080F",
    },
    "clean_light": {
        "label": "极简白卡",
        "bg": "#1E2025",
        "bg_top": "#2B2F37",
        "card_bg": "#F8F7F4",
        "card_border": "#E5E3DC",
        "accent": "#F59E0B",
        "accent_text": "#141413",
        "text": "#FFFFFF",
        "muted": "#E2E8F0",
        "badge_bg": "#1F242C",
        "progress_bg": "#3A3F4B",
        "sub_primary": "&H00FFFFFF",
        "sub_outline": "&H00141413",
    },
    "finance_gold": {
        "label": "财经黑金",
        "bg": "#110E0B",
        "bg_top": "#1E1811",
        "card_bg": "#1A1510",
        "card_border": "#4A3C24",
        "accent": "#FACC15",
        "accent_text": "#120F0A",
        "text": "#FFFBEB",
        "muted": "#E5D8BF",
        "badge_bg": "#241D13",
        "progress_bg": "#2D2518",
        "sub_primary": "&H00E8F9FF",
        "sub_outline": "&H00080705",
    },
}

VALID_SCRIPT_MODES = ("single_deep", "multi_digest")
VALID_BGM_STYLES = video_studio_config.VALID_BGM_STYLES


def list_themes() -> List[Dict[str, str]]:
    return [{"id": k, "label": v["label"]} for k, v in THEMES.items()]


def video_dir() -> Path:
    return Path(paths.DATA_DIR) / "briefing_videos"


def video_file_path(briefing_id: str) -> Path:
    return video_dir() / f"{briefing_id}.mp4"


def cover_file_path(briefing_id: str) -> Path:
    return video_dir() / f"{briefing_id}.cover.png"


def video_meta_path(briefing_id: str) -> Path:
    return video_dir() / f"{briefing_id}.json"


def briefing_work_id(briefing_id: str) -> str:
    return f"bv_{briefing_id}"


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _extract_bvid(url: str) -> str:
    m = _BVID_RE.search(str(url or ""))
    return m.group(1) if m else ""


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
    for p in candidates:
        if Path(p).is_file():
            try:
                return ImageFont.truetype(p, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0])


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    max_width: int,
    max_lines: int = 0,
) -> List[str]:
    raw = str(text or "").replace("\r", "")
    lines: List[str] = []
    for paragraph in raw.split("\n"):
        p = paragraph.strip()
        if not p:
            continue
        cur = ""
        for ch in p:
            cand = cur + ch
            if _text_width(draw, cand, font) <= max_width:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = ch
                if max_lines and len(lines) >= max_lines:
                    break
        if cur and (not max_lines or len(lines) < max_lines):
            lines.append(cur)
        if max_lines and len(lines) >= max_lines:
            break
    if max_lines and len(lines) == max_lines and lines:
        last = lines[-1]
        if len(raw.replace("\n", "")) > sum(len(x) for x in lines):
            while last and _text_width(draw, last + "…", font) > max_width:
                last = last[:-1]
            lines[-1] = last + "…"
    return lines


def _parse_json_object(raw: str) -> Dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = _CODE_FENCE_RE.sub("", text).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}
        return {}


def _extract_key_stat(text: str) -> str:
    m = _STAT_RE.search(str(text or ""))
    return m.group(0).strip()[:12] if m else ""


def _item_media_url(item: Dict[str, Any]) -> str:
    for k in ("image_url", "cover", "thumbnail", "pic", "img"):
        v = str(item.get(k) or "").strip()
        if v.startswith(("http://", "https://")):
            return v
    return ""


def _select_items(
    briefing: Dict[str, Any],
    item_indices: Optional[List[int]],
    *,
    script_mode: str = "single_deep",
) -> List[Dict[str, Any]]:
    all_items = list(briefing.get("items") or [])
    if not all_items:
        return []
    picked: List[Dict[str, Any]] = []
    if item_indices:
        seen: set[int] = set()
        for idx in item_indices:
            try:
                i = int(idx)
            except (TypeError, ValueError):
                continue
            if 0 <= i < len(all_items) and i not in seen:
                seen.add(i)
                picked.append(all_items[i])
    if not picked:
        picked = all_items[:1] if script_mode == "single_deep" else all_items[:4]
    return picked[:1] if script_mode == "single_deep" else picked[:6]


def _pick_auto_bgm_style(briefing: Dict[str, Any], selected_items: List[Dict[str, Any]]) -> str:
    blob = " ".join(
        [
            str(briefing.get("title") or ""),
            *(str(it.get("headline") or it.get("title") or "") for it in selected_items[:3]),
        ]
    ).lower()
    if any(k in blob for k in ("ai", "大模型", "芯片", "gpt", "claude", "deepseek", "机器人", "科技", "算力")):
        return "tech_drive"
    if any(k in blob for k in ("安理会", "俄美", "俄乌", "外交", "深度", "制裁", "战争", "危机", "金融", "财经")):
        return "deep_focus"
    return "news_pulse"


# ------------------------------------------------------------------ script & storyboard


def _fallback_single_deep_script(briefing: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
    hl = str(item.get("headline") or item.get("title") or briefing.get("title") or "今日重磅").strip()
    summary = str(item.get("summary") or "").strip()
    kps = [str(p).strip() for p in (item.get("key_points") or []) if str(p).strip()]
    why = str(item.get("why_it_matters") or "").strip()
    angle = str(item.get("angle") or "").strip()
    source = str(item.get("source_name") or "").strip()
    stat = _extract_key_stat(f"{hl} {summary}")
    img_url = _item_media_url(item)
    art_url = str(item.get("url") or "")
    vis_q = video_media.infer_visual_query({"headline": hl, "narration": summary})

    fact_line = kps[0] if kps else summary[:55]
    logic_line = kps[1] if len(kps) > 1 else (summary[45:105] or "真正值得看的，是它背后的信号。")
    impact_line = why or angle or "接下来几天，这件事很可能会持续发酵。"

    scenes = [
        {
            "kind": "hook",
            "badge": "重磅速递",
            "headline": hl[:18],
            "key_stat": stat,
            "bullets": [f"核心看点：{hl[:16]}"],
            "narration": f"刚出来的消息，直接冲上热榜！{hl[:24]}，背后的信号非常不一般。",
            "visual_query": vis_q,
            "source": source,
            "score": item.get("score"),
            "image_url": img_url,
            "article_url": art_url,
        },
        {
            "kind": "item",
            "badge": "01 · 核心事实",
            "headline": "到底发生了什么？",
            "key_stat": stat,
            "bullets": [fact_line[:18]],
            "narration": f"先说清楚事实：{fact_line[:68]}。",
            "visual_query": vis_q,
            "source": source,
            "score": item.get("score"),
            "image_url": img_url,
            "article_url": art_url,
        },
        {
            "kind": "item",
            "badge": "02 · 关键细节",
            "headline": "真正反常的地方",
            "key_stat": "",
            "bullets": [logic_line[:18]],
            "narration": f"但真正让人意外的在这儿：{logic_line[:68]}。",
            "visual_query": vis_q,
            "source": source,
            "score": None,
            "image_url": img_url,
            "article_url": art_url,
        },
        {
            "kind": "item",
            "badge": "03 · 直接影响",
            "headline": "接下来会怎么走？",
            "key_stat": "",
            "bullets": [impact_line[:18]],
            "narration": f"说白了，{impact_line[:72]}。",
            "visual_query": vis_q,
            "source": source,
            "score": None,
            "image_url": img_url,
            "article_url": art_url,
        },
        {
            "kind": "outro",
            "badge": "你怎么看",
            "headline": "这一波你怎么判断？",
            "key_stat": "",
            "bullets": ["评论区聊聊你的观点"],
            "narration": "你怎么看这件事？评论区说说你的判断，关注我，明天继续拆热点。",
            "visual_query": vis_q,
            "source": "",
            "score": None,
            "image_url": img_url,
            "article_url": art_url,
        },
    ]
    tags = [str(t).strip().lstrip("#") for t in (item.get("tags") or []) if str(t).strip()]
    for base in ("深度解读", "每日热点", "资讯速览"):
        if base not in tags:
            tags.append(base)
    return {
        "douyin_title": hl[:32],
        "douyin_desc": (summary or hl)[:180],
        "douyin_tags": tags[:5],
        "cover_title": hl[:12],
        "cover_subtitle": (why or "40秒看懂关键信号")[:22],
        "scenes": scenes,
    }


def _fallback_video_script(
    briefing: Dict[str, Any],
    selected_items: List[Dict[str, Any]],
    *,
    script_mode: str = "multi_digest",
) -> Dict[str, Any]:
    if script_mode == "single_deep" and selected_items:
        return _fallback_single_deep_script(briefing, selected_items[0])

    title = str(briefing.get("title") or "今日重点速递").strip()
    date_str = str(briefing.get("date_str") or store.today_str()).strip()
    count = len(selected_items)
    top_headline = (
        str(selected_items[0].get("headline") or selected_items[0].get("title") or "").strip()
        if selected_items
        else title
    )
    top_stat = _extract_key_stat(
        f"{top_headline} {selected_items[0].get('summary', '') if selected_items else ''}"
    )
    cover_title = f"{top_headline[:12]}" if top_headline else title[:12]
    scenes: List[Dict[str, Any]] = [
        {
            "kind": "hook",
            "badge": f"今日速览 · {date_str}",
            "headline": f"今天最狠的 {count} 条动态",
            "key_stat": top_stat,
            "bullets": [str(it.get("headline") or it.get("title") or "")[:18] for it in selected_items[:1]],
            "narration": f"先看重点！今天有 {count} 条必须盯紧的变化，第一条就炸裂：{top_headline[:20]}。",
            "visual_query": video_media.infer_visual_query({"headline": top_headline}),
            "source": str(briefing.get("profile_name") or ""),
            "score": None,
            "image_url": _item_media_url(selected_items[0]) if selected_items else "",
            "article_url": str(selected_items[0].get("url") or "") if selected_items else "",
        }
    ]
    for idx, it in enumerate(selected_items, start=1):
        hl = str(it.get("headline") or it.get("title") or "").strip()
        summary = str(it.get("summary") or "").strip()
        kps = [str(p).strip()[:18] for p in (it.get("key_points") or []) if str(p).strip()][:1]
        why = str(it.get("why_it_matters") or "").strip()
        stat = _extract_key_stat(f"{hl} {summary}")
        narration = f"第 {idx} 条，{hl}。说白了，{summary[:70]}"
        if why:
            narration += f" 关键点是，{why[:34]}"
        scenes.append(
            {
                "kind": "item",
                "badge": f"0{idx} · 重点",
                "headline": hl[:20],
                "key_stat": stat,
                "bullets": kps or ([summary[:18]] if summary else []),
                "narration": _SPACE_RE.sub(" ", narration).strip()[:160],
                "visual_query": video_media.infer_visual_query({"headline": hl, "narration": summary}),
                "source": str(it.get("source_name") or ""),
                "score": it.get("score"),
                "image_url": _item_media_url(it),
                "article_url": str(it.get("url") or ""),
            }
        )
    scenes.append(
        {
            "kind": "outro",
            "badge": "下期见",
            "headline": "这几条你最关注哪个？",
            "key_stat": "",
            "bullets": ["评论区聊聊你的判断"],
            "narration": "这几条里哪个影响最大？评论区聊聊，关注我，明天继续 1 分钟看懂重点。",
            "visual_query": "modern city skyline night",
            "source": "",
            "score": None,
            "image_url": "",
            "article_url": "",
        }
    )

    tags = []
    for it in selected_items:
        for t in it.get("tags") or []:
            ts = str(t).strip().lstrip("#")
            if ts and ts not in tags:
                tags.append(ts)
    for base in ("每日热点", "科技资讯", "情报速览"):
        if base not in tags:
            tags.append(base)
    return {
        "douyin_title": f"{title[:24]} | {count}条重点速览",
        "douyin_desc": str(briefing.get("overview") or title)[:160],
        "douyin_tags": tags[:5],
        "cover_title": cover_title,
        "cover_subtitle": f"{date_str} · 精选 {count} 条核心变化",
        "scenes": scenes,
    }


async def _build_video_script(
    briefing: Dict[str, Any],
    selected_items: List[Dict[str, Any]],
    *,
    script_mode: str = "single_deep",
) -> Dict[str, Any]:
    if not selected_items:
        return _fallback_video_script(briefing, selected_items, script_mode=script_mode)

    compact_items = [
        {
            "index": idx,
            "headline": str(it.get("headline") or it.get("title") or ""),
            "summary": str(it.get("summary") or "")[:260],
            "key_points": [str(p) for p in (it.get("key_points") or [])[:4]],
            "why_it_matters": str(it.get("why_it_matters") or "")[:160],
            "angle": str(it.get("angle") or "")[:120],
            "source": str(it.get("source_name") or ""),
            "score": it.get("score"),
        }
        for idx, it in enumerate(selected_items, start=1)
    ]

    try:
        profile = store.get_profile(str(briefing.get("profile_id") or "")) or {}
        model_id = str(profile.get("compose_model_id") or "").strip()
        llm_cfg = (
            model_settings.resolve_model_by_id(model_id)
            if model_id and model_id != "default"
            else model_settings.resolve_settings()
        )
        if str(llm_cfg.get("provider") or "") != "ollama" and not str(llm_cfg.get("api_key") or "").strip():
            return _fallback_video_script(briefing, selected_items, script_mode=script_mode)

        if script_mode == "single_deep":
            system_prompt = (
                "你是抖音百万粉深度资讯编导。请把这 1 条热点拆解成 35-50 秒、强完播率的 5 镜竖屏口播脚本。\n"
                "硬性规则：\n"
                "1. 严禁「大家好」「欢迎收看」「以上就是」等套话，第 1 句必须抛反差/冲突/数字钩子。\n"
                "2. scenes 严格 5 镜：hook（3秒钩子）→ item（核心事实）→ item（关键反转/底层逻辑）→ item（直接影响）→ outro（引发评论区站队的犀利提问）。\n"
                "3. narration 像真人快节奏聊天：短句断句（每小句≤12字），禁止 URL/Markdown/括号。\n"
                "4. 每镜必须输出 visual_query：2-4 个英文视觉镜头词（如 \"united nations meeting\"、\"electric car night\"、\"stock market screen\"），用于拉取真实高清竖屏视频素材。\n"
                "5. key_stat 为极短大字视觉锚点（≤10字，如「31比1」「最高补1.3万」，无关键数字可留空）。\n"
                "6. headline ≤16字，bullets 仅 1 条精炼副标（≤18字），cover_title ≤12字。\n"
                "只输出一个 JSON 对象：\n"
                '{"douyin_title":"...","douyin_desc":"...","douyin_tags":["标签1","标签2"],'
                '"cover_title":"...","cover_subtitle":"...",'
                '"scenes":[{"kind":"hook|item|outro","badge":"...","headline":"...","key_stat":"...",'
                '"bullets":["..."],"narration":"...","visual_query":"english words","source":"...","score":null}]}'
            )
        else:
            system_prompt = (
                "你是抖音高完播率科技/财经/热点资讯口播编导。把精选简报拆解成 45-70 秒竖屏短视频脚本。\n"
                "硬性要求：\n"
                "1. 严禁「大家好」「今天是」「欢迎收看」「以上就是」等套话。\n"
                "2. scenes 依次包含：1 个 hook + 每个条目 1 个 item + 1 个 outro。\n"
                "3. narration 短句断句（每小句≤12字），口语化，禁止 URL/Markdown/括号。\n"
                "4. 每镜必须输出 visual_query：2-4 个英文视觉镜头词（用于匹配真实高清竖屏视频素材）。\n"
                "5. key_stat ≤10字，headline 8-18字，bullets 仅 1 条短副标（≤18字），cover_title 6-12字。\n"
                "只输出一个 JSON 对象：\n"
                '{"douyin_title":"...","douyin_desc":"...","douyin_tags":["标签1","标签2"],'
                '"cover_title":"...","cover_subtitle":"...",'
                '"scenes":[{"kind":"hook|item|outro","badge":"...","headline":"...","key_stat":"...",'
                '"bullets":["..."],"narration":"...","visual_query":"english words","source":"...","score":null}]}'
            )

        raw = await model_settings.chat(
            llm_cfg,
            [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "title": briefing.get("title", ""),
                            "date_str": briefing.get("date_str", ""),
                            "overview": str(briefing.get("overview") or "")[:200],
                            "items": compact_items,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            temperature=0.55,
            json_mode=True,
        )
        parsed = _parse_json_object(raw)
        raw_scenes = parsed.get("scenes") or []
        if isinstance(raw_scenes, list) and len(raw_scenes) >= 2:
            scenes: List[Dict[str, Any]] = []
            item_cursor = 0
            for s in raw_scenes[:8]:
                if not isinstance(s, dict):
                    continue
                narration = re.sub(r"[#*_`]+", "", str(s.get("narration") or "")).strip()
                headline = str(s.get("headline") or "").strip()
                if not narration or not headline:
                    continue
                kind = str(s.get("kind") or "item").strip().lower()
                if kind not in ("hook", "item", "outro"):
                    kind = "item"
                bullets = [str(b).strip()[:22] for b in (s.get("bullets") or []) if str(b).strip()][:2]
                if script_mode == "single_deep":
                    src_item = selected_items[0]
                elif kind == "item" and item_cursor < len(selected_items):
                    src_item = selected_items[item_cursor]
                    item_cursor += 1
                elif kind == "hook" and selected_items:
                    src_item = selected_items[0]
                else:
                    src_item = {}
                key_stat = str(s.get("key_stat") or "").strip()[:12]
                if not key_stat and kind != "outro":
                    key_stat = _extract_key_stat(f"{headline} {narration}")
                vq = video_media.infer_visual_query(
                    {
                        "visual_query": str(s.get("visual_query") or ""),
                        "headline": headline,
                        "narration": narration,
                    }
                )
                scenes.append(
                    {
                        "kind": kind,
                        "badge": str(s.get("badge") or ("重磅速递" if kind == "hook" else "你怎么看" if kind == "outro" else "重点解读")).strip()[:14],
                        "headline": headline[:24],
                        "key_stat": key_stat,
                        "bullets": bullets,
                        "narration": narration[:180],
                        "visual_query": vq,
                        "source": str(s.get("source") or src_item.get("source_name") or "").strip()[:24],
                        "score": s.get("score") if s.get("score") is not None else src_item.get("score"),
                        "image_url": _item_media_url(src_item),
                        "article_url": str(src_item.get("url") or ""),
                    }
                )
            if len(scenes) >= 2:
                tags = [str(t).strip().lstrip("#") for t in (parsed.get("douyin_tags") or []) if str(t).strip()][:5]
                return {
                    "douyin_title": str(parsed.get("douyin_title") or briefing.get("title") or "").strip()[:48],
                    "douyin_desc": str(parsed.get("douyin_desc") or briefing.get("overview") or "").strip()[:220],
                    "douyin_tags": tags or ["每日热点", "深度解读", "资讯速览"],
                    "cover_title": str(parsed.get("cover_title") or scenes[0]["headline"]).strip()[:16],
                    "cover_subtitle": str(parsed.get("cover_subtitle") or f"{briefing.get('date_str', '')} · 深度拆解").strip()[:28],
                    "scenes": scenes,
                }
    except Exception:  # noqa: BLE001
        pass

    return _fallback_video_script(briefing, selected_items, script_mode=script_mode)


# ------------------------------------------------------------------ layered rendering (Pillow)


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    h = str(hex_color or "#000000").lstrip("#")
    if len(h) != 6:
        return (15, 17, 23, alpha)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def _draw_vertical_gradient(
    canvas: Image.Image,
    y0: int,
    y1: int,
    rgb: Tuple[int, int, int],
    alpha_start: int,
    alpha_end: int,
) -> None:
    h = max(1, y1 - y0)
    overlay = Image.new("RGBA", (WIDTH, h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    for row in range(h):
        t = row / max(1, h - 1)
        a = int(alpha_start + (alpha_end - alpha_start) * t)
        odraw.line([(0, row), (WIDTH, row)], fill=(rgb[0], rgb[1], rgb[2], max(0, min(255, a))))
    canvas.alpha_composite(overlay, dest=(0, y0))


def _draw_text_shadow(
    draw: ImageDraw.ImageDraw,
    pos: Tuple[int, int],
    text: str,
    font: Any,
    fill: Tuple[int, int, int, int],
    shadow_color: Tuple[int, int, int, int] = (0, 0, 0, 195),
    offset: Tuple[int, int] = (0, 3),
) -> None:
    draw.text((pos[0] + offset[0], pos[1] + offset[1]), text, font=font, fill=shadow_color)
    draw.text(pos, text, font=font, fill=fill)


def _build_gradient_backdrop(theme: Dict[str, str], variant: int = 0) -> Image.Image:
    """无实拍图时的电影感暗色光斑渐变底图（满屏 1080×1920，无死黑）。"""
    bg_rgb = _hex_to_rgba(theme["bg"], 255)[:3]
    top_rgb = _hex_to_rgba(theme["bg_top"], 255)[:3]
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (*bg_rgb, 255))
    _draw_vertical_gradient(canvas, 0, HEIGHT, top_rgb, 210, 0)

    glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    accent_rgb = _hex_to_rgba(theme["accent"], 255)[:3]
    shift_x = (variant % 3) * 140 - 120
    gdraw.ellipse([WIDTH - 640 + shift_x, -220, WIDTH + 260 + shift_x, 680], fill=(*accent_rgb, 68))
    gdraw.ellipse([-320 - shift_x // 2, 760, 560 - shift_x // 2, 1640], fill=(*accent_rgb, 44))
    gdraw.ellipse([260, HEIGHT - 520, WIDTH + 180, HEIGHT + 220], fill=(*top_rgb, 110))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=110))
    return Image.alpha_composite(canvas, glow)


def render_scene_bg_image(
    theme_id: str,
    output_path: Path,
    bg_image_path: Optional[Path] = None,
    variant: int = 0,
) -> Path:
    """生成纯满屏背景底图（无任何文字/UI），彻底消除横图上下黑块与下半屏死黑。"""
    theme = THEMES.get(theme_id) or THEMES["tech_dark"]
    canvas: Optional[Image.Image] = None
    if bg_image_path and bg_image_path.is_file():
        try:
            with Image.open(bg_image_path) as raw:
                src = raw.convert("RGB")
                # 统一满屏铺满 1080×1920（略微提亮对比，确保前景暗罩层次分明）
                fitted = ImageOps.fit(src, (WIDTH, HEIGHT), method=Image.Resampling.LANCZOS).convert("RGBA")
                canvas = fitted
        except Exception:
            canvas = None
    if canvas is None:
        canvas = _build_gradient_backdrop(theme, variant=variant)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(str(output_path), format="JPEG", quality=92)
    return output_path


def render_scene_overlay_png(
    scene: Dict[str, Any],
    scene_index: int,
    total_scenes: int,
    theme_id: str,
    output_path: Path,
    shot_index: int = 0,
) -> Path:
    """生成 1080×1920 RGBA 透明前景叠加层：前景文字与进度条在视频播放时纹丝不动。"""
    theme = THEMES.get(theme_id) or THEMES["tech_dark"]
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))

    # 顶部与底部柔和暗罩，保证标题栏、焦点大字与底部快切字幕高对比可读
    _draw_vertical_gradient(canvas, 0, 480, (6, 9, 15), 210, 0)
    _draw_vertical_gradient(canvas, 860, 1340, (6, 9, 15), 0, 185)
    _draw_vertical_gradient(canvas, 1340, HEIGHT, (6, 9, 15), 185, 228)

    draw = ImageDraw.Draw(canvas)
    # 抖音 9:16 安全区：顶部 >= 170px，右侧避开点赞栏 >= 140px，底部避开文案栏 >= 380px
    left = 60
    right = WIDTH - 140
    content_w = right - left

    accent_rgba = _hex_to_rgba(theme["accent"], 255)
    accent_text = _hex_to_rgba(theme["accent_text"], 255)

    # 1. 顶部纤细进度条
    bar_y = 186
    bar_h = 8
    draw.rounded_rectangle([left, bar_y, right, bar_y + bar_h], radius=4, fill=(255, 255, 255, 85))
    ratio = max(0.08, min(1.0, (scene_index + 1) / max(1, total_scenes)))
    fill_x = left + int(content_w * ratio)
    draw.rounded_rectangle([left, bar_y, fill_x, bar_y + bar_h], radius=4, fill=accent_rgba)

    f_badge = _load_font(28, bold=True)
    f_headline = _load_font(54, bold=True)
    f_sub = _load_font(31, bold=False)
    f_meta = _load_font(24, bold=False)
    f_stat = _load_font(86, bold=True)

    # 2. 顶部栏目徽章 + 来源
    top_y = 216
    badge_text = str(scene.get("badge") or f"重点 {scene_index + 1}")
    bw = _text_width(draw, badge_text, f_badge) + 38
    draw.rounded_rectangle([left, top_y, left + bw, top_y + 52], radius=12, fill=accent_rgba)
    draw.text((left + 19, top_y + 9), badge_text, font=f_badge, fill=accent_text)

    source = str(scene.get("source") or "").strip()
    if source:
        src_text = f"来源 · {source}"
        sw = _text_width(draw, src_text, f_meta) + 30
        sx0 = left + bw + 14
        if sx0 + sw <= right:
            draw.rounded_rectangle([sx0, top_y + 4, sx0 + sw, top_y + 48], radius=10, fill=(0, 0, 0, 145))
            draw.text((sx0 + 15, top_y + 11), src_text, font=f_meta, fill=(226, 232, 240, 235))

    # 3. 顶部新闻标题毛玻璃栏（位于顶部安全区下方，留出中间 520~980px 纯净动态画面）
    panel_top = 286
    hl_lines = _wrap_text(draw, str(scene.get("headline") or ""), f_headline, content_w - 56, max_lines=2)
    bullets = [str(b).strip() for b in (scene.get("bullets") or []) if str(b).strip()]
    sub_text = bullets[shot_index % len(bullets)] if bullets else ""
    sub_lines = _wrap_text(draw, sub_text, f_sub, content_w - 56, max_lines=1) if sub_text else []

    panel_h = 34 + len(hl_lines) * 70 + (48 if sub_lines else 0) + 18
    panel_rect = [left, panel_top, right, panel_top + panel_h]
    draw.rounded_rectangle(panel_rect, radius=20, fill=(10, 14, 24, 175), outline=(255, 255, 255, 42), width=2)
    # 左侧强调竖条
    draw.rounded_rectangle([left + 16, panel_top + 22, left + 25, panel_top + panel_h - 22], radius=4, fill=accent_rgba)

    ty = panel_top + 22
    for line in hl_lines:
        _draw_text_shadow(draw, (left + 42, ty), line, f_headline, fill=(255, 255, 255, 255))
        ty += 70
    if sub_lines:
        ty += 6
        _draw_text_shadow(draw, (left + 42, ty), sub_lines[0], f_sub, fill=(226, 232, 240, 235))

    # 4. 视觉焦点大字（数据锚点，位于中下黄金区 y≈1040，彻底填补视觉重心）
    key_stat = str(scene.get("key_stat") or "").strip()
    if key_stat:
        stat_y = 1045
        stat_w = _text_width(draw, key_stat, f_stat)
        pill_pad_x = 34
        pill_w = min(content_w, stat_w + pill_pad_x * 2)
        draw.rounded_rectangle(
            [left, stat_y - 12, left + pill_w, stat_y + 114],
            radius=22,
            fill=(8, 12, 22, 170),
            outline=(*accent_rgba[:3], 220),
            width=3,
        )
        _draw_text_shadow(
            draw,
            (left + pill_pad_x, stat_y),
            key_stat,
            f_stat,
            fill=accent_rgba,
            shadow_color=(0, 0, 0, 220),
            offset=(0, 4),
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(output_path), format="PNG")
    return output_path


def render_cover_image(
    cover_title: str,
    cover_subtitle: str,
    theme_id: str,
    output_path: Path,
    bg_image_path: Optional[Path] = None,
) -> Path:
    """满屏竖版封面图（横图同样全屏裁切铺满，彻底消除上下黑块）。"""
    theme = THEMES.get(theme_id) or THEMES["tech_dark"]
    tmp_bg: Optional[Image.Image] = None
    if bg_image_path and bg_image_path.is_file():
        try:
            with Image.open(bg_image_path) as raw:
                tmp_bg = ImageOps.fit(raw.convert("RGB"), (WIDTH, HEIGHT), method=Image.Resampling.LANCZOS).convert("RGBA")
        except Exception:
            tmp_bg = None
    canvas = tmp_bg if tmp_bg is not None else _build_gradient_backdrop(theme, variant=0)

    _draw_vertical_gradient(canvas, 0, 420, (6, 9, 15), 140, 0)
    _draw_vertical_gradient(canvas, 780, HEIGHT, (6, 9, 15), 0, 238)

    draw = ImageDraw.Draw(canvas)
    f_badge = _load_font(32, bold=True)
    f_title = _load_font(98, bold=True)
    f_sub = _load_font(42, bold=False)

    top_y = 980
    accent_rgba = _hex_to_rgba(theme["accent"], 255)
    draw.rounded_rectangle([76, top_y, 286, top_y + 64], radius=14, fill=accent_rgba)
    draw.text((108, top_y + 12), "今日热点", font=f_badge, fill=_hex_to_rgba(theme["accent_text"], 255))

    title_lines = _wrap_text(draw, cover_title or "今日重点速览", f_title, WIDTH - 152, max_lines=3)
    y = top_y + 102
    for line in title_lines:
        _draw_text_shadow(draw, (76, y), line, f_title, fill=(255, 255, 255, 255), offset=(0, 5))
        y += 126

    draw.rounded_rectangle([76, y + 18, 256, y + 30], radius=6, fill=accent_rgba)
    sub_lines = _wrap_text(draw, cover_subtitle or "", f_sub, WIDTH - 152, max_lines=2)
    sy = y + 60
    for line in sub_lines:
        _draw_text_shadow(draw, (76, sy), line, f_sub, fill=(226, 232, 240, 240))
        sy += 58

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(str(output_path), format="PNG")
    return output_path


def render_scene_frame(
    scene: Dict[str, Any],
    scene_index: int,
    total_scenes: int,
    theme_id: str,
    output_path: Path,
    bg_image_path: Optional[Path] = None,
    shot_index: int = 0,
) -> Path:
    """兼容接口：把纯底图与 RGBA 前景叠加层合成为单张 1080×1920 PNG。"""
    tmp_bg = output_path.with_name(f"._bg_{output_path.stem}.jpg")
    tmp_ov = output_path.with_name(f"._ov_{output_path.stem}.png")
    try:
        render_scene_bg_image(theme_id, tmp_bg, bg_image_path=bg_image_path, variant=scene_index + shot_index)
        render_scene_overlay_png(scene, scene_index, total_scenes, theme_id, tmp_ov, shot_index=shot_index)
        with Image.open(tmp_bg) as bg_im, Image.open(tmp_ov) as ov_im:
            merged = Image.alpha_composite(bg_im.convert("RGBA"), ov_im.convert("RGBA"))
            output_path.parent.mkdir(parents=True, exist_ok=True)
            merged.convert("RGB").save(str(output_path), format="PNG")
        return output_path
    finally:
        tmp_bg.unlink(missing_ok=True)
        tmp_ov.unlink(missing_ok=True)


# ------------------------------------------------------------------ ASS punchy subtitles


def _probe_audio_duration(audio_path: Path) -> float:
    return video_tts.probe_audio_duration(audio_path)


def _fmt_ass_time(sec: float) -> str:
    s = max(0.0, float(sec))
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    rem = s % 60
    return f"{h}:{m:02d}:{rem:05.2f}"


def _split_punchy_chunks(text: str, max_chars: int = 11) -> List[str]:
    """将长口播句拆为抖音爆款短句（每屏 6~11 字单行快切）。"""
    clean = _SPACE_RE.sub(" ", str(text or "")).strip()
    if not clean:
        return []
    raw_clauses = [c.strip() for c in re.split(r"[，。！？；：、,.!?;:]+", clean) if c.strip()]
    if not raw_clauses:
        raw_clauses = [clean]
    chunks: List[str] = []
    for clause in raw_clauses:
        cur = clause
        while len(cur) > max_chars:
            chunks.append(cur[:max_chars].strip())
            cur = cur[max_chars:].strip()
        if cur:
            chunks.append(cur)
    return chunks


def _highlight_ass_keywords(text: str, accent_ass_color: str = "&H0000D7FF&") -> str:
    """将数字/单位/书名号关键词高亮为醒目副色，强化抖音资讯节奏感。"""
    return _ASS_HIGHLIGHT_RE.sub(
        lambda m: rf"{{\c{accent_ass_color}\b1}}{m.group(1)}{{\r}}",
        str(text or ""),
    )


def _build_ass_subtitles(
    scene_timings: List[Dict[str, Any]],
    theme_id: str,
    has_avatar: bool = False,
) -> str:
    theme = THEMES.get(theme_id) or THEMES["tech_dark"]
    margin_r = 360 if has_avatar else 120
    max_chars = 9 if has_avatar else 11
    header = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {WIDTH}",
            f"PlayResY: {HEIGHT}",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            f"Style: Default,Noto Sans SC,64,{theme['sub_primary']},&H000000FF,{theme['sub_outline']},&HA0000000,1,0,0,0,100,100,1,0,1,6,2,2,64,{margin_r},425,1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )
    events: List[str] = []

    def _emit_span(start_t: float, end_t: float, raw_text: str) -> None:
        chunks = _split_punchy_chunks(raw_text, max_chars=max_chars)
        if not chunks:
            return
        span = max(0.35, end_t - start_t)
        total_w = max(1, sum(len(c) + 1 for c in chunks))
        cur = start_t
        for i, ch in enumerate(chunks):
            seg_d = span * ((len(ch) + 1) / total_w)
            nxt = end_t if i == len(chunks) - 1 else min(end_t, cur + max(0.32, seg_d))
            styled = _highlight_ass_keywords(ch)
            # 轻微弹入缩放动效，告别死板平出字幕
            pop = r"{\fscx108\fscy108\t(0,110,\fscx100\fscy100)}"
            events.append(f"Dialogue: 0,{_fmt_ass_time(cur)},{_fmt_ass_time(nxt)},Default,,0,0,0,,{pop}{styled}")
            cur = nxt

    for st in scene_timings:
        base_start = float(st["start"])
        dur = float(st["duration"])
        narration = str(st["narration"] or "").strip()
        boundaries = [b for b in (st.get("boundaries") or []) if b.get("type") == "SentenceBoundary"]
        if boundaries:
            for b in boundaries:
                s = base_start + float(b["start"])
                e = min(base_start + dur, base_start + float(b["end"]))
                if e <= s:
                    e = s + 0.35
                _emit_span(s, e, str(b["text"]))
        else:
            _emit_span(base_start, base_start + dur, narration)
    return header + "\n" + "\n".join(events) + "\n"


# ------------------------------------------------------------------ rhythmic BGM & ducking


def _run_ffmpeg_cmd(cmd: List[str], cwd: Path, timeout: int = 300) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_flags(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"FFmpeg 渲染超时（超过 {timeout} 秒）") from exc


def _synthesize_rhythmic_bgm_wav(out_wav: Path, style: str = "news_pulse", loop_sec: float = 16.0) -> Path:
    """用纯 Python 标准库合成多轨律动配乐循环（底鼓 + 轻踩镲 + 低音脉冲 + 暖和弦，无电梯正弦感）。"""
    sr = 24000
    n_samples = int(sr * loop_sec)
    if style == "tech_drive":
        bpm = 118.0
        chord_prog = [(146.83, 174.61, 220.00), (130.81, 164.81, 196.00), (116.54, 146.83, 174.61), (130.81, 164.81, 196.00)]
    elif style == "deep_focus":
        bpm = 92.0
        chord_prog = [(110.00, 130.81, 164.81), (98.00, 123.47, 146.83), (87.31, 110.00, 130.81), (98.00, 123.47, 146.83)]
    else:  # news_pulse
        bpm = 112.0
        chord_prog = [(130.81, 164.81, 196.00), (110.00, 130.81, 164.81), (116.54, 146.83, 174.61), (146.83, 196.00, 220.00)]

    beat_sec = 60.0 / bpm
    buf = bytearray()
    seed = 1337
    for i in range(n_samples):
        t = i / sr
        beat_pos = (t / beat_sec) % 1.0
        beat_idx = int(t / beat_sec)
        bar_idx = (beat_idx // 4) % len(chord_prog)
        chord = chord_prog[bar_idx]

        # 柔和底鼓（每拍或隔拍）
        kick = 0.0
        if style == "deep_focus":
            if beat_idx % 2 == 0 and beat_pos < 0.25:
                k_env = math.exp(-beat_pos * 18.0)
                k_freq = 50.0 + 75.0 * math.exp(-beat_pos * 28.0)
                kick = 0.28 * k_env * math.sin(2.0 * math.pi * k_freq * beat_pos)
        else:
            if beat_pos < 0.22:
                k_env = math.exp(-beat_pos * 20.0)
                k_freq = 55.0 + 85.0 * math.exp(-beat_pos * 30.0)
                kick = 0.30 * k_env * math.sin(2.0 * math.pi * k_freq * beat_pos)

        # 轻巧踩镲（反拍，低频噪声近似）
        hat = 0.0
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        noise = ((seed / 0x7FFFFFFF) * 2.0 - 1.0)
        offbeat = ((t / beat_sec) + 0.5) % 1.0
        if offbeat < 0.08:
            hat = 0.045 * math.exp(-offbeat * 48.0) * noise

        # 脉冲贝斯（八分音符微律动）
        eighth_pos = (t / (beat_sec * 0.5)) % 1.0
        bass_env = 0.55 + 0.45 * math.exp(-eighth_pos * 5.5)
        bass = 0.14 * bass_env * math.sin(2.0 * math.pi * (chord[0] * 0.5) * t)

        # 暖电钢和弦铺底（带柔和呼吸）
        pad_env = 0.72 + 0.28 * math.sin(2.0 * math.pi * 0.25 * t)
        pad = 0.055 * pad_env * sum(math.sin(2.0 * math.pi * f * t) for f in chord)

        sample = max(-0.95, min(0.95, kick + hat + bass + pad))
        val = int(sample * 32767)
        buf.extend(struct.pack("<h", val))

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))
    return out_wav


def _resolve_bgm_track(
    ffmpeg: str,
    work_dir: Path,
    duration_sec: float,
    bgm_style: str = "news_pulse",
    studio_cfg: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """解析并裁切 BGM 音轨：自定义上传 MP3/WAV/M4A 优先，否则用多轨律动配乐循环。"""
    cfg = studio_cfg if studio_cfg is not None else video_studio_config.load_config()
    dur = max(2.0, float(duration_sec) + 1.0)
    fade_out_start = max(0.5, dur - 1.6)
    bgm_out = work_dir / "bgm_track.m4a"

    src_audio: Optional[Path] = None
    if bgm_style == "custom":
        custom_name = str(cfg.get("custom_bgm_file") or "").strip()
        if custom_name:
            cand = video_studio_config.bgm_dir() / Path(custom_name).name
            if cand.is_file() and cand.stat().st_size > 1024:
                src_audio = cand

    if src_audio is None:
        eff_style = bgm_style if bgm_style in ("news_pulse", "tech_drive", "deep_focus") else "news_pulse"
        loop_wav = work_dir / f"loop_{eff_style}.wav"
        _synthesize_rhythmic_bgm_wav(loop_wav, style=eff_style, loop_sec=16.0)
        src_audio = loop_wav
    else:
        local_src = work_dir / f"custom_bgm_src{src_audio.suffix.lower()}"
        shutil.copy2(src_audio, local_src)
        src_audio = local_src

    af = f"lowpass=f=4800,afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out_start:.2f}:d=1.4"
    proc = _run_ffmpeg_cmd(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", "-1", "-i", src_audio.name,
            "-t", f"{dur:.2f}",
            "-af", af,
            "-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "128k",
            bgm_out.name,
        ],
        work_dir,
        timeout=60,
    )
    if proc.returncode == 0 and bgm_out.is_file() and bgm_out.stat().st_size > 1024:
        return bgm_out
    return None


def _build_audio_mix_filter(voice_idx: int, bgm_idx: Optional[int], *, use_sidechain: bool = True) -> Tuple[List[str], str]:
    if bgm_idx is None:
        return [f"[{voice_idx}:a]loudnorm=I=-16:TP=-1.5:LRA=11,asoftclip=type=hard[aout]"], "[aout]"
    if use_sidechain:
        return [
            f"[{voice_idx}:a]loudnorm=I=-16:TP=-1.5:LRA=11,asoftclip=type=hard,asplit=2[vmain][vsc]",
            f"[{bgm_idx}:a]volume=0.34[abgm_raw]",
            "[abgm_raw][vsc]sidechaincompress=threshold=0.025:ratio=6:attack=35:release=320[abgm_ducked]",
            "[vmain][abgm_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]",
        ], "[aout]"
    return [
        f"[{voice_idx}:a]loudnorm=I=-16:TP=-1.5:LRA=11,asoftclip=type=hard[avoice]",
        f"[{bgm_idx}:a]volume=0.18[abgm]",
        "[avoice][abgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]",
    ], "[aout]"


# ------------------------------------------------------------------ FFmpeg assembly


def _copy_fonts_to_workdir(work_dir: Path) -> None:
    if FONT_PATH.is_file():
        shutil.copy2(FONT_PATH, work_dir / FONT_PATH.name)
    if FONT_BOLD_PATH.is_file():
        shutil.copy2(FONT_BOLD_PATH, work_dir / FONT_BOLD_PATH.name)


def _render_layered_segment(
    ffmpeg: str,
    work_dir: Path,
    seg_path: Path,
    idx: int,
    dur: float,
    enc: str,
    *,
    bg_kind: str,
    bg_path: Path,
    overlay_path: Optional[Path] = None,
) -> str:
    """渲染单个 30fps 镜头片段：底层视频/图片独立运动，前景 RGBA 透明层静止叠加。"""
    frames = max(30, int(round(dur * FPS)))
    if bg_kind == "video" and bg_path.is_file():
        base_filter = (
            f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},fps={FPS},eq=brightness=-0.06:contrast=1.06,format=yuv420p"
        )
        inputs = ["-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", bg_path.name]
    else:
        if idx % 2 == 0:
            z_expr = f"1+0.085*(on/{max(1, frames - 1)})"
            x_expr = f"(iw-iw/zoom)*(0.25+0.50*(on/{max(1, frames - 1)}))"
        else:
            z_expr = f"1.085-0.065*(on/{max(1, frames - 1)})"
            x_expr = f"(iw-iw/zoom)*(0.75-0.50*(on/{max(1, frames - 1)}))"
        base_filter = (
            f"[0:v]scale=1220:-1,"
            f"zoompan=z='{z_expr}':x='{x_expr}':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p"
        )
        inputs = ["-i", bg_path.name]

    if overlay_path is not None and overlay_path.is_file():
        inputs.extend(["-i", overlay_path.name])
        fc = f"{base_filter}[bg];[bg][1:v]overlay=0:0:format=auto,format=yuv420p[v]"
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            *inputs,
            "-filter_complex", fc,
            "-map", "[v]",
            "-frames:v", str(frames),
            *encoder_args(enc),
            "-an", seg_path.name,
        ]
    else:
        vf = base_filter.replace("[0:v]", "", 1)
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            *inputs,
            "-vf", vf,
            "-frames:v", str(frames),
            *encoder_args(enc),
            "-an", seg_path.name,
        ]

    proc = _run_ffmpeg_cmd(cmd, work_dir)
    if proc.returncode != 0 and enc != "libx264":
        enc = "libx264"
        cmd_fb = cmd[:-len(encoder_args(enc)) - 2] if False else [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            *inputs,
            *(["-filter_complex", f"{base_filter}[bg];[bg][1:v]overlay=0:0:format=auto,format=yuv420p[v]", "-map", "[v]"]
              if (overlay_path is not None and overlay_path.is_file())
              else ["-vf", base_filter.replace("[0:v]", "", 1)]),
            "-frames:v", str(frames),
            *encoder_args("libx264"),
            "-an", seg_path.name,
        ]
        proc = _run_ffmpeg_cmd(cmd_fb, work_dir)
    if proc.returncode != 0:
        raise RuntimeError(f"分镜渲染失败：{proc.stderr.strip()[:240]}")
    return enc


def _render_video_ffmpeg(
    work_dir: Path,
    frame_paths: List[Path],
    audio_paths: List[Path],
    durations: List[float],
    ass_path: Path,
    output_mp4: Path,
    *,
    enable_bgm: bool = True,
    bgm_style: str = "news_pulse",
    studio_cfg: Optional[Dict[str, Any]] = None,
    avatar_video_path: Optional[Path] = None,
    avatar_layout: str = "pip_circle",
    visual_items: Optional[List[Dict[str, Any]]] = None,
) -> None:
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("本机未检测到 FFmpeg，请先安装或配置 FFmpeg")

    _copy_fonts_to_workdir(work_dir)

    seg_paths: List[Path] = []
    enc = video_encoder()
    if visual_items:
        for idx, item in enumerate(visual_items):
            seg = work_dir / f"seg_{idx}.mp4"
            enc = _render_layered_segment(
                ffmpeg,
                work_dir,
                seg,
                idx,
                float(item["duration"]),
                enc,
                bg_kind=str(item.get("kind") or "image"),
                bg_path=Path(item["path"]),
                overlay_path=Path(item["overlay_path"]) if item.get("overlay_path") else None,
            )
            seg_paths.append(seg)
    else:
        # 向后兼容旧签名：直接渲染 frame_paths
        for idx, (frame, dur) in enumerate(zip(frame_paths, durations)):
            seg = work_dir / f"seg_{idx}.mp4"
            enc = _render_layered_segment(
                ffmpeg,
                work_dir,
                seg,
                idx,
                float(dur),
                enc,
                bg_kind="image",
                bg_path=frame,
                overlay_path=None,
            )
            seg_paths.append(seg)

    # 音频拼接
    audio_list = work_dir / "audio_list.txt"
    audio_list.write_text(
        "\n".join(f"file '{p.name}'" for p in audio_paths),
        encoding="utf-8",
    )
    merged_audio = work_dir / "merged_audio.mp3"
    proc_a = _run_ffmpeg_cmd(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", audio_list.name,
            "-c", "copy", merged_audio.name,
        ],
        work_dir,
    )
    if proc_a.returncode != 0:
        raise RuntimeError(f"配音合并失败：{proc_a.stderr.strip()[:240]}")

    seg_durations = [float(it["duration"]) for it in visual_items] if visual_items else list(durations)
    total_dur = max(1.0, sum(seg_durations) - max(0, len(seg_durations) - 1) * XFADE_SEC)
    bgm_path = _resolve_bgm_track(ffmpeg, work_dir, total_dur, bgm_style=bgm_style, studio_cfg=studio_cfg) if enable_bgm else None
    use_avatar = bool(avatar_video_path and avatar_video_path.is_file() and avatar_video_path.stat().st_size > 1024)

    tmp_out = work_dir / "final_out.mp4"
    inputs: List[str] = []
    for seg in seg_paths:
        inputs.extend(["-i", seg.name])
    voice_idx = len(seg_paths)
    inputs.extend(["-i", merged_audio.name])
    next_idx = voice_idx + 1

    bgm_idx: Optional[int] = None
    if bgm_path is not None:
        inputs.extend(["-i", bgm_path.name])
        bgm_idx = next_idx
        next_idx += 1

    avatar_idx: Optional[int] = None
    if use_avatar and avatar_video_path is not None:
        if avatar_video_path.parent != work_dir:
            local_av = work_dir / "avatar_input.mp4"
            shutil.copy2(avatar_video_path, local_av)
        else:
            local_av = avatar_video_path
        inputs.extend(["-stream_loop", "-1", "-i", local_av.name])
        avatar_idx = next_idx
        next_idx += 1

    def _build_final_cmd(use_enc: str, use_sidechain: bool) -> List[str]:
        fc_parts: List[str] = []
        transitions = ("fade", "smoothleft", "smoothright")
        prev_v = "[0:v]"
        if len(seg_paths) > 1:
            offset = max(0.2, seg_durations[0] - XFADE_SEC)
            for i in range(1, len(seg_paths)):
                out_label = f"[v{i}]"
                tr = transitions[(i - 1) % len(transitions)]
                fc_parts.append(
                    f"{prev_v}[{i}:v]xfade=transition={tr}:duration={XFADE_SEC}:offset={offset:.3f}{out_label}"
                )
                prev_v = out_label
                if i < len(seg_paths) - 1:
                    offset += max(0.2, seg_durations[i] - XFADE_SEC)

        if avatar_idx is not None:
            if avatar_layout == "pip_rounded":
                fc_parts.append(
                    f"[{avatar_idx}:v]fps={FPS},scale=280:370:force_original_aspect_ratio=increase,"
                    f"crop=280:370,format=rgba[av]"
                )
            else:
                fc_parts.append(
                    f"[{avatar_idx}:v]fps={FPS},scale=280:280:force_original_aspect_ratio=increase,"
                    f"crop=280:280,format=rgba,"
                    f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if(lte(hypot(X-W/2,Y-H/2),W/2-2),255,0)'[av]"
                )
            fc_parts.append(f"{prev_v}[av]overlay=W-w-44:H-h-400:shortest=1[vav]")
            prev_v = "[vav]"

        fc_parts.append(f"{prev_v}ass={ass_path.name}:fontsdir=.[vout]")
        audio_parts, audio_map = _build_audio_mix_filter(voice_idx, bgm_idx, use_sidechain=use_sidechain)
        fc_parts.extend(audio_parts)
        filter_complex = ";".join(fc_parts)

        return [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-map", audio_map,
            *encoder_args(use_enc),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-movflags", "+faststart",
            "-shortest",
            tmp_out.name,
        ]

    use_sidechain = bgm_idx is not None
    proc_f = _run_ffmpeg_cmd(_build_final_cmd(enc, use_sidechain), work_dir, timeout=420)
    if proc_f.returncode != 0 and use_sidechain:
        # 环境缺少 sidechaincompress 时自动降级普通音量混音
        use_sidechain = False
        proc_f = _run_ffmpeg_cmd(_build_final_cmd(enc, False), work_dir, timeout=420)
    if proc_f.returncode != 0 and enc != "libx264":
        enc = "libx264"
        proc_f = _run_ffmpeg_cmd(_build_final_cmd("libx264", use_sidechain), work_dir, timeout=420)
    if proc_f.returncode != 0:
        raise RuntimeError(f"成片合成失败：{proc_f.stderr.strip()[:240]}")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    atomic_tmp = output_mp4.with_name(output_mp4.name + ".tmp")
    shutil.copy2(tmp_out, atomic_tmp)
    os.replace(atomic_tmp, output_mp4)


# ------------------------------------------------------------------ publish helper


def publish_briefing_video_to_douyin(
    briefing_id: str,
    *,
    title: str = "",
    description: str = "",
    tags: Optional[List[str]] = None,
    visibility: str = "private",
) -> Dict[str, Any]:
    """将已生成的简报短视频提交到抖音发布队列。"""
    mp4 = video_file_path(briefing_id)
    if not mp4.is_file():
        raise ValueError("该期简报尚未生成短视频，请先生成视频")

    meta_file = video_meta_path(briefing_id)
    meta: Dict[str, Any] = {}
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}

    eff_title = str(title or meta.get("douyin_title") or "AI 简报").strip()
    eff_desc = str(description or meta.get("douyin_desc") or eff_title).strip()
    eff_tags = [str(t).strip().lstrip("#") for t in (tags if tags is not None else meta.get("douyin_tags") or []) if str(t).strip()][:5]
    eff_vis = "public" if visibility == "public" else "private"

    from api.services.publish import manager as publish_mgr

    result = publish_mgr.publish_manager.create(
        {
            "work_id": briefing_work_id(briefing_id),
            "platforms": ["douyin"],
            "visibilities": {"douyin": eff_vis},
            "title": eff_title,
            "description": eff_desc,
            "tags": eff_tags,
        }
    )
    task_ids = [str(t.get("id")) for t in (result.get("tasks") or []) if isinstance(t, dict) and t.get("id")]
    if task_ids:
        existing_ids = list(meta.get("publish_task_ids") or [])
        meta["publish_task_ids"] = list(dict.fromkeys([*existing_ids, *task_ids]))
        meta["last_publish_at"] = store.now_iso()
        meta_tmp = meta_file.with_name(meta_file.name + ".tmp")
        meta_tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(meta_tmp, meta_file)
    return result


# ------------------------------------------------------------------ async manager


class BriefingVideoManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, asyncio.Task] = {}
        self._states: Dict[str, Dict[str, Any]] = {}

    def _set_state(self, briefing_id: str, **patch: Any) -> Dict[str, Any]:
        cur = dict(self._states.get(briefing_id) or {"briefing_id": briefing_id})
        cur.update(patch)
        self._states[briefing_id] = cur
        return cur

    def get_status(self, briefing_id: str) -> Dict[str, Any]:
        state = self._states.get(briefing_id)
        if state and state.get("status") in ("running", "failed"):
            return dict(state)
        mp4 = video_file_path(briefing_id)
        meta_file = video_meta_path(briefing_id)
        if mp4.is_file():
            meta: Dict[str, Any] = {}
            if meta_file.is_file():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    meta = {}
            return {
                "briefing_id": briefing_id,
                "status": "completed",
                "progress": 100,
                "stage_detail": "视频已就绪",
                "error": "",
                "meta": meta or None,
            }
        if state:
            return dict(state)
        return {
            "briefing_id": briefing_id,
            "status": "idle",
            "progress": 0,
            "stage_detail": "",
            "error": "",
            "meta": None,
        }

    def list_jobs(self) -> List[Dict[str, Any]]:
        items = [dict(v) for v in self._states.values()]
        items.sort(key=lambda x: (x.get("status") != "running", str(x.get("briefing_id") or "")))
        return items

    def cancel(self, briefing_id: str) -> Dict[str, Any]:
        task = self._tasks.get(briefing_id)
        if task is not None and not task.done():
            task.cancel()
        return self._set_state(
            briefing_id,
            status="failed",
            stage_detail="已取消生成",
            error="用户已手动取消",
        )

    def start_generate(
        self,
        briefing_id: str,
        *,
        theme: str = "tech_dark",
        voice: str = DEFAULT_VOICE,
        rate: str = "+10%",
        item_indices: Optional[List[int]] = None,
        auto_publish_douyin: bool = False,
        douyin_visibility: str = "private",
        enable_bgm: bool = True,
        enable_bg_media: bool = True,
        enable_avatar: bool = False,
        script_mode: str = "single_deep",
        bgm_style: str = "auto",
    ) -> Dict[str, Any]:
        briefing = store.get_briefing(briefing_id)
        if briefing is None:
            raise ValueError("简报不存在")
        existing_task = self._tasks.get(briefing_id)
        if existing_task is not None and not existing_task.done():
            return self.get_status(briefing_id)

        eff_theme = theme if theme in THEMES else "tech_dark"
        eff_voice = str(voice or DEFAULT_VOICE).strip()
        eff_rate = str(rate or "+10%").strip()
        eff_mode = script_mode if script_mode in VALID_SCRIPT_MODES else "single_deep"
        eff_bgm = bgm_style if bgm_style in VALID_BGM_STYLES else "auto"

        state = self._set_state(
            briefing_id,
            briefing_title=str(briefing.get("title") or ""),
            status="running",
            progress=5,
            stage_detail="正在准备短视频 V2 渲染任务...",
            error="",
            meta=None,
        )
        task = asyncio.create_task(
            self._run(
                briefing_id,
                briefing,
                theme=eff_theme,
                voice=eff_voice,
                rate=eff_rate,
                item_indices=item_indices,
                auto_publish_douyin=auto_publish_douyin,
                douyin_visibility=douyin_visibility,
                enable_bgm=bool(enable_bgm),
                enable_bg_media=bool(enable_bg_media),
                enable_avatar=bool(enable_avatar),
                script_mode=eff_mode,
                bgm_style=eff_bgm,
            )
        )
        self._tasks[briefing_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(briefing_id, None))
        return dict(state)

    async def _run(
        self,
        briefing_id: str,
        briefing: Dict[str, Any],
        *,
        theme: str,
        voice: str,
        rate: str,
        item_indices: Optional[List[int]],
        auto_publish_douyin: bool,
        douyin_visibility: str,
        enable_bgm: bool = True,
        enable_bg_media: bool = True,
        enable_avatar: bool = False,
        script_mode: str = "single_deep",
        bgm_style: str = "auto",
    ) -> None:
        tmp_root = Path(tempfile.mkdtemp(prefix=f"briefing_vid_{briefing_id[:10]}_"))
        try:
            studio_cfg = video_studio_config.load_config()
            selected_items = _select_items(briefing, item_indices, script_mode=script_mode)
            if not selected_items:
                raise ValueError("该期简报没有可用于生成视频的条目")

            # 1. AI 爆款口语分镜脚本（含每镜英文视觉镜头词）
            mode_label = "单条热点深度解读" if script_mode == "single_deep" else "多条资讯速览"
            self._set_state(briefing_id, progress=14, stage_detail=f"正在生成「{mode_label}」分镜脚本...")
            script_data = await _build_video_script(briefing, selected_items, script_mode=script_mode)
            scenes = script_data["scenes"]

            # 2. 并发拉取真实竖屏 B-roll 视频或洁净高清摄影图
            asset_lists: List[List[Dict[str, Any]]] = [[] for _ in scenes]
            if enable_bg_media:
                self._set_state(briefing_id, progress=28, stage_detail="正在匹配真实竖屏动态视频与洁净高清配图...")
                bg_sem = asyncio.Semaphore(3)

                async def _grab_assets(idx: int, sc: Dict[str, Any]) -> List[Dict[str, Any]]:
                    async with bg_sem:
                        return await video_media.fetch_scene_visual_assets(
                            sc,
                            tmp_root,
                            idx=idx,
                            max_assets=2 if sc.get("kind") == "item" else 1,
                            studio_cfg=studio_cfg,
                        )

                asset_lists = list(await asyncio.gather(*[_grab_assets(i, sc) for i, sc in enumerate(scenes)]))

            # 3. 并发合成逐镜拟真配音 + 时间轴
            self._set_state(briefing_id, progress=46, stage_detail=f"正在并发合成 {len(scenes)} 镜配音...")
            sem = asyncio.Semaphore(3)

            async def _synth_one(idx: int, sc: Dict[str, Any]) -> Tuple[Path, float, List[Dict[str, Any]], str, str]:
                out_mp3 = tmp_root / f"scene_{idx}.mp3"
                async with sem:
                    dur, bounds, actual_prov, warn = await video_tts.synthesize_speech(
                        sc["narration"],
                        voice=voice,
                        rate=rate,
                        out_mp3=out_mp3,
                        studio_cfg=studio_cfg,
                    )
                return out_mp3, dur, bounds, actual_prov, warn

            synth_results = await asyncio.gather(*[_synth_one(i, sc) for i, sc in enumerate(scenes)])
            audio_paths: List[Path] = []
            durations: List[float] = []
            scene_timings: List[Dict[str, Any]] = []
            tts_providers: List[str] = []
            tts_warnings: List[str] = []
            cursor = 0.0
            for idx, (mp3, dur, bounds, actual_prov, warn) in enumerate(synth_results):
                audio_paths.append(mp3)
                durations.append(dur)
                tts_providers.append(actual_prov)
                if warn and warn not in tts_warnings:
                    tts_warnings.append(warn)
                scene_timings.append(
                    {
                        "start": cursor,
                        "duration": dur,
                        "narration": scenes[idx]["narration"],
                        "boundaries": bounds,
                    }
                )
                cursor += max(0.2, dur - (XFADE_SEC if idx < len(scenes) - 1 else 0.0))

            # 4. 可选：云端数字人画中画
            avatar_video_path: Optional[Path] = None
            avatar_layout = "pip_circle"
            avatar_warning = ""
            if enable_avatar:
                dh_cfg = digital_human.load_config()
                avatar_layout = str(dh_cfg.get("layout") or "pip_circle")
                self._set_state(briefing_id, progress=60, stage_detail="正在调用云端数字人 API 生成口播主播...")
                try:
                    ffmpeg = ffmpeg_path()
                    if ffmpeg:
                        av_list = tmp_root / "av_audio_list.txt"
                        av_list.write_text("\n".join(f"file '{p.name}'" for p in audio_paths), encoding="utf-8")
                        full_mp3 = tmp_root / "av_merged_audio.mp3"
                        _run_ffmpeg_cmd(
                            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", av_list.name, "-c", "copy", full_mp3.name],
                            tmp_root,
                        )
                        if full_mp3.is_file():
                            avatar_video_path = await digital_human.generate_avatar_video(
                                full_mp3,
                                tmp_root / "avatar.mp4",
                                on_progress=lambda msg: self._set_state(briefing_id, progress=64, stage_detail=msg),
                            )
                except Exception as av_exc:  # noqa: BLE001
                    utils.logger.warning(f"[BriefingVideo] avatar failed for {briefing_id}: {av_exc}")
                    avatar_video_path = None
                    avatar_warning = f"数字人未叠加：{av_exc}"

            # 5. 构建图层分离的素材计划 + 封面 + 爆款快切 ASS 字幕
            self._set_state(briefing_id, progress=72, stage_detail="正在生成满屏封面、透明前景层与爆款快切字幕...")
            cover_path = cover_file_path(briefing_id)
            first_img = next((a["path"] for lst in asset_lists for a in lst if a.get("kind") == "image"), None)
            render_cover_image(
                script_data["cover_title"],
                script_data["cover_subtitle"],
                theme,
                cover_path,
                bg_image_path=first_img,
            )

            visual_items: List[Dict[str, Any]] = []
            broll_video_count = 0
            for idx, sc in enumerate(scenes):
                assets = asset_lists[idx]
                dur = durations[idx]
                if len(assets) >= 2 and dur >= 6.5:
                    shot_slices = [
                        (assets[0], round((dur + XFADE_SEC) / 2.0, 3), 0),
                        (assets[1], round(dur + XFADE_SEC - round((dur + XFADE_SEC) / 2.0, 3), 3), 1),
                    ]
                else:
                    chosen = assets[0] if assets else None
                    shot_slices = [(chosen, dur, 0)]

                for asset, s_dur, shot_idx in shot_slices:
                    ov_png = tmp_root / f"ov_{idx}_{shot_idx}.png"
                    render_scene_overlay_png(sc, idx, len(scenes), theme, ov_png, shot_index=shot_idx)
                    if asset and asset.get("kind") == "video" and Path(asset["path"]).is_file():
                        broll_video_count += 1
                        visual_items.append(
                            {
                                "kind": "video",
                                "path": Path(asset["path"]),
                                "overlay_path": ov_png,
                                "duration": s_dur,
                            }
                        )
                    else:
                        bg_jpg = tmp_root / f"bg_clean_{idx}_{shot_idx}.jpg"
                        src_img = Path(asset["path"]) if (asset and asset.get("kind") == "image") else None
                        render_scene_bg_image(theme, bg_jpg, bg_image_path=src_img, variant=idx + shot_idx)
                        visual_items.append(
                            {
                                "kind": "image",
                                "path": bg_jpg,
                                "overlay_path": ov_png,
                                "duration": s_dur,
                            }
                        )

            ass_path = tmp_root / "subs.ass"
            ass_path.write_text(
                _build_ass_subtitles(scene_timings, theme, has_avatar=bool(avatar_video_path)),
                encoding="utf-8",
            )

            eff_bgm_style = bgm_style
            if eff_bgm_style == "auto":
                eff_bgm_style = _pick_auto_bgm_style(briefing, selected_items)

            # 6. FFmpeg 分层合成 + 律动 BGM 闪避 + 爆款字幕
            self._set_state(briefing_id, progress=84, stage_detail="正在 FFmpeg 分层合成动态画面、律动 BGM 与字幕...")
            out_mp4 = video_file_path(briefing_id)
            await asyncio.to_thread(
                _render_video_ffmpeg,
                tmp_root,
                [],
                audio_paths,
                durations,
                ass_path,
                out_mp4,
                enable_bgm=enable_bgm,
                bgm_style=eff_bgm_style,
                studio_cfg=studio_cfg,
                avatar_video_path=avatar_video_path,
                avatar_layout=avatar_layout,
                visual_items=visual_items,
            )

            total_dur = round(sum(durations) - max(0, len(durations) - 1) * XFADE_SEC, 2)
            primary_tts = next((p for p in tts_providers if p != "edge"), "edge")
            meta: Dict[str, Any] = {
                "briefing_id": briefing_id,
                "work_id": briefing_work_id(briefing_id),
                "theme": theme,
                "voice": voice,
                "rate": rate,
                "script_mode": script_mode,
                "bgm_style": eff_bgm_style,
                "tts_provider": primary_tts,
                "tts_warning": tts_warnings[0] if tts_warnings else "",
                "broll_video_count": broll_video_count,
                "enable_bgm": enable_bgm,
                "enable_bg_media": enable_bg_media,
                "enable_avatar": bool(avatar_video_path),
                "avatar_warning": avatar_warning,
                "duration": max(1.0, total_dur),
                "width": WIDTH,
                "height": HEIGHT,
                "bytes": out_mp4.stat().st_size if out_mp4.is_file() else 0,
                "douyin_title": script_data["douyin_title"],
                "douyin_desc": script_data["douyin_desc"],
                "douyin_tags": script_data["douyin_tags"],
                "cover_title": script_data["cover_title"],
                "cover_subtitle": script_data["cover_subtitle"],
                "scene_count": len(scenes),
                "video_url": f"/api/briefing/briefings/{briefing_id}/video/file",
                "cover_url": f"/api/briefing/briefings/{briefing_id}/video/cover",
                "publish_task_ids": [],
                "created_at": store.now_iso(),
            }
            meta_file = video_meta_path(briefing_id)
            meta_file.parent.mkdir(parents=True, exist_ok=True)
            meta_tmp = meta_file.with_name(meta_file.name + ".tmp")
            meta_tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(meta_tmp, meta_file)

            publish_warning = ""
            if auto_publish_douyin:
                self._set_state(briefing_id, progress=95, stage_detail="成片已生成，正在提交抖音发布任务...")
                try:
                    publish_briefing_video_to_douyin(
                        briefing_id,
                        title=meta["douyin_title"],
                        description=meta["douyin_desc"],
                        tags=meta["douyin_tags"],
                        visibility=douyin_visibility,
                    )
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception as pub_exc:  # noqa: BLE001
                    publish_warning = f"（视频已生成，但自动发布未提交：{pub_exc}）"

            self._set_state(
                briefing_id,
                status="completed",
                progress=100,
                stage_detail=f"成片已就绪（{meta['duration']:.0f}s）{publish_warning}",
                error="",
                meta=meta,
            )
            try:
                notification_store.publish(
                    type="briefing_video_ready",
                    category="crawl",
                    level="good",
                    title_key="notification.briefingVideoReady.title",
                    title_params={"name": "抖音短视频"},
                    body_key="notification.briefingVideoReady.body",
                    body_params={"count": len(scenes)},
                    detail=str(meta.get("douyin_title") or briefing.get("title") or ""),
                    dedupe_key=f"briefing_video:{briefing_id}:{meta['created_at']}",
                    origin="manual",
                )
            except Exception:  # noqa: BLE001
                pass
        except asyncio.CancelledError:
            self._set_state(
                briefing_id,
                status="failed",
                stage_detail="已取消生成",
                error="用户已手动取消",
            )
            raise
        except Exception as exc:  # noqa: BLE001
            utils.logger.warning(f"[BriefingVideo] {briefing_id} failed: {exc}")
            self._set_state(
                briefing_id,
                status="failed",
                stage_detail="生成失败",
                error=str(exc)[:320],
            )
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)


video_manager = BriefingVideoManager()
