# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直播长跑 + 并发验收（docs/10 §31）。

``live_probe.py`` 只回答「能不能读到首字节」；本工具回答另一个问题：
**能不能连续录 30 分钟、还能同时录 4 路**。

用法::

    ./.venv/Scripts/python.exe tool/soak/live_soak.py --minutes 30 --concurrency 4
    ./.venv/Scripts/python.exe tool/soak/live_soak.py --platforms huya,bilibili --minutes 5

与探针的分工（不是重复实现）：

- 线路解析走**运行时适配器**（``registry`` 里那几个，与录制同一条代码路径），
  不是探针那份副本；探针适配器只借来一件事——``discover_room()`` 找在播房间。
- 录制参数直接用生产的 ``live_session.build_segment_argv``（``-c copy``、
  4 秒 mpegts 分片、live 播放列表），收尾用生产的 ``LiveRecorder.merge`` 出 mp4。
  这样这里量出来的卡顿 / 断流，才是录制真的会遇到的那种。
- 断流后的重连也照生产走：``live_errors.primary`` 判定可重试 / 需刷新租约，
  就重新解析线路再起 ffmpeg，上限取 ``live_settings`` 的 ``reconnect_max``。
- 判据是**分片到达节奏**：分片每 4 秒到一片，间隔被拉长就是卡了。不猜、不算码率。

为什么在 ``tool/soak/`` 而不是 ``tool/probes/``：探针要可复现、不许读运行时设置
（``check_live_deps.py`` 把守）；验收要和生产同口径，必须读同一份阈值。
放一起只能靠放宽守卫解决，那等于废掉「探针不依赖运行时」这条不变量。

红线：
- 播放地址 / headers 只在内存；报告落盘前过一遍 ``redact_report``，命中 URL
  直接抛错而不是写出去。
- 房间号只留 sha256 短引用。
- 没有在播房间（``no_live_room``）与解析失败（``resolve_failed``）分开记，
  不混进「录失败了」。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "server") not in sys.path:
    sys.path.insert(0, str(ROOT / "server"))

from api.services import live_settings  # noqa: E402
from api.services.live_errors import primary as classify_log  # noqa: E402
from api.services.live_sites import registry as site_registry  # noqa: E402
from api.services.live_sites.base import (  # noqa: E402
    STATUS_LIVE as ROOM_LIVE,
    STATUS_OFFLINE,
)
from api.services.live_sites.site_ids import (  # noqa: E402
    P0_MEDIA_FIRST_BYTE,
    PLATFORM_NAMES,
)
from api.services.live_session import (  # noqa: E402
    PRODUCTIVE_RESET_SEGMENTS,
    SEGMENT_SECONDS,
    LineHealth,
    LiveRecorder,
    build_segment_argv,
    choose_line_index,
    next_segment_number,
    note_line_outcome,
    stall_timeout,
)
from tool.probes.adapters import PROBE_ADAPTERS, redact_report  # noqa: E402
from tool.probes.transport import HttpxTransport  # noqa: E402

DEFAULT_WORKDIR = ROOT / "tmp" / "live_soak"
DEFAULT_REPORT = ROOT / "tmp" / "live_soak_report.json"

# 分片间隔超过 seg * STALL_FACTOR 记一次卡顿；4 秒片 → 12 秒
STALL_FACTOR = 3.0
# 无数据看门狗：与生产同一个 stall_timeout() 推导，不另抄一份秒数。
# 没有它，工具只能看见「分片之间的间隔」，看不见「连上一个字节都不给的进程」——
# 2026-11-11 的斗鱼就是这样：最后 4 分钟一片没有，而 gap 统计里一次卡顿都记不到。
STALL_KILL_SEC = stall_timeout(SEGMENT_SECONDS)
# 成品时长 / 计划时长：≥ 95% 算全程，70%~95% 算打折
PASS_RATIO = 0.95
DEGRADED_RATIO = 0.70
# 报告里保留的 ffmpeg 日志行数上限（脱敏后）
MAX_LOG_LINES = 12
# 单个平台解析线路的超时
RESOLVE_TIMEOUT = 40.0
# 候选房间轮换的节流与上限。2026-11-12 真机：5 个候选不加间隔连发房间页，
# 快手把三个不同房间都回成**同一个** 57783 字节验证页（playUrls=0、含「验证」），
# 等于自己招来风控。轮换是为了「首条下播还有下一条」，不是为了刷接口。
DISCOVER_ROOM_GAP = 0.8
DISCOVER_MAX_ATTEMPTS = 3
# 凭据族：默认空串走各平台自己的线路；native 是虎牙 WUP 那条（§34）。
# 放在 StreamResult 之前，字段默认值才能引用它。
CREDENTIAL_DEFAULT = ""
CREDENTIAL_NATIVE = "native"
# 收尾时等 ffmpeg 退出的宽限（秒）
STOP_GRACE = 12.0
# 备线抽检每条最多读这么多字节就断（只证明「能出流」，不下完）
SECONDARY_LIMIT = 64 * 1024
SECONDARY_TIMEOUT = 8.0

_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_SEGMENT_NAME_RE = re.compile(r"^seg_(\d{5})\.ts$")


# ---------------------------------------------------------------- 纯函数


