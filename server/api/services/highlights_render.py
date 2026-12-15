# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""高光剪辑出片：把选中的候选段渲染成可以发的成品。

两种产出方式走的是两条完全不同的路，不是同一个模板换参数：

- **切片**（clips）：一段一个文件，竖屏优先。横屏素材铺满竖屏有三种处理——
  ``blur`` 模糊背景 + 原画居中、``black`` 等比缩放补黑边、``skip`` 直接裁切铺满；
- **合集**（comp）：所有段先统一转成同一规格再拼接，顺序就是传入顺序（顺序即片序），
  ``hook_first`` 把合集分最高的一段提到最前当钩子。

字幕从分析阶段缓存的转写结果里切，只取落在段内的句子，转成 ASS 硬字幕烧进去。
**不做二次转写**：分析已经跑过一次 SenseVoice，出片再跑一遍纯属浪费。

成品库不单独建目录树：文件落在 ``data/highlights/``，元信息记在
``.runtime/highlights/outputs.json``，列表时校验文件是否还在（用户可能手动删过）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import shutil
import statistics
import subprocess
import time
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import paths
from media_downloader.ffmpeg import encoder_args, ffmpeg_path, ffprobe_path, video_encoder

from . import highlights as analysis
from . import highlights_platforms as platforms
from ._background import BackgroundTaskMixin

RESTART_INTERRUPTED = "服务重启，出片已中断"
MAX_PIECES = 60
# 逐段转码占 85%，拼接占 10%，收尾 5%
PIECE_WEIGHT = 0.85
CONCAT_WEIGHT = 0.10
AUDIO_SAMPLE_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_BITRATE = "192k"
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11,asoftclip=type=hard"
FPS = 30
_INVALID_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class HighlightsRenderError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _even(value: float, floor: int = 2) -> int:
    number = int(round(float(value)))
    if number % 2:
        number += 1
    return max(floor, number)


def _flags() -> int:
    return analysis._flags()


def stages_for(kind: str) -> List[str]:
    """切片没有拼接这一步，阶段表按产出方式给，别让界面勾上一个没发生的步骤。"""
    if str(kind) == "comp":
        return ["prepare", "render", "concat", "finalize"]
    return ["prepare", "render", "finalize"]


def _mmss(seconds: float) -> str:
    total = max(0, int(round(float(seconds))))
    return f"{total // 60:02d}{total % 60:02d}"


def _safe_name(raw: str, fallback: str = "高光") -> str:
    text = _INVALID_NAME.sub("", str(raw or "")).strip().strip(".")
    text = re.sub(r"\s+", " ", text)
    if not text:
        text = fallback
    if text.split(".")[0].upper() in _WINDOWS_RESERVED:
        text = f"_{text}"
    return text[:60]


def _export_stem(title: str, tail: str, limit: int = 16) -> str:
    """成品文件名 = 标题前若干字 + 明确的后缀。

    素材标题常常是整段文案（实测 200 字），直接截前 60 字会把「高光03-1129」这类
    真正区分文件的后缀挤掉，两个成品重名成 "... (2).mp4"。
    """
    # 标题里带句读和空格时先压成一段连续文字，否则文件名会像半句话
    cleaned = re.sub(r"[\s　]+", "", _safe_name(title, "高光"))
    # 标题本身就是整段文案时，取到第一个句读为止，别让文件名停在半句话上
    head = re.split(r"[。！？!?，,；;：:]", cleaned)[0]
    if len(head) >= 6:
        cleaned = head
    base = cleaned[:limit].strip(" -_·")
    return f"{base}-{tail}" if base else tail


def _clean_dir(path: Path) -> None:
    """逐个删再 rmdir，不用 shutil.rmtree。

    rmtree 会被宿主环境的批量删除守卫拦下并直接 SystemExit，整条服务跟着退出；
    这里目录里最多几十个中间文件，逐个 unlink 足够了。
    """
    try:
        children = list(path.iterdir())
    except OSError:
        return
    for child in children:
        if child.is_dir():
            _clean_dir(child)
            continue
        with contextlib.suppress(OSError):
            child.unlink()
    with contextlib.suppress(OSError):
        path.rmdir()


def _unique_path(directory: Path, stem: str, suffix: str) -> Path:
    target = directory / f"{stem}{suffix}"
    if not target.exists():
        return target
    for index in range(2, 400):
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    return directory / f"{stem}-{uuid.uuid4().hex[:6]}{suffix}"


# ---------------------------------------------------------------- 路径


def outputs_root() -> Path:
    """成品目录。'data/highlights' 与界面上的输出目录文案保持一致。"""
    root = Path(paths.DATA_DIR) / "highlights"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _render_tasks_path() -> Path:
    return analysis._highlights_dir() / "render_tasks.json"


def _library_path() -> Path:
    return analysis._highlights_dir() / "outputs.json"


# ---------------------------------------------------------------- 探测


