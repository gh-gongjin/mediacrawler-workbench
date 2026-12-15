# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""一键出片：分析 → 自动选段 → 按平台批量出片 → 物料包。

原型定下的口径是「默认一键，候选折叠成结果清单」：用户只选源和平台配方，
分析层照旧保留（转写/分段/打分），选段变成出片记录里可改的清单。这里不另写
一套转写与编码，全部复用 ``highlights`` 与 ``highlights_render``。

渲染管理器同一时刻只跑一个任务，所以多平台按顺序出一组，进度合并到一条记录。
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import highlights as analysis
from . import highlights_bundle as bundle
from . import highlights_platforms as platforms
from . import highlights_render as render
from ._background import BackgroundTaskMixin

RESTART_INTERRUPTED = "服务重启，一键出片已中断"
MAX_JOBS = 40
ANALYSIS_STAGES = ["transcribing", "segmenting", "scoring", "settling", "thumbing"]
# 预览与任务都按「硬件编码约 5.5×、软件约 2.2×」估，界面永远带「约」
BYTES_PER_SECOND = 0.75 * 1024 * 1024


class HighlightsAutoError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class _Canceled(Exception):
    pass


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _jobs_path() -> Path:
    return analysis._highlights_dir() / "auto_jobs.json"


def _record_or_none(material_id: str) -> Optional[Dict[str, Any]]:
    try:
        return analysis.highlights_manager.get_record(material_id)
    except analysis.HighlightsError:
        return None


def _stage_table(analyzed: bool, with_bundle: bool) -> List[str]:
    stages: List[str] = []
    if not analyzed:
        stages.extend(ANALYSIS_STAGES)
    stages.extend(["picking", "render"])
    if with_bundle:
        stages.append("bundle")
    return stages


def _analysis_seconds(duration: float, segments: int = 0) -> int:
    seconds = max(0.0, float(duration or 0))
    count = segments or max(8, round(seconds / 27))
    return int(
        max(1, round(seconds / 12.8))
        + max(1, round(count / 12))
        + max(2, round(count / 2))
        + 1
        + max(1, round(count / 8))
    )


def _render_speed() -> float:
    try:
        encoder = str(render.video_encoder() or "").lower()
    except Exception:  # noqa: BLE001 - 探测失败只影响估时口径
        encoder = ""
    if any(key in encoder for key in ("nvenc", "videotoolbox", "qsv", "amf")):
        return 5.5
    return 2.2


PRESET_OPTIONS = ("general", "talk", "drama", "action")


def _segment_score(segment: Dict[str, Any], preset: str = "general") -> float:
    hook = float(segment.get("hook") or 0)
    insight = float(segment.get("insight") or 0)
    emotion = float(segment.get("emotion") or 0)
    standalone = float(segment.get("standalone") or 0)
    sound_val = segment.get("sound")
    sound = float(sound_val) if sound_val is not None else 5.0
    kind = str(segment.get("kind") or "")
    key = str(preset or "general").strip().lower()
    if key == "talk":
        return 0.45 * hook + 0.35 * insight + 0.20 * standalone
    if key == "drama":
        return 0.35 * emotion + 0.30 * hook + 0.20 * standalone + 0.15 * sound
    if key == "action":
        bonus = 1.5 if kind == "action" else 0.0
        return bonus + 0.40 * sound + 0.35 * emotion + 0.25 * hook
    return max(float(segment.get("shorts") or 0), float(segment.get("comp") or 0))


def _pick_payload(
    record: Dict[str, Any],
    segment: Dict[str, Any],
    duration: Optional[float] = None,
    start_offset: float = 0.0,
) -> Dict[str, Any]:
    seg_start = float(segment.get("start") or 0)
    seg_end = float(segment.get("end") or 0)
    offset = min(max(0.0, float(start_offset or 0)), max(0.0, seg_end - seg_start - 0.5))
    start = seg_start + offset
    seg_dur = max(0.5, seg_end - start)
    dur = seg_dur if not duration else max(0.5, min(seg_dur, float(duration)))
    return {
        "material_id": str(record.get("material_id") or ""),
        "i": int(segment.get("i") or 0),
        "start": round(start, 2),
        "end": round(start + dur, 2),
        "dur": round(dur, 2),
        "start_offset": round(offset, 2),
        "kind": str(segment.get("kind") or ""),
        "score": round(max(float(segment.get("shorts") or 0), float(segment.get("comp") or 0)), 2),
        "first": str(segment.get("first") or ""),
        "text": str(segment.get("text") or ""),
        "thumb": str(segment.get("thumb") or ""),
        "why": str(segment.get("why") or ""),
    }


