# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 简报高清分享长图 PNG 生成器（零新增依赖，复用已安装的 ``Pillow``）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

from PIL import Image, ImageDraw, ImageFont

from . import store

_FONT_CANDIDATES_REGULAR = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)
_FONT_CANDIDATES_BOLD = (
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0])


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int, max_lines: int = 0) -> List[str]:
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
        if len(raw) > sum(len(x) for x in lines):
            while last and _text_width(draw, last + "…", font) > max_width:
                last = last[:-1]
            lines[-1] = last + "…"
    return lines


def generate_briefing_poster(briefing_id: str) -> Dict[str, Any]:
    briefing = store.get_briefing(briefing_id)
    if briefing is None:
        raise ValueError("简报不存在")

    width = 1080
    pad_x = 56
    card_pad = 32
    content_w = width - pad_x * 2
    inner_w = content_w - card_pad * 2

    # 先用临时画布计算所需总高度
    measure_img = Image.new("RGB", (width, 100), "#F7F6F2")
    mdraw = ImageDraw.Draw(measure_img)

    f_badge = _load_font(22, bold=True)
    f_title = _load_font(46, bold=True)
    f_meta = _load_font(24, bold=False)
    f_section = _load_font(24, bold=True)
    f_body = _load_font(25, bold=False)
    f_headline = _load_font(30, bold=True)
    f_small = _load_font(21, bold=False)

    title_lines = _wrap_text(mdraw, str(briefing.get("title") or "拾流Pro AI 简报"), f_title, content_w, max_lines=2)
    overview_lines = _wrap_text(mdraw, str(briefing.get("overview") or ""), f_body, inner_w, max_lines=8)

    items = list(briefing.get("items") or [])[:8]
    card_layouts: List[Dict[str, Any]] = []
    total_h = 56 + 44 + 22 + len(title_lines) * 62 + 16 + 34 + 34

    if overview_lines:
        ov_h = card_pad * 2 + 40 + len(overview_lines) * 40
        total_h += ov_h + 36
    else:
        ov_h = 0

    for idx, it in enumerate(items, start=1):
        hl_lines = _wrap_text(mdraw, f"{idx}. {it.get('headline') or it.get('title') or ''}", f_headline, inner_w - 110, max_lines=2)
        sm_lines = _wrap_text(mdraw, str(it.get("summary") or ""), f_body, inner_w, max_lines=4)
        kp_raw = [str(p).strip() for p in (it.get("key_points") or []) if str(p).strip()][:2]
        kp_lines: List[str] = []
        for p in kp_raw:
            kp_lines.extend(_wrap_text(mdraw, f"• {p}", f_small, inner_w, max_lines=2))
        card_h = card_pad * 2 + len(hl_lines) * 42 + 40
        if sm_lines:
            card_h += 14 + len(sm_lines) * 38
        if kp_lines:
            card_h += 14 + len(kp_lines) * 31
        card_layouts.append(
            {
                "item": it,
                "hl_lines": hl_lines,
                "sm_lines": sm_lines,
                "kp_lines": kp_lines,
                "height": card_h,
            }
        )
        total_h += card_h + 24

    total_h += 90  # 页脚

    # 正式绘制
    img = Image.new("RGB", (width, total_h), "#F7F6F2")
    draw = ImageDraw.Draw(img)

    y = 56
    # 顶部品牌徽章
    badge_text = "拾流Pro · AI 每日简报"
    bw = _text_width(draw, badge_text, f_badge) + 34
    draw.rounded_rectangle([pad_x, y, pad_x + bw, y + 44], radius=12, fill="#141413")
    draw.text((pad_x + 17, y + 8), badge_text, font=f_badge, fill="#FFFFFF")
    y += 66

    # 标题
    for line in title_lines:
        draw.text((pad_x, y), line, font=f_title, fill="#141413")
        y += 62
    y += 10

    meta_text = f"{briefing.get('date_str') or ''}  ·  {briefing.get('profile_name') or ''}  ·  精选 {len(items)} 条"
    draw.text((pad_x, y), meta_text, font=f_meta, fill="#6B6A66")
    y += 58

    # 今日核心速览卡片
    if overview_lines:
        draw.rounded_rectangle([pad_x, y, width - pad_x, y + ov_h], radius=20, fill="#ECEAE3")
        iy = y + card_pad
        draw.text((pad_x + card_pad, iy), "今日核心速览", font=f_section, fill="#141413")
        iy += 42
        for line in overview_lines:
            draw.text((pad_x + card_pad, iy), line, font=f_body, fill="#2A2A28")
            iy += 40
        y += ov_h + 32

    # 精选情报卡片
    for layout in card_layouts:
        it = layout["item"]
        ch = layout["height"]
        draw.rounded_rectangle([pad_x, y, width - pad_x, y + ch], radius=20, fill="#FFFFFF", outline="#E5E3DC", width=2)
        iy = y + card_pad

        # 评分角标
        score = it.get("score")
        score_text = f"{score} 分" if score is not None else "精选"
        sw = _text_width(draw, score_text, f_small) + 24
        sx1 = width - pad_x - card_pad
        sx0 = sx1 - sw
        draw.rounded_rectangle([sx0, iy, sx1, iy + 36], radius=10, fill="#E8F5E9")
        draw.text((sx0 + 12, iy + 5), score_text, font=f_small, fill="#15803D")

        for line in layout["hl_lines"]:
            draw.text((pad_x + card_pad, iy), line, font=f_headline, fill="#141413")
            iy += 42

        merged = it.get("merged_sources") or []
        src_text = f"{len(merged)} 源印证：{' / '.join(str(m) for m in merged)}" if len(merged) > 1 else str(it.get("source_name") or "")
        draw.text((pad_x + card_pad, iy + 4), src_text, font=f_small, fill="#6B6A66")
        iy += 40

        if layout["sm_lines"]:
            iy += 10
            for line in layout["sm_lines"]:
                draw.text((pad_x + card_pad, iy), line, font=f_body, fill="#2F2E2B")
                iy += 38

        if layout["kp_lines"]:
            iy += 12
            for line in layout["kp_lines"]:
                draw.text((pad_x + card_pad, iy), line, font=f_small, fill="#575652")
                iy += 31

        y += ch + 24

    # 页脚
    footer = f"由 拾流Pro AI 简报自动生成  ·  {str(briefing.get('created_at') or '')[:16].replace('T', ' ')}"
    fw = _text_width(draw, footer, f_small)
    draw.text(((width - fw) // 2, y + 14), footer, font=f_small, fill="#8A8983")

    out_path = store.poster_file_path(briefing_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    img.save(str(tmp_path), format="PNG", optimize=True)
    os.replace(tmp_path, out_path)

    return {
        "poster_url": f"/api/briefing/briefings/{briefing_id}/poster",
        "width": width,
        "height": total_h,
        "bytes": out_path.stat().st_size,
    }