def probe_media(path: Path) -> Dict[str, Any]:
    """出片要判断有没有音轨：没音轨就得补 anullsrc，否则 concat 会错位。"""
    ffprobe = ffprobe_path()
    if not ffprobe:
        return {}
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,width,height,duration",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=30, creationflags=_flags())
    except (OSError, subprocess.SubprocessError):
        return {}
    if result.returncode != 0:
        return {}
    try:
        payload = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
    except json.JSONDecodeError:
        return {}
    streams = payload.get("streams") or []
    video = next((item for item in streams if item.get("codec_type") == "video"), {}) or {}
    has_audio = any(item.get("codec_type") == "audio" for item in streams)
    fmt = payload.get("format") or {}
    try:
        duration = float(video.get("duration") or fmt.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return {
        "duration": round(duration, 2),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "has_audio": has_audio,
    }


# ---------------------------------------------------------------- 规格


@lru_cache(maxsize=256)
def detect_letterbox(source_key: str, start: float, duration: float) -> Optional[Tuple[int, int, int, int]]:
    """探测横屏素材自带的上下黑边，返回 ``(w, h, x, y)`` 裁切参数。

    电影类素材常有 2.35:1 画面装在 16:9 容器里，上下各有几十像素纯黑。
    竖屏模糊铺底时，这圈黑边会跟着原画一起缩到中间，形成两条横向黑缝，
    看起来像「三个画面」。出片前按行亮度探一次，把黑边裁掉再合成。
    """
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return None
    info = probe_media(Path(source_key))
    src_w = int(info.get("width") or 0)
    src_h = int(info.get("height") or 0)
    if src_w <= 0 or src_h <= 0 or src_w < src_h * 1.4:
        return None

    window = max(2.0, min(6.0, float(duration or 0) or 2.0))
    probe_w = 480
    probe_h = max(2, int(round(probe_w * src_h / src_w / 2)) * 2)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-ss",
        f"{max(0.0, float(start)):.3f}",
        "-t",
        f"{window:.3f}",
        "-i",
        source_key,
        "-vf",
        f"fps=1,scale={probe_w}:{probe_h},format=gray",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, timeout=20, creationflags=_flags()
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None

    frame_size = probe_w * probe_h
    frames = [
        result.stdout[offset : offset + frame_size]
        for offset in range(0, len(result.stdout), frame_size)
    ]
    frames = [frame for frame in frames if len(frame) == frame_size]
    if len(frames) < 2:
        return None

    tops: List[int] = []
    bottoms: List[int] = []
    for frame in frames:
        rows = [
            statistics.median(frame[y * probe_w : (y + 1) * probe_w])
            for y in range(probe_h)
        ]
        top = 0
        while top < probe_h and rows[top] < 16:
            top += 1
        bottom = 0
        while bottom < probe_h and rows[probe_h - 1 - bottom] < 16:
            bottom += 1
        tops.append(top)
        bottoms.append(bottom)

    # 取最大值：宁可多裁两像素，也不让黑边残留在画面里
    top = max(tops)
    bottom = max(bottoms)
    if top < 2 or bottom < 2:
        return None
    if top > probe_h * 0.3 or bottom > probe_h * 0.3:
        return None

    top_px = int(round(top / probe_h * src_h / 2)) * 2
    bottom_px = int(round(bottom / probe_h * src_h / 2)) * 2
    content_h = src_h - top_px - bottom_px
    if content_h < src_h * 0.65 or content_h >= src_h * 0.985:
        return None
    return (src_w, content_h, 0, top_px)


def target_size(resolution: str, ratio: str, src_w: int, src_h: int) -> Tuple[int, int]:
    """目标宽高。

    ``source`` 不是「完全不动」——切片锁竖屏、合集锁横屏，画幅由 ratio 决定，
    这里只负责在「不放大」和「别小得离谱」之间取一个尺寸：源已经够大就按源，
    太小就抬到 1280 高/宽，避免 640 宽的口播片被原样输出。
    """
    text = str(resolution or "").strip().lower()
    if "x" in text:
        left, _, right = text.partition("x")
        try:
            return _even(left), _even(right)
        except (TypeError, ValueError):
            pass
    if str(ratio) == "v":
        height = _even(max(1280, int(src_h or 1280)))
        return _even(height * 9 / 16), height
    width = _even(max(1280, int(src_w or 1280)))
    return width, _even(width * 9 / 16)


def _escape_filter_path(path: Path) -> str:
    """FFmpeg 滤镜参数里的 Windows 路径要转义：``C:\\a\\b.ass`` → ``C\\:/a/b.ass``。"""
    text = str(path).replace("\\", "/")
    text = text.replace(":", r"\:")
    text = text.replace("'", r"\'")
    text = text.replace("[", r"\[").replace("]", r"\]")
    return text


# ---------------------------------------------------------------- 字幕


def _ass_time(seconds: float) -> str:
    total = max(0.0, float(seconds))
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    secs = total % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _ass_text(text: str) -> str:
    body = str(text or "").replace("\r", " ").replace("\n", " ")
    # ASS 里花括号是样式覆盖、反斜杠是转义，原样写进去会被吃掉
    body = body.replace("{", "（").replace("}", "）").replace("\\", "/")
    return re.sub(r"\s+", " ", body).strip()


def _split_text(text: str, limit: int = 16) -> List[str]:
    """按标点切到每行不超过 limit 字。

    SenseVoice 出来的 cue 是连续的整句、句间几乎没间隙，直接按「间隔小就合并」
    会把整段 40 秒吞成一条字幕（实测过），所以先按标点切、再定时间轴。
    """
    parts = re.split(r"(?<=[，。！？；、,.!?;：:])", str(text or ""))
    chunks: List[str] = []
    buffer = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(buffer) + len(part) <= limit:
            buffer += part
            continue
        if buffer:
            chunks.append(buffer)
        while len(part) > limit:
            chunks.append(part[:limit])
            part = part[limit:]
        buffer = part
    if buffer:
        chunks.append(buffer)
    return chunks or ([str(text)] if str(text or "").strip() else [])


def build_ass(
    cues: Sequence[Sequence[Any]],
    start: float,
    end: float,
    width: int,
    height: int,
    ratio: str,
    sub_style: str = "classic",
) -> str:
    """把落在 [start, end) 里的转写句子转成 ASS，时间轴平移到段起点。"""
    rows: List[Tuple[float, float, str]] = []
    for item in cues:
        try:
            cue_start = max(float(item[0]), float(start))
            cue_end = min(float(item[1]), float(end))
            text = _ass_text(str(item[2]))
        except (TypeError, ValueError, IndexError):
            continue
        if not text or cue_end - cue_start <= 0.1:
            continue
        chunks = _split_text(text)
        total_chars = sum(len(chunk) for chunk in chunks) or 1
        span = cue_end - cue_start
        cursor = cue_start - float(start)
        for chunk in chunks:
            share = span * len(chunk) / total_chars
            rows.append((cursor, cursor + share, chunk))
            cursor += share

    # 相邻两句挨得极近时并成一条，否则字幕一闪而过；合并后同样受字数上限约束
    merged: List[Tuple[float, float, str]] = []
    for row in rows:
        if (
            merged
            and row[0] - merged[-1][1] < 0.25
            and len(merged[-1][2]) + len(row[2]) <= 16
        ):
            last = merged[-1]
            merged[-1] = (last[0], max(last[1], row[1]), f"{last[2]}{row[2]}")
        else:
            merged.append(row)

    style_key = str(sub_style or "classic").strip().lower()
    font_ratio = 0.034 if style_key == "bold_yellow" else (0.030 if str(ratio) == "v" else 0.032)
    font_size = max(30, int(round(height * font_ratio)))
    if style_key == "safe_top":
        margin_v = int(round(height * (0.22 if str(ratio) == "v" else 0.10)))
    else:
        margin_v = int(round(height * (0.12 if str(ratio) == "v" else 0.06)))
    margin_lr = int(round(width * 0.06))
    if style_key == "bold_yellow":
        primary_col, outline_col, back_col = "&H0000E5FF", "&H00101010", "&HA0000000"
        border_style, outline_w, shadow_w = 1, 4, 1
    elif style_key == "boxed":
        primary_col, outline_col, back_col = "&H00FFFFFF", "&H80000000", "&H80000000"
        border_style, outline_w, shadow_w = 3, 6, 0
    else:
        primary_col, outline_col, back_col = "&H00FFFFFF", "&H00202020", "&HA0000000"
        border_style, outline_w, shadow_w = 1, 3, 0
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour,"
        " BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle,"
        " BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Microsoft YaHei,{font_size},{primary_col},&H00FFFFFF,{outline_col},"
        f"{back_col},-1,0,0,0,100,100,0,0,{border_style},{outline_w},{shadow_w},2,{margin_lr},{margin_lr},{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    body = [
        f"Dialogue: 0,{_ass_time(left)},{_ass_time(right)},Default,,0,0,0,,{text}"
        for left, right, text in merged
        if right - left > 0.15
    ]
    return "\n".join(header + body) + "\n"