def framing_for_pick(
    item: Dict[str, Any],
    ratio: str,
    fallback: str,
    auto_mix: bool,
) -> str:
    """逐段决定竖屏填充方式。

    用户手选 ``mix`` 时原样返回；自动模式下动作段满屏裁切，对白段保留
    整幅画面并用模糊背景补齐，避免源片硬字幕被左右切掉。
    """
    if not auto_mix:
        return fallback
    if ratio != "v":
        return "black"
    return "skip" if str(item.get("kind") or "") == "action" else "blur"


def auto_pick(
    record: Dict[str, Any],
    codes: List[str],
    per: int,
    limit: int,
    preset: str = "general",
) -> Tuple[List[Dict[str, Any]], Dict[str, List[int]], str, List[str]]:
    """按平台硬门槛自动选段。

    竖屏（抖音/视频号/小红书/Shorts）先过滤掉“脱离上下文听不懂”的段：
    ``shorts`` 分数、hook、standalone 任一不达标就不自动发。横屏（B站）
    仍按 ``max(shorts, comp)`` 取，保留合集需要的高信息量段。

    没有合格段时宁可返回空清单，也不硬凑 3 条；界面会把 warnings 展示出来。
    """
    segments = [item for item in (record.get("segments") or []) if isinstance(item, dict)]
    segments.sort(
        key=lambda item: _segment_score(item, preset),
        reverse=True,
    )
    cap = max(0, int(limit or 0))
    warnings: List[str] = []
    selected: Dict[int, Dict[str, Any]] = {}
    platform_picks: Dict[str, List[int]] = {}

    def rows_for(code: str) -> List[Dict[str, Any]]:
        spec = platforms.get_platform(code)
        vertical = str(spec.get("ratio") or "") == "v"
        platform_cap = min(cap, int(spec.get("max_duration") or 0)) if cap else int(
            spec.get("max_duration") or 0
        )

        def eligible(segment: Dict[str, Any], max_duration: int) -> bool:
            if str(segment.get("kind") or "") == "transition":
                return False
            if max_duration and float(segment.get("dur") or 0) > max_duration + 0.5:
                return False
            if vertical and not analysis.shorts_quality(segment):
                return False
            return True

        rows = [item for item in segments if eligible(item, platform_cap)]
        if not rows:
            # 时长兜底：只放宽时长，不放宽竖屏质量门槛
            relaxed = [
                item
                for item in segments
                if str(item.get("kind") or "") != "transition"
                and (not vertical or analysis.shorts_quality(item))
            ]
            if relaxed:
                warnings.append(
                    f"{spec['label']} 没有片段落在 {platform_cap}s 内，已保留原长；"
                    "超过平台上限的片段会在出片后提示。"
                )
                rows = relaxed
            elif vertical:
                warnings.append(
                    f"{spec['label']} 没有达到硬门槛的片段"
                    f"（shorts≥{analysis.SHORTS_MIN_SCORE}、"
                    f"hook≥{analysis.SHORTS_MIN_HOOK}、"
                    f"standalone≥{analysis.SHORTS_MIN_STANDALONE}），已跳过。"
                )

        rows = sorted(
            rows,
            key=lambda item: _segment_score(item, preset),
            reverse=True,
        )[: max(1, int(per or 1))]
        if rows and len(rows) < max(1, int(per or 1)):
            warnings.append(
                f"{spec['label']} 只有 {len(rows)} 段符合硬门槛/时长，已少出 "
                f"{max(1, int(per or 1)) - len(rows)} 个文件。"
            )
        return rows

    for code in codes:
        rows = rows_for(code)
        platform_picks[code] = [int(item.get("i") or 0) for item in rows]
        for item in rows:
            selected[int(item.get("i") or 0)] = item

    picks = sorted(
        selected.values(),
        key=lambda item: _segment_score(item, preset),
        reverse=True,
    )
    if not picks:
        return [], {}, "当前平台没有达到硬门槛的可用片段。", warnings

    source = f"按平台硬门槛与高分取 {len(picks)} 段"
    if cap:
        source += f"，自动跳过过渡句与超过 {cap}s 的段"
    return [_pick_payload(record, item) for item in picks], platform_picks, source + "。", warnings