def segment_indices(names: Iterable[str]) -> List[int]:
    """只认生产分片命名 ``seg_%05d.ts``，外来文件一概不列（与 §4 清理同口径）。"""
    out: List[int] = []
    for name in names or []:
        matched = _SEGMENT_NAME_RE.match(str(name))
        if matched:
            out.append(int(matched.group(1)))
    return sorted(out)


def sanitize_lines(lines: Iterable[str]) -> List[str]:
    """ffmpeg 报错里常带完整播放地址；落报告前统一抹掉，并只留前 N 行。"""
    cleaned: List[str] = []
    for raw in list(lines or [])[: MAX_LOG_LINES * 4]:
        text = _URL_RE.sub("<redacted-url>", str(raw).strip())
        text = text.replace("\r", " ").replace("\n", " ")
        if not text:
            continue
        cleaned.append(text[:220])
        if len(cleaned) >= MAX_LOG_LINES:
            break
    return cleaned


def arrival_gaps(
    arrivals: List[Tuple[float, int]], started_at: float
) -> List[Dict[str, Any]]:
    """分片到达时间 → 间隔列表。``started_at`` 是 ffmpeg 启动时刻。

    第一片之前的等待单独算（``first_segment_sec``），不算进卡顿：起播本来就要
    等一个 4 秒片切出来；把它当卡顿会让每家平台白挨一次。
    """
    ordered = sorted(arrivals, key=lambda item: item[0])
    if not ordered:
        return []
    gaps: List[Dict[str, Any]] = []
    previous = ordered[0][0]
    for at, index in ordered[1:]:
        gaps.append({"at_sec": round(at - started_at, 2), "index": index, "gap_sec": round(at - previous, 2)})
        previous = at
    return gaps


def summarize_gaps(
    gaps: List[Dict[str, Any]], segment_seconds: int = SEGMENT_SECONDS, factor: float = STALL_FACTOR
) -> Dict[str, Any]:
    """卡顿统计：阈值 = 分片时长 × factor。返回次数、最长一次、累计超时。"""
    threshold = float(segment_seconds) * float(factor)
    worst = [item for item in gaps if float(item.get("gap_sec") or 0) > threshold]
    longest = max((float(item.get("gap_sec") or 0) for item in gaps), default=0.0)
    return {
        "gap_count": len(gaps),
        "stall_threshold_sec": threshold,
        "stall_count": len(worst),
        "stall_total_sec": round(sum(float(item["gap_sec"]) - segment_seconds for item in worst), 2),
        "max_gap_sec": round(longest, 2),
    }