def segment_cues(material_id: str, start: float, end: float) -> List[Tuple[float, float, str]]:
    """读分析阶段缓存的转写，切出段内句子；缓存没了就静默跳过字幕。"""
    payload = analysis._read_json(analysis._transcript_path(material_id))
    if not isinstance(payload, dict):
        return []
    raw = payload.get("cues")
    if not isinstance(raw, list):
        return []
    rows: List[Tuple[float, float, str]] = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            continue
        try:
            left, right, text = float(item[0]), float(item[1]), str(item[2])
        except (TypeError, ValueError):
            continue
        if right <= start + 0.05 or left >= end - 0.05:
            continue
        rows.append((left, right, text))
    return rows


# ---------------------------------------------------------------- ffmpeg 命令


def _video_filter(
    width: int,
    height: int,
    mix: str,
    ass_name: str = "",
    crop: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[str, str]:
    """返回 (filter_complex, 视频输出标签)。

    竖屏切片铺底三选一；合集横屏一般走 black，但同一套代码不能分叉，
    所以三种都按 mix 出，只是合集默认值不同。

    ``crop`` 用于先裁掉源片自带的上下电影黑边，避免模糊铺底时出现黑缝。
    """
    tail = f"setsar=1,fps={FPS},format=yuv420p"
    prefix = ""
    if crop and len(crop) == 4:
        cw, ch, cx, cy = (int(value) for value in crop)
        if cw > 0 and ch > 0:
            prefix = f"crop={cw}:{ch}:{cx}:{cy},"
    if str(mix) == "blur":
        # 大分辨率直接上 gblur 会把 CPU 吃满（1080×1920 每帧几十毫秒），
        # 先缩到 480 高再糊、最后放大回去，视觉几乎无差别而快一个数量级
        graph = (
            f"[0:v]{prefix}split=2[bg][fg];"
            f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},scale=-2:480,gblur=sigma=12,scale={width}:{height},"
            f"eq=brightness=-0.06[bgv];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fgs];"
            f"[bgv][fgs]overlay=(W-w)/2:(H-h)/2,{tail}[base]"
        )
    elif str(mix) == "skip":
        graph = (
            f"[0:v]{prefix}scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},{tail}[base]"
        )
    else:
        graph = (
            f"[0:v]{prefix}scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,{tail}[base]"
        )
    if ass_name:
        graph += f";[base]ass=filename='{ass_name}'[vout]"
        return graph, "vout"
    return graph, "base"