def preview(payload: Dict[str, Any]) -> Dict[str, Any]:
    material_id = str(payload.get("material_id") or "").strip()
    codes = platforms.normalize(payload.get("platforms") or [])
    if not material_id:
        raise HighlightsAutoError("没有选择素材")
    if not codes:
        raise HighlightsAutoError("至少选择一个平台")
    per = max(1, min(12, int(payload.get("per") or 3)))
    limit = max(0, min(1800, int(payload.get("limit") or 0)))
    kind = str(payload.get("kind") or "clips").strip().lower()
    if kind not in ("clips", "comp"):
        raise HighlightsAutoError("产出方式不合法")
    hook_first = bool(payload.get("hook_first", False))
    preset = str(payload.get("preset") or "general").strip().lower()
    if preset not in PRESET_OPTIONS:
        raise HighlightsAutoError("场景预设不合法")

    index = analysis.material_index()
    try:
        _path, material = analysis.resolve_material(material_id, index)
    except analysis.HighlightsError as exc:
        raise HighlightsAutoError(exc.message, exc.detail, exc.status_code) from exc
    record = _record_or_none(material_id)
    duration = float(
        (record or {}).get("duration") or material.get("duration") or 0
    )
    title = str(
        (record or {}).get("material", {}).get("title")
        or material.get("title")
        or material_id
    )

    if record is None:
        seconds = _analysis_seconds(duration) + 8
        return {
            "material_id": material_id,
            "analyzed": False,
            "duration": duration,
            "title": title,
            "kind": kind,
            "hook_first": hook_first,
            "preset": preset,
            "picks": [],
            "platform_picks": {},
            "files": 0,
            "output_seconds": 0,
            "seconds": seconds,
            "bytes": 0,
            "analysis_seconds": seconds,
            "note": "还没分析过这条素材，点一下会先转写与打分，再按规则自动选段。",
            "warnings": [],
        }

    picks, platform_picks, note, warnings = auto_pick(record, codes, per, limit, preset=preset)
    output_seconds = 0.0
    files = 0
    for code in codes:
        keys = set(platform_picks.get(code) or [])
        rows = [item for item in picks if int(item.get("i") or 0) in keys]
        if not rows:
            continue
        dur_sum = sum(float(item.get("dur") or 0) for item in rows)
        if kind == "comp":
            files += 1
            spec = platforms.get_platform(code)
            max_dur = int(spec.get("max_duration") or 0)
            if max_dur and dur_sum > max_dur + 0.5:
                warnings.append(
                    f"{spec['label']} 合集总长约 {int(round(dur_sum))}s，超过平台上限 {max_dur}s。"
                )
        else:
            files += len(rows)
        output_seconds += dur_sum

    render_seconds = output_seconds / _render_speed() + files * 3
    seconds = int(round(render_seconds + 2))
    return {
        "material_id": material_id,
        "analyzed": True,
        "duration": duration,
        "title": title,
        "kind": kind,
        "hook_first": hook_first,
        "preset": preset,
        "picks": picks,
        "platform_picks": platform_picks,
        "files": files,
        "output_seconds": round(output_seconds, 1),
        "seconds": seconds,
        "bytes": int(output_seconds * BYTES_PER_SECOND),
        "analysis_seconds": 0,
        "note": note,
        "warnings": warnings,
    }