def parse_ffprobe(text: str) -> Dict[str, Any]:
    """``ffprobe -show_format -show_streams -print_format json`` 的输出 → 关键字段。

    拿不到就是 ``{}``，由上层按「成品不可读」判失败——绝不拿文件大小冒充时长。
    """
    try:
        payload = json.loads(text or "")
    except (TypeError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    streams = payload.get("streams") if isinstance(payload.get("streams"), list) else []
    video = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"), {})

    def _num(value: Any) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    return {
        "duration_sec": round(_num(fmt.get("duration")), 2),
        "size_bytes": int(_num(fmt.get("size"))),
        "bit_rate_kbps": int(_num(fmt.get("bit_rate")) / 1000),
        "format_name": str(fmt.get("format_name") or ""),
        "video_codec": str(video.get("codec_name") or ""),
        "width": int(_num(video.get("width"))),
        "height": int(_num(video.get("height"))),
        "audio_codec": str(audio.get("codec_name") or ""),
        "stream_count": len(streams),
    }


def judge(
    coverage_sec: float,
    planned_sec: float,
    stalls: int,
    readable: bool,
    status_ended: bool,
    interruptions: int = 0,
) -> str:
    """PASS / DEGRADED / FAIL / ENDED。

    覆盖率用**墙钟**（最后一片到达 - 开录），不用成品 duration：``-c copy`` 出来的
    mp4 时长是按 PTS 算的，源时间戳一跳就会虚高（实测 60 秒录出 68.9 秒），
    拿它当覆盖率会把掉流盖掉。成品只负责回答「能不能读」。

    ``interruptions`` 是重连次数：重连说明中间断过，即便补回来了也不叫「全程无断」，
    最多算 degraded。这一条最容易被「最终文件是完整的」骗过去。
    """
    if status_ended:
        return "ended"
    if not readable or coverage_sec <= 0:
        return "fail"
    if planned_sec <= 0:
        return "fail"
    ratio = coverage_sec / planned_sec
    if ratio >= PASS_RATIO and stalls == 0 and interruptions == 0:
        return "pass"
    if ratio >= DEGRADED_RATIO:
        return "degraded"
    return "fail"


def rate_curve(samples: List[Tuple[float, int]]) -> List[Dict[str, Any]]:
    """``(t_sec, 累计字节)`` → 每段速率。用来抓「越录越慢」这种渐变劣化。"""
    curve: List[Dict[str, Any]] = []
    ordered = sorted(samples, key=lambda item: item[0])
    for (prev_t, prev_bytes), (at, total) in zip(ordered, ordered[1:]):
        span = at - prev_t
        if span <= 0:
            continue
        curve.append(
            {
                "t_sec": round(at, 1),
                "kbps": round(max(0, total - prev_bytes) * 8 / span / 1000, 1),
            }
        )
    return curve


def _bucket(results: List[StreamResult]) -> Dict[str, int]:
    """按判定分桶计数；桶名固定，不随平台增减变化。"""
    out: Dict[str, int] = {}
    for item in results:
        out[item.verdict] = out.get(item.verdict, 0) + 1
    return out


def room_ref(platform: str, room_id: str) -> str:
    """房间号的短引用：sha256 前 8 位，够对齐日志，又反推不回房间。"""
    digest = hashlib.sha256(f"{platform}:{room_id}".encode("utf-8")).hexdigest()
    return digest[:8]


def cdn_host_of(url: str) -> str:
    from urllib.parse import urlparse

    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


# ---------------------------------------------------------------- 采集


@dataclass
class StreamResult:
    platform: str
    status: str = "pending"
    reason: str = ""
    room_ref: str = ""
    # 凭据族：默认空串（各平台自己的线路），native 是虎牙 WUP 那条（§34）。
    credential_family: str = CREDENTIAL_DEFAULT
    # 发现候选池与实际用了第几个：用来在真机报告里看出「轮换是否真的生效」。
    discover_candidates: int = 0
    room_candidate_index: int = -1
    protocol: str = ""
    quality_id: str = ""
    quality_label: str = ""
    quality_unconfirmed: bool = False
    cdn_host: str = ""
    planned_sec: int = 0
    wall_sec: float = 0.0
    coverage_sec: float = 0.0
    segments: int = 0
    first_data_sec: Optional[float] = None
    gap_stats: Dict[str, Any] = field(default_factory=dict)
    rates: List[Dict[str, Any]] = field(default_factory=list)
    ts_bytes: int = 0
    mp4_bytes: int = 0
    probe: Dict[str, Any] = field(default_factory=dict)
    lines_total: int = 0
    lines_checked: int = 0
    lines_ok: int = 0
    line_checks: List[Dict[str, Any]] = field(default_factory=list)
    reconnects: int = 0
    reconnect_kinds: List[str] = field(default_factory=list)
    # 线路健康度快照：指纹（哈希，不含地址）→ 连续成败。用来在真机报告里
    # 看出「有没有线被熔断、哪条线一直在断」，不是页面展示数据。
    line_health: Dict[str, Dict[str, int]] = field(default_factory=dict)
    # 被看门狗踢掉的次数：与「分片间隔卡顿」是两件事——那种一次分片都没来，
    # 只能靠「多久没新片」发现，不能算进 arrivals 的 gap 里。
    stall_kills: int = 0
    cdn_hosts: List[str] = field(default_factory=list)
    room_status_seen: List[str] = field(default_factory=list)
    ffmpeg_exit: Optional[int] = None
    stopped_by_soak: bool = False
    log: List[str] = field(default_factory=list)
    verdict: str = "pending"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "verdict": self.verdict,
            "status": self.status,
            "reason": self.reason,
            "room_ref": self.room_ref,
            "credential_family": self.credential_family,
            "discover_candidates": self.discover_candidates,
            "room_candidate_index": self.room_candidate_index,
            "protocol": self.protocol,
            "quality_id": self.quality_id,
            "quality_label": self.quality_label,
            "quality_unconfirmed": self.quality_unconfirmed,
            "cdn_host": self.cdn_host,
            "planned_sec": self.planned_sec,
            "wall_sec": round(self.wall_sec, 1),
            "coverage_sec": round(self.coverage_sec, 1),
            "segments": self.segments,
            "first_data_sec": self.first_data_sec,
            "gap_stats": dict(self.gap_stats),
            "rates": list(self.rates),
            "ts_bytes": self.ts_bytes,
            "mp4_bytes": self.mp4_bytes,
            "probe": dict(self.probe),
            "lines_total": self.lines_total,
            "lines_checked": self.lines_checked,
            "lines_ok": self.lines_ok,
            "line_checks": list(self.line_checks),
            "reconnects": self.reconnects,
            "reconnect_kinds": list(self.reconnect_kinds),
            "line_health": {k: dict(v) for k, v in self.line_health.items()},
            "stall_kills": self.stall_kills,
            "cdn_hosts": list(self.cdn_hosts),
            "room_status_seen": list(self.room_status_seen),
            "ffmpeg_exit": self.ffmpeg_exit,
            "stopped_by_soak": self.stopped_by_soak,
            "log": list(self.log),
        }


async def _discover_rooms(platform: str) -> List[str]:
    """借探针适配器取候选房间池（探测端已有逐家的发现逻辑，不重复写）。

    探针层只给候选、不碰运行时；「这个房间现在真能拉到流」由工具层逐个验。
    """
    adapter_cls = PROBE_ADAPTERS.get(platform)
    if adapter_cls is None:
        return []
    transport = HttpxTransport()
    try:
        adapter = adapter_cls(transport)
        rooms = await asyncio.to_thread(adapter.discover_rooms)
        # 只留非空的规范房间 id；顺序就是发现优先级，不去重以外的重排
        return [str(room) for room in rooms if room]
    except Exception:  # noqa: BLE001  发现失败按「没有在播房间」处理，不炸整批
        return []
    finally:
        transport.close()


