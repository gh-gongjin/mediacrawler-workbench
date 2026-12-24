# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""录制会话调度与录制器（docs/10 §2.4 / §7 / §8 / §9 P1）。

三件事：

1. **配额调度**：``max_concurrency`` 生效，超出排队；改配额时**不打断在跑会话**
   （§14-13），调小后标记 ``over_quota``、期间不派新任务，等在跑的自然结束后收敛；
   ``resolving`` 起就占槽，终态才释放。
2. **状态机**：``queued → resolving → starting → live → ending → completed``，
   异常 ``reconnecting`` / ``failed`` / ``canceled``。失败不改写成「未开播」。
3. **录制**：全链路 ``-c copy``、argv list（不拼 shell）、分段落盘、关播 concat 定稿；
   ``record_max_gb`` 兜住磁盘；ffmpeg 失败按 ``live_errors`` 分类决定重连 / 刷新租约。
4. **只看不录（默认）**：同一路 ffmpeg 继续切片供本地 HLS 播放，但分片只做环形缓冲
   （留最新若干片、边播边删），结束 ``watched``：不 concat、不写 records、不进素材库、
   清掉自己的分片目录。**省磁盘与素材库，不省 CPU**。要录必须显式 ``record=True``。

平台差异不在本模块：适配器从 ``registry`` 取，本文件不写任何按平台 id 的分支。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from . import live_settings
from .live_errors import primary as classify_log
from .live_relay import relay as live_relay
from .live_sites import registry
from .live_sites import quality_label
from .live_sites.base import LiveLine, pick_headers
from .live_sites.base import STATUS_LIVE as ROOM_LIVE
from .live_sites.errors import SiteError, public_payload

# ---- 状态常量（§7）
STATUS_QUEUED = "queued"
STATUS_RESOLVING = "resolving"
STATUS_STARTING = "starting"
STATUS_LIVE = "live"
STATUS_RECONNECTING = "reconnecting"
STATUS_ENDING = "ending"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELED = "canceled"
STATUS_EXPIRED = "expired"
# 只看不录的终态：没有成品、也不是失败。单独一个状态，避免「今日录制」把
# 纯观看算成录成了片子（页面统计与素材库都按这个区分）。
STATUS_WATCHED = "watched"

ACTIVE_STATES = frozenset(
    {STATUS_RESOLVING, STATUS_STARTING, STATUS_LIVE, STATUS_RECONNECTING}
)
QUEUE_STATES = frozenset({STATUS_QUEUED})
TERMINAL_STATES = frozenset(
    {STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELED, STATUS_EXPIRED, STATUS_WATCHED}
)

# 失败/结束码（给页面用，不含签名与 URL）
REASON_QUEUE_FULL = "queue_full"
REASON_ALREADY_RUNNING = "already_running"
REASON_PLATFORM_NOT_IMPLEMENTED = "platform_not_implemented"
REASON_DISK_LIMIT = "disk_limit_reached"
REASON_RESTART = "process_restart"
REASON_STOPPED = "stopped_by_user"
REASON_NO_LINE = "no_playable_line"
# 进程活着但一个字都不往盘上写：ffmpeg 自己不会退出，重连也就永远不会触发。
# 05 分钟长跑里微博就是这么卡了 104 s 而 ffmpeg 依然「正常」的。
REASON_STALLED = "stalled_no_data"
# 干净 EOF：ffmpeg rc=0、stderr 一个字都没有，但对端关流时主播还在播。
# 这一态与「主播下播」在日志层面完全一样，只能回查房间状态区分。
# 2026-11-11 斗鱼真机：5 分 07 秒 rc=0 自行退出，同一时刻该房间 410 万在线
# 仍在挂在播——不区分就会把「还在播」记成「录完了」，录制到此为止。
REASON_UPSTREAM_CLOSED = "upstream_closed"
# 会话中换清晰度：不是失败、不是断流，是**我们自己**把 ffmpeg 停掉重解析。
# 单独一个哨兵值，主流程据此走「不花重连预算、不换线路、同一分片目录续号」
# 的重入路径——混进 stalled / upstream_closed 会被算成一次异常断流。
REASON_QUALITY_SWITCH = "quality_switch"

# 分片时长决定「起播要等多久」；4 秒是实测过能稳定切片的档位（P2 实验）。
SEGMENT_SECONDS = 4
# 重连预算按**连续失败**算：一次重连前已经安稳录满这么久（默认 60 秒，
# 按分片时长折算），就说明这条会话是健康的、这次断开是「跑到一半被掐」，
# 不从 0 数起的话一小时的长会话会被三四次正常断流把预算耗光。
# 下限 3 片，避免分片时长调大后把「跑了 8 秒就断」也算成有产出。
PRODUCTIVE_RESET_SECONDS = 60.0
PRODUCTIVE_RESET_SEGMENTS = max(3, int(PRODUCTIVE_RESET_SECONDS / SEGMENT_SECONDS))
# 播放列表滑窗保留的分片数：窗口太小播放器容易追不上，太大则回看占带宽。
PLAYLIST_WINDOW = 6

# 成品最小体积：concat 失败时 ffmpeg 仍会留下一个 8 字节的空 mp4，
# 只看「文件存在」会把它当成品写进素材库（真实发生过）。
MIN_MEDIA_BYTES = 1024

# 只看不录的环形缓冲：ffmpeg 必须继续切片（播放列表就是从分片长出来的），
# 所以「不录」不是不起进程，而是**不给分片留全量**——只留最新若干片，
# 更早的边播边删。保留数必须大于播放列表窗口，否则播放器会请求到已删分片。
WATCH_KEEP_SEGMENTS = PLAYLIST_WINDOW + 3
# 回收节奏：一个分片 4 秒，2 秒扫一次盘足够跟得上，又不会让目录频繁抖动。
WATCH_RECLAIM_INTERVAL = 2.0

# 结束清理失败（Windows 上播放器还占着句柄）后的重试节奏：总量约 3.5 分钟。
# 覆盖「暂停后播放器仍握着最后几片」的常见情形；再失败就交给启动清扫，
# 不无限重试把任务表一直撑住。
CLEANUP_RETRY_DELAYS = (2.0, 5.0, 10.0, 30.0, 60.0, 120.0)

# 启动清扫只动「够旧」的目录：两个实例共用同一数据目录时，
# 另一实例刚建的分片目录不能当成残留删掉。
ORPHAN_MIN_AGE_SECONDS = 120.0

# 环形缓冲的可配上限（秒）：240 秒 ≈ 6 Mbps 下 180 MB/路，再大就不像临时缓冲了。
WATCH_BUFFER_MAX_SECONDS = 240

# 只认 ffmpeg 自己的分片命名。清理与回收都按这个形态逐个删，
# **不按通配符批量删目录内容**（宁可不删，也不误删别人的文件）。
_SEGMENT_NAME_RE = re.compile(r"^seg_\d{5}\.ts$")
_WATCH_RESIDUE_NAMES = frozenset({"index.m3u8", "concat.txt"})

# 无数据看门狗：分片 4 秒一片，健康流每 4 秒左右必出新片。连续 15 个分片周期
# **既没有新分片、最新分片也不再增长**，才判卡死——这个阈值给足了
# 起播缓冲与 CDN 抖动（实测起播最慢 8 秒），又能在 1 分钟内发现真卡死。
# 判卡死后由会话自己 terminate 进程：目的不是「杀掉」，而是让既有的
# 重连/换线回路有机会跑起来（进程活着时它永远不会触发）。
#
# 阈值**不写死秒数**：分片时长是唯一的输入，改 SEGMENT_SECONDS 自动缩放。
# §32.8 曾把它记成「改分片时长要手动同步 STALL_TIMEOUT」的欠账，那样迟早漏改；
# 验收工具也调同一个 stall_timeout()，两边不会漂。
STALL_SEGMENTS = 15


def stall_timeout(segment_seconds: float) -> float:
    """连续 ``STALL_SEGMENTS`` 个分片周期无进展 → 判卡死的秒数。

    4 s × 15 = 60 s 是 W13 真机定下的口径；改成 2 s / 10 s 分片时自动变成
    30 s / 150 s。零或负分片时长没有物理意义，直接拒绝而不是静默兜底。
    """
    seconds = float(segment_seconds)
    if seconds <= 0:
        raise ValueError("segment_seconds must be positive")
    return seconds * STALL_SEGMENTS


STALL_TIMEOUT = stall_timeout(SEGMENT_SECONDS)
STALL_POLL_INTERVAL = 5.0

# ------------------------------------------------------------------ 线路健康度
# §32.8 的欠账：游标只做 (i+1) % n，一条长期坏的线每轮重连仍会被轮到一次。
# 统计只在**本次会话进程内**保留：重启收编时重新观察，和 reconnect_streak
# 一样，不假装记得上一场的事。
LINE_FUSE_FAILURES = 2


@dataclass
class LineHealth:
    """一条线路在本场会话里的连续证据（不落盘、不含地址）。"""

    failures: int = 0
    successes: int = 0

    @property
    def fused(self) -> bool:
        return self.failures >= LINE_FUSE_FAILURES

    def note_failure(self) -> "LineHealth":
        return LineHealth(failures=self.failures + 1, successes=self.successes)

    def reset_failures(self) -> "LineHealth":
        """安稳跑满一段：线路能用，连续失败清零，成功次数留作观测。"""
        return LineHealth(failures=0, successes=self.successes + 1)


def line_fingerprint(line: LiveLine) -> str:
    """跨重连稳定的线路标识：协议 + CDN 主机 + 档位，哈希后**不含 URL 明文**。

    线路每次重连都会重新解析、顺序和数量都可能变，按下标记健康度会串线；
    按完整 URL 记又会因为签名参数每次都变而永远统计不到，还会把凭据带进
    内存统计。取 host 是「哪条 CDN 线」的最小充分标识，哈希是为了不落明文。
    """
    try:
        host = (urlsplit(str(line.url or "")).hostname or "").lower()
    except ValueError:
        host = ""
    raw = f"{getattr(line, 'protocol', '')}|{host}|{getattr(line, 'quality_id', '')}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:12]


