# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直播弹幕 ASS 压制与直播分片实时语音字幕。"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import live_session

_SUBTITLE_CACHE: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
_SUBTITLE_CACHE_MAX = 120


def _ass_time(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def danmaku_jsonl_to_ass(
    jsonl_path: Path, ass_path: Path, width: int = 1280, height: int = 720
) -> int:
    """将 ``.danmaku.jsonl`` 转换为标准滚动弹幕 ASS 字幕文件，返回写入条数。"""
    if not jsonl_path.is_file():
        return 0
    events: List[Tuple[float, str]] = []
    first_ts: Optional[float] = None
    try:
        with jsonl_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                text = str(row.get("text") or row.get("content") or "").strip()
                if not text:
                    continue
                text = text.replace("\n", " ").replace("{", "｛").replace("}", "｝")
                offset: Optional[float] = None
                if row.get("offset_sec") is not None:
                    try:
                        offset = max(0.0, float(row["offset_sec"]))
                    except (TypeError, ValueError):
                        offset = None
                if offset is None:
                    ts_val = row.get("ts") or row.get("timestamp")
                    if ts_val is not None:
                        try:
                            ts = float(ts_val)
                            if first_ts is None:
                                first_ts = ts
                            offset = max(0.0, ts - first_ts)
                        except (TypeError, ValueError):
                            offset = None
                if offset is None:
                    offset = float(len(events)) * 0.5
                events.append((offset, text))
    except OSError:
        return 0

    if not events:
        return 0

    events.sort(key=lambda x: x[0])
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Danmaku,Microsoft YaHei,32,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,"
        "0,0,0,0,100,100,0,0,1,1.5,0,7,10,10,10,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lanes = 8
    lane_free = [0.0] * lanes
    lines = [header]
    duration = 8.0
    for start, text in events:
        lane = 0
        for idx in range(lanes):
            if lane_free[idx] <= start:
                lane = idx
                break
            if lane_free[idx] < lane_free[lane]:
                lane = idx
        lane_free[lane] = start + 2.2
        y = 28 + lane * 40
        x_start = width + 40
        x_end = -max(240, len(text) * 28)
        end = start + duration
        lines.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Danmaku,,0,0,0,,"
            f"{{\\move({x_start},{y},{x_end},{y})}}{text}\n"
        )
    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text("".join(lines), encoding="utf-8")
    return len(events)


async def burn_danmaku_to_recording(sid: str) -> Tuple[bool, str, Dict[str, Any]]:
    """将录播伴生弹幕压制进 MP4 并登记为新成片。"""
    mgr = live_session.session_manager
    records = mgr.recordings()
    target = next((r for r in records if str(r.get("session_id") or "") == sid), None)
    if target is None:
        return False, "recording_not_found", {}
    mp4_path = Path(str(target.get("merged_path") or ""))
    if not mp4_path.is_file():
        return False, "recording_file_missing", {}
    jsonl_path = mp4_path.with_suffix(".danmaku.jsonl")
    if not jsonl_path.is_file():
        return False, "danmaku_file_missing", {}

    ass_path = mp4_path.with_suffix(".danmaku.ass")
    count = await asyncio.to_thread(danmaku_jsonl_to_ass, jsonl_path, ass_path)
    if count <= 0 or not ass_path.is_file():
        return False, "danmaku_empty", {}

    from media_downloader.ffmpeg import ffmpeg_path

    exe = ffmpeg_path()
    if not exe:
        return False, "ffmpeg_missing", {}

    out_path = mp4_path.with_name(f"{mp4_path.stem}_danmaku.mp4")
    temp_path = mp4_path.with_name(f"{mp4_path.stem}_danmaku.part.mp4")
    # ffmpeg ass filter 需转义盘符冒号与反斜杠
    ass_arg = str(ass_path).replace("\\", "/").replace(":", "\\:")
    argv = [
        exe,
        "-y",
        "-i",
        str(mp4_path),
        "-vf",
        f"ass='{ass_arg}'",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        str(temp_path),
    ]
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    code = await proc.wait()
    if code != 0 or not live_session.is_usable_media(temp_path):
        temp_path.unlink(missing_ok=True)
        return False, "burn_failed", {}
    os.replace(temp_path, out_path)

    new_sid = f"{sid}_danmaku"
    size = out_path.stat().st_size
    new_record = live_session.LiveSessionRecord(
        sid=new_sid,
        room_key=str(target.get("room_key") or ""),
        room_id=str(target.get("room_id") or ""),
        platform=str(target.get("platform") or ""),
        title=f"{target.get('title') or target.get('anchor_name') or target.get('room_id')} · 弹幕版",
        anchor_id=str(target.get("anchor_id") or ""),
        anchor_name=str(target.get("anchor_name") or ""),
        started_at=float(target.get("live_started_at") or 0.0),
        protocol=str(target.get("protocol") or ""),
        quality_id=str(target.get("quality_id") or ""),
        applied_quality_id=str(target.get("applied_quality_id") or ""),
        wall_seconds=float(target.get("duration") or 0.0),
        segments=int(target.get("segments") or 0),
        bytes=size,
        merged_path=str(out_path),
    )
    mgr._append_recording(new_record)
    return (
        True,
        "",
        {
            "material_id": f"live:{new_sid}",
            "path": str(out_path),
            "danmaku_count": count,
            "size": size,
        },
    )