def play_info_call(site: Any, room: str, credential_family: str = CREDENTIAL_DEFAULT):
    """按凭据族选解析入口。

    ``native`` 是虎牙 WUP 那条独立凭据族（§34）：只有实现了
    ``get_native_play_info`` 的适配器能用；**没有就抛错，不静默回落到默认
    路径**——静默回落会让一场「native 长录」其实录的是默认凭据，报告骗人。
    """
    if credential_family == CREDENTIAL_NATIVE:
        method = getattr(site, "get_native_play_info", None)
        if method is None:
            raise RuntimeError("该平台没有 native 凭据实现，不能用 --credential-family native")
        return method(room)
    return site.get_play_info(room)


async def resolve_first_playable(
    site: Any,
    rooms: Sequence[str],
    *,
    gap: float = DISCOVER_ROOM_GAP,
    max_attempts: int = DISCOVER_MAX_ATTEMPTS,
    credential_family: str = CREDENTIAL_DEFAULT,
) -> Tuple[str, Any, str]:
    """按发现顺序试候选，返回第一个**真有线路**的 ``(room, play, note)``。

    空线路不算能拉：不写空壳、不假装可用。候选之间留间隔、总尝试数有上限
    （``DISCOVER_ROOM_GAP`` / ``DISCOVER_MAX_ATTEMPTS``）——房间页是 SSR，
    连发会被平台下发统一验证页，那种情况下再试多少条都是同一个页面。
    全失败时 note 区分「都没在播」与「解析全抛错」。
    """
    if not rooms:
        return "", None, "发现逻辑没有给出候选房间"
    attempted = list(rooms[:max(0, max_attempts)])
    if not attempted:
        return "", None, "候选池为空（尝试上限为 0）"
    last_error = ""
    empty = 0
    for position, room in enumerate(attempted):
        if position and gap > 0:
            await asyncio.sleep(gap)
        try:
            play = await asyncio.wait_for(
                play_info_call(site, room, credential_family), RESOLVE_TIMEOUT
            )
        except asyncio.TimeoutError:
            last_error = f"get_play_info 超过 {int(RESOLVE_TIMEOUT)}s"
            continue
        except Exception as error:  # noqa: BLE001
            last_error = f"{type(error).__name__}: {str(error)[:120]}"
            continue
        if play is not None and getattr(play, "lines", None):
            return room, play, ""
        empty += 1
    if empty == len(attempted):
        return "", None, f"{len(attempted)} 个候选房间都没有在播线路"
    return "", None, f"{len(attempted)} 个候选房间解析全失败：{last_error}"


def summarize_reconnect_kinds(kinds: Iterable[str]) -> str:
    """把重连原因压成 ``network×2 upstream_closed×1``，按首次出现排序。

    直接 ``"/".join(kinds)`` 会写出「重连 1 次（network/network/network）」这种
    自相矛盾的话——总次数与原因列表必须分开数。
    """
    counts: Dict[str, int] = {}
    for kind in kinds:
        if kind:
            counts[kind] = counts.get(kind, 0) + 1
    return " ".join(f"{kind}×{count}" for kind, count in counts.items())


def retry_decision(stalled: bool, closed_while_live: bool, failure: Any) -> Tuple[bool, str]:
    """本轮要不要重连、原因叫什么（与生产 ``live_session`` 同口径）。

    三条来源互不覆盖：卡死（进程活着不给数据）、干净 EOF 但房间仍在播
    （对端关流）、以及日志能分类的失败（断流/4xx）。工具与生产必须同一个
    判断顺序，否则「验收跑绿了、生产还是断」这种偏差没人看得见。
    """
    if stalled:
        return True, "stalled_no_data"
    if closed_while_live:
        return True, "upstream_closed"
    if failure is not None and (failure.retryable or failure.refresh_lease):
        return True, failure.kind
    return False, ""


async def _room_still_live(site: Any, room: str) -> bool:
    """干净 EOF 后回查房间：还在播 → 是对端关流，不是主播下播。

    查不到一律当「不知道」（False）。重连预算是有限的，不能让一次接口抽风
    把验收跑成无限重连；宁可少录一段尾巴，也不许刷接口。
    """
    getter = getattr(site, "get_room_detail", None)
    if getter is None:
        return False
    try:
        detail = await asyncio.wait_for(getter(room), RESOLVE_TIMEOUT)
    except Exception:  # noqa: BLE001  探一次状态失败不该改变验收结论
        return False
    return getattr(detail, "status", "") == ROOM_LIVE


