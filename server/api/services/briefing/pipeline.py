# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 简报 6 阶段可观测流水线：

1. ``ingest``  — 并发抓取档案绑定的启用信源并记录健康度
2. ``dedupe``  — 屏蔽词过滤 + 批内/跨期指纹去重
3. ``score``   — 复用全局 ``model_settings`` 批量打分（0–10）与事件标签
4. ``cluster`` — 跨源相似事件合并，标记多源印证并按配额截断
5. ``enrich``  — （可选）用 ``trafilatura`` 抽取高分条目网页正文
6. ``compose`` — 生成结构化简报 JSON + Markdown，通知并推送飞书/钉钉/企微
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from api.services import model_settings
from api.services.notifications import notification_store
from tools import utils

from . import delivery, sources as src_mod, store

SCORE_BATCH_SIZE = 18
COMPOSE_BATCH_SIZE = 4
_NON_WORD_RE = re.compile(r"[\s\W_]+", re.UNICODE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _normalize_text(text: str) -> str:
    return _NON_WORD_RE.sub("", str(text or "").lower())


def compute_fingerprint(item: Dict[str, Any]) -> str:
    url = str(item.get("url") or "").strip().split("#", 1)[0].rstrip("/")
    title = _normalize_text(str(item.get("title") or ""))
    basis = url.lower() if url.startswith(("http://", "https://")) and "weibo.com/search" not in url else title
    if not basis:
        basis = title or str(uuid.uuid4())
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def _bigrams(text: str) -> set[str]:
    norm = _normalize_text(text)
    if len(norm) < 2:
        return {norm} if norm else set()
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / len(a | b)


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


def _render_markdown(briefing: Dict[str, Any]) -> str:
    lines: List[str] = [
        f"# {briefing.get('title') or 'AI 简报'}",
        "",
        f"> 生成时间：{briefing.get('created_at') or store.now_iso()} · 主题档案：{briefing.get('profile_name') or ''} · 共 {len(briefing.get('items') or [])} 条精选",
        "",
    ]
    overview = str(briefing.get("overview") or "").strip()
    overview_en = str(briefing.get("overview_en") or "").strip()
    if overview:
        lines.extend(["## 今日速览", "", overview, ""])
        if overview_en:
            lines.extend([overview_en, ""])

    lines.extend(["## 精选情报", ""])
    for idx, item in enumerate(briefing.get("items") or [], start=1):
        headline = str(item.get("headline") or item.get("title") or "").strip()
        score = item.get("score")
        score_str = f"（{score} 分）" if score is not None else ""
        url = str(item.get("url") or "").strip()
        title_md = f"[{headline}]({url})" if url else headline
        lines.append(f"### {idx}. {title_md} {score_str}".strip())
        meta_parts: List[str] = []
        merged = item.get("merged_sources") or []
        if len(merged) > 1:
            meta_parts.append(f"多源印证：{' / '.join(str(m) for m in merged)}")
        elif item.get("source_name"):
            meta_parts.append(f"来源：{item['source_name']}")
        tags = item.get("tags") or []
        if tags:
            meta_parts.append("标签：" + " ".join(f"`{t}`" for t in tags[:4]))
        if meta_parts:
            lines.append("*" + " · ".join(meta_parts) + "*")
        lines.append("")
        if item.get("summary"):
            lines.append(str(item["summary"]).strip())
            lines.append("")
        if item.get("summary_en"):
            lines.append(f"> {str(item['summary_en']).strip()}")
            lines.append("")
        key_points = [str(p).strip() for p in (item.get("key_points") or []) if str(p).strip()]
        if key_points:
            lines.append("**核心要点：**")
            for pt in key_points:
                lines.append(f"- {pt}")
            lines.append("")
        if item.get("why_it_matters"):
            lines.append(f"- **深度影响**：{str(item['why_it_matters']).strip()}")
        if item.get("angle"):
            lines.append(f"- **选题切入点**：{str(item['angle']).strip()}")
        refs = item.get("references") or []
        if refs:
            ref_links = [
                f"[{str(r.get('title') or r.get('url'))}]({r['url']})"
                for r in refs
                if isinstance(r, dict) and r.get("url")
            ]
            if ref_links:
                lines.append(f"- **参考来源**：{' · '.join(ref_links)}")
        if item.get("why_it_matters") or item.get("angle") or refs:
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def _resolve_llm_config(model_id: str = "") -> Dict[str, str]:
    mid = str(model_id or "").strip()
    if mid and mid != "default":
        cfg = model_settings.resolve_model_by_id(mid)
    else:
        cfg = model_settings.resolve_settings()
    provider = str(cfg.get("provider") or "")
    if provider != "ollama" and not str(cfg.get("api_key") or "").strip():
        raise model_settings.ModelSettingsError(
            "请先在「模型设置」中配置大模型 API Key（或切换为本地 Ollama）",
            status_code=400,
        )
    return cfg


def _feedback_prompt_hint(profile_id: str = "") -> str:
    fb = store.list_recent_feedback(limit=24, profile_id=profile_id)
    parts: List[str] = []
    if fb.get("likes"):
        parts.append("用户近期喜欢（可适当加分）：" + "；".join(fb["likes"][:6]))
    if fb.get("dislikes"):
        parts.append("用户近期不喜欢（可适当降分）：" + "；".join(fb["dislikes"][:6]))
    if fb.get("preferred_sources"):
        parts.append("用户偏好信源（可略微加权）：" + "、".join(fb["preferred_sources"][:6]))
    if fb.get("muted_sources"):
        parts.append("用户常点踩信源（提高筛选门槛）：" + "、".join(fb["muted_sources"][:6]))
    return "\n".join(parts)


async def _score_batch(
    llm_cfg: Dict[str, str],
    profile: Dict[str, Any],
    batch: List[Dict[str, Any]],
    feedback_hint: str,
) -> Dict[str, Dict[str, Any]]:
    editorial = str(profile.get("editorial_prompt") or "筛选高价值、有信息增量的内容，过滤水贴和重复信息。")
    lang_note = "全部用简体中文作答。" if profile.get("language", "zh") == "zh" else "Write reasons in English."
    system_prompt = (
        f"你是情报雷达评分引擎。\n"
        f"编辑准则：{editorial}\n"
        f"{feedback_hint}\n"
        f"请对输入的每条条目按 0 到 10 分打分（可带一位小数），判断价值并给出简短理由与事件聚类标签（同一事件用相同的短英文/拼音 slug，如 ai-agent-launch）。\n"
        f"只输出一个 JSON 对象，格式：\n"
        f'{{"results": [{{"id": "条目id", "score": 8.2, "reason": "不超过24字的理由", "cluster_key": "short-slug"}}]}}'
        f"\n{lang_note}"
    )
    compact_items = [
        {
            "id": it["id"],
            "source": it["source_name"],
            "title": it["title"][:140],
            "summary": str(it.get("summary") or "")[:180],
        }
        for it in batch
    ]
    user_prompt = json.dumps({"items": compact_items}, ensure_ascii=False)
    raw = await model_settings.chat(
        llm_cfg,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
        json_mode=True,
    )
    parsed = _parse_json_object(raw)
    results = parsed.get("results") or []
    mapping: Dict[str, Dict[str, Any]] = {}
    if isinstance(results, list):
        for row in results:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            try:
                score = max(0.0, min(10.0, float(row.get("score", 0))))
            except (TypeError, ValueError):
                score = 0.0
            mapping[str(row["id"])] = {
                "score": round(score, 1),
                "reason": str(row.get("reason") or "")[:100],
                "cluster_key": _normalize_text(str(row.get("cluster_key") or ""))[:40],
            }
    return mapping


def _containment(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    min_len = min(len(a), len(b))
    if min_len < 6:
        return 0.0
    return len(a & b) / min_len


def _same_cluster_key(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 6 and shorter in longer:
        return True
    return _jaccard(_bigrams(a), _bigrams(b)) >= 0.60


def _rank_score(item: Dict[str, Any]) -> float:
    """综合排序分：以内容价值分为主，多源交叉印证适度加权（每多 1 源 +0.35，封顶 +0.8）。"""
    base = float(item.get("score") or 0.0)
    src_count = len(item.get("merged_sources") or [])
    bonus = min(0.8, max(0, src_count - 1) * 0.35)
    return base + bonus


def _cluster_and_cap(
    kept: List[Dict[str, Any]],
    max_items: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """跨源事件合并 + 配额截断。返回 (final_items, merged_items, quota_dropped)。"""
    sorted_items = sorted(kept, key=lambda x: float(x.get("score") or 0), reverse=True)
    clusters: List[Dict[str, Any]] = []
    merged_out: List[Dict[str, Any]] = []

    for item in sorted_items:
        ckey = str(item.get("cluster_key") or "").strip()
        item_bg = _bigrams(item.get("title", ""))
        matched_lead: Optional[Dict[str, Any]] = None
        for lead in clusters:
            lead_ckey = str(lead.get("cluster_key") or "").strip()
            if _same_cluster_key(ckey, lead_ckey):
                matched_lead = lead
                break
            lead_bg = _bigrams(lead.get("title", ""))
            if _jaccard(item_bg, lead_bg) >= 0.55 or _containment(item_bg, lead_bg) >= 0.72:
                matched_lead = lead
                break
        if matched_lead is None:
            item["merged_sources"] = [item["source_name"]]
            clusters.append(item)
        else:
            src_name = item["source_name"]
            if src_name not in matched_lead["merged_sources"]:
                matched_lead["merged_sources"].append(src_name)
            item["decision"] = "merged"
            item["reason"] = f"已并入：{matched_lead['title'][:36]}"
            item["merged_sources"] = [matched_lead["source_name"]]
            merged_out.append(item)

    # 按「基础分 + 多源印证加权」排序，防止低分多源谣言/八卦霸占头条
    clusters.sort(key=_rank_score, reverse=True)
    final_items = clusters[:max_items]
    quota_dropped: List[Dict[str, Any]] = []
    for extra in clusters[max_items:]:
        extra["decision"] = "dropped_quota"
        extra["reason"] = f"超出档案配额上限（{max_items} 条）"
        quota_dropped.append(extra)
    return final_items, merged_out, quota_dropped


async def _compose_batch(
    llm_cfg: Dict[str, str],
    profile: Dict[str, Any],
    batch: List[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    lang = profile.get("language", "zh")
    is_bilingual = lang == "bilingual"
    lang_note = (
        "同时输出简体中文和英文对照字段。"
        if is_bilingual
        else ("全部使用简体中文。" if lang == "zh" else "Write everything in English.")
    )
    bilingual_schema = (
        ', "headline_en": "English headline", "summary_en": "English summary (60-110 words)"'
        if is_bilingual
        else ""
    )
    editorial = str(profile.get("editorial_prompt") or "")
    system_prompt = (
        f"你是「拾流Pro」每日 AI 简报资深主编。\n"
        f"主题档案：{profile.get('name', '')}\n"
        f"编辑要求：{editorial}\n"
        f"严格依据提供的 title、summary、enriched_excerpt 撰写深度情报卡片，不要编造不存在的数字或引用；"
        f"若背景素材较丰富，必须把事件来龙去脉、关键事实、各方观点写透；禁止只换句话复述标题。{lang_note}\n"
        f"只输出一个 JSON 对象：\n"
        f'{{"items": [{{"audit_id": "对应id", "headline": "精炼有信息量的标题", '
        f'"summary": "120-220字事件详情，讲清背景、核心事实与关键进展", '
        f'"key_points": ["要点1（20-45字，含具体事实或观点）", "要点2", "要点3"], '
        f'"why_it_matters": "60-120字深度影响分析，解释行业/市场/技术逻辑", '
        f'"angle": "60-120字可执行选题切入点或行动建议（可含标题方向）", '
        f'"tags": ["标签1", "标签2", "标签3"]{bilingual_schema}}}]}}'
    )
    payload_items = [
        {
            "audit_id": it["id"],
            "title": it["title"],
            "source_name": it["source_name"],
            "merged_sources": it.get("merged_sources") or [it["source_name"]],
            "score": it.get("score"),
            "summary": it.get("summary") or "",
            "enriched_excerpt": (it.get("enriched_text") or "")[:1800],
        }
        for it in batch
    ]
    raw = await model_settings.chat(
        llm_cfg,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({"items": payload_items}, ensure_ascii=False)},
        ],
        temperature=0.3,
        json_mode=True,
    )
    parsed = _parse_json_object(raw)
    mapping: Dict[str, Dict[str, Any]] = {}
    for row in parsed.get("items") or []:
        if isinstance(row, dict) and row.get("audit_id"):
            mapping[str(row["audit_id"])] = row
    return mapping


async def _compose_briefing(
    llm_cfg: Dict[str, str],
    profile: Dict[str, Any],
    items: List[Dict[str, Any]],
) -> Dict[str, Any]:
    lang = profile.get("language", "zh")
    lang_note = "全部使用简体中文。" if lang == "zh" else "Write everything in English."
    date_str = store.today_str()

    # 分批深度撰写（每批 4 条，并发 2），避免单次把 12 条挤在一起导致输出过薄
    batches = [items[i : i + COMPOSE_BATCH_SIZE] for i in range(0, len(items), COMPOSE_BATCH_SIZE)]
    sem = asyncio.Semaphore(2)

    async def _run_batch(b: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        async with sem:
            return await _compose_batch(llm_cfg, profile, b)

    batch_results = await asyncio.gather(*[_run_batch(b) for b in batches])
    composed_by_id: Dict[str, Dict[str, Any]] = {}
    for mapping in batch_results:
        composed_by_id.update(mapping)

    final_items: List[Dict[str, Any]] = []
    for it in items:
        ai_row = composed_by_id.get(it["id"], {})
        raw_points = ai_row.get("key_points") or []
        key_points = [str(p).strip() for p in raw_points if str(p).strip()][:5] if isinstance(raw_points, list) else []
        refs = (it.get("metrics") or {}).get("references") or it.get("references") or []
        clean_refs = [
            {"title": str(r.get("title") or "").strip(), "url": str(r.get("url") or "").strip()}
            for r in refs
            if isinstance(r, dict) and r.get("url")
        ][:3]
        final_items.append(
            {
                "audit_id": it["id"],
                "fingerprint": it["fingerprint"],
                "source_id": it["source_id"],
                "source_name": it["source_name"],
                "source_type": it["source_type"],
                "region": it["region"],
                "merged_sources": it.get("merged_sources") or [it["source_name"]],
                "score": it.get("score"),
                "title": it["title"],
                "headline": str(ai_row.get("headline") or it["title"]).strip(),
                "headline_en": str(ai_row.get("headline_en") or "").strip(),
                "url": it.get("url") or "",
                "summary": str(ai_row.get("summary") or it.get("summary") or it.get("reason") or "").strip(),
                "summary_en": str(ai_row.get("summary_en") or "").strip(),
                "key_points": key_points,
                "why_it_matters": str(ai_row.get("why_it_matters") or "").strip(),
                "angle": str(ai_row.get("angle") or "").strip(),
                "tags": [str(t).strip() for t in (ai_row.get("tags") or []) if str(t).strip()][:5],
                "references": clean_refs,
            }
        )

    # 汇总生成有洞察力的标题与今日速览
    title = f"{profile.get('name', 'AI 简报')} · {date_str}"
    title_en = ""
    overview = f"今日共精选 {len(final_items)} 条高价值情报。"
    overview_en = ""
    try:
        ov_schema = (
            '{"title": "...", "overview": "...", "title_en": "...", "overview_en": "..."}'
            if lang == "bilingual"
            else '{"title": "...", "overview": "..."}'
        )
        overview_raw = await model_settings.chat(
            llm_cfg,
            [
                {
                    "role": "system",
                    "content": (
                        f"你是「拾流Pro」每日简报总编。根据下面精选条目生成简报总标题和一段 160-260 字的「今日核心速览」，"
                        f"要能串联出 2-3 条主线趋势，不要简单罗列标题。{lang_note}"
                        f"只输出 JSON：{ov_schema}"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        [
                            {"headline": x["headline"], "score": x["score"], "summary": x["summary"][:160]}
                            for x in final_items
                        ],
                        ensure_ascii=False,
                    ),
                },
            ],
            temperature=0.3,
            json_mode=True,
        )
        ov_parsed = _parse_json_object(overview_raw)
        if ov_parsed.get("title"):
            title = str(ov_parsed["title"]).strip()
        if ov_parsed.get("title_en"):
            title_en = str(ov_parsed["title_en"]).strip()
        if ov_parsed.get("overview"):
            overview = str(ov_parsed["overview"]).strip()
        if ov_parsed.get("overview_en"):
            overview_en = str(ov_parsed["overview_en"]).strip()
    except Exception:  # noqa: BLE001 - 速览失败不阻断已撰写的深度条目
        pass

    return {
        "title": title,
        "title_en": title_en,
        "overview": overview,
        "overview_en": overview_en,
        "items": final_items,
    }


class BriefingPipelineManager:
    def __init__(self) -> None:
        self._active_runs: Dict[str, asyncio.Task] = {}
        self._profile_running: Dict[str, str] = {}

    def is_profile_running(self, profile_id: str) -> Optional[str]:
        run_id = self._profile_running.get(profile_id)
        if not run_id:
            return None
        task = self._active_runs.get(run_id)
        if task is None or task.done():
            self._profile_running.pop(profile_id, None)
            return None
        return run_id

    def start_run(
        self,
        profile_id: str,
        *,
        force_ignore_seen: bool = False,
        enable_enrich: Optional[bool] = None,
        trigger: str = "manual",
    ) -> Dict[str, Any]:
        profile = store.get_profile(profile_id)
        if profile is None:
            raise ValueError("主题档案不存在")
        running_id = self.is_profile_running(profile_id)
        if running_id:
            existing = store.get_run(running_id)
            if existing:
                return existing

        run = store.create_run(profile_id, str(profile.get("name") or profile_id))
        run_id = run["id"]
        self._profile_running[profile_id] = run_id

        task = asyncio.create_task(
            self._execute(
                run_id,
                profile,
                force_ignore_seen=force_ignore_seen,
                enable_enrich=enable_enrich,
                trigger=trigger,
            )
        )
        self._active_runs[run_id] = task

        def _cleanup(_t: asyncio.Task) -> None:
            self._active_runs.pop(run_id, None)
            if self._profile_running.get(profile_id) == run_id:
                self._profile_running.pop(profile_id, None)

        task.add_done_callback(_cleanup)
        return run

    def cancel_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        """取消正在运行（或数据库中残留 running）的任务。"""
        task = self._active_runs.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            store.update_run(
                run_id,
                status="failed",
                stage="cancelled",
                stage_detail="已手动取消",
                error="用户手动取消了生成任务",
                finished_at=store.now_iso(),
            )
            return store.get_run(run_id)
        existing = store.get_run(run_id)
        if existing is None:
            return None
        if existing.get("status") == "running":
            store.update_run(
                run_id,
                status="failed",
                stage="cancelled",
                stage_detail="已手动取消",
                error="用户手动取消了生成任务",
                finished_at=store.now_iso(),
            )
            return store.get_run(run_id)
        return existing

    async def execute_sync(
        self,
        profile_id: str,
        *,
        force_ignore_seen: bool = False,
        enable_enrich: Optional[bool] = None,
        trigger: str = "manual",
    ) -> Dict[str, Any]:
        """测试或同步调用入口：直接执行完流水线并返回最终 run 记录。"""
        profile = store.get_profile(profile_id)
        if profile is None:
            raise ValueError("主题档案不存在")
        run = store.create_run(profile_id, str(profile.get("name") or profile_id))
        await self._execute(
            run["id"],
            profile,
            force_ignore_seen=force_ignore_seen,
            enable_enrich=enable_enrich,
            trigger=trigger,
        )
        return store.get_run(run["id"], include_audit=True) or run

    async def _execute(
        self,
        run_id: str,
        profile: Dict[str, Any],
        *,
        force_ignore_seen: bool = False,
        enable_enrich: Optional[bool] = None,
        trigger: str = "manual",
    ) -> None:
        stats: Dict[str, Any] = {
            "trigger": trigger,
            "sources_total": 0,
            "sources_ok": 0,
            "raw_count": 0,
            "deduped_count": 0,
            "scored_count": 0,
            "kept_count": 0,
            "merged_count": 0,
            "dropped_count": 0,
            "enriched_count": 0,
            "enrich_cache_hits": 0,
            "estimated_tokens": 0,
            "ingest_ms": 0,
            "dedupe_ms": 0,
            "score_ms": 0,
            "cluster_ms": 0,
            "enrich_ms": 0,
            "compose_ms": 0,
            "total_ms": 0,
            "briefing_id": "",
        }
        t_total_start = time.perf_counter()
        try:
            # 0. 提前检查大模型配置（支持分阶段指定不同模型）
            score_llm_cfg = _resolve_llm_config(str(profile.get("score_model_id") or ""))
            compose_llm_cfg = _resolve_llm_config(str(profile.get("compose_model_id") or ""))
            stats["score_model"] = score_llm_cfg.get("model", "")
            stats["compose_model"] = compose_llm_cfg.get("model", "")

            # 1. ingest
            t0 = time.perf_counter()
            all_sources = store.list_sources()
            wanted_ids = set(profile.get("source_ids") or [])
            selected_sources = [
                s for s in all_sources if s.get("enabled", True) and (not wanted_ids or s.get("id") in wanted_ids)
            ]
            stats["sources_total"] = len(selected_sources)
            if not selected_sources:
                raise ValueError("该主题档案没有可用的启用信源，请先在「信源管理」或「主题档案」中勾选启用")

            store.update_run(
                run_id,
                stage="ingest",
                progress=8,
                stage_detail=f"正在并发抓取 {len(selected_sources)} 个信源",
                stats=stats,
            )
            sem = asyncio.Semaphore(5)

            async def _fetch_one(src: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]], str]:
                async with sem:
                    items, err = await src_mod.fetch_source(src)
                    return src, items, err

            fetch_results = await asyncio.gather(*[_fetch_one(s) for s in selected_sources])
            raw_items: List[Dict[str, Any]] = []
            for src, items, err in fetch_results:
                ok = not err or bool(items)
                if ok:
                    stats["sources_ok"] += 1
                store.record_source_health(str(src["id"]), ok=ok, count=len(items), error=err)
                for it in items:
                    raw_items.append(
                        {
                            "id": f"itm_{uuid.uuid4().hex[:10]}",
                            **it,
                            "fingerprint": compute_fingerprint(it),
                            "score": None,
                            "decision": "pending",
                            "reason": "",
                            "cluster_key": "",
                            "merged_sources": [it.get("source_name", "")],
                            "enriched_text": "",
                            "created_at": store.now_iso(),
                        }
                    )
            stats["raw_count"] = len(raw_items)
            stats["ingest_ms"] = int((time.perf_counter() - t0) * 1000)
            if not raw_items:
                raise ValueError("本轮未抓到任何有效内容，请检查信源连通性或网络")

            # 2. dedupe
            t0 = time.perf_counter()
            store.update_run(
                run_id,
                stage="dedupe",
                progress=24,
                stage_detail=f"已抓取 {len(raw_items)} 条，正在执行去重与屏蔽词过滤",
                stats=stats,
            )
            seen_window = 0 if force_ignore_seen else int(profile.get("dedupe_window_hours") or 48)
            seen_fps = store.load_recent_seen_fingerprints(seen_window)
            seen_titles = store.load_recent_seen_titles(seen_window) if seen_window > 0 else []
            seen_bgs = [_bigrams(t) for t in seen_titles if len(t.strip()) >= 6]
            blocked = [str(k).strip().lower() for k in (profile.get("blocked_keywords") or []) if str(k).strip()]
            batch_fps: set[str] = set()
            candidates: List[Dict[str, Any]] = []
            audit_all: List[Dict[str, Any]] = []

            for it in raw_items:
                title_lower = str(it.get("title") or "").lower()
                hit_kw = next((kw for kw in blocked if kw in title_lower), "")
                if hit_kw:
                    it["decision"] = "dropped_blocked"
                    it["reason"] = f"命中屏蔽词：{hit_kw}"
                    stats["dropped_count"] += 1
                    audit_all.append(it)
                    continue
                fp = it["fingerprint"]
                if fp in batch_fps:
                    it["decision"] = "dropped_dup"
                    it["reason"] = "本轮抓取重复"
                    stats["dropped_count"] += 1
                    audit_all.append(it)
                    continue
                if fp in seen_fps:
                    it["decision"] = "dropped_seen"
                    it["reason"] = f"近 {seen_window} 小时已报道"
                    stats["dropped_count"] += 1
                    audit_all.append(it)
                    continue
                if seen_bgs:
                    cand_bg = _bigrams(str(it.get("title") or ""))
                    if len(cand_bg) >= 4 and any(
                        _jaccard(cand_bg, sb) >= 0.48 or _containment(cand_bg, sb) >= 0.75
                        for sb in seen_bgs
                    ):
                        it["decision"] = "dropped_seen_fuzzy"
                        it["reason"] = f"近 {seen_window} 小时已报道相似主题"
                        stats["dropped_count"] += 1
                        audit_all.append(it)
                        continue
                batch_fps.add(fp)
                candidates.append(it)

            stats["deduped_count"] = len(candidates)
            stats["dedupe_ms"] = int((time.perf_counter() - t0) * 1000)
            if not candidates:
                store.save_audit_items(run_id, audit_all)
                raise ValueError("去重后没有新增候选内容（如需重跑请勾选「忽略历史去重」）")

            # 3. score（按档案隔离反馈偏好，2 并发批次提速）
            t0 = time.perf_counter()
            feedback_hint = _feedback_prompt_hint(str(profile.get("id") or ""))
            min_score = float(profile.get("min_score") or 6.5)
            chunks = [candidates[i : i + SCORE_BATCH_SIZE] for i in range(0, len(candidates), SCORE_BATCH_SIZE)]
            kept_candidates: List[Dict[str, Any]] = []
            score_sem = asyncio.Semaphore(2)
            done_batches = 0

            store.update_run(
                run_id,
                stage="score",
                progress=32,
                stage_detail=f"AI 正在并发评分筛选（共 {len(chunks)} 批 / {len(candidates)} 条）",
                stats=stats,
            )

            async def _run_score_chunk(chunk_items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
                nonlocal done_batches
                async with score_sem:
                    mapping = await _score_batch(score_llm_cfg, profile, chunk_items, feedback_hint)
                    done_batches += 1
                    progress = 30 + int(35 * done_batches / max(1, len(chunks)))
                    store.update_run(
                        run_id,
                        stage="score",
                        progress=progress,
                        stage_detail=f"AI 正在评分筛选（已完成 {done_batches}/{len(chunks)} 批，共 {len(candidates)} 条）",
                        stats=stats,
                    )
                    return chunk_items, mapping

            score_batch_results = await asyncio.gather(*[_run_score_chunk(c) for c in chunks])
            est_chars = 0
            for chunk, score_map in score_batch_results:
                est_chars += sum(len(str(x.get("title") or "")) + len(str(x.get("summary") or "")[:180]) for x in chunk)
                est_chars += len(json.dumps(score_map, ensure_ascii=False))
                for it in chunk:
                    info = score_map.get(it["id"])
                    if info is None:
                        it["score"] = 5.0
                        it["reason"] = "模型未返回评分，默认低分"
                        it["cluster_key"] = ""
                    else:
                        it["score"] = info["score"]
                        it["reason"] = info["reason"]
                        it["cluster_key"] = info["cluster_key"]
                    stats["scored_count"] += 1
                    if float(it["score"]) >= min_score:
                        it["decision"] = "keep"
                        kept_candidates.append(it)
                    else:
                        it["decision"] = "dropped_low_score"
                        stats["dropped_count"] += 1
                        audit_all.append(it)
            stats["score_ms"] = int((time.perf_counter() - t0) * 1000)
            stats["estimated_tokens"] += max(0, est_chars // 3)

            # 如果高阈值把全部条目都筛掉了，保留得分最高的前 3 条兜底，避免产出空简报
            if not kept_candidates and candidates:
                fallback = sorted(candidates, key=lambda x: float(x.get("score") or 0), reverse=True)[:3]
                fallback_ids = {x["id"] for x in fallback}
                audit_all = [a for a in audit_all if a["id"] not in fallback_ids]
                for it in fallback:
                    it["decision"] = "keep"
                    it["reason"] = (it.get("reason") or "") + "（兜底保留）"
                    kept_candidates.append(it)
                stats["dropped_count"] = max(0, stats["dropped_count"] - len(fallback))

            # 4. cluster
            t0 = time.perf_counter()
            store.update_run(
                run_id,
                stage="cluster",
                progress=70,
                stage_detail=f"正在跨源合并相似事件（{len(kept_candidates)} 条高分候选）",
                stats=stats,
            )
            max_items = int(profile.get("max_items") or 12)
            final_items, merged_items, quota_dropped = _cluster_and_cap(kept_candidates, max_items)
            stats["merged_count"] = len(merged_items)
            stats["dropped_count"] += len(quota_dropped)
            stats["kept_count"] = len(final_items)
            stats["cluster_ms"] = int((time.perf_counter() - t0) * 1000)
            audit_all.extend(merged_items)
            audit_all.extend(quota_dropped)

            # 5. enrich
            t0 = time.perf_counter()
            should_enrich = bool(profile.get("enable_enrich", True)) if enable_enrich is None else bool(enable_enrich)
            if should_enrich:
                store.update_run(
                    run_id,
                    stage="enrich",
                    progress=78,
                    stage_detail=f"正在联网补全 {len(final_items)} 条入选热点的事件背景与正文",
                    stats=stats,
                )
                enrich_sem = asyncio.Semaphore(4)

                async def _enrich_one(item: Dict[str, Any]) -> None:
                    async with enrich_sem:
                        res = await src_mod.enrich_item(item)
                        if res.get("cached"):
                            stats["enrich_cache_hits"] += 1
                        text = str(res.get("enriched_text") or "")
                        refs = res.get("references") or []
                        if text:
                            item["enriched_text"] = text
                            stats["enriched_count"] += 1
                        if refs:
                            metrics = dict(item.get("metrics") or {})
                            metrics["references"] = refs
                            item["metrics"] = metrics
                            item["references"] = refs

                await asyncio.gather(*[_enrich_one(it) for it in final_items])
            stats["enrich_ms"] = int((time.perf_counter() - t0) * 1000)

            audit_all.extend(final_items)
            store.save_audit_items(run_id, audit_all)

            # 6. compose
            t0 = time.perf_counter()
            store.update_run(
                run_id,
                stage="compose",
                progress=90,
                stage_detail=f"正在撰写「{profile.get('name', '')}」每日简报",
                stats=stats,
            )
            composed = await _compose_briefing(compose_llm_cfg, profile, final_items)
            compose_in_chars = sum(
                len(str(x.get("title") or "")) + len(str(x.get("summary") or "")) + len(str(x.get("enriched_text") or "")[:1800])
                for x in final_items
            )
            compose_out_chars = len(json.dumps(composed, ensure_ascii=False))
            stats["estimated_tokens"] += max(0, (compose_in_chars + compose_out_chars) // 3)
            stats["compose_ms"] = int((time.perf_counter() - t0) * 1000)

            briefing_payload: Dict[str, Any] = {
                "run_id": run_id,
                "profile_id": profile["id"],
                "profile_name": profile.get("name", ""),
                "date_str": store.today_str(),
                "title": composed["title"],
                "title_en": composed.get("title_en", ""),
                "overview": composed["overview"],
                "overview_en": composed.get("overview_en", ""),
                "items": composed["items"],
                "language": profile.get("language", "zh"),
                "created_at": store.now_iso(),
            }
            briefing_payload["markdown"] = _render_markdown(briefing_payload)
            saved_briefing = store.save_briefing(briefing_payload)
            stats["briefing_id"] = saved_briefing["id"]
            stats["total_ms"] = int((time.perf_counter() - t_total_start) * 1000)
            store.mark_fingerprints_seen(final_items)

            # 推送：应用内通知 + 绑定的飞书/钉钉/企微渠道
            channel_ids = [str(c) for c in (profile.get("channel_ids") or []) if str(c).strip()]
            if channel_ids:
                await delivery.push_briefing(saved_briefing, channel_ids)

            notification_store.publish(
                type="briefing_ready",
                category="crawl",
                level="good",
                title_key="notification.briefingReady.title",
                title_params={"name": profile.get("name", "AI 简报")},
                body_key="notification.briefingReady.body",
                body_params={"count": len(final_items)},
                detail=saved_briefing["title"],
                dedupe_key=f"briefing:{saved_briefing['id']}",
                origin="manual" if trigger == "manual" else "auto",
            )

            store.update_run(
                run_id,
                status="completed",
                stage="done",
                progress=100,
                stage_detail=f"已完成，精选 {len(final_items)} 条，合并 {len(merged_items)} 条",
                stats=stats,
                finished_at=store.now_iso(),
            )
        except asyncio.CancelledError:
            stats["total_ms"] = int((time.perf_counter() - t_total_start) * 1000)
            store.update_run(
                run_id,
                status="failed",
                stage="cancelled",
                stage_detail="已手动取消",
                stats=stats,
                error="用户手动取消了生成任务",
                finished_at=store.now_iso(),
            )
            raise
        except Exception as exc:  # noqa: BLE001
            stats["total_ms"] = int((time.perf_counter() - t_total_start) * 1000)
            utils.logger.warning(f"[Briefing] run {run_id} failed: {exc}")
            store.update_run(
                run_id,
                status="failed",
                stage="failed",
                stage_detail="执行失败",
                stats=stats,
                error=str(exc)[:400],
                finished_at=store.now_iso(),
            )


def rescue_audit_item(run_id: str, item_id: str) -> Dict[str, Any]:
    """将流水线中淘汰的条目一键捞回，并追加到该轮生成的简报中。"""
    item = store.get_audit_item(run_id, item_id)
    if item is None:
        raise ValueError("审计条目不存在")
    briefing = store.get_briefing_by_run(run_id)
    if briefing is None:
        raise ValueError("该轮运行尚未生成简报")

    store.update_audit_decision(run_id, item_id, "rescued", reason="用户手动捞回")
    items = list(briefing.get("items") or [])
    if not any(x.get("audit_id") == item_id for x in items):
        items.append(
            {
                "audit_id": item_id,
                "fingerprint": item["fingerprint"],
                "source_id": item["source_id"],
                "source_name": item["source_name"],
                "source_type": item["source_type"],
                "region": item["region"],
                "merged_sources": item.get("merged_sources") or [item["source_name"]],
                "score": item.get("score"),
                "title": item["title"],
                "headline": item["title"],
                "url": item.get("url") or "",
                "summary": item.get("summary") or item.get("reason") or "用户从流水线手动捞回。",
                "why_it_matters": "",
                "angle": "",
                "tags": ["手动捞回"],
            }
        )
        briefing["items"] = items
        briefing["markdown"] = _render_markdown(briefing)
        briefing = store.save_briefing(briefing)
    store.mark_fingerprints_seen([item])
    return briefing


async def rescue_audit_item_with_ai(run_id: str, item_id: str) -> Dict[str, Any]:
    """将淘汰条目捞回，同时联网补全背景并调用 AI 撰写完整情报卡片。"""
    item = store.get_audit_item(run_id, item_id)
    if item is None:
        raise ValueError("审计条目不存在")
    briefing = store.get_briefing_by_run(run_id)
    if briefing is None:
        raise ValueError("该轮运行尚未生成简报")

    enriched_text = str(item.get("enriched_text") or "")
    refs = (item.get("metrics") or {}).get("references") or []
    try:
        res = await src_mod.enrich_item(item)
        if res.get("enriched_text"):
            enriched_text = str(res["enriched_text"])
        if res.get("references"):
            refs = list(res["references"])
    except Exception:  # noqa: BLE001
        pass

    work_item = {**item, "enriched_text": enriched_text}
    ai_row: Dict[str, Any] = {}
    try:
        profile = store.get_profile(str(briefing.get("profile_id") or "")) or {}
        llm_cfg = _resolve_llm_config(str(profile.get("compose_model_id") or ""))
        mapping = await _compose_batch(llm_cfg, profile, [work_item])
        ai_row = mapping.get(item_id, {})
    except Exception:  # noqa: BLE001
        ai_row = {}

    raw_points = ai_row.get("key_points") or []
    key_points = [str(p).strip() for p in raw_points if str(p).strip()][:5] if isinstance(raw_points, list) else []
    clean_refs = [
        {"title": str(r.get("title") or "").strip(), "url": str(r.get("url") or "").strip()}
        for r in refs
        if isinstance(r, dict) and r.get("url")
    ][:3]
    card = {
        "audit_id": item_id,
        "fingerprint": item["fingerprint"],
        "source_id": item["source_id"],
        "source_name": item["source_name"],
        "source_type": item["source_type"],
        "region": item["region"],
        "merged_sources": item.get("merged_sources") or [item["source_name"]],
        "score": item.get("score"),
        "title": item["title"],
        "headline": str(ai_row.get("headline") or item["title"]).strip(),
        "headline_en": str(ai_row.get("headline_en") or "").strip(),
        "url": item.get("url") or "",
        "summary": str(ai_row.get("summary") or item.get("summary") or item.get("reason") or "用户从流水线手动捞回。").strip(),
        "summary_en": str(ai_row.get("summary_en") or "").strip(),
        "key_points": key_points,
        "why_it_matters": str(ai_row.get("why_it_matters") or "").strip(),
        "angle": str(ai_row.get("angle") or "").strip(),
        "tags": [str(t).strip() for t in (ai_row.get("tags") or ["手动捞回"]) if str(t).strip()][:5],
        "references": clean_refs,
    }

    store.update_audit_decision(run_id, item_id, "rescued", reason="用户手动捞回（AI 补写）")
    items = list(briefing.get("items") or [])
    existing_idx = next((i for i, x in enumerate(items) if x.get("audit_id") == item_id), -1)
    if existing_idx >= 0:
        items[existing_idx] = card
    else:
        items.append(card)
    briefing["items"] = items
    briefing["markdown"] = _render_markdown(briefing)
    briefing = store.save_briefing(briefing)
    store.mark_fingerprints_seen([item])
    return briefing


async def translate_briefing_bilingual(briefing_id: str) -> Dict[str, Any]:
    """为已有简报一键补全高质量英文对照版（分批并发防截断）并回写存储。"""
    briefing = store.get_briefing(briefing_id)
    if briefing is None:
        raise ValueError("简报不存在")
    profile = store.get_profile(str(briefing.get("profile_id") or "")) or {}
    llm_cfg = _resolve_llm_config(str(profile.get("compose_model_id") or ""))

    items = list(briefing.get("items") or [])

    async def _translate_header() -> Dict[str, Any]:
        raw = await model_settings.chat(
            llm_cfg,
            [
                {
                    "role": "system",
                    "content": (
                        "You are a professional bilingual tech & business editor. "
                        "Translate the briefing title and overview faithfully into crisp, natural English. "
                        'Return ONLY a JSON object: {"title_en": "...", "overview_en": "..."}'
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {"title": briefing.get("title", ""), "overview": briefing.get("overview", "")},
                        ensure_ascii=False,
                    ),
                },
            ],
            temperature=0.2,
            json_mode=True,
        )
        return _parse_json_object(raw)

    sem = asyncio.Semaphore(2)

    async def _translate_batch(batch: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        async with sem:
            raw = await model_settings.chat(
                llm_cfg,
                [
                    {
                        "role": "system",
                        "content": (
                            "You are a professional bilingual tech & business editor. "
                            "Translate every item faithfully into crisp, natural English. "
                            'Return ONLY a JSON object: {"items": [{"audit_id": "...", "headline_en": "...", '
                            '"summary_en": "...", "why_it_matters_en": "...", "angle_en": "..."}]}'
                        ),
                    },
                    {
                        "role": "user",
                        "content": json.dumps(
                            {
                                "items": [
                                    {
                                        "audit_id": it.get("audit_id", ""),
                                        "headline": it.get("headline") or it.get("title", ""),
                                        "summary": it.get("summary", ""),
                                        "why_it_matters": it.get("why_it_matters", ""),
                                        "angle": it.get("angle", ""),
                                    }
                                    for it in batch
                                ]
                            },
                            ensure_ascii=False,
                        ),
                    },
                ],
                temperature=0.2,
                json_mode=True,
            )
            parsed = _parse_json_object(raw)
            out: Dict[str, Dict[str, Any]] = {}
            for row in parsed.get("items") or []:
                if isinstance(row, dict) and row.get("audit_id"):
                    out[str(row["audit_id"])] = row
            return out

    batches = [items[i : i + COMPOSE_BATCH_SIZE] for i in range(0, len(items), COMPOSE_BATCH_SIZE)]
    header_task = _translate_header()
    batch_tasks = [_translate_batch(b) for b in batches]
    header_res, *batch_results = await asyncio.gather(header_task, *batch_tasks)

    by_id: Dict[str, Dict[str, Any]] = {}
    for mapping in batch_results:
        by_id.update(mapping)

    updated_items: List[Dict[str, Any]] = []
    for it in items:
        tr = by_id.get(str(it.get("audit_id") or ""), {})
        merged = dict(it)
        for field in ("headline_en", "summary_en", "why_it_matters_en", "angle_en"):
            if tr.get(field):
                merged[field] = str(tr[field]).strip()
        updated_items.append(merged)

    briefing["title_en"] = str(header_res.get("title_en") or briefing.get("title_en") or "").strip()
    briefing["overview_en"] = str(header_res.get("overview_en") or briefing.get("overview_en") or "").strip()
    briefing["items"] = updated_items
    briefing["language"] = "bilingual"
    briefing["markdown"] = _render_markdown(briefing)
    return store.save_briefing(briefing)


async def generate_weekly_digest(profile_id: str = "", days: int = 7) -> Dict[str, Any]:
    """基于近 N 天已生成的历史简报二次归纳，产出趋势周报。"""
    eff_days = max(2, min(30, int(days)))
    pid = str(profile_id or "").strip()
    history = store.list_briefings_since(days=eff_days, profile_id=pid, limit=60)
    if not history:
        raise ValueError(f"近 {eff_days} 天内暂无可汇总的历史简报")

    by_fp: Dict[str, Dict[str, Any]] = {}
    for brf in history:
        for it in brf.get("items") or []:
            fp = str(it.get("fingerprint") or it.get("title") or "").strip()
            if not fp:
                continue
            existing = by_fp.get(fp)
            if existing is None:
                by_fp[fp] = dict(it)
            else:
                merged = list(existing.get("merged_sources") or [])
                for s in it.get("merged_sources") or []:
                    if s and s not in merged:
                        merged.append(s)
                existing["merged_sources"] = merged
                if float(it.get("score") or 0) > float(existing.get("score") or 0):
                    existing["score"] = it.get("score")

    top_items = sorted(by_fp.values(), key=_rank_score, reverse=True)[:15]
    if not top_items:
        raise ValueError(f"近 {eff_days} 天内的简报没有可归纳的条目")

    profile = store.get_profile(pid) if pid else None
    profile_label = str(profile.get("name") or "") if profile else ""
    digest_name = f"近 {eff_days} 天周报" + (f" · {profile_label}" if profile_label else "")
    title = f"{digest_name}（{store.today_str()}）"
    overview = f"汇总近 {eff_days} 天共 {len(history)} 期简报、提炼 {len(top_items)} 条最具持续影响力的重点信号。"

    try:
        llm_cfg = _resolve_llm_config(str((profile or {}).get("compose_model_id") or ""))
        raw = await model_settings.chat(
            llm_cfg,
            [
                {
                    "role": "system",
                    "content": (
                        f"你是资深产业与内容主编。请基于近 {eff_days} 天的精选情报条目，撰写一份周报总标题和 "
                        f"220-360 字的「本周核心趋势综述」，串联出 3-4 条宏观主线、演进方向与行动建议。"
                        f'只输出 JSON：{{"title": "周报标题", "overview": "综述正文"}}'
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        [
                            {
                                "headline": x.get("headline") or x.get("title", ""),
                                "score": x.get("score"),
                                "sources": x.get("merged_sources") or [],
                                "summary": str(x.get("summary") or "")[:160],
                            }
                            for x in top_items
                        ],
                        ensure_ascii=False,
                    ),
                },
            ],
            temperature=0.35,
            json_mode=True,
        )
        parsed = _parse_json_object(raw)
        if parsed.get("title"):
            title = str(parsed["title"]).strip()
        if parsed.get("overview"):
            overview = str(parsed["overview"]).strip()
    except Exception:  # noqa: BLE001
        pass

    payload: Dict[str, Any] = {
        "run_id": f"weekly_{uuid.uuid4().hex[:8]}",
        "profile_id": pid or "weekly",
        "profile_name": digest_name,
        "date_str": store.today_str(),
        "title": title,
        "overview": overview,
        "items": top_items,
        "language": "zh",
        "created_at": store.now_iso(),
    }
    payload["markdown"] = _render_markdown(payload)
    return store.save_briefing(payload)


async def generate_social_copy(briefing_id: str, platform: str = "xhs") -> Dict[str, Any]:
    """将简报一键改写为适合小红书 / 公众号 / 微博发布的图文文案。"""
    briefing = store.get_briefing(briefing_id)
    if briefing is None:
        raise ValueError("简报不存在")
    plat = platform if platform in ("xhs", "wechat", "weibo") else "xhs"
    style_hint = {
        "xhs": "小红书风格：标题抓人带少量 emoji，正文分段清晰、口语化、有干货清单，末尾附 4-6 个热门话题标签。",
        "wechat": "微信公众号短讯风格：专业克制、小标题分明、强调行业洞察与可执行启示。",
        "weibo": "微博长文风格：观点鲜明、节奏紧凑、适合转发讨论，带 2-4 个 #话题# 标签。",
    }[plat]

    compact = {
        "title": briefing.get("title", ""),
        "overview": briefing.get("overview", ""),
        "items": [
            {
                "headline": it.get("headline") or it.get("title", ""),
                "summary": str(it.get("summary") or "")[:180],
                "angle": str(it.get("angle") or "")[:100],
            }
            for it in (briefing.get("items") or [])[:6]
        ],
    }

    try:
        profile = store.get_profile(str(briefing.get("profile_id") or "")) or {}
        llm_cfg = _resolve_llm_config(str(profile.get("compose_model_id") or ""))
        raw = await model_settings.chat(
            llm_cfg,
            [
                {
                    "role": "system",
                    "content": (
                        f"你是资深新媒体编辑。请根据简报素材撰写发布文案。\n"
                        f"{style_hint}\n"
                        f"只输出 JSON：{{\"title\": \"标题\", \"body\": \"正文\", \"tags\": [\"标签1\", \"标签2\"]}}"
                    ),
                },
                {"role": "user", "content": json.dumps(compact, ensure_ascii=False)},
            ],
            temperature=0.5,
            json_mode=True,
        )
        parsed = _parse_json_object(raw)
        if parsed.get("title") and parsed.get("body"):
            return {
                "platform": plat,
                "title": str(parsed["title"]).strip(),
                "body": str(parsed["body"]).strip(),
                "tags": [str(t).strip().lstrip("#") for t in (parsed.get("tags") or []) if str(t).strip()][:8],
            }
    except Exception:  # noqa: BLE001 - 大模型不可用时自动退回模板文案
        pass

    lines = [str(briefing.get("overview") or "").strip(), ""]
    for idx, it in enumerate((briefing.get("items") or [])[:6], start=1):
        lines.append(f"{idx}. {it.get('headline') or it.get('title', '')}")
        if it.get("summary"):
            lines.append(str(it["summary"]).strip()[:140])
        lines.append("")
    return {
        "platform": plat,
        "title": str(briefing.get("title") or "今日 AI 情报速递"),
        "body": "\n".join(lines).strip(),
        "tags": ["AI简报", "每日热点", "行业观察"],
    }


pipeline_manager = BriefingPipelineManager()