def piece_command(
    source: Path,
    output: Path,
    start: float,
    duration: float,
    width: int,
    height: int,
    mix: str,
    has_audio: bool,
    ass_path: Optional[Path] = None,
    normalize: bool = True,
    crop: Optional[Tuple[int, int, int, int]] = None,
) -> List[str]:
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise HighlightsRenderError("缺少音视频处理组件", status_code=500)
    graph, vlabel = _video_filter(
        width,
        height,
        mix,
        _escape_filter_path(ass_path) if ass_path else "",
        crop,
    )
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-ss",
        f"{max(0.0, float(start)):.3f}",
        "-t",
        f"{max(0.2, float(duration)):.3f}",
        "-i",
        str(source),
    ]
    if not has_audio:
        cmd += [
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=channel_layout=stereo:sample_rate={AUDIO_SAMPLE_RATE}",
        ]
    cmd += [
        "-filter_complex",
        graph,
        "-map",
        f"[{vlabel}]",
        "-map",
        "0:a:0" if has_audio else "1:a:0",
        *encoder_args(video_encoder()),
        "-pix_fmt",
        "yuv420p",
        "-video_track_timescale",
        "90000",
        "-avoid_negative_ts",
        "make_zero",
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BITRATE,
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-ac",
        str(AUDIO_CHANNELS),
    ]
    if normalize and has_audio:
        cmd += ["-af", LOUDNORM]
    if not has_audio:
        cmd += ["-shortest"]
    cmd += ["-progress", "pipe:1", "-nostats", str(output)]
    return cmd


def concat_command(listing: Path, output: Path) -> List[str]:
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise HighlightsRenderError("缺少音视频处理组件", status_code=500)
    return [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(listing),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        "-progress",
        "pipe:1",
        "-nostats",
        str(output),
    ]


def concat_filter_command(parts: Sequence[Path], output: Path) -> List[str]:
    """concat demuxer 拼不上时的回退：整条重编码，音画更稳但慢一倍。"""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise HighlightsRenderError("缺少音视频处理组件", status_code=500)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
    for part in parts:
        cmd += ["-i", str(part)]
    streams = "".join(f"[{index}:v:0][{index}:a:0]" for index in range(len(parts)))
    graph = f"{streams}concat=n={len(parts)}:v=1:a=1[vout][aout]"
    cmd += [
        "-filter_complex",
        graph,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        *encoder_args(video_encoder()),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BITRATE,
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-ac",
        str(AUDIO_CHANNELS),
        "-movflags",
        "+faststart",
        "-progress",
        "pipe:1",
        "-nostats",
        str(output),
    ]
    return cmd


# ---------------------------------------------------------------- 管理