async def _probe_file(path: Path) -> Dict[str, Any]:
    """ffprobe 读成品：拿不到就返回 ``{}``。"""
    from media_downloader.ffmpeg import ffprobe_path

    executable = ffprobe_path()
    if not executable or not path.exists():
        return {}
    process = await asyncio.create_subprocess_exec(
        executable,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    raw, _ = await process.communicate()
    return parse_ffprobe(raw.decode("utf-8", "replace"))


async def _check_line(url: str, headers: Dict[str, str]) -> Dict[str, Any]:
    """备线抽检：读够 64 KB 就断，只证明「这条线也出流」。"""
    import httpx

    started = time.monotonic()
    total = 0
    try:
        async with httpx.AsyncClient(timeout=SECONDARY_TIMEOUT, follow_redirects=True) as client:
            async with client.stream("GET", url, headers=headers) as response:
                if response.status_code >= 400:
                    return {
                        "ok": False,
                        "http_status": response.status_code,
                        "elapsed_ms": int((time.monotonic() - started) * 1000),
                    }
                async for chunk in response.aiter_bytes(4096):
                    total += len(chunk)
                    if total >= SECONDARY_LIMIT:
                        break
                return {
                    "ok": total > 0,
                    "http_status": response.status_code,
                    "bytes": total,
                    "elapsed_ms": int((time.monotonic() - started) * 1000),
                }
    except Exception as error:  # noqa: BLE001  httpx 的异常族太宽，统一按「这条线不通」
        return {
            "ok": False,
            "error": type(error).__name__,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }


def ready_segments(segment_dir: Path) -> List[Tuple[int, int]]:
    """已落盘的（非空）分片：``[(序号, 字节数)]``，按序号升序。

    必须看 ``st_size > 0``：ffmpeg 一启动就把 ``seg_00000.ts`` 建出来，
    只按文件名记账会把「开始出流」算成 0 秒，看不出真实起播耗时。
    """
    out: List[Tuple[int, int]] = []
    for index in segment_indices(os.listdir(segment_dir)):
        path = segment_dir / f"seg_{index:05d}.ts"
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > 0:
            out.append((index, size))
    return out


async def soak_one(
    platform: str,
    minutes: float,
    workdir: Path,
    segment_seconds: int,
    status_interval: float,
    secondary_lines: int,
    sample_interval: float = 30.0,
    run_id: str = "run",
    credential_family: str = CREDENTIAL_DEFAULT,
) -> StreamResult:
    result = StreamResult(
        platform=platform,
        planned_sec=int(minutes * 60),
        credential_family=credential_family,
    )
    site = site_registry.get(platform)
    if site is None:
        result.status = "not_implemented"
        result.reason = "注册表里没有适配器"
        return result

    rooms = await _discover_rooms(platform)
    if not rooms:
        result.status = "no_live_room"
        result.reason = "当前没有在播房间（发现逻辑返回空）"
        return result
    result.discover_candidates = len(rooms)
    # 首条主播下播 / 风控时继续试下一条，别把整场判成 no_live_room。
    room, play, note = await resolve_first_playable(
        site, rooms, credential_family=credential_family
    )
    if not room:
        result.status = "resolve_failed" if "解析全失败" in note else "no_live_room"
        result.reason = note
        return result
    result.room_candidate_index = rooms.index(room)
    result.room_ref = room_ref(platform, room)

    # 与生产同一个口径：从第 0 条起，断了按健康度选下一条。
    line_health: Dict[str, LineHealth] = {}
    line_index = 0
    line = play.line_at(line_index)
    if line is None:
        result.status = "resolve_failed"
        result.reason = "适配器返回空线路"
        return result

    result.protocol = line.protocol
    result.quality_id = play.applied_quality_id
    result.quality_label = line.quality_label
    result.quality_unconfirmed = bool(play.quality_unconfirmed)
    result.cdn_host = cdn_host_of(line.url)
    result.cdn_hosts = [result.cdn_host]
    result.lines_total = len(play.lines)

    platform_dir = workdir / run_id / f"{platform}_{result.room_ref}"
    segment_dir = platform_dir / "segments"
    segment_dir.mkdir(parents=True, exist_ok=True)
    output = platform_dir / "final.mp4"

    recorder = LiveRecorder()
    executable = recorder.executable()

    started = time.monotonic()
    deadline = started + minutes * 60
    arrivals: List[Tuple[float, int]] = []
    seen: set = set()
    statuses: List[str] = []
    rate_samples: List[Tuple[float, int]] = [(0.0, 0)]
    raw_log: List[str] = []

    watch_tasks = [
        asyncio.create_task(_watch_status(site, room, status_interval, deadline, statuses)),
        asyncio.create_task(
            _watch_rate(segment_dir, sample_interval, deadline, started, rate_samples)
        ),
    ]

    # 与生产同口径：403 这类「签名过期」靠**重新解析线路**恢复，不是拿旧地址重试。
    # 分类器用生产那一个（live_errors.primary），阈值用同一个设置项，不另立标准。
    max_reconnect = int(live_settings.get().get("reconnect_max") or 0)
    # streak 是预算计数器（跑满一段会清零），reconnects 是「一共重连了几次」。
    # 混用一个变量会出现「报告写重连 1 次、实际发生过 3 次」这种自相矛盾。
    streak = 0
    reconnects = 0
    reconnect_kinds: List[str] = []
    exit_codes: List[int] = []
    last_failure = ""
    # 这次长跑的看门狗阈值按命令行分片时长缩放，与生产同一个函数。
    # 不读模块级 STALL_KILL_SEC：那是默认分片时长的值，--segment-seconds
    # 一改就会拿旧阈值去卡新分片，误杀或迟钝。
    stall_kill_sec = stall_timeout(segment_seconds)

    while True:
        current = play.line_at(line_index)
        if current is None:
            last_failure = "重新解析后没有可用线路"
            break
        argv = build_segment_argv(
            executable,
            current,
            segment_dir,
            segment_seconds,
            start_number=next_segment_number(segment_dir),
        )
        # 这一轮开跑前已经见过的分片数：重连预算要不要清零，看的是「这一轮」
        # 产出了多少，不看累计——跑了一小时的会话不该被几次正常断流耗光资格。
        attempt_seen_before = len(seen)
        process = await recorder.spawn(argv, platform_dir)
        log_task = asyncio.create_task(_drain(process.stderr))
        stop_reason = "deadline"
        # 无数据看门狗：进程活着但不再落新分片，`returncode` 永远是 None，
        # 循环就只会一路空转到 deadline——把「卡死」伪装成「跑到点了」。
        last_progress = time.monotonic()
        while True:
            now = time.monotonic()
            if now >= deadline:
                break
            if process.returncode is not None:
                stop_reason = "exited"
                break
            moved = False
            for index, _size in ready_segments(segment_dir):
                if index not in seen:
                    seen.add(index)
                    arrivals.append((time.monotonic(), index))
                    moved = True
            if moved:
                last_progress = now
            elif now - last_progress >= stall_kill_sec:
                stop_reason = "stalled"
                result.stall_kills += 1
                break
            await asyncio.sleep(1.0)

        if process.returncode is None:
            # 到点了还活着：是本工具叫停的，不是它自己挂的
            if stop_reason == "deadline":
                result.stopped_by_soak = True
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), STOP_GRACE)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        exit_codes.append(process.returncode)
        log = await log_task
        if log:
            raw_log.extend(log)

        if stop_reason == "deadline":
            break
        failure = classify_log("\n".join(log)) if log else None
        # 看门狗踢掉的进程 stderr 往往是空的（它没报错也没退出），
        # 所以「可重连」不能只看日志分类。
        stalled = stop_reason == "stalled"
        # 干净 EOF（rc=0、stderr 无错）分不清「主播下播」和「CDN 掐了这条流」。
        # 只能回查房间：还挂着在播就是对端关流，该重连。2026-11-11 斗鱼这一轮
        # 就是这样——5 分 07 秒 rc=0 自退，房间 410 万在线仍在播。
        closed_while_live = False
        if failure is None and not stalled:
            closed_while_live = await _room_still_live(site, room)
        produced = len(seen) - attempt_seen_before
        retryable, kind = retry_decision(stalled, closed_while_live, failure)
        # 与生产同口径：先安稳跑满一段再断的不算「连续失败」。清零要在判断
        # 预算**之前**——放进 if 里，预算刚好用尽那一刻就再也进不来了。
        if retryable and produced >= PRODUCTIVE_RESET_SEGMENTS:
            streak = 0
        if retryable and streak < max_reconnect:
            streak += 1
            reconnects += 1
            reconnect_kinds.append(kind)
            try:
                play = await asyncio.wait_for(
                    play_info_call(site, room, credential_family), RESOLVE_TIMEOUT
                )
            except Exception as error:  # noqa: BLE001  重连也要如实记原因
                last_failure = f"重连解析失败 {type(error).__name__}"
                break
            # 与生产同一条口径：4xx 是凭据问题（重取签名就能好）留在原线，
            # 连不上/断流/卡死才按健康度换线；跑满一段的线清掉连续失败。
            signature_expired = failure is not None and failure.refresh_lease
            note_line_outcome(
                line_health,
                current,
                retryable=retryable,
                productive=produced >= PRODUCTIVE_RESET_SEGMENTS,
                signature_expired=signature_expired,
            )
            line_index = choose_line_index(
                play.lines,
                line_health,
                line_index,
                avoid_current=not signature_expired,
            )
            fresh = play.line_at(line_index)
            host = cdn_host_of(fresh.url) if fresh is not None else ""
            if host and host not in result.cdn_hosts:
                result.cdn_hosts.append(host)
            continue
        last_failure = (
            "卡死（进程活着但不再落新分片）" if stalled
            else (
                "对端关流但房间仍在播（重连次数用尽）" if closed_while_live
                else (failure.kind if failure is not None else "流提前结束（无可分类日志）")
            )
        )
        break

    for task in watch_tasks:
        task.cancel()
    await asyncio.gather(*watch_tasks, return_exceptions=True)

    for index, _size in ready_segments(segment_dir):
        if index not in seen:
            seen.add(index)
            arrivals.append((time.monotonic(), index))

    result.segments = len(seen)
    result.line_health = {
        fp: {"failures": health.failures, "successes": health.successes}
        for fp, health in line_health.items()
    }
    result.reconnects = reconnects
    result.reconnect_kinds = reconnect_kinds
    result.ffmpeg_exit = exit_codes[-1] if exit_codes else None
    result.log = sanitize_lines(raw_log)
    result.wall_sec = time.monotonic() - started
    if arrivals:
        ordered = sorted(arrivals)
        result.first_data_sec = round(ordered[0][0] - started, 1)
        # 覆盖率按墙钟：最后一片到达 - 开录。PTS 跳变不影响这个数。
        result.coverage_sec = round(ordered[-1][0] - started, 1)
    result.gap_stats = summarize_gaps(arrival_gaps(arrivals, started), segment_seconds)
    rate_samples.append((result.wall_sec, sum(size for _index, size in ready_segments(segment_dir))))
    result.rates = rate_curve(rate_samples)

    merged = False
    if result.segments > 0:
        merged = await recorder.merge(segment_dir, output)
    if merged and output.exists():
        result.mp4_bytes = output.stat().st_size
        result.probe = await _probe_file(output)

    ended = STATUS_OFFLINE in statuses
    result.verdict = judge(
        result.coverage_sec,
        float(result.planned_sec),
        int(result.gap_stats.get("stall_count") or 0),
        readable=bool(result.probe.get("duration_sec")),
        status_ended=ended,
        interruptions=reconnects,
    )
    result.status = "recorded" if result.segments else "no_segment"
    # 关掉轮询就如实写 not_polled，不能拿 unknown 冒充「查了但不知道」
    result.room_status_seen = list(statuses) if status_interval > 0 else ["not_polled"]

    # 备线抽检：主线之外再验 1~2 条，回答「换线还能不能出流」
    if secondary_lines > 0 and len(play.lines) > 1:
        for offset in range(1, min(secondary_lines, len(play.lines) - 1) + 1):
            extra = play.line_at(offset)
            if extra is None:
                continue
            check = await _check_line(extra.url, extra.headers or {})
            check.update(
                {
                    "protocol": extra.protocol,
                    "quality_id": extra.quality_id,
                    "cdn_host": cdn_host_of(extra.url),
                }
            )
            result.line_checks.append(check)
            result.lines_checked += 1
            result.lines_ok += 1 if check.get("ok") else 0

    if not result.reason:
        if result.verdict == "ended":
            result.reason = "录制期间平台侧关播"
        elif result.verdict != "pass" and last_failure:
            result.reason = f"断流原因：{last_failure}"
        elif reconnects:
            result.reason = (
                f"重连 {reconnects} 次（{summarize_reconnect_kinds(reconnect_kinds)}）"
            )
    return result