async def live_segment_subtitles(
    sid: str, target_lang: str = "zh"
) -> Tuple[bool, str, Dict[str, Any]]:
    """识别当前活跃直播最新已写完的 4 秒分片，返回实时双语字幕。"""
    mgr = live_session.session_manager
    record = mgr._sessions.get(sid)
    if record is None:
        return False, "session_not_found", {}
    if not record.segment_dir:
        return True, "", {"segment": "", "lang": "", "text": "", "translated": ""}
    files = live_session.segment_files(Path(record.segment_dir))
    if len(files) < 2:
        return True, "", {"segment": "", "lang": "", "text": "", "translated": ""}
    # 取倒数第二片，确保 ffmpeg 已经写完关闭句柄
    seg_path = files[-2]
    cache_key = (sid, seg_path.name, target_lang)
    if cache_key in _SUBTITLE_CACHE:
        return True, "", dict(_SUBTITLE_CACHE[cache_key])

    try:
        from .subtitle import subtitle_manager

        if not subtitle_manager._whisper_files_ready():
            return True, "", {"segment": seg_path.name, "lang": "", "text": "", "translated": "", "model_ready": False}
        lang, cues, _ = await subtitle_manager.transcribe_path(seg_path)
        text = " ".join(str(c[2]).strip() for c in cues if str(c[2]).strip()).strip()
        translated = ""
        if text and target_lang and lang and lang != target_lang:
            if subtitle_manager._translate_files_ready():
                try:
                    t_cues = await asyncio.to_thread(
                        subtitle_manager._translate_cues, cues, lang, target_lang
                    )
                    translated = " ".join(
                        str(c[2]).strip() for c in t_cues if str(c[2]).strip()
                    ).strip()
                except Exception:  # noqa: BLE001
                    translated = ""
        payload = {
            "segment": seg_path.name,
            "lang": lang,
            "text": text,
            "translated": translated,
            "model_ready": True,
        }
    except Exception:  # noqa: BLE001
        payload = {"segment": seg_path.name, "lang": "", "text": "", "translated": ""}

    if len(_SUBTITLE_CACHE) >= _SUBTITLE_CACHE_MAX:
        _SUBTITLE_CACHE.clear()
    _SUBTITLE_CACHE[cache_key] = payload
    return True, "", dict(payload)


def danmaku_density(jsonl_path: Path, bucket_seconds: int = 10) -> Dict[str, Any]:
    """统计 .jsonl 弹幕按时间桶的密度分布，并标记高能爆发时刻点。"""
    bucket = max(1, min(120, int(bucket_seconds or 10)))
    if not jsonl_path.is_file():
        return {"total": 0, "bucket_seconds": bucket, "peak_sec": 0, "highlights": [], "buckets": []}
    timestamps: List[float] = []
    for raw in jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if item.get("type") not in ("chat", "gift"):
            continue
        ts = float(item.get("ts") or 0)
        if ts >= 0:
            timestamps.append(ts)
    if not timestamps:
        return {"total": 0, "bucket_seconds": bucket, "peak_sec": 0, "highlights": [], "buckets": []}

    base_ts = min(timestamps)
    counts: Dict[int, int] = {}
    for ts in timestamps:
        rel = ts - base_ts if base_ts > 1e8 else ts
        idx = max(0, int(rel // bucket))
        counts[idx] = counts.get(idx, 0) + 1

    max_idx = max(counts.keys(), default=0)
    non_zero = [c for c in counts.values() if c > 0]
    avg = sum(non_zero) / max(1, len(non_zero))
    threshold = max(3.0, avg * 1.8)

    buckets: List[Dict[str, Any]] = []
    highlights: List[int] = []
    peak_idx = 0
    peak_count = -1
    for idx in range(max_idx + 1):
        cnt = counts.get(idx, 0)
        start_sec = idx * bucket
        is_hl = cnt >= threshold
        if is_hl:
            highlights.append(start_sec)
        if cnt > peak_count:
            peak_count = cnt
            peak_idx = idx
        buckets.append({"start_sec": start_sec, "count": cnt, "highlight": is_hl})

    return {
        "total": len(timestamps),
        "bucket_seconds": bucket,
        "peak_sec": peak_idx * bucket,
        "highlights": highlights,
        "buckets": buckets,
    }