def _health_of(health: Mapping[str, Any], line: LiveLine) -> LineHealth:
    value = health.get(line_fingerprint(line)) if isinstance(health, Mapping) else None
    return value if isinstance(value, LineHealth) else LineHealth()


def choose_line_index(
    lines: Sequence[LiveLine],
    health: Mapping[str, Any],
    current: int,
    *,
    avoid_current: bool = True,
) -> int:
    """重连时选下一条线：跳过被熔断的，其次挑连续失败最少的。

    不变量（§32.3 一条都不能破）：空/单线/越界一律回绕到 0，不判「无线路」；
    全部候选都被熔断时自动解封，回退成普通轮转——那说明是整场网络不好，
    不是某条线坏了；``avoid_current=False`` 用于 4xx 签名类失败，重取签名
    就能好，留在原线。健康度为空时，结果与旧的 ``(i+1) % n`` 完全一致。
    """
    total = len(lines)
    if total <= 1:
        return 0
    if current < 0 or current >= total:
        current = 0
    if not avoid_current:
        return current
    # 从「下一条」起按环形距离排；同分时 min 取第一个，行为与纯轮转一致。
    # 打分先看「这条线跑满过几段」，再看连续失败：曾经很稳但现在连断的线，
    # 靠 successes 会重新排到前面，所以必须先用 fused 把它挡掉——熔断不是
    # 打分的重复，W15 变异电池 M35 就是靠这个差异抓出来的。
    order = [(current + step) % total for step in range(1, total)]
    usable = [i for i in order if not _health_of(health, lines[i]).fused]
    if not usable:
        usable = order
    return min(
        usable,
        key=lambda i: (
            -_health_of(health, lines[i]).successes,
            _health_of(health, lines[i]).failures,
        ),
    )


def note_line_outcome(
    health: Dict[str, LineHealth],
    line: LiveLine,
    *,
    retryable: bool,
    productive: bool,
    signature_expired: bool,
) -> None:
    """把本轮结果记进健康度（原地更新）。生产与验收工具都调这一个函数。

    - 不可重连（用户停止 / 真下播 / 预算用尽）：不是线路问题，不记；
    - 4xx 签名类失败：重取签名就能好，既不记失败也不换线；
    - 安稳跑满一段：线路能用，连续失败清零；
    - 其余可重连失败：记一次线路级失败，累计到阈值由选线函数熔断。
    """
    if not retryable or signature_expired:
        return
    fp = line_fingerprint(line)
    old = health.get(fp)
    if not isinstance(old, LineHealth):
        old = LineHealth()
    health[fp] = old.reset_failures() if productive else old.note_failure()


# 干净 EOF 后的状态回查是这个状态机里唯一「一次网络请求决定往哪走」的地方：
# 卡住就等于会话永远停在 live。给它一个硬上限，超时按「不知道」处理。
STATUS_PROBE_TIMEOUT = 15.0


def is_usable_media(path: Optional[Path]) -> bool:
    """成品必须真有内容；空壳 mp4 一律不算落盘。"""
    if path is None:
        return False
    try:
        return path.is_file() and path.stat().st_size >= MIN_MEDIA_BYTES
    except OSError:
        return False


def segment_files(segment_dir: Path) -> List[Path]:
    """目录里的 ffmpeg 分片，按序号升序；外来文件一律不列。"""
    try:
        items = list(Path(segment_dir).glob("seg_*.ts"))
    except OSError:
        return []
    return sorted((path for path in items if _SEGMENT_NAME_RE.match(path.name)), key=lambda p: p.name)


def next_segment_number(segment_dir: Path) -> int:
    """下一个分片序号 = 现有最大序号 + 1。

    不能用「有几个分片」来推：只看不录会边播边删，目录里剩 9 片但序号已经到 47，
    按数量续号会让 ffmpeg 从 ``seg_00009`` 重写，播放列表的
    ``EXT-X-MEDIA-SEQUENCE`` 会倒退，播放器直接卡死。
    """
    highest = -1
    for path in segment_files(segment_dir):
        try:
            highest = max(highest, int(path.stem.split("_")[1]))
        except (IndexError, ValueError):
            continue
    return highest + 1


def segment_progress(segment_dir: Path) -> Tuple[int, int]:
    """推进信号：``(最大分片序号, 最新分片的字节数)``。

    不能用「分片数量」当进度：只看不录会边播边删，片数长期钉在保留数上；
    最大序号与最新分片的字节数才是单调递增的真实进展。两段都没动，
    才说明 ffmpeg 虽然活着但一个字节都没再拿到。
    """
    files = segment_files(segment_dir)
    if not files:
        return (-1, 0)
    newest = files[-1]
    try:
        size = newest.stat().st_size
    except OSError:
        size = 0
    try:
        index = int(newest.stem.split("_")[1])
    except (IndexError, ValueError):
        index = -1
    return (index, size)


def reclaim_watch_segments(segment_dir: Path, keep: int = WATCH_KEEP_SEGMENTS) -> int:
    """只看不录的环形缓冲：只留最新 ``keep`` 片，更早的删掉，返回删除数。

    只删 ``seg_%05d.ts``：不碰正在写的列表、不碰任何别的文件；
    删失败（Windows 上播放器还占着句柄）就留到下一轮，不抛错打断会话。
    """
    files = segment_files(segment_dir)
    budget = max(1, int(keep))
    if len(files) <= budget:
        return 0
    removed = 0
    for path in files[:-budget]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def clear_watch_dir(segment_dir: Path) -> int:
    """只看不录收尾：删掉本会话的分片与播放列表，不留观看残留。

    逐文件按白名单删除再 ``rmdir``，不做递归删除——路径来自记录，
    宁可少删也不能因为一个坏记录把别的目录清掉。

    返回**没删掉的目标文件数**：Windows 上播放器还握着句柄时 ``unlink`` 会失败，
    调用方据此决定要不要排一次延迟重试；返回 0 才算真清干净。
    """
    root = Path(segment_dir)
    try:
        children = list(root.iterdir())
    except OSError:
        return 0
    residual = 0
    for child in children:
        if not (_SEGMENT_NAME_RE.match(child.name) or child.name in _WATCH_RESIDUE_NAMES):
            continue
        try:
            child.unlink()
        except OSError:
            residual += 1
    if residual == 0:
        try:
            root.rmdir()
        except OSError:
            pass
    return residual


def sweep_orphan_segment_dirs(
    root: Path,
    keep_sids: Any = (),
    min_age_seconds: float = ORPHAN_MIN_AGE_SECONDS,
    now: Any = None,
) -> Tuple[int, int]:
    """启动兜底清扫：回收不属于任何「要保留」会话的分片目录。

    只处理 ``live_segments`` 的**直接子目录**，且目录必须够旧（默认 2 分钟），
    避免把另一实例正在写的目录当残留。

    ``keep_sids`` 里的目录整目录跳过：录制会话的分片是合流失败时唯一的素材，
    宁可留着让人手工救，也不能被清扫顺手删掉。观看残留与无主目录才回收。
    返回 ``(清掉的目录数, 回收的字节数)``。
    """
    base_path = Path(root)
    try:
        children = list(base_path.iterdir())
    except OSError:
        return (0, 0)
    keep = {str(item) for item in keep_sids}
    clock = now or time.time
    removed = 0
    freed = 0
    for child in children:
        try:
            if not child.is_dir() or child.name in keep:
                continue
            if clock() - child.stat().st_mtime < float(min_age_seconds):
                continue
        except OSError:
            continue
        size = 0
        for path in child.glob("*"):
            try:
                size += path.stat().st_size
            except OSError:
                continue
        residual = clear_watch_dir(child)
        # 有文件没删掉（句柄占用 / 外来文件）就整目录留着，下一轮再来
        if residual == 0 and not child.exists():
            removed += 1
            freed += size
    return (removed, freed)