async def _watch_status(
    site: Any, room: str, interval: float, deadline: float, statuses: List[str]
) -> None:
    """录制全程轮询房间状态，只记**变化**：这是「关播↔开播翻转」的证据。"""
    if interval <= 0:
        return
    next_at = time.monotonic() + min(interval, 20.0)
    while time.monotonic() < deadline:
        await asyncio.sleep(max(0.0, next_at - time.monotonic()))
        next_at = time.monotonic() + interval
        if time.monotonic() >= deadline:
            return
        try:
            detail = await asyncio.wait_for(site.get_room_detail(room), 20)
        except Exception:  # noqa: BLE001  状态查询失败不打断录制
            continue
        if not statuses or statuses[-1] != detail.status:
            statuses.append(detail.status)


async def _watch_rate(
    segment_dir: Path,
    interval: float,
    deadline: float,
    started: float,
    samples: List[Tuple[float, int]],
) -> None:
    """定时记一次累计字节，收尾时算成每段速率曲线。"""
    if interval <= 0:
        return
    while time.monotonic() < deadline:
        await asyncio.sleep(interval)
        if time.monotonic() >= deadline:
            return
        samples.append(
            (time.monotonic() - started, sum(size for _index, size in ready_segments(segment_dir)))
        )


async def _drain(stream: Any) -> List[str]:
    """把 ffmpeg 的 stderr 全部读掉（不读会堵住子进程）。"""
    if stream is None:
        return []
    chunks: List[bytes] = []
    while True:
        piece = await stream.readline()
        if not piece:
            break
        chunks.append(piece)
    return [line.decode("utf-8", "replace") for line in chunks]


