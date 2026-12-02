# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""高光成片的发布物料：标题候选、简介、话题、封面与 ZIP。

全部走规则生成，不额外依赖模型：标题取各段首句，简介取段内正文首句，
话题用 jieba 高频词。用户要的是「发之前手里有东西」，不是再调一次大模型。
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import jieba

from . import highlights as analysis
from . import highlights_platforms as platforms
from . import highlights_render as render

_STOPWORDS = {
    "我们", "你们", "他们", "自己", "这个", "那个", "就是", "不是", "可以", "什么",
    "怎么", "因为", "所以", "但是", "如果", "没有", "一个", "一种", "这样", "那样",
    "时候", "已经", "还是", "只是", "觉得", "知道", "现在", "开始", "其实", "真的",
    "很多", "非常", "然后", "而且", "或者", "东西", "事情", "问题", "其实", "一样",
}
_INVALID_FILE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _clean_title(raw: str, limit: Optional[int] = None) -> str:
    text = str(raw or "").strip()
    text = re.sub(r"^[，。！？；：、\s]+", "", text)
    text = re.sub(r"[，。！？；：、\s]+$", "", text)
    text = re.sub(r"\s+", " ", text)
    if limit and limit > 0:
        text = text[:limit].strip()
    return text


def _sentence(raw: str, limit: int = 90) -> str:
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not text:
        return ""
    head = re.split(r"[。！？!?]", text)[0].strip()
    if not head:
        head = text
    if len(head) > limit:
        head = head[:limit].rstrip("，,、；;：:") + "…"
    return head


def _source_title(raw: str, limit: Optional[int] = None) -> str:
    """源视频标题常常是一整段带换行与话题的描述，取首行首句当作品名。"""
    text = re.sub(r"#\S+", " ", str(raw or ""))
    text = re.split(r"[\r\n]+", text)[0]
    return _clean_title(_sentence(text, limit or 30), limit)


def keywords_of(texts: List[str], limit: int = 5) -> List[str]:
    """高频实词。词长 2–6 字，去掉口语虚词，按出现次数排序。"""
    counts: Dict[str, int] = {}
    for text in texts:
        for word in jieba.cut(str(text or "")):
            word = word.strip()
            if not (2 <= len(word) <= 6):
                continue
            if word in _STOPWORDS or not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]+", word):
                continue
            counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], -len(item[0]), item[0]))
    picked: List[str] = []
    for word, _count in ranked:
        # 被已有词包含的短词不要（「焦虑」已选就别再来「虑」这类残词）
        if any(word in item or item in word for item in picked):
            continue
        picked.append(word)
        if len(picked) >= limit:
            break
    return picked


def _headline(pick: Dict[str, Any], source_title: str) -> str:
    """段首句；动作段没有台词，用「素材名 + 动作高光」兜底，成品不至于无标题。"""
    head = str(pick.get("first") or pick.get("text") or "").strip()
    if head:
        return head
    if str(pick.get("kind") or "") == "action":
        return f"{source_title} 动作高光"
    return ""


def clip_materials(
    picks: List[Dict[str, Any]],
    title: str,
    codes: List[str],
) -> List[Dict[str, Any]]:
    """每段自己的发布文案：标题取该段首句，简介取该段正文首句。

    一条任务出多条成品（每段一条），「载入发布」要按成品取对应那一段的文案；
    只给一份合并文案的话，几条片子会填成同样的标题和简介。
    """
    limit = platforms.title_limit(codes)
    source_title = _source_title(title, 30) or "原片"
    rows: List[Dict[str, Any]] = []
    for pick in picks:
        body = re.sub(r"\s+", " ", str(pick.get("text") or "")).strip()
        if len(body) > 120:
            body = body[:120].rstrip("，,、；;：:") + "…"
        tail = f"来自《{source_title}》的高光片段。"
        rows.append(
            {
                "i": int(pick.get("i") or 0),
                "title": _clean_title(_headline(pick, source_title), limit),
                "desc": f"{body}\n{tail}" if body else tail,
            }
        )
    return rows


def build_meta(
    picks: List[Dict[str, Any]],
    title: str,
    codes: List[str],
) -> Dict[str, Any]:
    """规则生成物料。标题至少给一条，标签按各平台最严上限截断。"""
    limit = platforms.title_limit(codes)
    source_title = _source_title(title, 30) or "原片"
    titles: List[str] = []
    for pick in picks:
        candidate = _clean_title(_headline(pick, source_title), limit)
        if candidate and candidate not in titles:
            titles.append(candidate)
    if title and len(titles) < 3:
        candidate = _source_title(title, limit)
        if candidate and candidate not in titles:
            titles.append(candidate)
    if not titles:
        titles = ["高光片段"]

    desc_lines: List[str] = []
    for pick in picks[:3]:
        sentence = _sentence(str(pick.get("text") or ""))
        if sentence and sentence not in desc_lines:
            desc_lines.append(f"{sentence}。")
    if not desc_lines:
        desc_lines.append(f"来自《{source_title}》的高光片段。")
    elif title:
        desc_lines.append(f"来自《{source_title}》的高光片段。")
    desc = "\n".join(desc_lines)[:300]

    tag_limit = 5
    for code in codes:
        try:
            tag_limit = min(tag_limit, int(platforms.get_platform(code).get("max_tags") or 5))
        except platforms.PlatformError:
            continue
    tags = keywords_of([str(pick.get("text") or "") for pick in picks], tag_limit)
    return {
        "titles": titles[:3],
        "desc": desc,
        "tags": tags,
        "cover": "",
        "items": clip_materials(picks, title, codes),
    }


def _bundle_dir(job_id: str) -> Path:
    root = analysis._highlights_dir() / "bundles" / str(job_id)
    root.mkdir(parents=True, exist_ok=True)
    return root


def write_cover(job: Dict[str, Any], picks: List[Dict[str, Any]]) -> str:
    """复制最高分段的缩略图当封面；没有就返回空串，不阻断物料生成。"""
    folder = _bundle_dir(str(job.get("id")))
    target = folder / "cover.jpg"
    if target.is_file():
        return target.name
    for pick in picks:
        source = analysis.thumb_path(str(pick.get("material_id") or ""), int(pick.get("i") or 0))
        if source.is_file():
            try:
                target.write_bytes(source.read_bytes())
                return target.name
            except OSError:
                return ""
    return ""


def export_zip(job: Dict[str, Any]) -> Path:
    """视频 + meta.json + 简介.txt + cover.jpg 打成一个包。"""
    job_id = str(job.get("id"))
    folder = _bundle_dir(job_id)
    meta = dict(job.get("bundle_meta") or {})
    picks = list(job.get("picks") or [])
    cover = write_cover(job, picks)
    if cover:
        meta["cover"] = cover
    meta_path = folder / "meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    tags = " ".join(f"#{item}" for item in (meta.get("tags") or []))
    brief_path = folder / "简介.txt"
    brief_path.write_text(
        f"{meta.get('desc') or ''}\n\n{tags}\n", encoding="utf-8"
    )

    zip_path = folder / "物料包.zip"
    if zip_path.is_file():
        try:
            zip_path.unlink()
        except OSError:
            pass
    outputs_dir = render.outputs_root()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.write(meta_path, "meta.json")
        bundle.write(brief_path, "简介.txt")
        if cover and (folder / cover).is_file():
            bundle.write(folder / cover, "cover.jpg")
        for item in job.get("files") or []:
            name = str((item or {}).get("name") or "")
            if not name:
                continue
            path = outputs_dir / name
            if path.is_file():
                bundle.write(path, _INVALID_FILE.sub("", name))
    return zip_path