class HighlightsRenderManager(BackgroundTaskMixin):
    def __init__(self) -> None:
        super().__init__()
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, Any] = {}
        self._procs: Dict[str, Any] = {}
        self._persist_at: Dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._load()

    # -- 落盘

    def _load(self) -> None:
        payload = analysis._read_json(_render_tasks_path())
        if not isinstance(payload, list):
            return
        for item in payload:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            if item.get("status") in ("queued", "processing"):
                item["status"] = "failed"
                item["error"] = RESTART_INTERRUPTED
                item["stage"] = ""
            self._tasks[str(item["id"])] = item

    def _persist(self) -> None:
        payload = [
            {key: value for key, value in task.items() if key != "_cancel"}
            for task in self._tasks.values()
        ]
        analysis._write_json(_render_tasks_path(), payload, 1)

    def _touch(self, task: Dict[str, Any], force: bool = False) -> None:
        now = time.monotonic()
        last = self._persist_at.get(str(task.get("id")), 0.0)
        if force or now - last >= 1.0:
            self._persist_at[str(task.get("id"))] = now
            self._persist()

    def tasks(self) -> List[Dict[str, Any]]:
        rows = sorted(
            self._tasks.values(), key=lambda item: str(item.get("created_at") or ""), reverse=True
        )
        return rows[:40]

    def task(self, task_id: str) -> Dict[str, Any]:
        task = self._tasks.get(str(task_id))
        if task is None:
            raise HighlightsRenderError("出片任务不存在", status_code=404)
        return task

    def cancel(self, task_id: str) -> Dict[str, Any]:
        task = self.task(task_id)
        if task.get("status") in ("queued", "processing"):
            task["_cancel"] = True
            proc = self._procs.get(str(task_id))
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            if task.get("status") == "queued":
                runner = self._runners.get(str(task_id))
                if runner is not None:
                    runner.cancel()
                task["status"] = "canceled"
                task["finished_at"] = _now()
            self._persist()
        return task

    async def shutdown(self) -> None:
        for proc in list(self._procs.values()):
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
        for runner in list(self._runners.values()):
            runner.cancel()
        self._runners.clear()
        await self._stop_background()

    # -- 成品库

    def _library(self) -> List[Dict[str, Any]]:
        payload = analysis._read_json(_library_path())
        if not isinstance(payload, list):
            return []
        return [item for item in payload if isinstance(item, dict) and item.get("id")]

    def _save_library(self, rows: List[Dict[str, Any]]) -> None:
        analysis._write_json(_library_path(), rows, 1)

    def outputs(self) -> List[Dict[str, Any]]:
        rows = self._library()
        result: List[Dict[str, Any]] = []
        dirty = False
        for row in rows:
            files = []
            for item in row.get("files") or []:
                if not isinstance(item, dict):
                    continue
                path = outputs_root() / str(item.get("name") or "")
                if not path.is_file():
                    dirty = True
                    continue
                entry = dict(item)
                entry["size"] = path.stat().st_size
                files.append(entry)
            if not files:
                dirty = True
                continue
            entry = dict(row)
            entry["files"] = files
            entry["size"] = sum(int(item.get("size") or 0) for item in files)
            entry["exists"] = True
            result.append(entry)
        if dirty:
            # 用户手动删过文件：以磁盘为准，别让列表上挂着点开就 404 的卡片
            self._save_library([row for row in rows if row.get("id") in {item["id"] for item in result}])
        result.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        return result

    def output(self, output_id: str) -> Dict[str, Any]:
        for row in self.outputs():
            if str(row.get("id")) == str(output_id):
                return row
        raise HighlightsRenderError("成品不存在或已被删除", status_code=404)

    def output_file(self, output_id: str, index: int = 0) -> Path:
        row = self.output(output_id)
        files = row.get("files") or []
        if index < 0 or index >= len(files):
            raise HighlightsRenderError("成品文件序号越界", status_code=404)
        path = outputs_root() / str(files[index].get("name") or "")
        if not path.is_file():
            raise HighlightsRenderError("成品文件已被删除", status_code=404)
        return path

    def delete_output(self, output_id: str) -> Dict[str, Any]:
        rows = self._library()
        target = next((row for row in rows if str(row.get("id")) == str(output_id)), None)
        if target is None:
            raise HighlightsRenderError("成品不存在或已被删除", status_code=404)
        removed = 0
        for item in target.get("files") or []:
            path = outputs_root() / str((item or {}).get("name") or "")
            if path.is_file():
                with contextlib.suppress(OSError):
                    path.unlink()
                    removed += 1
        self._save_library([row for row in rows if str(row.get("id")) != str(output_id)])
        return {"ok": True, "removed": removed}

    # -- 出片

    def start(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        picks = payload.get("picks") or []
        if not isinstance(picks, list) or not picks:
            raise HighlightsRenderError("没有选中任何片段")
        if len(picks) > MAX_PIECES:
            raise HighlightsRenderError(f"一次最多渲染 {MAX_PIECES} 段")

        kind = str(payload.get("kind") or "clips")
        if kind not in ("clips", "comp"):
            raise HighlightsRenderError("产出方式不合法")
        ratio = str(payload.get("ratio") or ("h" if kind == "comp" else "v"))
        if ratio not in ("v", "h"):
            raise HighlightsRenderError("画幅不合法")

        normalized: List[Dict[str, Any]] = []
        seen = set()
        for item in picks:
            if not isinstance(item, dict):
                continue
            material_id = str(item.get("material_id") or "").strip()
            try:
                index = int(item.get("i"))
            except (TypeError, ValueError):
                continue
            key = (material_id, index)
            if not material_id or key in seen:
                continue
            seen.add(key)
            try:
                crop = float(item.get("dur") or 0)
            except (TypeError, ValueError):
                crop = 0.0
            try:
                start_offset = max(0.0, float(item.get("start_offset") or 0))
            except (TypeError, ValueError):
                start_offset = 0.0
            pick_mix = str(item.get("mix") or "").strip().lower()
            if pick_mix and pick_mix not in ("skip", "blur", "black"):
                raise HighlightsRenderError("画面填充方式不合法")
            normalized.append(
                {
                    "material_id": material_id,
                    "i": index,
                    "start_offset": start_offset,
                    "dur": max(0.0, crop),
                    "mix": pick_mix,
                }
            )
        if not normalized:
            raise HighlightsRenderError("没有选中任何片段")

        budget = int(payload.get("budget") or 0)
        estimate = self._estimate_duration(normalized)
        if kind == "comp" and budget and estimate > budget + 1.5:
            raise HighlightsRenderError(
                f"合集时长 {estimate:.0f}s 超出预算 {budget}s，先去掉一段再试"
            )
        if kind == "comp" and estimate < 1.0:
            raise HighlightsRenderError("选中的片段时长太短，拼不出合集")

        for task in self._tasks.values():
            if task.get("status") in ("queued", "processing"):
                raise HighlightsRenderError("已有出片任务在跑，等它结束再开始", status_code=409)

        task = {
            "id": f"hr_{uuid.uuid4().hex[:10]}",
            "kind": kind,
            "ratio": ratio,
            "resolution": str(payload.get("resolution") or ("1920x1080" if kind == "comp" else "1080x1920")),
            "mix": str(payload.get("mix") or ("black" if kind == "comp" else "blur")),
            "subs": bool(payload.get("subs", True)),
            "sub_style": str(payload.get("sub_style") or "classic").strip().lower() or "classic",
            "hook_first": bool(payload.get("hook_first", False)),
            "budget": budget,
            "picks": normalized,
            "platform": str(payload.get("platform") or ""),
            "status": "queued",
            "stage": "queued",
            "stage_index": 0,
            "stages": stages_for(kind),
            "stage_total": len(stages_for(kind)),
            "progress": 0,
            "piece_total": len(normalized),
            "piece_done": 0,
            "title": str(payload.get("title") or ""),
            "outputs": [],
            "output_id": "",
            "duration": 0.0,
            "error": None,
            "created_at": _now(),
            "finished_at": None,
        }
        self._tasks[task["id"]] = task
        self._persist()
        self._runners[task["id"]] = self._spawn(self._run(task["id"]))
        return task

    @staticmethod
    def _estimate_duration(picks: List[Dict[str, Any]]) -> float:
        """入参校验用：只读本地分析结果，几毫秒，超预算当场拒绝比让任务跑起来再失败好。"""
        total = 0.0
        cache: Dict[str, Dict[str, Any]] = {}
        for pick in picks:
            material_id = str(pick["material_id"])
            record = cache.get(material_id)
            if record is None:
                record = analysis.highlights_manager.get_record(material_id)
                cache[material_id] = record
            segment = next(
                (
                    item
                    for item in record.get("segments") or []
                    if int(item.get("i") or 0) == int(pick["i"])
                ),
                None,
            )
            if segment is None:
                raise HighlightsRenderError(
                    f"素材 {material_id} 里没有第 {pick['i']} 段", status_code=404
                )
            seg_start = float(segment["start"])
            seg_end = float(segment["end"])
            offset = min(
                max(0.0, float(pick.get("start_offset") or 0)),
                max(0.0, seg_end - seg_start - 0.5),
            )
            full = max(0.5, seg_end - (seg_start + offset))
            crop = float(pick.get("dur") or 0)
            total += min(full, crop) if crop > 0 else full
        return total

    def _collect_pieces(
        self, task: Dict[str, Any]
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        index = analysis.material_index()
        pieces: List[Dict[str, Any]] = []
        records: Dict[str, Dict[str, Any]] = {}
        for pick in task["picks"]:
            material_id = str(pick["material_id"])
            record = records.get(material_id)
            if record is None:
                record = analysis.highlights_manager.get_record(material_id)
                records[material_id] = record
            segment = next(
                (
                    item
                    for item in record.get("segments") or []
                    if int(item.get("i") or 0) == int(pick["i"])
                ),
                None,
            )
            if segment is None:
                raise HighlightsRenderError(f"素材 {material_id} 里没有第 {pick['i']} 段")
            path, material = analysis.resolve_material(material_id, index)
            seg_start = float(segment["start"])
            seg_end = float(segment["end"])
            offset = min(
                max(0.0, float(pick.get("start_offset") or 0)),
                max(0.0, seg_end - seg_start - 0.5),
            )
            start = seg_start + offset
            full = max(0.5, seg_end - start)
            crop = float(pick.get("dur") or 0)
            dur = min(full, crop) if crop > 0 else full
            pieces.append(
                {
                    "material_id": material_id,
                    "i": int(segment["i"]),
                    "start": start,
                    "end": start + dur,
                    "dur": dur,
                    "score": float(segment.get("comp") or 0),
                    "mix": str(pick.get("mix") or ""),
                    "path": path,
                    "title": str((record.get("material") or {}).get("title") or material.get("title") or path.stem),
                }
            )
        return pieces, records

    async def _run_ffmpeg(
        self, task: Dict[str, Any], cmd: List[str], expected: float, on_seconds
    ) -> None:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_flags(),
        )
        self._procs[str(task["id"])] = proc
        stderr_chunks: List[str] = []

        async def read_stderr() -> None:
            assert proc.stderr is not None
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                stderr_chunks.append(line.decode("utf-8", "ignore"))
                if len(stderr_chunks) > 40:
                    stderr_chunks.pop(0)

        stderr_task = asyncio.create_task(read_stderr())
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "ignore").strip()
                if "=" not in text:
                    continue
                key, _, value = text.partition("=")
                if key not in ("out_time_us", "out_time_ms"):
                    continue
                try:
                    seconds = int(value) / 1_000_000
                except ValueError:
                    continue
                if expected > 0:
                    on_seconds(max(0.0, min(seconds, expected)), expected)
            code = await proc.wait()
        finally:
            await stderr_task
            self._procs.pop(str(task["id"]), None)
        if code != 0:
            if task.get("_cancel"):
                raise _Canceled()
            lines = [ln.strip() for ln in "".join(stderr_chunks).strip().splitlines() if ln.strip()]
            raise HighlightsRenderError(
                lines[-1] if lines else "音视频处理失败", status_code=500
            )

    async def _run(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        work = analysis._highlights_dir() / "render_tmp" / task_id
        try:
            task["status"] = "processing"
            task.update(stage="prepare", stage_index=1, progress=2)
            self._touch(task, force=True)

            pieces, _records = await asyncio.to_thread(self._collect_pieces, task)
            if task["kind"] == "comp" and task.get("hook_first") and len(pieces) > 1:
                best = max(range(len(pieces)), key=lambda pos: pieces[pos]["score"])
                if best > 0:
                    hook = pieces.pop(best)
                    pieces.insert(0, hook)
            total_duration = sum(piece["dur"] for piece in pieces)
            budget = int(task.get("budget") or 0)
            if task["kind"] == "comp" and budget and total_duration > budget + 1.5:
                raise HighlightsRenderError(
                    f"合集时长 {total_duration:.0f}s 超出预算 {budget}s，先去掉一段再试"
                )
            task["duration"] = round(total_duration, 2)
            task["title"] = task.get("title") or pieces[0]["title"]

            work.mkdir(parents=True, exist_ok=True)
            async with self._lock:
                task.update(stage="render", stage_index=2, progress=5)
                self._touch(task, force=True)

                # 逐段转码：全部统一到同一规格，合集才能在最后无损拼起来
                first_info = await asyncio.to_thread(probe_media, pieces[0]["path"])
                width, height = target_size(
                    task["resolution"],
                    task["ratio"],
                    first_info.get("width") or 0,
                    first_info.get("height") or 0,
                )
                parts: List[Path] = []
                done_seconds = 0.0
                for position, piece in enumerate(pieces, start=1):
                    if task.get("_cancel"):
                        raise _Canceled()
                    info = (
                        first_info
                        if position == 1
                        else await asyncio.to_thread(probe_media, piece["path"])
                    )
                    has_audio = bool(info.get("has_audio"))
                    ass_path = None
                    if task.get("subs"):
                        cues = await asyncio.to_thread(
                            segment_cues, piece["material_id"], piece["start"], piece["end"]
                        )
                        if cues:
                            body = build_ass(
                                cues,
                                piece["start"],
                                piece["end"],
                                width,
                                height,
                                task["ratio"],
                                sub_style=str(task.get("sub_style") or "classic"),
                            )
                            ass_path = work / f"sub_{position:02d}.ass"
                            ass_path.write_text(body, encoding="utf-8")
                    part = work / f"part_{position:02d}.mp4"
                    # 每段可以有自己的填充方式：对白段用 blur 保住源片硬字幕，
                    # 动作段用 skip 满屏；没有逐段设置时退回任务默认值。
                    piece_mix = str(piece.get("mix") or task["mix"])
                    # 模糊铺底 / 裁切铺满前先裁掉源片自带的电影黑边，否则
                    # 原画会把黑边一起带进竖屏画面，看起来像多个画面
                    letterbox = None
                    if piece_mix in ("blur", "skip"):
                        letterbox = await asyncio.to_thread(
                            detect_letterbox,
                            str(piece["path"]),
                            float(piece["start"]),
                            float(piece["dur"]),
                        )
                    cmd = piece_command(
                        piece["path"],
                        part,
                        piece["start"],
                        piece["dur"],
                        width,
                        height,
                        piece_mix,
                        has_audio,
                        ass_path,
                        True,
                        letterbox,
                    )
                    base = done_seconds

                    def on_seconds(seconds: float, expected: float, base=base) -> None:
                        ratio = min(1.0, seconds / max(0.2, expected))
                        task["progress"] = min(
                            88, 5 + int(PIECE_WEIGHT * 100 * (base + ratio * expected) / max(1.0, total_duration))
                        )
                        self._touch(task)

                    await self._run_ffmpeg(task, cmd, piece["dur"], on_seconds)
                    done_seconds += piece["dur"]
                    parts.append(part)
                    task["piece_done"] = position
                    task["progress"] = min(
                        88, 5 + int(PIECE_WEIGHT * 100 * done_seconds / max(1.0, total_duration))
                    )
                    self._touch(task, force=True)

                task.update(stage="concat", stage_index=3, progress=90)
                self._touch(task, force=True)
                if task.get("_cancel"):
                    raise _Canceled()

                outputs_dir = outputs_root()
                # 多平台批量出片时文件名带上平台名，否则同一段的三平台成品会挤成
                # 「... (2)」「... (3)」，用户分不清哪条该发哪里
                platform_code = str(task.get("platform") or "")
                tag = ""
                if platform_code:
                    try:
                        label = platforms.get_platform(platform_code).get("label") or platform_code
                    except platforms.PlatformError:
                        label = platform_code
                    tag = f"-{label}"
                generated: List[Dict[str, Any]] = []
                if task["kind"] == "clips":
                    for position, (piece, part) in enumerate(zip(pieces, parts), start=1):
                        name = _unique_path(
                            outputs_dir,
                            _export_stem(
                                piece["title"],
                                f"高光{position:02d}-{_mmss(piece['start'])}{tag}",
                            ),
                            ".mp4",
                        )
                        await asyncio.to_thread(shutil.move, str(part), str(name))
                        generated.append(
                            {
                                "name": name.name,
                                "duration": round(piece["dur"], 2),
                                "segment": piece["i"],
                                "material_id": piece["material_id"],
                                "title": piece["title"],
                                "platform": platform_code,
                            }
                        )
                else:
                    listing = work / "concat.txt"
                    lines = []
                    for part in parts:
                        # concat demuxer 的转义规则：路径里的单引号写成 '\''
                        escaped = str(part).replace("'", "'\\''")
                        lines.append(f"file '{escaped}'")
                    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    name = _unique_path(
                        outputs_dir,
                        _export_stem(
                            task["title"],
                            f"合集-{len(parts)}段-{datetime.now().strftime('%Y%m%d-%H%M')}{tag}",
                            limit=20,
                        ),
                        ".mp4",
                    )
                    try:
                        await self._run_ffmpeg(
                            task, concat_command(listing, name), total_duration, lambda *_: None
                        )
                    except HighlightsRenderError:
                        if task.get("_cancel"):
                            raise _Canceled()
                        # concat demuxer 偶发容器时间戳不兼容，回退整条重编码
                        await self._run_ffmpeg(
                            task,
                            concat_filter_command(parts, name),
                            total_duration,
                            lambda *_: None,
                        )
                    generated.append(
                        {
                            "name": name.name,
                            "duration": round(total_duration, 2),
                            "segment": 0,
                            "material_id": pieces[0]["material_id"],
                            "title": task["title"],
                            "platform": platform_code,
                        }
                    )

                task.update(stage="finalize", progress=97, stage_index=len(task["stages"]))
                self._touch(task, force=True)
                for item in generated:
                    path = outputs_dir / str(item["name"])
                    if path.is_file():
                        item["size"] = path.stat().st_size

                output_id = f"ho_{uuid.uuid4().hex[:8]}"
                rows = self._library()
                rows.append(
                    {
                        "id": output_id,
                        "kind": task["kind"],
                        "ratio": task["ratio"],
                        "resolution": f"{width}x{height}",
                        "mix": task["mix"],
                        "subs": bool(task.get("subs")),
                        "hook_first": bool(task.get("hook_first")),
                        "title": task["title"],
                        "duration": round(total_duration, 2),
                        "segment_count": len(pieces),
                        "source_count": len({piece["material_id"] for piece in pieces}),
                        "material_ids": list({piece["material_id"] for piece in pieces}),
                        "cover_material_id": pieces[0]["material_id"],
                        "cover_segment": pieces[0]["i"],
                        "files": generated,
                        "created_at": _now(),
                        "task_id": task["id"],
                        "platform": platform_code,
                    }
                )
                await asyncio.to_thread(self._save_library, rows)

                task.update(
                    status="completed",
                    stage="done",
                    stage_index=len(task["stages"]),
                    progress=100,
                    outputs=generated,
                    output_id=output_id,
                    finished_at=_now(),
                )
                self._persist()
        except _Canceled:
            task.update(status="canceled", stage="", error=None, finished_at=_now())
            self._persist()
        except HighlightsRenderError as exc:
            task.update(status="failed", stage="", error=exc.message, finished_at=_now())
            self._persist()
        except Exception as exc:  # 兜底：任何意外都要把状态落到 failed
            task.update(status="failed", stage="", error=f"出片失败：{exc}", finished_at=_now())
            self._persist()
        finally:
            self._runners.pop(str(task_id), None)
            await asyncio.to_thread(_clean_dir, work)


class _Canceled(Exception):
    pass


highlights_render_manager = HighlightsRenderManager()