async def run_soak(
    platforms: List[str],
    minutes: float,
    concurrency: int,
    workdir: Path,
    segment_seconds: int,
    status_interval: float,
    secondary_lines: int,
    sample_interval: float = 30.0,
    run_id: str = "run",
    on_result: Optional[Any] = None,
    credential_family: str = CREDENTIAL_DEFAULT,
) -> List[StreamResult]:
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def worker(platform: str) -> StreamResult:
        async with semaphore:
            try:
                result = await soak_one(
                    platform,
                    minutes,
                    workdir,
                    segment_seconds,
                    status_interval,
                    secondary_lines,
                    sample_interval,
                    run_id,
                    credential_family,
                )
            except Exception as error:  # noqa: BLE001  单家炸掉不影响其它家
                result = StreamResult(
                    platform=platform, status="error", reason=f"{type(error).__name__}: {error}"
                )
            # 边跑边交卷：2 小时的批次不能等全跑完才落盘
            if on_result is not None:
                on_result(result)
            return result

    return list(await asyncio.gather(*(worker(platform) for platform in platforms)))


def print_row(item: StreamResult) -> None:
    probe = item.probe or {}
    print(
        f"  [{item.verdict.upper():<8}] {item.platform:<12} {item.status:<14} "
        f"seg={item.segments:<4} cover={item.coverage_sec}/{item.planned_sec}s "
        f"dur={probe.get('duration_sec', 0):<7} first={item.first_data_sec} "
        f"max_gap={item.gap_stats.get('max_gap_sec', '-')} "
        f"stalls={item.gap_stats.get('stall_count', 0)} recon={item.reconnects} "
        f"kills={item.stall_kills} "
        f"lines={item.lines_ok}/{item.lines_checked} "
        f"mbps={round((probe.get('bit_rate_kbps') or 0) / 1000, 2)}",
        flush=True,
    )
    if item.reason:
        print(f"           reason: {item.reason}", flush=True)