class HighlightsAutoManager(BackgroundTaskMixin):
    def __init__(self) -> None:
        super().__init__()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, Any] = {}
        self._persist_at: Dict[str, float] = {}
        self._queue_lock: Optional[asyncio.Lock] = None
        self._load()

    def _lock(self) -> asyncio.Lock:
        if self._queue_lock is None:
            self._queue_lock = asyncio.Lock()
        return self._queue_lock

    # -- 落盘

    def _load(self) -> None:
        payload = analysis._read_json(_jobs_path())
        if not isinstance(payload, list):
            return
        for item in payload:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            if item.get("status") in ("queued", "processing"):
                item["status"] = "failed"
                item["error"] = RESTART_INTERRUPTED
                item["stage"] = ""
                item["dirty_platforms"] = []
            self._jobs[str(item["id"])] = item

    def _persist(self) -> None:
        rows = sorted(self._jobs.values(), key=lambda item: str(item.get("created_at") or ""))
        payload = [
            {key: value for key, value in item.items() if not key.startswith("_")}
            for item in rows[-MAX_JOBS:]
        ]
        analysis._write_json(_jobs_path(), payload, 1)

    def _touch(self, job: Dict[str, Any], force: bool = False) -> None:
        now = time.monotonic()
        last = self._persist_at.get(str(job.get("id")), 0.0)
        if force or now - last >= 1.0:
            self._persist_at[str(job.get("id"))] = now
            self._persist()

    # -- 读取

    def _public(self, job: Dict[str, Any]) -> Dict[str, Any]:
        row = {key: value for key, value in job.items() if not key.startswith("_")}
        row["size"] = sum(int(item.get("size") or 0) for item in row.get("files") or [])
        meta = row.get("bundle_meta")
        # 老记录只有整批一份文案；按同一规则现算每段标题/简介，不必逼用户重出成品
        if meta and not meta.get("items") and row.get("picks"):
            meta = dict(meta)
            meta["items"] = bundle.clip_materials(
                row["picks"], row.get("title") or "", list(row.get("platforms") or [])
            )
            row["bundle_meta"] = meta
        return row

    def jobs(self) -> List[Dict[str, Any]]:
        rows = sorted(
            self._jobs.values(), key=lambda item: str(item.get("created_at") or ""), reverse=True
        )
        return [self._public(item) for item in rows[:MAX_JOBS]]

    def job(self, job_id: str) -> Dict[str, Any]:
        job = self._jobs.get(str(job_id))
        if job is None:
            raise HighlightsAutoError("出片记录不存在", status_code=404)
        return job

    def public(self, job_id: str) -> Dict[str, Any]:
        return self._public(self.job(job_id))

    def output_ids(self) -> set[str]:
        ids: set[str] = set()
        for job in self._jobs.values():
            for item in job.get("files") or []:
                output_id = str(item.get("output_id") or "")
                if output_id:
                    ids.add(output_id)
        return ids

    # -- 启动

    def start(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        material_id = str(payload.get("material_id") or "").strip()
        if not material_id:
            raise HighlightsAutoError("没有选择素材")
        try:
            codes = platforms.normalize(payload.get("platforms") or [])
        except platforms.PlatformError as exc:
            raise HighlightsAutoError(str(exc)) from exc
        if not codes:
            raise HighlightsAutoError("至少选择一个平台")
        per = max(1, min(12, int(payload.get("per") or 3)))
        limit = max(0, min(1800, int(payload.get("limit") or 0)))
        kind = str(payload.get("kind") or "clips").strip().lower()
        if kind not in ("clips", "comp"):
            raise HighlightsAutoError("产出方式不合法")
        hook_first = bool(payload.get("hook_first", False))
        preset = str(payload.get("preset") or "general").strip().lower()
        if preset not in PRESET_OPTIONS:
            raise HighlightsAutoError("场景预设不合法")
        raw_mix = str(payload.get("mix") or "").strip().lower()
        raw_sub_style = str(payload.get("sub_style") or "classic").strip().lower()
        if raw_sub_style not in ("classic", "bold_yellow", "boxed", "safe_top"):
            raise HighlightsAutoError("字幕样式不合法")
        if raw_mix and raw_mix not in ("skip", "blur", "black"):
            raise HighlightsAutoError("画面填充方式不合法")
        # 不传 mix 时按段类型自动选：对白保住整幅画面，动作满屏裁切。
        # 传了 mix 就按用户手选，不再自作主张。
        mix = raw_mix or "skip"
        auto_mix = not raw_mix

        index = analysis.material_index()
        try:
            _path, material = analysis.resolve_material(material_id, index)
        except analysis.HighlightsError as exc:
            raise HighlightsAutoError(exc.message, exc.detail, exc.status_code) from exc

        for task in render.highlights_render_manager.tasks():
            if task.get("status") in ("queued", "processing") and not any(
                job.get("status") in ("queued", "processing") for job in self._jobs.values()
            ):
                raise HighlightsAutoError("已有出片任务在跑，等它结束再开始", status_code=409)

        record = _record_or_none(material_id)
        analyzed = record is not None
        with_bundle = bool(payload.get("bundle", True))
        stages = _stage_table(analyzed, with_bundle)
        title = str(
            (record or {}).get("material", {}).get("title")
            or material.get("title")
            or material_id
        )
        job = {
            "id": f"hj_{uuid.uuid4().hex[:10]}",
            "material_id": material_id,
            "title": title,
            "status": "queued",
            "stage": stages[0] if stages else "render",
            "stage_index": 1,
            "stages": stages,
            "progress": 0,
            "platforms": codes,
            "per": per,
            "limit": limit,
            "kind": kind,
            "hook_first": hook_first,
            "preset": preset,
            "subs": bool(payload.get("subs", True)),
            "sub_style": raw_sub_style,
            "bundle": with_bundle,
            "mix": mix,
            "auto_mix": auto_mix,
            "picks": [],
            "platform_picks": {},
            "files": [],
            "duration": float((record or {}).get("duration") or material.get("duration") or 0),
            "note": "",
            "warnings": [],
            "bundle_meta": None,
            "error": None,
            "created_at": _now(),
            "finished_at": None,
            "applied_at": "",
            "dirty_platforms": [],
            "_cancel": False,
        }
        self._jobs[job["id"]] = job
        self._persist()
        self._runners[job["id"]] = self._spawn(self._run(job["id"]))
        return self._public(job)

    def start_batch(self, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        raw_ids = payload.get("material_ids") or []
        seen: set[str] = set()
        ids: List[str] = []
        for raw in raw_ids:
            mid = str(raw or "").strip()
            if mid and mid not in seen:
                seen.add(mid)
                ids.append(mid)
        if not ids:
            raise HighlightsAutoError("至少选择一条素材")
        created: List[Dict[str, Any]] = []
        for mid in ids:
            item_payload = dict(payload)
            item_payload["material_id"] = mid
            created.append(self.start(item_payload))
        return created

    def cancel(self, job_id: str) -> Dict[str, Any]:
        job = self.job(job_id)
        if job.get("status") in ("queued", "processing"):
            job["_cancel"] = True
            analysis_id = str(job.get("_analysis_task") or "")
            if analysis_id:
                with contextlib.suppress(Exception):
                    analysis.highlights_manager.cancel(analysis_id)
            render_id = str(job.get("_render_task") or "")
            if render_id:
                with contextlib.suppress(Exception):
                    render.highlights_render_manager.cancel(render_id)
            runner = self._runners.get(str(job_id))
            if runner is not None and job.get("status") == "queued":
                runner.cancel()
                job["status"] = "canceled"
                job["finished_at"] = _now()
            self._persist()
        return self._public(job)

    async def polish_bundle(self, job_id: str) -> Dict[str, Any]:
        job = self.job(job_id)
        picks = job.get("picks") or []
        if not picks:
            raise HighlightsAutoError("当前记录没有可用片段，无法润色文案")
        try:
            polished = await bundle.polish_meta(
                picks,
                job.get("title") or "",
                list(job.get("platforms") or []),
                job.get("bundle_meta"),
            )
        except Exception as exc:
            raise HighlightsAutoError(str(exc)) from exc
        job["bundle_meta"] = polished
        with contextlib.suppress(OSError):
            (analysis._highlights_dir() / "bundles" / str(job_id) / "物料包.zip").unlink()
        self._persist()
        return self._public(job)

    async def shutdown(self) -> None:
        for runner in list(self._runners.values()):
            runner.cancel()
        self._runners.clear()
        await self._stop_background()

    # -- 编辑重出

    def apply(self, job_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        job = self.job(job_id)
        if job.get("status") in ("queued", "processing"):
            raise HighlightsAutoError("这条记录正在出片，等它结束再改", status_code=409)

        picks: List[Dict[str, Any]] = []
        seen: set[Tuple[str, int]] = set()
        for item in payload.get("picks") or []:
            material_id = str((item or {}).get("material_id") or job["material_id"])
            try:
                index = int((item or {}).get("i"))
            except (TypeError, ValueError):
                continue
            key = (material_id, index)
            if key in seen:
                continue
            record = _record_or_none(material_id)
            if record is None:
                raise HighlightsAutoError("这条素材的分析结果已被删除，无法重出")
            segment = next(
                (
                    row
                    for row in record.get("segments") or []
                    if int(row.get("i") or 0) == index
                ),
                None,
            )
            if segment is None:
                raise HighlightsAutoError(f"素材里没有第 {index} 段")
            seen.add(key)
            picks.append(
                _pick_payload(
                    record,
                    segment,
                    float((item or {}).get("dur") or 0),
                    float((item or {}).get("start_offset") or 0),
                )
            )
        if not picks:
            raise HighlightsAutoError("至少要保留一段")

        wanted = payload.get("platforms") or job.get("platforms") or []
        try:
            targets = [code for code in platforms.normalize(wanted) if code in job["platforms"]]
        except platforms.PlatformError as exc:
            raise HighlightsAutoError(str(exc)) from exc
        if not targets:
            raise HighlightsAutoError("没有要重出的平台")

        job["picks"] = picks
        job["platform_picks"] = {
            code: [item["i"] for item in picks] for code in job["platforms"]
        }
        job["dirty_platforms"] = targets
        job["status"] = "queued"
        job["stage"] = "render"
        job["stage_index"] = 1
        job["progress"] = 0
        job["error"] = None
        job["_cancel"] = False
        self._persist()
        self._runners[job_id] = self._spawn(self._run_apply(job_id, targets))
        return self._public(job)

    def _replace_files(
        self,
        job: Dict[str, Any],
        code: str,
        task: Dict[str, Any],
    ) -> None:
        old = [item for item in job.get("files") or [] if str(item.get("platform")) == code]
        job["files"] = [item for item in job.get("files") or [] if str(item.get("platform")) != code]
        for item in old:
            output_id = str(item.get("output_id") or "")
            if not output_id:
                continue
            with contextlib.suppress(render.HighlightsRenderError):
                render.highlights_render_manager.delete_output(output_id)
        output_id = str(task.get("output_id") or "")
        for index, item in enumerate(task.get("outputs") or []):
            job["files"].append(
                {
                    "platform": code,
                    "name": str(item.get("name") or ""),
                    "duration": float(item.get("duration") or 0),
                    "segment": int(item.get("segment") or 0),
                    "material_id": str(item.get("material_id") or ""),
                    "size": int(item.get("size") or 0),
                    "output_id": output_id,
                    "index": index,
                    "work_id": f"{output_id}-{index}" if output_id else "",
                }
            )
        job["files"].sort(key=lambda item: (job["platforms"].index(item["platform"]), item["index"]))

    async def _render_platform(
        self,
        job: Dict[str, Any],
        code: str,
        picks: List[Dict[str, Any]],
        base: int,
        span: int,
    ) -> Dict[str, Any]:
        spec = platforms.get_platform(code)
        auto_mix = bool(job.get("auto_mix"))
        fallback_mix = str(job.get("mix") or ("skip" if spec["ratio"] == "v" else "black"))
        payload = {
            "picks": [
                {
                    "material_id": item["material_id"],
                    "i": item["i"],
                    "start_offset": float(item.get("start_offset") or 0),
                    "dur": item.get("dur") or 0,
                    "kind": str(item.get("kind") or ""),
                    "mix": framing_for_pick(item, spec["ratio"], fallback_mix, auto_mix),
                }
                for item in picks
            ],
            "kind": str(job.get("kind") or "clips"),
            "hook_first": bool(job.get("hook_first", False)),
            "ratio": spec["ratio"],
            "resolution": spec["resolution"],
            "mix": fallback_mix,
            "subs": bool(job.get("subs", True)),
            "sub_style": str(job.get("sub_style") or "classic"),
            "title": job.get("title") or "",
            "platform": code,
        }
        try:
            task = render.highlights_render_manager.start(payload)
        except render.HighlightsRenderError as exc:
            raise HighlightsAutoError(exc.message, exc.detail, exc.status_code) from exc
        job["_render_task"] = task["id"]
        while True:
            await asyncio.sleep(0.8)
            if job.get("_cancel"):
                with contextlib.suppress(Exception):
                    render.highlights_render_manager.cancel(task["id"])
                raise _Canceled()
            current = render.highlights_render_manager.task(task["id"])
            job["stage"] = "render"
            job["progress"] = min(97, base + int(span * float(current.get("progress") or 0) / 100))
            self._touch(job)
            if current.get("status") not in ("queued", "processing"):
                break
        job.pop("_render_task", None)
        if current.get("status") != "completed":
            raise HighlightsAutoError(current.get("error") or "出片失败")
        return current

    async def _run(self, job_id: str) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        bundle_start = 96
        try:
            async with self._lock():
                if job.get("_cancel"):
                    raise _Canceled()
                job["status"] = "processing"
                record = await asyncio.to_thread(_record_or_none, job["material_id"])
                if record is None:
                    job["stage"] = "transcribing"
                    job["progress"] = 2
                    self._touch(job, force=True)
                    task = await asyncio.to_thread(
                        analysis.highlights_manager.start, job["material_id"], False
                    )
                    job["_analysis_task"] = task["id"]
                    while True:
                        await asyncio.sleep(0.8)
                        if job.get("_cancel"):
                            raise _Canceled()
                        current = analysis.highlights_manager.task(task["id"])
                        job["stage"] = str(current.get("stage") or "transcribing")
                        job["progress"] = min(40, max(2, int(float(current.get("progress") or 0) * 0.4)))
                        self._touch(job)
                        if current.get("status") not in ("queued", "processing"):
                            break
                    job.pop("_analysis_task", None)
                    if current.get("status") != "completed":
                        raise HighlightsAutoError(current.get("error") or "分析失败")
                    record = await asyncio.to_thread(_record_or_none, job["material_id"])
                    if record is None:
                        raise HighlightsAutoError("分析完成后没有读到高光结果")
                    job["title"] = str(
                        (record.get("material") or {}).get("title") or job.get("title") or ""
                    )
                    job["duration"] = float(record.get("duration") or job.get("duration") or 0)
                else:
                    job["progress"] = 8

                job["stage"] = "picking"
                job["stage_index"] = max(1, len(job["stages"]) - (2 if job.get("bundle") else 1))
                picks, platform_picks, note, warnings = await asyncio.to_thread(
                    auto_pick,
                    record,
                    job["platforms"],
                    job["per"],
                    job["limit"],
                    str(job.get("preset") or "general"),
                )
                job["picks"] = picks
                job["platform_picks"] = platform_picks
                job["note"] = note
                job["warnings"] = warnings
                if not picks:
                    reason = warnings[0] if warnings else "没有片段通过平台硬门槛"
                    raise HighlightsAutoError(f"没有可自动发布的高光段：{reason}")
                job["progress"] = 45
                self._touch(job, force=True)

                span = bundle_start - 45
                groups = len(job["platforms"]) or 1
                for position, code in enumerate(job["platforms"]):
                    if job.get("_cancel"):
                        raise _Canceled()
                    keys = set(platform_picks.get(code) or [])
                    rows = [item for item in picks if int(item["i"]) in keys]
                    if not rows:
                        continue
                    base = 45 + int(span * position / groups)
                    width = max(1, int(span / groups))
                    task = await self._render_platform(job, code, rows, base, width)
                    self._replace_files(job, code, task)
                    self._touch(job, force=True)

                if job.get("bundle"):
                    job["stage"] = "bundle"
                    job["progress"] = bundle_start
                    self._touch(job, force=True)
                    meta = await asyncio.to_thread(
                        bundle.build_meta, picks, job.get("title") or "", job["platforms"]
                    )
                    cover = await asyncio.to_thread(bundle.write_cover, job, picks)
                    if cover:
                        meta["cover"] = cover
                    job["bundle_meta"] = meta

                job["status"] = "completed"
                job["stage"] = "done"
                job["stage_index"] = len(job["stages"])
                job["progress"] = 100
                job["finished_at"] = _now()
                self._persist()
        except _Canceled:
            job.update(status="canceled", stage="", error=None, finished_at=_now())
            job["dirty_platforms"] = []
            self._persist()
        except HighlightsAutoError as exc:
            job.update(status="failed", stage="", error=exc.message, finished_at=_now())
            job["dirty_platforms"] = []
            self._persist()
        except Exception as exc:  # noqa: BLE001 - 任何意外都要落到 failed
            job.update(status="failed", stage="", error=f"一键出片失败：{exc}", finished_at=_now())
            job["dirty_platforms"] = []
            self._persist()
        finally:
            self._runners.pop(str(job_id), None)

    async def _run_apply(self, job_id: str, targets: List[str]) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        try:
            async with self._lock():
                if job.get("_cancel"):
                    raise _Canceled()
                job["status"] = "processing"
                job["progress"] = 2
                job["stage"] = "render"
                self._touch(job, force=True)
                groups = len(targets) or 1
                for position, code in enumerate(targets):
                    if job.get("_cancel"):
                        raise _Canceled()
                    base = 5 + int(88 * position / groups)
                    width = max(1, int(88 / groups))
                    task = await self._render_platform(job, code, job["picks"], base, width)
                    self._replace_files(job, code, task)
                    self._touch(job, force=True)
                if job.get("bundle"):
                    # 换段/裁短后物料跟着片单变，旧标题与旧 ZIP 都不能再发出去
                    meta = await asyncio.to_thread(
                        bundle.build_meta, job["picks"], job.get("title") or "", job["platforms"]
                    )
                    cover = await asyncio.to_thread(bundle.write_cover, job, job["picks"])
                    if cover:
                        meta["cover"] = cover
                    job["bundle_meta"] = meta
                    with contextlib.suppress(OSError):
                        (analysis._highlights_dir() / "bundles" / job_id / "物料包.zip").unlink()
                job["status"] = "completed"
                job["stage"] = "done"
                job["progress"] = 100
                job["applied_at"] = _now()
                job["dirty_platforms"] = []
                job["finished_at"] = _now()
                self._persist()
        except _Canceled:
            job.update(status="canceled", stage="", error=None, finished_at=_now())
            job["dirty_platforms"] = []
            self._persist()
        except HighlightsAutoError as exc:
            job.update(status="failed", stage="", error=exc.message, finished_at=_now())
            job["dirty_platforms"] = []
            self._persist()
        except Exception as exc:  # noqa: BLE001
            job.update(status="failed", stage="", error=f"重出失败：{exc}", finished_at=_now())
            job["dirty_platforms"] = []
            self._persist()
        finally:
            self._runners.pop(str(job_id), None)

    # -- 文件与物料

    def file(self, job_id: str, index: int) -> Path:
        job = self.job(job_id)
        files = job.get("files") or []
        if index < 0 or index >= len(files):
            raise HighlightsAutoError("文件序号越界", status_code=404)
        path = render.outputs_root() / str(files[index].get("name") or "")
        if not path.is_file():
            raise HighlightsAutoError("成品文件已被删除", status_code=404)
        return path

    def zip_bundle(self, job_id: str) -> Dict[str, Any]:
        job = self.job(job_id)
        if not job.get("files"):
            raise HighlightsAutoError("这条记录还没有成品文件", status_code=409)
        if not job.get("bundle_meta"):
            with contextlib.suppress(Exception):
                job["bundle_meta"] = bundle.build_meta(
                    job.get("picks") or [], job.get("title") or "", job.get("platforms") or []
                )
        path = bundle.export_zip(job)
        self._persist()
        return {
            "path": str(path),
            "size": path.stat().st_size,
            "url": f"/api/highlights/auto/jobs/{job_id}/bundle.zip",
        }

    def update_bundle(self, job_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        job = self.job(job_id)
        existing = dict(job.get("bundle_meta") or {})
        titles = [str(item).strip() for item in (payload.get("titles") or []) if str(item).strip()]
        tags = [str(item).strip().lstrip("#") for item in (payload.get("tags") or []) if str(item).strip()]
        items: List[Dict[str, Any]] = []
        for row in payload.get("items") or []:
            if not isinstance(row, dict):
                continue
            items.append(
                {
                    "i": int(row.get("i") or 0),
                    "title": str(row.get("title") or "").strip(),
                    "desc": str(row.get("desc") or "").strip(),
                }
            )
        job["bundle_meta"] = {
            "titles": titles,
            "desc": str(payload.get("desc") or "").strip(),
            "tags": tags,
            "cover": str(existing.get("cover") or ""),
            "items": items,
        }
        with contextlib.suppress(OSError):
            (analysis._highlights_dir() / "bundles" / str(job_id) / "物料包.zip").unlink()
        self._persist()
        return self._public(job)

    async def polish_bundle(self, job_id: str) -> Dict[str, Any]:
        job = self.job(job_id)
        picks = job.get("picks") or []
        if not picks:
            raise HighlightsAutoError("当前记录没有可用片段，无法润色文案")
        try:
            polished = await bundle.polish_meta(
                picks,
                job.get("title") or "",
                list(job.get("platforms") or []),
                job.get("bundle_meta"),
            )
        except Exception as exc:
            raise HighlightsAutoError(str(exc)) from exc
        job["bundle_meta"] = polished
        with contextlib.suppress(OSError):
            (analysis._highlights_dir() / "bundles" / str(job_id) / "物料包.zip").unlink()
        self._persist()
        return self._public(job)

    def zip_path(self, job_id: str) -> Path:
        job = self.job(job_id)
        folder = analysis._highlights_dir() / "bundles" / str(job_id)
        path = folder / "物料包.zip"
        if not path.is_file():
            self.zip_bundle(job_id)
        return path

    def delete(self, job_id: str) -> Dict[str, Any]:
        job = self.job(job_id)
        if job.get("status") in ("queued", "processing"):
            self.cancel(job_id)
        seen: set[str] = set()
        removed = 0
        for item in job.get("files") or []:
            output_id = str(item.get("output_id") or "")
            if not output_id or output_id in seen:
                continue
            seen.add(output_id)
            with contextlib.suppress(render.HighlightsRenderError):
                render.highlights_render_manager.delete_output(output_id)
            removed += 1
        folder = analysis._highlights_dir() / "bundles" / str(job_id)
        if folder.is_dir():
            for child in list(folder.iterdir()):
                with contextlib.suppress(OSError):
                    child.unlink()
            with contextlib.suppress(OSError):
                folder.rmdir()
        self._jobs.pop(job_id, None)
        self._persist()
        return {"ok": True, "removed": removed}

    def reveal(self, job_id: str, index: int = 0) -> Path:
        return self.file(job_id, index)


highlights_auto_manager = HighlightsAutoManager()