def watch_keep_segments(settings: Dict[str, Any] | None = None) -> int:
    """环形缓冲保留的分片数：设置按秒给，换算成片，且不低于播放列表窗口。

    保留数必须大于 ``PLAYLIST_WINDOW``，否则播放器会请求到已删分片；
    下限因此是窗口 + 1，上限由 ``WATCH_BUFFER_MAX_SECONDS`` 兜住。
    """
    data = settings or {}
    try:
        seconds = float(data.get("watch_buffer_seconds") or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    if seconds <= 0:
        return WATCH_KEEP_SEGMENTS
    seconds = min(seconds, WATCH_BUFFER_MAX_SECONDS)
    return max(PLAYLIST_WINDOW + 1, int(seconds // SEGMENT_SECONDS))


# ------------------------------------------------------------------ 数据模型


@dataclass
class LiveSessionRecord:
    sid: str
    # room_key 是 live_state 的内部 id（幂等/去重/前端匹配用）；
    # room_id 是**平台房间号**，只有它才能发给适配器、进素材去重 key。
    # 两者混用会让适配器拿内部 uuid 去请求平台接口（真实踩过：B站返回 -400）。
    room_key: str
    room_id: str
    platform: str
    status: str = STATUS_QUEUED
    # False = 只看不录（**默认**）：仍然拉流切片供本地 HLS 播放，但分片只做
    # 环形缓冲、结束不 concat、不写 records、不进素材库。True 才是录制。
    record: bool = False
    # 会话中途从「只看不录」补录的时间点；0 = 全程按起播时的开关走。
    # 页面要据此说明「补录从这一刻起」，不能假装前面没保留的那段也录到了。
    record_upgraded_at: float = 0.0
    # 升级那一刻环形缓冲里还剩多少秒可用画面：成品实际比「从升级起」更长，
    # 页面按这个数如实说明，不夸大成「整场都录到了」。
    preroll_seconds: float = 0.0
    # True = 这条会话由巡检调度自动起的（房间开了「开播自动录」）。
    # 关播时只允许停自己起的会话：用户手动开的会话不能被巡检顺手停掉。
    auto: bool = False
    title: str = ""
    anchor_id: str = ""
    anchor_name: str = ""
    protocol: str = ""
    quality_id: str = ""
    applied_quality_id: str = ""
    applied_quality_label: str = ""
    quality_unconfirmed: bool = False
    reason: str = ""
    error_code: str = ""
    created_at: float = 0.0
    started_at: float = 0.0
    ended_at: float = 0.0
    wall_seconds: float = 0.0
    bytes: int = 0
    segments: int = 0
    segment_dir: str = ""
    merged_path: str = ""
    reconnects: int = 0
    # 重连预算的计数器：只数**连续**失败，跑满一段再断的会清零（见
    # PRODUCTIVE_RESET_SEGMENTS）。与 reconnects 分开是因为 reconnects 是
    # 「这场一共重连了几次」（页面直接显示），清过一次之后再拿它当预算用，
    # 页面上的数字就会比实际发生过的少。重启收编时**不还原**：进程重启本身
    # 就是一次中断，连续计数从 0 起算才对。
    reconnect_streak: int = 0
    # 线路游标：最近一次解析出的线路里，当前用的是第几条。重连时往后挪一格，
    # 让「第 0 条坏了」变成「换下一条」而不是原地重试同一条死线。
    # 记录它是为了观测（页面上能看出这场最终跑在哪条线上）。
    line_index: int = 0
    lines_total: int = 0
    split_index: int = 0

    def as_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if self.started_at and not self.ended_at:
            data["wall_seconds"] = round(time.time() - self.started_at, 1)
        # 录制期间现场统计分片：否则列表在整段录制里一直显示 0 段 0 字节，
        # 页面看到的是假的「没在写盘」。终态由 _finalize 落定，不再扫盘。
        if self.status in ACTIVE_STATES and self.segment_dir:
            segments, size = self._scan_segments()
            data["segments"] = segments
            data["bytes"] = size
        return data

    def _scan_segments(self) -> Tuple[int, int]:
        # 只看不录时这里读到的是环形缓冲的现状（片数稳定在保留数附近），
        # 不是「一共看了多少」——页面按 record 标志分别措辞，不把缓冲说成录像。
        files = segment_files(Path(self.segment_dir))
        size = 0
        for path in files:
            try:
                size += path.stat().st_size
            except OSError:
                continue
        return len(files), size


# ------------------------------------------------------------------ argv


def build_segment_argv(
    executable: str,
    line: LiveLine,
    segment_dir: Path,
    segment_seconds: int = SEGMENT_SECONDS,
    start_number: int = 0,
) -> List[str]:
    """拉流 + 分段落盘；**只 -c copy，不重编码**（§8 / §14-10）。"""
    argv = [
        executable,
        "-hide_banner",
        "-loglevel",
        "warning",
        "-nostdin",
        "-fflags",
        "+genpts+discardcorrupt",
        "-rw_timeout",
        "15000000",
        "-reconnect",
        "1",
        "-reconnect_streamed",
        "1",
        "-reconnect_delay_max",
        "5",
    ]
    # headers 必须在这里再净化一次：适配器漏了 pick_headers 也不能让 CRLF 进 argv
    headers = pick_headers(line.headers or {})
    if headers:
        blob = "".join(f"{key}: {value}\r\n" for key, value in sorted(headers.items()))
        argv += ["-headers", blob]
    argv += [
        "-i",
        line.url,
        "-c",
        "copy",
        "-f",
        "segment",
        "-segment_format",
        "mpegts",
        # 顺手写一份 live 播放列表：播放端读的就是「正在录的那份」，
        # 与源协议无关（FLV 源同样可播），也不需要为观看再起一路 ffmpeg。
        "-segment_list_type",
        "m3u8",
        "-segment_list",
        str(segment_dir / "index.m3u8"),
        "-segment_list_flags",
        "+live",
        "-segment_list_size",
        str(int(PLAYLIST_WINDOW)),
        "-segment_time",
        str(int(segment_seconds)),
        # 绝不能加 ``-reset_timestamps 1``：那会让每段都从 ~0 重新计时，
        # 分片能单独解码，但 HLS 播放器串不成连续时间轴——表现为「播完一段就卡住」。
        # 录制定稿走 concat，时间戳连续本来就更合适。
    ]
    if start_number > 0:
        # 只在重连续号时出现：ffmpeg 默认从 seg_00000 重写，会覆盖上一轮的分片
        argv += ["-segment_start_number", str(int(start_number))]
    argv.append(str(segment_dir / "seg_%05d.ts"))
    return argv


def build_merge_argv(executable: str, list_path: Path, output_path: Path) -> List[str]:
    """关播定稿：concat 清单 + ``-c copy`` + faststart（§8）。"""
    return [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        "-avoid_negative_ts",
        "make_non_negative",
        str(output_path),
    ]


BANNED_CODEC_ARGS = frozenset({"-c:v", "-c:a", "-crf", "-preset", "-b:v", "libx264", "libx265"})


def assert_copy_only(argv: List[str]) -> None:
    """机械兜底：argv 里出现重编码参数就立刻抛错，不让它跑到线上（§14-10）。"""
    hits = [item for item in argv if item in BANNED_CODEC_ARGS]
    if hits:
        raise ValueError(f"录制禁止重编码参数: {hits}")


# ------------------------------------------------------------------ 录制器


class LiveRecorder:
    """把 ffmpeg 子进程包起来；``spawn`` / ``merge`` 可注入，单测不启真实进程。"""

    def __init__(
        self,
        spawn: Optional[Callable[..., Any]] = None,
        merge: Optional[Callable[..., Any]] = None,
        executable: Optional[str] = None,
    ) -> None:
        self._spawn = spawn
        self._merge = merge
        self._executable = executable

    def executable(self) -> str:
        if self._executable:
            return self._executable
        from media_downloader.ffmpeg import ffmpeg_path

        found = ffmpeg_path()
        if not found:
            raise SiteError("本机缺少 ffmpeg，无法录制直播")
        return found

    async def spawn(self, argv: List[str], cwd: Path) -> Any:
        assert_copy_only(argv)
        if self._spawn is not None:
            return await self._spawn(argv, cwd)
        return await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )

    async def merge(
        self,
        segment_dir: Path,
        output_path: Path,
        *,
        max_segments: int = 0,
        list_name: str = "concat.txt",
        files: Optional[Sequence[Path]] = None,
    ) -> bool:
        """把分片 concat 成 mp4；没有分片返回 False，绝不留下空壳文件。

        先写 ``*.part.mp4`` 再 rename：ffmpeg 失败时它会留下一个 8 字节的空
        mp4，而 Windows 上进程刚退出时原路径可能还被占着、删不掉；写临时名
        就绕开了这个竞态，最终路径要么是完整成品，要么根本不存在。
        """
        candidates = list(files) if files is not None else sorted(segment_dir.glob("seg_*.ts"))
        segments = []
        for path in candidates:
            try:
                # 关播瞬间最后一段常是 0 字节，参与 concat 会让 ffmpeg 直接失败
                if path.stat().st_size > 0:
                    segments.append(path)
            except OSError:
                continue
        if max_segments > 0 and len(segments) > max_segments:
            segments = segments[-max_segments:]
        if not segments:
            return False
        list_path = segment_dir / list_name
        list_path.write_text(
            "".join(f"file '{path.name}'\n" for path in segments), encoding="utf-8"
        )
        if self._merge is not None:
            return bool(await self._merge(segment_dir, output_path, segments))
        temp_path = output_path.with_name(output_path.stem + ".part.mp4")
        argv = build_merge_argv(self.executable(), list_path, temp_path)
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(segment_dir),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        code = await process.wait()
        if code != 0 or not is_usable_media(temp_path):
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return False
        os.replace(temp_path, output_path)
        return True


# ------------------------------------------------------------------ 会话管理


class LiveSessionManager:
    def __init__(
        self,
        *,
        settings_getter: Callable[[], Dict[str, Any]] = live_settings.get,
        adapter_getter: Callable[[str], Any] = registry.get,
        recorder: Optional[LiveRecorder] = None,
        runtime_dir: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        now: Callable[[], float] = time.time,
        stall_timeout: float = STALL_TIMEOUT,
        stall_poll: float = STALL_POLL_INTERVAL,
    ) -> None:
        self._settings_getter = settings_getter
        self._adapter_getter = adapter_getter
        self._recorder = recorder or LiveRecorder()
        self._runtime_dir = runtime_dir
        self._data_dir = data_dir
        self._now = now
        # 看门狗阈值可注入：真机按 60 s/5 s 跑，单测塞小值，不必真等一分钟
        self._stall_timeout = max(0.0, float(stall_timeout))
        self._stall_poll = max(0.001, float(stall_poll))
        self._sessions: Dict[str, LiveSessionRecord] = {}
        self._queue: List[str] = []
        self._tasks: Dict[str, asyncio.Task] = {}
        self._handles: Dict[str, Any] = {}
        # 只看不录的环形回收任务；会话结束必须取消，否则会一直扫一个已删目录
        self._reclaim: Dict[str, asyncio.Task] = {}
        # 结束清理被句柄占用时的延迟重试任务（键是 sid）
        self._cleanup_retries: Dict[str, asyncio.Task] = {}
        # 合并成功后回收分片的后台任务（不阻塞派发，也不无限增长）
        self._post_merge_cleanups: set[asyncio.Task] = set()
        # 无数据看门狗任务，会话结束 / 重连换进程时必须取消
        self._stall_watches: Dict[str, asyncio.Task] = {}
        # 长直播自动分段定稿任务与上次分段时间戳
        self._split_watches: Dict[str, asyncio.Task] = {}
        self._last_split_at: Dict[str, float] = {}
        # 实时弹幕采集任务与内存缓冲（仅在活跃会话期间存在）
        self._danmaku_tasks: Dict[str, asyncio.Task] = {}
        self._danmaku_stops: Dict[str, asyncio.Event] = {}
        self._danmaku_buffers: Dict[str, List[Dict[str, Any]]] = {}
        self._danmaku_seq: Dict[str, int] = {}
        # 线路健康度：sid → (线路指纹 → 连续成败)。只在内存，不落盘、不进报告。
        # 会话结束即丢弃；重启收编的会话重新观察，不继承上一条进程的判断。
        self._line_health: Dict[str, Dict[str, LineHealth]] = {}
        # 纯看播 FLV 免缓冲等待事件与按需回退 HLS 集合
        self._direct_watches: Dict[str, asyncio.Event] = {}
        self._hls_forced: set[str] = set()
        self._loaded = False

    # -------------------------------------------------------- 持久化
    @property
    def runtime_dir(self) -> Path:
        if self._runtime_dir is not None:
            return self._runtime_dir
        import paths

        return paths.RUNTIME_DIR

    @property
    def data_dir(self) -> Path:
        """成品 mp4 落数据区（``data/live/records``），分片才留在 runtime。"""
        if self._data_dir is not None:
            return self._data_dir
        import paths

        return paths.DATA_DIR

    @property
    def records_path(self) -> Path:
        return self.runtime_dir / "live_recordings.json"

    @property
    def sessions_path(self) -> Path:
        return self.runtime_dir / "live_sessions.json"

    def _persist(self) -> None:
        try:
            self.sessions_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "sessions": [
                    record.as_dict()
                    for record in self._sessions.values()
                    if record.status not in TERMINAL_STATES
                ]
            }
            temp = self.sessions_path.with_name(self.sessions_path.name + ".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, self.sessions_path)
        except OSError:
            pass

    def load(self) -> None:
        """重启收编：在跑/排队一律标 ``failed(process_restart)``，分片保留可复算。

        收编完顺手做一次残留清扫：进程被强杀时收尾分支根本跑不到，
        只看不录的分片目录会原样留在 ``live_segments`` 下。这里只回收
        观看残留与无主目录，录制会话的分片整目录保留（合流失败时是唯一素材）。
        """
        if self._loaded:
            return
        self._loaded = True
        try:
            raw = json.loads(self.sessions_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        items = raw.get("sessions", []) if isinstance(raw, dict) else []
        for item in items:
            if not isinstance(item, dict) or not item.get("sid"):
                continue
            record = LiveSessionRecord(
                sid=str(item["sid"]),
                room_key=str(item.get("room_key") or item.get("room_id", "")),
                room_id=str(item.get("room_id", "")),
                platform=str(item.get("platform", "")),
                status=str(item.get("status", STATUS_QUEUED)),
                # 收编时也要还原「这条是不是录制会话」：否则重启后一条只看不录的
                # 残留会话会被当成录制，收尾时去 concat 一堆环形分片。
                record=bool(item.get("record", False)),
                record_upgraded_at=float(item.get("record_upgraded_at") or 0.0),
                preroll_seconds=float(item.get("preroll_seconds") or 0.0),
                auto=bool(item.get("auto", False)),
                title=str(item.get("title", "")),
                anchor_id=str(item.get("anchor_id", "")),
                anchor_name=str(item.get("anchor_name", "")),
                protocol=str(item.get("protocol", "")),
                quality_id=str(item.get("quality_id", "")),
                applied_quality_id=str(item.get("applied_quality_id", "")),
                applied_quality_label=str(item.get("applied_quality_label", "")),
                quality_unconfirmed=bool(item.get("quality_unconfirmed", False)),
                created_at=float(item.get("created_at") or 0.0),
                started_at=float(item.get("started_at") or 0.0),
                segment_dir=str(item.get("segment_dir", "")),
                segments=int(item.get("segments") or 0),
                bytes=int(item.get("bytes") or 0),
                line_index=int(item.get("line_index") or 0),
                lines_total=int(item.get("lines_total") or 0),
                reconnects=int(item.get("reconnects") or 0),
            )
            if record.status not in TERMINAL_STATES:
                record.status = STATUS_FAILED
                record.reason = REASON_RESTART
                record.error_code = "E_PROCESS_RESTART"
                record.ended_at = self._now()
                record.wall_seconds = (
                    round(record.ended_at - record.started_at, 1) if record.started_at else 0.0
                )
            self._sessions[record.sid] = record
        self.sweep_orphans()

    def sweep_orphans(self) -> Tuple[int, int]:
        """清扫 ``live_segments`` 下的观看残留与无主目录，返回 (目录数, 字节数)。

        保留集 = **没合并成功的录制会话** + 在跑/排队会话的 sid。
        合并成功的录制会话分片只是冗余副本，杀掉进程时后台清理没跑到的，
        就在这里一并回收；合并失败的必须留——那是唯一可救的素材。
        """
        keep = {
            record.sid
            for record in self._sessions.values()
            if (record.record and not record.merged_path)
            or record.status in ACTIVE_STATES | QUEUE_STATES
        }
        try:
            return sweep_orphan_segment_dirs(self.runtime_dir / "live_segments", keep)
        except OSError:
            return (0, 0)

    # -------------------------------------------------------- 查询
    def sessions(self) -> List[Dict[str, Any]]:
        self.load()
        return [record.as_dict() for record in self._sessions.values()]

    def session(self, sid: str) -> Optional[LiveSessionRecord]:
        self.load()
        return self._sessions.get(sid)

    def _running(self) -> List[LiveSessionRecord]:
        return [r for r in self._sessions.values() if r.status in ACTIVE_STATES]

    def _queued(self) -> List[LiveSessionRecord]:
        return [r for r in self._sessions.values() if r.status in QUEUE_STATES]

    def counts(self) -> Dict[str, Any]:
        self.load()
        settings = self._settings_getter()
        limit = max(1, int(settings.get("max_concurrency") or 1))
        active = self._running()
        recording = sum(1 for record in active if record.record)
        return {
            # running 是「占着槽位的会话」：只看不录同样起 ffmpeg、同样占槽
            "running": len(active),
            "recording": recording,
            "watching": len(active) - recording,
            "queued": len(self._queued()),
            "effective_limit": limit,
            "over_quota": len(active) > limit,
        }

    def active_for_room(self, room_key: str) -> Optional[LiveSessionRecord]:
        for record in self._sessions.values():
            if record.room_key == room_key and record.status in ACTIVE_STATES | QUEUE_STATES:
                return record
        return None

    # -------------------------------------------------------- 起停
    async def start(
        self,
        room: Dict[str, Any],
        quality_id: str = "",
        record: bool = False,
        auto: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """``room`` 是 ``live_state`` 的房间 dict；返回 (会话, 说明码)。

        ``record`` 默认 False（只看不录）——「要不要录」是每次起播时由用户显式
        打开开关决定的事，不看房间级 ``auto_record``。
        ``auto=True`` 只由开播自动录巡检传，用来标记「这条会话是调度起的」，
        关播时据此判断能不能自动停。
        """
        self.load()
        # 每次起新会话顺手扫一次残留：启动清扫之后又清失败（句柄占用、
        # 重试耗尽）的目录，不必等到下次重启才有机会回收——
        # 这里保留集包含所有在跑会话，正在写的目录不会被当残留。
        self.sweep_orphans()
        room_key = str(room.get("id") or "")
        # 平台房间号与内部 id 是两件事：适配器只认前者
        room_id = str(room.get("room_id") or room_key)
        platform = str(room.get("platform") or "")
        existing = self.active_for_room(room_key)
        if existing is not None:
            return existing.as_dict(), REASON_ALREADY_RUNNING
        if self._adapter_getter(platform) is None:
            return None, REASON_PLATFORM_NOT_IMPLEMENTED

        settings = self._settings_getter()
        limit = max(1, int(settings.get("max_concurrency") or 1))
        capacity = int(settings.get("queue_capacity") or 0)
        if capacity and len(self._queued()) >= capacity:
            return None, REASON_QUEUE_FULL

        session = LiveSessionRecord(
            sid=uuid.uuid4().hex[:12],
            room_key=room_key,
            room_id=room_id,
            platform=platform,
            status=STATUS_QUEUED if len(self._running()) >= limit else STATUS_RESOLVING,
            record=bool(record),
            auto=bool(auto),
            title=str(room.get("name") or ""),
            quality_id=quality_id,
            created_at=self._now(),
        )
        if session.status == STATUS_QUEUED:
            self._queue.append(session.sid)
        else:
            session.started_at = self._now()
        self._sessions[session.sid] = session
        self._persist()
        if session.status != STATUS_QUEUED:
            self._spawn(session)
        return session.as_dict(), ""

    def stop(self, sid: str) -> bool:
        self.load()
        record = self._sessions.get(sid)
        if record is None:
            return False
        if record.status in TERMINAL_STATES:
            return True
        record.reason = REASON_STOPPED
        direct_event = self._direct_watches.get(sid)
        if direct_event is not None:
            record.status = STATUS_ENDING
            direct_event.set()
            return True
        handle = self._handles.get(sid)
        if handle is not None:
            record.status = STATUS_ENDING
            try:
                handle.terminate()
            except ProcessLookupError:
                pass
            return True
        if sid in self._queue:
            self._queue.remove(sid)
        self._finish(record, STATUS_CANCELED, REASON_STOPPED)
        return True

    def upgrade_to_record(self, sid: str) -> Tuple[bool, str]:
        """会话内补录：只看不录 → 录制（反向不支持）。

        为什么能就地升级：分片本来就是同一路 ffmpeg 写的，观看模式与录制模式
        的差别只有两点——环形回收会不会删旧片、结束要不要 concat 入库。
        升级就是「停掉回收 + 置 record」，不必停流重拉（重拉会丢现场，抖音还
        要再赌一次风控）。

        代价必须说清：**已经在环形窗口外被删掉的分片补不回来**，所以录到的是
        从此刻起（加上缓冲里还留着的那几十秒），页面按 ``record_upgraded_at``
        如实标注。

        反向（录制 → 只看不录）不做：已落盘分片删掉不可逆，硬降级等于替用户
        丢素材；要停就停会话。
        """
        self.load()
        record = self._sessions.get(sid)
        if record is None:
            return False, "session_not_found"
        # 先判死活再判幂等：已经结束的会话不能因为「它本来就是录制」而回 true，
        # 那样前端会把一条死会话当成补录成功。
        if record.status not in ACTIVE_STATES | QUEUE_STATES:
            return False, "session_not_active"
        if record.record:
            # 幂等：连点两下不该报错，也不该改写起始时间
            return True, ""
        record.record = True
        record.record_upgraded_at = self._now()
        direct_event = self._direct_watches.get(sid)
        if direct_event is not None:
            record.preroll_seconds = 0.0
            record.reason = "upgrade_record"
            self._persist()
            direct_event.set()
            return True, ""
        # 先量缓冲再停回收：停掉之后分片不再被删，但已经删掉的回不来
        record.preroll_seconds = self._preroll_seconds(record)
        # 先停回收再改状态：留着那个任务的话，它下一轮还会再删一片
        self._stop_reclaim(sid)
        self._persist()
        return True, ""

    def ensure_hls_fallback(self, sid: str) -> Tuple[bool, str]:
        """纯看播 FLV 直推异常时，唤醒 _execute 拉起本地 ffmpeg 切 HLS 兜底。"""
        self.load()
        record = self._sessions.get(sid)
        if record is None:
            return False, "session_not_found"
        if record.status not in ACTIVE_STATES | QUEUE_STATES:
            return False, "session_not_active"
        self._hls_forced.add(sid)
        direct_event = self._direct_watches.get(sid)
        if direct_event is not None:
            record.reason = "hls_fallback"
            self._persist()
            direct_event.set()
        return True, ""

    def _preroll_seconds(self, record: LiveSessionRecord) -> float:
        """升级瞬间缓冲里还剩多少秒可用画面（按片数估，不读分片内容）。"""
        if not record.segment_dir:
            return 0.0
        kept = len(segment_files(Path(record.segment_dir)))
        seconds = kept * SEGMENT_SECONDS
        if record.started_at:
            # 会话刚起几秒时，缓冲不可能比实际时长更长
            seconds = min(seconds, max(0.0, self._now() - record.started_at))
        return round(float(seconds), 1)

    def switch_quality(self, sid: str, quality_id: str) -> Tuple[bool, str]:
        """会话中换清晰度：改档位 + 让当前 ffmpeg 退出，主流程按新档重新解析。

        为什么不是「停止再起」：``stop()`` 会走 ``_finish``——录像定稿入库、只看
        不录的环形分片被清空，再起是一条新会话、新的分片目录，成片断成两段。
        这里只换流：分片目录、续号、录像开关、弹幕都留在同一条会话里，切换处
        只是一次分辨率跳变（本来就是换了一路编码，跳变无法避免也不影响播放）。

        抖音这类平台换档必须重新 ``enter``（档位码就是流地址的 key），所以必然
        要重开一路 ffmpeg——这不是实现偷懒，是平台只给整路流、不给轨道切换。

        返回 ``(是否受理, 说明码)``；``quality_id`` 归一化成去掉空白的字符串，
        空串表示「回到自动」，与起播时传的语义一致。
        """
        self.load()
        record = self._sessions.get(sid)
        if record is None:
            return False, "session_not_found"
        if record.status not in ACTIVE_STATES | QUEUE_STATES:
            return False, "session_not_active"
        wanted = str(quality_id or "").strip()
        if wanted == record.quality_id:
            # 幂等：连点同一个档位不该把流重开一次（每重开一次就是一次断流风险）
            return True, ""
        record.quality_id = wanted
        direct_event = self._direct_watches.get(sid)
        if direct_event is not None:
            record.reason = REASON_QUALITY_SWITCH
            record.status = STATUS_RECONNECTING
            self._persist()
            direct_event.set()
            return True, ""
        handle = self._handles.get(sid)
        if handle is None:
            # 还在排队 / 首次解析中：还没有进程可停，改完档位下一次 _execute 自然会用
            self._persist()
            return True, ""
        record.reason = REASON_QUALITY_SWITCH
        record.status = STATUS_RECONNECTING
        self._persist()
        try:
            handle.terminate()
        except ProcessLookupError:
            # 进程刚好自己退了：主流程已经在收尾，档位已经记下，交给它重入
            pass
        return True, ""

    def apply_settings(self, data: Dict[str, Any]) -> None:
        """配额变更：增大立刻派发；减小只标记 over_quota，**绝不打断在跑会话**。"""
        limit = max(1, int(data.get("max_concurrency") or 1))
        if len(self._running()) < limit:
            self.dispatch()
        self._persist()

    # -------------------------------------------------------- 派发
    def _spawn(self, record: LiveSessionRecord) -> None:
        """在事件循环里起任务；同步上下文（如设置回调线程）里没有循环就跳过。"""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._tasks[record.sid] = loop.create_task(self._run(record))

    def dispatch(self) -> None:
        self.load()
        limit = max(1, int(self._settings_getter().get("max_concurrency") or 1))
        while self._queue and len(self._running()) < limit:
            sid = self._queue.pop(0)
            record = self._sessions.get(sid)
            if record is None or record.status != STATUS_QUEUED:
                continue
            record.status = STATUS_RESOLVING
            record.started_at = self._now()
            self._persist()
            self._spawn(record)

    # -------------------------------------------------------- 主流程
    async def _run(self, record: LiveSessionRecord) -> None:
        try:
            await self._execute(record)
        except asyncio.CancelledError:
            if record.status not in TERMINAL_STATES:
                self._finish(record, STATUS_CANCELED, record.reason or REASON_STOPPED)
            raise
        except SiteError as error:
            payload = public_payload(error)
            self._finish(record, STATUS_FAILED, payload["code"], payload.get("export_code", ""))
        except Exception as error:  # noqa: BLE001
            self._finish(record, STATUS_FAILED, type(error).__name__, "E_UNEXPECTED")
        finally:
            self._handles.pop(record.sid, None)
            self._tasks.pop(record.sid, None)
            self._line_health.pop(record.sid, None)
            self._stop_reclaim(record.sid)
            self._stop_stall_watch(record.sid)
            if record.status in TERMINAL_STATES:
                live_relay.close_lease(record.sid)
            # 只要有分片就定稿：用户中途停下的录像同样是成品，不能丢。
            # 只看不录不进这条分支——它的分片是环形缓冲，concat 出来只有几十秒，
            # 还会在素材库里凭空多出一条「录到了」的假记录。
            if record.record and record.segments > 0 and record.segment_dir and record.status in (
                STATUS_COMPLETED,
                STATUS_CANCELED,
            ):
                await self._finalize_media(record)
            if not record.record and record.segment_dir and record.status in TERMINAL_STATES:
                await self._discard_watch_segments(record)
            if record.status in TERMINAL_STATES:
                self._persist()
            self.dispatch()

    async def _execute(self, record: LiveSessionRecord) -> None:
        adapter = self._adapter_getter(record.platform)
        if adapter is None:
            self._finish(record, STATUS_FAILED, REASON_PLATFORM_NOT_IMPLEMENTED, "E_NOT_IMPLEMENTED")
            return

        settings = self._settings_getter()
        if not self._disk_ok(settings):
            self._finish(record, STATUS_FAILED, REASON_DISK_LIMIT, "E_DISK_LIMIT")
            return

        detail = await adapter.get_room_detail(record.room_id)
        record.title = detail.title or record.title
        record.anchor_id = detail.anchor_id or record.anchor_id
        record.anchor_name = detail.anchor_name or record.anchor_name

        play = await adapter.get_play_info(record.room_id, record.quality_id)
        record.lines_total = len(play.lines)
        # 线路游标：第 0 条坏了要能换第 1 条。游标越界（平台这次只给了一条、
        # 或给的比上次少）就回绕到 0——**回绕而不是判无线路**，否则一次
        # 重连后线路变少就会把一场好端端的录播判死。
        if record.line_index >= record.lines_total:
            record.line_index = 0
        line = play.line_at(record.line_index)
        if line is None:
            self._finish(record, STATUS_FAILED, REASON_NO_LINE, "E_NO_LINE")
            return
        record.protocol = line.protocol
        record.applied_quality_id = play.applied_quality_id
        record.applied_quality_label = quality_label.normalize(
            record.platform, play.applied_quality_id
        )
        record.quality_unconfirmed = play.quality_unconfirmed

        segment_dir = self.runtime_dir / "live_segments" / record.sid
        segment_dir.mkdir(parents=True, exist_ok=True)
        record.segment_dir = str(segment_dir)
        # 租约要带上分片目录：播放端读的就是这份正在写的分片，
        # 与源协议无关（FLV 会话同样能播），也不是开放代理。
        live_relay.open_lease(
            record.sid,
            platform=record.platform,
            room_id=record.room_id,
            line=line,
            lease=play.lease,
            segment_dir=segment_dir,
        )
        record.status = STATUS_STARTING
        self._persist()

        # 纯看播且源为 FLV、开启 watch_flv_direct 时：不启动 ffmpeg 写本地环形缓冲，
        # 等点「录制」或前端触发 HLS 回退时再按需拉起 ffmpeg。
        if (
            not record.record
            and line.protocol == "flv"
            and bool(settings.get("watch_flv_direct", False))
            and record.sid not in self._hls_forced
        ):
            record.status = STATUS_LIVE
            self._persist()
            self._ensure_danmaku(record, adapter)
            direct_event = asyncio.Event()
            self._direct_watches[record.sid] = direct_event
            try:
                await direct_event.wait()
            finally:
                self._direct_watches.pop(record.sid, None)
            if record.reason == REASON_QUALITY_SWITCH:
                record.reason = ""
                record.status = STATUS_RESOLVING
                self._persist()
                return await self._execute(record)
            if record.reason in ("upgrade_record", "hls_fallback"):
                record.reason = ""
                record.status = STATUS_STARTING
                self._persist()
            else:
                self._hls_forced.discard(record.sid)
                self._finish(record, STATUS_WATCHED, REASON_STOPPED)
                return

        # 重连时按**最大序号 + 1** 续号（不是数片数）：ffmpeg 默认从 seg_00000
        # 重写会覆盖上一轮；只看不录还会边播边删，按片数续号会让序号倒退。
        start_number = next_segment_number(segment_dir)
        argv = build_segment_argv(
            self._recorder.executable(),
            line,
            segment_dir,
            SEGMENT_SECONDS,
            start_number=start_number,
        )
        # 这一轮开跑前的最大分片序号：重连预算要不要清零看的是「这一轮产出了多少」。
        # 用序号差而不是文件数——只看不录会边写边删，片数永远停在环形窗口大小上，
        # 用它算产出会得出「跑了一小时零产出」。
        index_before = segment_progress(segment_dir)[0]
        handle = await self._recorder.spawn(argv, segment_dir)
        self._handles[record.sid] = handle
        record.status = STATUS_LIVE
        self._persist()
        # 只看不录：分片只当环形缓冲用，起一个回收任务边播边删
        self._ensure_reclaim(record, segment_dir)
        # 有数据看门狗：进程活着但不再写盘时，靠它把重连回路踢醒
        self._ensure_stall_watch(record, handle, segment_dir)
        # 长直播定时分段定稿
        self._ensure_split_watch(record, segment_dir)
        # 实时弹幕（仅当平台适配器实现了 DanmakuProvider 时启动，失败不拖垮主流程）
        self._ensure_danmaku(record, adapter)

        stderr = await self._wait(handle)
        self._stop_stall_watch(record.sid)
        self._handles.pop(record.sid, None)
        files = segment_files(segment_dir)
        record.segments = len(files)
        record.bytes = sum(path.stat().st_size for path in files)

        if record.status in (STATUS_ENDING, STATUS_CANCELED) or record.reason == REASON_STOPPED:
            # 用户主动停止：录制会话里已经落盘的分片照常定稿入库，不把成果丢掉；
            # 一段都没录到才退化成 canceled（不产空文件、不产空素材）。
            if record.record:
                self._finish(
                    record,
                    STATUS_COMPLETED if record.segments else STATUS_CANCELED,
                    REASON_STOPPED,
                )
            else:
                # 只看不录：停下就是「看完」，不产出任何文件，与录制区分开
                self._finish(record, STATUS_WATCHED, REASON_STOPPED)
            return

        if record.reason == REASON_QUALITY_SWITCH:
            # 换档：进程是 ``switch_quality`` 自己杀的，不是断流——不花重连预算、
            # 不换线路（换线是为了躲坏线，这里平台给的新档位就在同一批线路里）。
            # 分片目录与续号都不动，所以成片只有切换处一次分辨率跳变，不断成两段。
            record.reason = ""
            record.status = STATUS_RESOLVING
            self._persist()
            return await self._execute(record)

        log = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else str(stderr or "")
        failure = classify_log(log) if log.strip() else None
        # 看门狗判卡死时 stderr 往往是空的（ffmpeg 没报错、也没退出），
        # 所以「可重连」不能只看 stderr 分类，还要看是不是我们主动踢的。
        stalled = record.reason == REASON_STALLED
        # 干净 EOF 时日志里什么错都没有，但「主播下播」和「CDN 掐了这条流」
        # 在日志层面长得一模一样。只有回查房间状态能分开：还挂着在播就说明
        # 是对端关流，该重连；真下线了才收尾。
        closed_while_live = False
        if failure is None and not stalled:
            closed_while_live = await self._room_still_live(adapter, record.room_id)
        produced = segment_progress(segment_dir)[0] - index_before
        max_reconnect = int(settings.get("reconnect_max") or 0)
        retryable = (
            stalled
            or closed_while_live
            or (failure is not None and (failure.retryable or failure.refresh_lease))
        )
        # 先安稳跑满一段再断的，不算「连续失败」：把预算清零重数，否则长会话
        # 迟早被几次正常断流耗光重连资格。清零必须在**判断预算之前**做——
        # 放在 if 里面的话，预算刚好用尽那一刻就再也进不来了。
        if retryable and produced >= PRODUCTIVE_RESET_SEGMENTS:
            record.reconnect_streak = 0
        if retryable and record.reconnect_streak < max_reconnect:
            record.reconnect_streak += 1
            record.reconnects += 1
            record.status = STATUS_RECONNECTING
            # 换下一条线路——但**签名类失败（4xx）留在原线**：重连已经把整组
            # 线路重新签过名，凭据过期/被拒这种情况重取签名就能好，换线反而
            # 把一条本来能用的线丢掉。只有连不上、断流、卡死才换。
            signature_expired = failure is not None and failure.refresh_lease
            health = self._line_health.setdefault(record.sid, {})
            note_line_outcome(
                health,
                line,
                retryable=retryable,
                productive=produced >= PRODUCTIVE_RESET_SEGMENTS,
                signature_expired=signature_expired,
            )
            record.line_index = choose_line_index(
                play.lines,
                health,
                record.line_index,
                avoid_current=not signature_expired,
            )
            record.reason = ""
            self._persist()
            record.status = STATUS_RESOLVING
            return await self._execute(record)

        # 自然结束（上游关播/断流）同样是 watched：失败原因仍写在 reason 里，
        # 不把「流断了」说成「录成了」。
        reason = (
            REASON_STALLED
            if stalled
            else (
                REASON_UPSTREAM_CLOSED
                if closed_while_live
                else (failure.kind if failure else "")
            )
        )
        self._finish(
            record,
            STATUS_COMPLETED if record.record else STATUS_WATCHED,
            reason,
        )

    async def _room_still_live(self, adapter: Any, room_id: str) -> bool:
        """干净 EOF 后回查房间：还在播 → 是对端关流，不是主播下播。

        查不到就当「不知道」（返回 False）。宁可少录一段尾巴，也不能因为
        接口抽风把一场已经结束的直播无限重连下去——重连预算是有限的，
        而这条判断每次断开都会问一次。
        """
        getter = getattr(adapter, "get_room_detail", None)
        if getter is None:
            return False
        try:
            detail = await asyncio.wait_for(getter(room_id), STATUS_PROBE_TIMEOUT)
        except Exception:  # noqa: BLE001  探一次状态失败不该改变录制结局
            return False
        return getattr(detail, "status", "") == ROOM_LIVE

    async def _wait(self, handle: Any) -> bytes:
        wait = getattr(handle, "wait", None)
        if wait is not None:
            try:
                await wait()
            except Exception:  # noqa: BLE001
                pass
        stderr = getattr(handle, "stderr", None)
        if stderr is None:
            return b""
        try:
            return await stderr.read()
        except Exception:  # noqa: BLE001
            return b""

    def _disk_ok(self, settings: Dict[str, Any]) -> bool:
        limit_gb = int(settings.get("record_max_gb") or 0)
        if limit_gb <= 0:
            return True
        try:
            usage = shutil.disk_usage(str(self.runtime_dir))
        except OSError:
            return True
        used_gb = (usage.total - usage.free) / 1024 ** 3
        ok = used_gb < limit_gb or usage.free > 2 * 1024 ** 3
        if ok:
            return True
        if settings.get("disk_auto_prune"):
            freed = self._prune_oldest_recordings(max(0, int(2 * 1024 ** 3 - usage.free)))
            if freed > 0:
                try:
                    usage_after = shutil.disk_usage(str(self.runtime_dir))
                    used_after = (usage_after.total - usage_after.free) / 1024 ** 3
                    return used_after < limit_gb or usage_after.free > 2 * 1024 ** 3
                except OSError:
                    return True
        return False

    def _prune_oldest_recordings(self, target_bytes: int = 0) -> int:
        """按时间从旧到新清理录播成品（含伴生弹幕），释放空间给新录制。"""
        records_dir = self.data_dir / "live" / "records"
        if not records_dir.is_dir():
            return 0
        candidates: List[Tuple[float, Path]] = []
        for mp4 in records_dir.glob("*.mp4"):
            try:
                candidates.append((mp4.stat().st_mtime, mp4))
            except OSError:
                continue
        candidates.sort(key=lambda item: item[0])
        freed = 0
        removed_paths: set[str] = set()
        for _, mp4 in candidates:
            try:
                size = mp4.stat().st_size
                mp4.unlink(missing_ok=True)
                danmaku = mp4.with_suffix(".danmaku.jsonl")
                danmaku.unlink(missing_ok=True)
                freed += size
                removed_paths.add(str(mp4))
            except OSError:
                continue
            if target_bytes > 0 and freed >= target_bytes:
                break
        if removed_paths:
            try:
                existing = self.recordings()
                kept = [
                    item
                    for item in existing
                    if str(item.get("merged_path") or "") not in removed_paths
                ]
                self.records_path.parent.mkdir(parents=True, exist_ok=True)
                self.records_path.write_text(
                    json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except OSError:
                pass
        return freed

    # -------------------------------------------------------- 只看不录
    def _ensure_reclaim(self, record: LiveSessionRecord, segment_dir: Path) -> None:
        """只看不录：起一个后台任务，边播边把旧分片删掉。

        为什么不另起一路「纯播放」的 ffmpeg：播放列表本来就由录制那一路写，
        再起一路等于同一路流拉两次、并发预算翻倍，还要处理两套 token。
        所以「不录」的省法是不给分片留全量，而不是不跑进程——
        **只看不录省的是磁盘和素材库，不省 CPU**。
        """
        if record.record:
            return
        running = self._reclaim.get(record.sid)
        if running is not None and not running.done():
            return
        # 保留数在会话开始时就定下来：中途改设置只影响下一场，
        # 避免同一场里窗口忽大忽小把播放器正在等的分片删掉。
        keep = watch_keep_segments(self._settings_getter())
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._reclaim[record.sid] = loop.create_task(
            self._reclaim_loop(record, segment_dir, keep)
        )

    async def _reclaim_loop(
        self, record: LiveSessionRecord, segment_dir: Path, keep: int = WATCH_KEEP_SEGMENTS
    ) -> None:
        while record.status in ACTIVE_STATES:
            await asyncio.sleep(WATCH_RECLAIM_INTERVAL)
            if record.status not in ACTIVE_STATES:
                return
            try:
                reclaim_watch_segments(segment_dir, keep)
            except OSError:
                # 删不掉就下一轮再来（Windows 上播放器可能还占着句柄）
                continue

    def _stop_reclaim(self, sid: str) -> None:
        task = self._reclaim.pop(sid, None)
        if task is not None and not task.done():
            task.cancel()

    # -------------------------------------------------------- 实时弹幕
    def _ensure_danmaku(self, record: LiveSessionRecord, adapter: Any) -> None:
        if os.environ.get("MW_LIVE_DANMAKU", "1") == "0":
            return
        if not callable(getattr(adapter, "get_danmaku", None)):
            return
        running = self._danmaku_tasks.get(record.sid)
        if running is not None and not running.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        stop_event = asyncio.Event()
        self._danmaku_stops[record.sid] = stop_event
        self._danmaku_tasks[record.sid] = loop.create_task(
            self._danmaku_loop(record, adapter, stop_event)
        )

    async def _danmaku_loop(
        self, record: LiveSessionRecord, adapter: Any, stop_event: asyncio.Event
    ) -> None:
        danmaku_path = self.data_dir / "live" / "records" / f"{record.sid}.danmaku.jsonl"
        try:
            async for event in adapter.get_danmaku(record.room_id, stop_event=stop_event):
                if stop_event.is_set() or record.status not in ACTIVE_STATES:
                    break
                seq = self._danmaku_seq.get(record.sid, 0) + 1
                self._danmaku_seq[record.sid] = seq
                base_ts = record.started_at or record.created_at or self._now()
                offset_sec = round(max(0.0, self._now() - base_ts), 2)
                item = {**dict(event), "seq": seq, "offset_sec": offset_sec}
                buf = self._danmaku_buffers.setdefault(record.sid, [])
                buf.append(item)
                if len(buf) > 200:
                    del buf[: len(buf) - 200]
                try:
                    from .obs import obs_service

                    obs_service.on_danmaku_event(item)
                except Exception:
                    pass
                if record.record:
                    try:
                        danmaku_path.parent.mkdir(parents=True, exist_ok=True)
                        with danmaku_path.open("a", encoding="utf-8") as fh:
                            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
                    except OSError:
                        pass
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001
            # 弹幕采集异常绝不拖垮视频观看与录制主流程
            print(f"[live_danmaku] sid={record.sid} stopped: {exc}")

    def _stop_danmaku(self, sid: str) -> None:
        ev = self._danmaku_stops.pop(sid, None)
        if ev is not None:
            ev.set()
        task = self._danmaku_tasks.pop(sid, None)
        if task is not None and not task.done():
            task.cancel()

    def danmaku(self, sid: str, after_seq: int = 0) -> List[Dict[str, Any]]:
        buf = self._danmaku_buffers.get(sid) or []
        if after_seq <= 0:
            return list(buf)
        return [item for item in buf if int(item.get("seq") or 0) > after_seq]

    # -------------------------------------------------------- 无数据看门狗
    def _ensure_stall_watch(self, record: LiveSessionRecord, handle: Any, segment_dir: Path) -> None:
        """给这一个 ffmpeg 进程挂一个「还活着但没数据」的看门狗。

        为什么必须有它：ffmpeg 连上 CDN 后如果对面不再给数据，进程会**静静地
        挂着既不报错也不退出**；``_wait`` 等不到返回，重连分支就永远不会执行。
        真机上微博 5 分钟里卡了 104 秒、状态还显示 live，就是这条路。
        看门狗的动作是 terminate，把决策权交回既有的重连回路——
        这里不直接判失败，也不自己换线。
        """
        previous = self._stall_watches.pop(record.sid, None)
        if previous is not None and not previous.done():
            previous.cancel()
        if self._stall_timeout <= 0:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._stall_watches[record.sid] = loop.create_task(
            self._stall_loop(record, handle, segment_dir)
        )

    async def _stall_loop(self, record: LiveSessionRecord, handle: Any, segment_dir: Path) -> None:
        last = segment_progress(segment_dir)
        idle = 0.0
        while True:
            await asyncio.sleep(self._stall_poll)
            # 进程已经被换掉 / 会话已不在跑：这个看门狗就该退场
            if self._handles.get(record.sid) is not handle or record.status not in ACTIVE_STATES:
                return
            current = segment_progress(segment_dir)
            if current > last:
                last, idle = current, 0.0
                continue
            idle += self._stall_poll
            if idle < self._stall_timeout:
                continue
            # 先记原因再踢进程：terminate 会让 _wait 立刻返回，
            # 重连判定读到 reason 才知道「这是卡死，不是自然结束」。
            record.reason = REASON_STALLED
            try:
                handle.terminate()
            except ProcessLookupError:
                pass
            return

    def _stop_stall_watch(self, sid: str) -> None:
        task = self._stall_watches.pop(sid, None)
        if task is not None and not task.done():
            task.cancel()

    async def _discard_watch_segments(self, record: LiveSessionRecord) -> None:
        """只看不录收尾：删掉本次观看的分片与播放列表，不留任何残留。"""
        await self._discard_segment_dir(record)

    async def _discard_segment_dir(self, record: LiveSessionRecord) -> None:
        """回收会话的 runtime 分片目录（观看收尾 / 合并后不留分片共用）。

        只动 ``runtime/live_segments/<sid>``；删不掉时排延迟重试，
        而不是把「没删掉」当成已清理。
        """
        if not record.segment_dir:
            return
        try:
            root = Path(record.segment_dir).resolve()
            base = (self.runtime_dir / "live_segments").resolve()
        except OSError:
            return
        # 只动 runtime/live_segments/<sid>：记录里的路径再奇怪也不越过这一层
        if root.parent != base:
            return
        try:
            residual = await asyncio.to_thread(clear_watch_dir, root)
        except OSError:
            residual = 1
        # Windows 上播放器可能还握着最后几片：排一次延迟重试，
        # 而不是把「没删掉」当成已清理——那份空间会一直挂到下次启动清扫。
        if residual > 0:
            self._schedule_cleanup_retry(root, record.sid)

    def _schedule_cleanup_retry(self, root: Path, sid: str) -> None:
        previous = self._cleanup_retries.pop(sid, None)
        if previous is not None and not previous.done():
            previous.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # 没有事件循环（同步收尾）时只能靠启动清扫兜底
            return
        self._cleanup_retries[sid] = loop.create_task(
            self._cleanup_retry_loop(root, sid)
        )

    async def _cleanup_retry_loop(self, root: Path, sid: str) -> None:
        try:
            for delay in CLEANUP_RETRY_DELAYS:
                await asyncio.sleep(delay)
                try:
                    residual = await asyncio.to_thread(clear_watch_dir, root)
                except OSError:
                    continue
                if residual == 0:
                    return
        finally:
            # 只清自己：上一轮被取消的任务可能在新任务挂上之后才走到这里，
            # 直接 pop 会把新任务从表里摘掉，之后再也取消不了。
            if self._cleanup_retries.get(sid) is asyncio.current_task():
                self._cleanup_retries.pop(sid, None)

    def _ensure_split_watch(self, record: LiveSessionRecord, segment_dir: Path) -> None:
        existing = self._split_watches.get(record.sid)
        if existing is not None and not existing.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if record.sid not in self._last_split_at:
            self._last_split_at[record.sid] = record.started_at or self._now()
        task = loop.create_task(self._split_loop(record, segment_dir))
        self._split_watches[record.sid] = task

    async def _split_loop(self, record: LiveSessionRecord, segment_dir: Path) -> None:
        try:
            while record.status in ACTIVE_STATES:
                await asyncio.sleep(30)
                if record.status not in ACTIVE_STATES:
                    break
                await self._maybe_split_segments(record, segment_dir)
        except asyncio.CancelledError:
            return
        finally:
            if self._split_watches.get(record.sid) is asyncio.current_task():
                self._split_watches.pop(record.sid, None)

    async def _maybe_split_segments(
        self, record: LiveSessionRecord, segment_dir: Path
    ) -> Optional[str]:
        if not record.record:
            return None
        split_minutes = int(self._settings_getter().get("auto_split_minutes") or 0)
        if split_minutes <= 0:
            return None
        last_at = self._last_split_at.get(record.sid, record.started_at or self._now())
        if self._now() - last_at < split_minutes * 60:
            return None
        files = segment_files(segment_dir)
        # 保留最新 6 个分片给正在运行的 HLS 播放器与 ffmpeg 写入
        if len(files) <= 6:
            return None
        batch = files[:-6]
        part_no = record.split_index + 1
        part_id = f"{record.sid}_part{part_no:02d}"
        output = self.data_dir / "live" / "records" / f"{part_id}.mp4"
        output.parent.mkdir(parents=True, exist_ok=True)
        list_name = f"split_{part_no:02d}.txt"
        try:
            merged = await self._recorder.merge(
                segment_dir, output, list_name=list_name, files=batch
            )
        finally:
            try:
                (segment_dir / list_name).unlink(missing_ok=True)
            except OSError:
                pass
        if not merged or not output.is_file():
            return None
        record.split_index = part_no
        self._last_split_at[record.sid] = self._now()
        self._persist()
        size = output.stat().st_size
        base_title = record.title or record.anchor_name or record.room_id
        part_record = LiveSessionRecord(
            **{
                **asdict(record),
                "sid": part_id,
                "title": f"{base_title} · 第{part_no}段",
                "wall_seconds": round(len(batch) * float(SEGMENT_SECONDS), 1),
                "bytes": size,
                "segments": len(batch),
                "merged_path": str(output),
            }
        )
        self._append_recording(part_record)
        for seg in batch:
            try:
                seg.unlink(missing_ok=True)
            except OSError:
                pass
        await self._maybe_trigger_auto_highlights(part_record)
        return str(output)

    # -------------------------------------------------------- 收尾
    async def _finalize_media(self, record: LiveSessionRecord) -> None:
        # 成品必须落在数据区：素材库的 local_path 契约是 ``data/…``，
        # 落 .runtime 会让它变成绝对路径，和下载成品走两套分支。
        if record.split_index > 0:
            part_no = record.split_index + 1
            output = self.data_dir / "live" / "records" / f"{record.sid}_part{part_no:02d}.mp4"
        else:
            output = self.data_dir / "live" / "records" / f"{record.sid}.mp4"
        output.parent.mkdir(parents=True, exist_ok=True)
        merged = False
        try:
            merged = await self._recorder.merge(Path(record.segment_dir), output)
        except Exception:  # noqa: BLE001
            merged = False
        record.merged_path = str(output) if merged else ""
        self._append_recording(record)
        # 合并成功就回收原始分片：TS 只是过程产物，成品已落 data/live/records。
        # 合并失败绝不删——那些分片是这条录像唯一可救的素材。
        # 删盘必须放后台：整场分片可能有十几 GB，卡在这里会把
        # 「定稿 → 派发下一个排队会话」整条链路一起拖慢。
        if merged:
            self._schedule_post_merge_cleanup(record)
            await self._maybe_trigger_auto_highlights(record)
            room_label = record.anchor_name or record.room_id
            await live_settings.emit_webhook(
                "live.recorded",
                "直播录制完成",
                f"{room_label}（{record.platform}）录制已定稿：{output.name}",
                {
                    "sid": record.sid,
                    "platform": record.platform,
                    "room_id": record.room_id,
                    "path": str(output),
                },
            )

    async def _maybe_trigger_auto_highlights(self, record: LiveSessionRecord) -> None:
        if not record.merged_path or not live_settings.get().get("auto_highlights"):
            return
        material_id = f"live:{record.sid}"
        try:
            from .highlights import highlights_manager

            await asyncio.to_thread(highlights_manager.start, material_id)
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning(
                "live auto highlights trigger failed for %s: %s", material_id, exc
            )

    def _schedule_post_merge_cleanup(self, record: LiveSessionRecord) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # 没有事件循环时交给启动清扫（见 sweep_orphans 的保留规则）
            return
        task = loop.create_task(self._discard_segment_dir(record))
        self._post_merge_cleanups.add(task)
        task.add_done_callback(self._post_merge_cleanups.discard)

    def _finish(
        self, record: LiveSessionRecord, status: str, reason: str = "", error_code: str = ""
    ) -> None:
        self._stop_danmaku(record.sid)
        split_task = self._split_watches.pop(record.sid, None)
        if split_task is not None and not split_task.done():
            split_task.cancel()
        self._last_split_at.pop(record.sid, None)
        record.status = status
        record.reason = reason
        record.error_code = error_code or record.error_code
        record.ended_at = self._now()
        record.wall_seconds = (
            round(record.ended_at - record.started_at, 1) if record.started_at else 0.0
        )
        self._persist()

    async def clip_recent(
        self, sid: str, seconds: int = 60
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """边录边剪：把当前分片目录里最近 N 秒的无损分片合并为独立 MP4 并入库。"""
        record = self._sessions.get(sid)
        if record is None:
            return False, "session_not_found", {}
        if not record.segment_dir:
            return False, "clip_no_segments", {}
        seg_dir = Path(record.segment_dir)
        snapshot = LiveSessionRecord(**asdict(record))
        if not seg_dir.is_dir():
            return False, "clip_no_segments", {}

        clamped_sec = max(12, min(600, int(seconds or 60)))
        max_segments = max(1, round(clamped_sec / 4))
        stamp = int(self._now())
        clip_id = f"{snapshot.sid}_clip_{stamp}"
        output = self.data_dir / "live" / "clips" / f"{clip_id}.mp4"
        output.parent.mkdir(parents=True, exist_ok=True)
        list_name = f"clip_{uuid.uuid4().hex[:6]}.txt"
        try:
            merged = await self._recorder.merge(
                seg_dir,
                output,
                max_segments=max_segments,
                list_name=list_name,
            )
        finally:
            try:
                (seg_dir / list_name).unlink(missing_ok=True)
            except OSError:
                pass
        if not merged or not output.is_file():
            return False, "clip_no_segments", {}

        size = output.stat().st_size
        base_title = snapshot.title or snapshot.anchor_name or snapshot.room_id
        clip_record = LiveSessionRecord(
            **{
                **asdict(snapshot),
                "sid": clip_id,
                "title": f"{base_title} · {clamped_sec}s快剪",
                "wall_seconds": float(clamped_sec),
                "bytes": size,
                "segments": min(max_segments, len(segment_files(seg_dir))),
                "merged_path": str(output),
            }
        )
        self._append_recording(clip_record)
        return (
            True,
            "",
            {
                "material_id": f"live:{clip_id}",
                "path": str(output),
                "filename": output.name,
                "seconds": clamped_sec,
                "size": size,
            },
        )

    def _append_recording(self, record: LiveSessionRecord) -> None:
        payload = self._record_dict(record)
        try:
            self.records_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                existing = json.loads(self.records_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = []
            if not isinstance(existing, list):
                existing = []
            existing = [item for item in existing if item.get("session_id") != record.sid]
            existing.append(payload)
            self.records_path.write_text(
                json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def _record_dict(self, record: LiveSessionRecord) -> Dict[str, Any]:
        return {
            "session_id": record.sid,
            "room_id": record.room_id,
            "room_key": record.room_key,
            "platform": record.platform,
            "title": record.title,
            "anchor_id": record.anchor_id,
            "anchor_name": record.anchor_name,
            "live_started_at": record.started_at,
            "protocol": record.protocol,
            "quality_id": record.quality_id,
            "applied_quality_id": record.applied_quality_id,
            "duration": record.wall_seconds,
            "segments": record.segments,
            "size": record.bytes,
            "merged_path": record.merged_path,
        }

    def recordings(self) -> List[Dict[str, Any]]:
        try:
            data = json.loads(self.records_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return data if isinstance(data, list) else []


session_manager = LiveSessionManager()
live_settings.on_apply(session_manager.apply_settings)


# ---------------------------------------------------------------- 模块级代理


def sessions() -> List[Dict[str, Any]]:
    return session_manager.sessions()


def counts() -> Dict[str, Any]:
    return session_manager.counts()


def session(sid: str) -> Optional[LiveSessionRecord]:
    """单条会话记录（补录接口要把升级后的记录原样回给前端）。"""
    return session_manager.session(sid)


async def start(
    room: Dict[str, Any],
    quality_id: str = "",
    record: bool = False,
    auto: bool = False,
) -> Tuple[Optional[Dict[str, Any]], str]:
    return await session_manager.start(room, quality_id, record, auto)


def stop(sid: str) -> bool:
    return session_manager.stop(sid)


def upgrade_to_record(sid: str) -> Tuple[bool, str]:
    """会话内补录（只在观看态可用）；返回 (是否成功, 说明码)。"""
    return session_manager.upgrade_to_record(sid)


def ensure_hls_fallback(sid: str) -> Tuple[bool, str]:
    """FLV 直推异常时按需拉起本地 ffmpeg 切片。"""
    return session_manager.ensure_hls_fallback(sid)


def switch_quality(sid: str, quality_id: str) -> Tuple[bool, str]:
    """会话中换清晰度（重解析同一路流）；返回 (是否受理, 说明码)。"""
    return session_manager.switch_quality(sid, quality_id)


def dispatch() -> None:
    session_manager.dispatch()


def recordings() -> List[Dict[str, Any]]:
    return session_manager.recordings()


async def clip_recent(sid: str, seconds: int = 60) -> Tuple[bool, str, Dict[str, Any]]:
    return await session_manager.clip_recent(sid, seconds)


def danmaku(sid: str, after_seq: int = 0) -> List[Dict[str, Any]]:
    return session_manager.danmaku(sid, after_seq=after_seq)


def danmaku_map(items: Optional[List[Dict[str, Any]]] = None) -> Dict[str, List[Dict[str, Any]]]:
    """只取活跃会话的弹幕缓冲（最近 50 条），``/sessions`` 与 ``/ws/live`` 共用。

    两边必须同形：WebSocket 断开时前端退回 5 秒轮询，若 HTTP 侧不带 danmaku，
    弹幕列表会整段消失。
    """
    rows = sessions() if items is None else items
    out: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        if row.get("status") in ACTIVE_STATES:
            sid = str(row.get("sid") or "")
            msgs = session_manager.danmaku(sid)
            if msgs:
                out[sid] = msgs[-50:]
    return out


def snapshot() -> Dict[str, Any]:
    """``/ws/live`` 的推送帧：与 ``GET /sessions`` 同形，前端可直接拿它覆盖缓存。

    每帧都是全量快照而不是增量事件——会话数量是个位数，全量避免客户端做
    状态机合并；也因为没有增量，断线重连不存在「漏帧导致状态错乱」。
    """
    items = sessions()
    return {
        "type": "live_snapshot",
        "ts": int(time.time()),
        "items": items,
        "danmaku": danmaku_map(items),
        **counts(),
    }