# ---------------------------------------------------------------- CLI


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="直播长跑 + 并发录制验收（真实网络，报告脱敏）")
    parser.add_argument("--platforms", help="逗号分隔；默认全部已注册平台")
    parser.add_argument("--minutes", type=float, default=30.0, help="每路录制时长（分钟）")
    parser.add_argument("--concurrency", type=int, default=4, help="同时录制路数")
    parser.add_argument("--segment-seconds", type=int, default=SEGMENT_SECONDS)
    parser.add_argument("--status-interval", type=float, default=60.0, help="房间状态轮询间隔；0 关掉")
    parser.add_argument("--secondary-lines", type=int, default=2, help="主线之外再抽检几条线路")
    parser.add_argument("--sample-interval", type=float, default=30.0, help="速率采样间隔；0 关掉")
    parser.add_argument("--run-id", default="", help="本次运行目录名；默认按时间戳")
    parser.add_argument("--workdir", default=str(DEFAULT_WORKDIR))
    parser.add_argument("--out", default=str(DEFAULT_REPORT))
    parser.add_argument("--min-free-gb", type=float, default=6.0, help="低于这个剩余空间就拒绝开跑")
    parser.add_argument(
        "--credential-family",
        choices=[CREDENTIAL_DEFAULT, CREDENTIAL_NATIVE],
        default=CREDENTIAL_DEFAULT,
        help="默认空串走各平台自己的线路；native 走虎牙 WUP 凭据（只用于取证对照，不能长录，见 §34.7）",
    )
    args = parser.parse_args(argv)

    if args.platforms:
        platforms = [item.strip() for item in args.platforms.split(",") if item.strip()]
    else:
        platforms = list(P0_MEDIA_FIRST_BYTE)
    unknown = [item for item in platforms if item not in PLATFORM_NAMES]
    if unknown:
        print(f"未知平台: {','.join(unknown)}")
        return 2

    # ffmpeg 的 cwd 是每路的 platform_dir（LiveRecorder.spawn），分片路径若是
    # 相对路径会被解析到 platform_dir 底下，直接 "No such file or directory"。
    # 默认 workdir 本来就是绝对路径，只有命令行传相对路径才会踩到，统一 resolve。
    workdir = Path(args.workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    # 每次运行独立目录：不删旧数据，批次之间也不会互相覆盖分片序号
    run_id = args.run_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    free_gb = shutil.disk_usage(workdir).free / 1024 / 1024 / 1024
    if free_gb < args.min_free_gb:
        print(f"剩余空间 {free_gb:.1f} GB < {args.min_free_gb} GB，拒绝开跑")
        return 2

    print(
        f"长跑验收 platforms={len(platforms)} minutes={args.minutes} "
        f"concurrency={args.concurrency} segment={args.segment_seconds}s free={free_gb:.1f}GB"
    )
    started = time.monotonic()
    finished: List[StreamResult] = []
    progress_path = Path(args.out).with_suffix(".progress.json")

    def on_result(item: StreamResult) -> None:
        finished.append(item)
        print_row(item)
        # 每交一份卷就落一次盘：2 小时的批次中途断了也要留下已完成的部分
        partial = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "mode": "soak-partial",
            "params": {
                "platforms": platforms,
                "minutes": args.minutes,
                "concurrency": args.concurrency,
            },
            "summary": {
                "done": len(finished),
                "total": len(platforms),
                "verdicts": _bucket(finished),
            },
            "streams": [entry.to_dict() for entry in finished],
        }
        try:
            redact_report(partial)
        except ValueError as error:
            print(f"进度落盘被脱敏闸门拦下: {error}", flush=True)
            return
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        progress_path.write_text(json.dumps(partial, ensure_ascii=False, indent=2), encoding="utf-8")

    results = asyncio.run(
        run_soak(
            platforms,
            args.minutes,
            args.concurrency,
            workdir,
            args.segment_seconds,
            args.status_interval,
            args.secondary_lines,
            args.sample_interval,
            run_id,
            on_result,
            args.credential_family,
        )
    )
    elapsed = time.monotonic() - started

    buckets = _bucket(results)
    total_bytes = sum(item.mp4_bytes for item in results)
    report: Dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "soak",
        "params": {
            "platforms": platforms,
            "minutes": args.minutes,
            "concurrency": args.concurrency,
            "segment_seconds": args.segment_seconds,
            "credential_family": args.credential_family,
            "stall_kill_sec": stall_timeout(args.segment_seconds),
            "status_interval": args.status_interval,
            "secondary_lines": args.secondary_lines,
            "sample_interval": args.sample_interval,
        },
        "summary": {
            "total": len(results),
            "verdicts": buckets,
            "wall_sec": round(elapsed, 1),
            "recorded_bytes": total_bytes,
            "lines_ok": sum(item.lines_ok for item in results),
            "lines_checked": sum(item.lines_checked for item in results),
        },
        "streams": [item.to_dict() for item in results],
        "redaction": {
            "play_url": "removed",
            "headers": "removed",
            "cookies": "removed",
            "room_id": "sha256 short ref",
        },
        "limitations": [
            "分片到达节奏是「卡没卡」的代理指标，不是逐帧完整性校验",
            "并发路数受本机带宽与磁盘写入限制，结果不外推到别的机器",
            "备线抽检只读 64 KB，证明「能出流」，不证明「能连续录」",
        ],
    }
    # 命中 URL / cookie 痕迹会在这里抛错，宁可不写报告也不落盘
    redact_report(report)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告: {out_path}  verdicts={buckets}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
