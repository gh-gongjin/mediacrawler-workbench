# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import asyncio
import json
import os
import shutil
import subprocess
import signal
import sys
import time
import uuid
from typing import Dict, Optional, List
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from paths import CRAWLER_LOG_DIR, RUNTIME_DIR, SERVER_DIR
from runtime import crawler_command, crawler_cwd
from tools.console_decode import decode_console
from ..schemas import (
    CrawlerProgress,
    CrawlerProgressTargets,
    CrawlerStartRequest,
    LogEntry,
    LoginTypeEnum,
)
from . import creator_favorites, notifications, platform_auth, run_history
from .login_probe import probe_login_state
from .runtime_settings import runtime_settings

PROGRESS_ENV = "MEDIA_WORKBENCH_PROGRESS_FILE"
TRACKING_SAVE_OPTIONS = {"jsonl", "json", "csv", "excel"}
DB_SAVE_OPTIONS = {"sqlite", "db", "mysql", "postgres", "mongodb"}
PROGRESS_SAVE_OPTIONS = TRACKING_SAVE_OPTIONS | DB_SAVE_OPTIONS
MAX_LOGS = 500

# 订阅源条目没有评论结构，这些平台的评论开关一律按关闭处理
NO_COMMENT_PLATFORMS = ("feed",)

# Creator mode supports scope/retry-resume resume collection platforms (core side honors CRAWLER_CREATOR_*)
CREATOR_RESUME_PLATFORMS = ("dy", "xhs", "bili", "wb")

# 通知标题只放得下一条任务名，超长会顶掉平台和动作词
NOTIFICATION_TARGET_MAX_CHARS = 36


def _creator_display_name(platform: str, creator_id: str) -> str:
    """把创作者 ID（抖音是 sec_uid）换成收藏里保存的昵称。"""
    creator_id = str(creator_id or "").strip()
    if not platform or not creator_id:
        return ""
    try:
        favorites = creator_favorites.load_favorites(platform)
    except Exception:  # noqa: BLE001 - 收藏文件异常不该阻断通知
        return ""
    for item in favorites:
        if str(item.get("creator_id") or "").strip() == creator_id:
            nickname = str(item.get("nickname") or "").strip()
            if nickname:
                return nickname
    return ""


def _notification_target(progress: dict) -> tuple[str, int]:
    """从本次采集目标里提炼一条可辨识的任务名。

    详情任务优先用 ``titles`` 里的作品标题；搜索/创作者任务用关键词或昵称。
    返回 ``(首个目标, 其余目标数量)``，由前端把后者本地化成「等 N 个」。
    """
    queries = progress.get("queries") if isinstance(progress.get("queries"), list) else []
    queries = [str(item).strip() for item in queries if str(item).strip()]
    titles = progress.get("titles") if isinstance(progress.get("titles"), dict) else {}

    source = queries[0] if queries else ""
    label = str(titles.get(source) or source or "").strip()
    if not label:
        label = next(
            (str(value).strip() for value in titles.values() if str(value).strip()),
            "",
        )
    if not label:
        return "", 0

    if str(progress.get("crawler_type") or "") == "creator":
        label = _creator_display_name(str(progress.get("platform") or ""), label) or label

    if label.startswith(("http://", "https://")):
        parts = urlsplit(label)
        host = parts.netloc.removeprefix("www.")
        label = f"{host}{parts.path}".rstrip("/")
    label = " ".join(label.split())
    if len(label) > NOTIFICATION_TARGET_MAX_CHARS:
        label = f"{label[:NOTIFICATION_TARGET_MAX_CHARS]}…"
    return label, max(0, len(queries) - 1)


class _CrawlerLogBus:
    """共享日志总线：各平台的整理进程写进同一份日志流（日志页是统一控制台）。"""

    def __init__(self):
        self._logs: List[LogEntry] = []
        self._log_id = 0
        self._log_queue: Optional[asyncio.Queue] = None

    @property
    def logs(self) -> List[LogEntry]:
        return self._logs

    def restore(self, log_dir: Path) -> Optional[Path]:
        """Load the latest persisted run log so a server restart keeps history"""
        try:
            candidates = sorted(
                log_dir.glob("*.log"),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return None
        if not candidates:
            return None

        entries: List[LogEntry] = []
        try:
            with open(candidates[0], "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entries.append(LogEntry.model_validate_json(line))
                    except ValueError:
                        continue
        except OSError:
            return None

        self._logs = entries[-MAX_LOGS:]
        self._log_id = self._logs[-1].id if self._logs else 0
        return candidates[0]

    def next_id(self) -> int:
        self._log_id += 1
        return self._log_id

    def append(self, entry: LogEntry) -> None:
        self._logs.append(entry)
        # Keep last 500 logs
        if len(self._logs) > MAX_LOGS:
            self._logs = self._logs[-MAX_LOGS:]

    def get_queue(self) -> asyncio.Queue:
        if self._log_queue is None:
            self._log_queue = asyncio.Queue()
        return self._log_queue

    def push(self, entry: LogEntry) -> None:
        if self._log_queue is not None:
            try:
                self._log_queue.put_nowait(entry)
            except asyncio.QueueFull:
                pass


_LOG_BUS = _CrawlerLogBus()

# 进度缓存写盘失败只是本地状态刷新延迟，采集数据照常落盘，不能据此把任务判失败
_BENIGN_ERROR_PATTERNS = (
    "failed to update progress file",
    "failed to prepare crawl progress file",
    # 字幕是旁路能力，失败不影响已保存的视频，不该按错误级上报
    "_ensure_subtitles",
)


def _is_benign_error_line(line: str) -> bool:
    lowered = line.lower()
    return any(pattern in lowered for pattern in _BENIGN_ERROR_PATTERNS)


_ACCOUNT_HEALTH: Dict[tuple[str, str], dict] = {}


def record_account_event(
    platform: str,
    account_id: str,
    kind: str,
    detail: str = "",
) -> None:
    """记录账号最近一次采集健康事件（成功/风控冷却/人机验证/凭证失效）。"""
    plat = (platform or "").strip().lower()
    if not plat:
        return
    acc = (account_id or "").strip() or "_default"
    now = time.time()
    prev = _ACCOUNT_HEALTH.get((plat, acc), {})
    risk_count = int(prev.get("risk_count") or 0)
    cooldown_until = float(prev.get("cooldown_until") or 0.0)
    if kind == "ok":
        status = "healthy"
        cooldown_until = 0.0
    elif kind == "risk_control":
        status = "cooldown"
        risk_count += 1
        cooldown_until = now + 300.0
    elif kind == "human_verify":
        status = "verify_required"
        cooldown_until = now + 120.0
    elif kind == "auth_expired":
        status = "expired"
        cooldown_until = 0.0
    else:
        status = kind
    _ACCOUNT_HEALTH[(plat, acc)] = {
        "platform": plat,
        "account_id": "" if acc == "_default" else acc,
        "status": status,
        "risk_count": risk_count,
        "cooldown_until": cooldown_until,
        "last_detail": (detail or "")[:180],
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }


def get_account_health(platform: Optional[str] = None) -> List[dict]:
    now = time.time()
    target = (platform or "").strip().lower()
    rows: List[dict] = []
    for (plat, _acc), item in _ACCOUNT_HEALTH.items():
        if target and plat != target:
            continue
        remaining = max(0, int(round(float(item.get("cooldown_until") or 0.0) - now)))
        status = item.get("status", "healthy")
        if status in ("cooldown", "verify_required") and remaining == 0:
            status = "healthy"
        rows.append(
            {
                "platform": item["platform"],
                "account_id": item["account_id"],
                "status": status,
                "risk_count": item["risk_count"],
                "cooldown_remaining": remaining,
                "last_detail": item["last_detail"],
                "updated_at": item["updated_at"],
            }
        )
    rows.sort(key=lambda r: r.get("updated_at", ""), reverse=True)
    return rows


class CrawlerManager:
    """单平台/单账号整理进程管理器（同槽位串行：浏览器 profile 与登录态独占）。"""

    def __init__(self, platform: str = "", slot_key: Optional[str] = None):
        self.platform = (platform or "").strip().lower()
        self._slot_key = slot_key or self.platform
        self._lock = asyncio.Lock()
        self.process: Optional[subprocess.Popen] = None
        self.status = "idle"
        self.started_at: Optional[datetime] = None
        self.current_config: Optional[CrawlerStartRequest] = None
        self.pending_queue: List[CrawlerStartRequest] = []
        self._read_task: Optional[asyncio.Task] = None
        # 抖音风控的空响应会以「接口连续返回空响应」（旧版本写作 "account blocked"）
        # 出现在子进程输出里
        self._risk_control_seen = False
        self._human_verify_notified = False
        self._last_error_line: Optional[str] = None
        # 无头被拦后是否已经降级重跑过：同一次整理只降级一次，避免无限重跑
        self._headless_fallback_used = False
        # 这一次用的是不是无头：有头都被拦就没必要再降级重跑了
        self._last_headless: Optional[bool] = None
        # 代码目录（随包资源、爬虫入口都在这里）
        self._project_root = SERVER_DIR
        self._progress: Optional[dict] = None
        # 本平台当前这次运行的日志文件（落盘用；列表与 WS 队列在共享 LogBus 上）
        self._log_path: Optional[Path] = None
        # 「全部作品」跳过已整理时写出的作品 ID 清单，运行结束后删除
        self._skip_ids_path: Optional[Path] = None

    @property
    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    @property
    def logs(self) -> List[LogEntry]:
        return _LOG_BUS.logs

    @property
    def progress_path(self) -> Path:
        if self.platform:
            return RUNTIME_DIR / f"crawler_progress_{self.platform}.json"
        return RUNTIME_DIR / "crawler_progress.json"

    @property
    def log_dir(self) -> Path:
        return CRAWLER_LOG_DIR

    @staticmethod
    def _split_units(value: str) -> List[str]:
        normalized = value.replace("，", ",").replace("\n", ",")
        return [part.strip() for part in normalized.split(",") if part.strip()]

    def _collected_aweme_ids(self, config: CrawlerStartRequest) -> set[str]:
        """本地已整理的作品 ID（按创作者哈希匹配），用于全平台「跳过重复整理」。"""
        if (
            not config.creator_skip_collected
            or config.crawler_type.value != "creator"
        ):
            return set()
        plat = config.platform.value
        creator_hashes = {
            creator_favorites.get_creator_hash(plat, creator_id)
            for creator_id in self._split_units(config.creator_ids)
        }
        creator_hashes.discard("")
        if not creator_hashes:
            return set()

        from . import content_index

        return content_index.get_collected_note_ids(plat, creator_hashes)

    def _prepare_creator_skip(self, config: CrawlerStartRequest, run_id: str) -> tuple[Optional[Path], int]:
        """把已整理清单写成临时文件交给整理进程；返回 (路径, 条数)。"""
        self._cleanup_skip_file()
        collected_ids = self._collected_aweme_ids(config)
        if not collected_ids:
            return None, 0
        path = RUNTIME_DIR / f"creator_skip_{run_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"ids": sorted(collected_ids)}, ensure_ascii=False),
            encoding="utf-8",
        )
        self._skip_ids_path = path
        return path, len(collected_ids)

    def _cleanup_skip_file(self) -> None:
        path = self._skip_ids_path
        self._skip_ids_path = None
        if path is None:
            return
        try:
            path.unlink()
        except OSError:
            pass

    def _build_progress(
        self, config: CrawlerStartRequest, request_account_id: str = ""
    ) -> dict:
        if str(self._project_root) not in sys.path:
            sys.path.insert(0, str(self._project_root))
        import config as app_config

        crawler_type = config.crawler_type.value
        per_unit_limit = config.max_notes_count or app_config.CRAWLER_MAX_NOTES_COUNT
        creator_scope = None
        creator_resume = None
        comments_enabled = (
            config.enable_comments
            and config.platform.value not in NO_COMMENT_PLATFORMS
        )
        per_content_comment_limit = 0
        if comments_enabled:
            per_content_comment_limit = (
                config.max_comments_count or app_config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES
            )

        if crawler_type == "search":
            unit = "keyword"
            queries = self._split_units(config.keywords)
            units = len(queries)
        elif crawler_type == "detail":
            unit = "content"
            queries = self._split_units(config.specified_ids)
            units = len(queries)
            per_unit_limit = 1
        elif crawler_type == "homefeed":
            # 首页推荐没有输入清单，数量上限就是本轮目标条数
            unit = "content"
            queries = []
            units = 0
        else:
            unit = "creator"
            queries = self._split_units(config.creator_ids)
            units = len(queries)
            if config.platform.value in CREATOR_RESUME_PLATFORMS:
                if config.creator_resume != "none":
                    creator_resume = config.creator_resume
                else:
                    creator_scope = config.creator_scope
                    if creator_scope != "latest":
                        per_unit_limit = 0

        if crawler_type == "detail":
            max_contents = units
        elif crawler_type == "homefeed":
            max_contents = per_unit_limit
        else:
            max_contents = units * per_unit_limit
        max_comments = max_contents * per_content_comment_limit

        # The caller may already know each creator's platform count (the
        # favorites pane fetches it). Seed it so an "all" run shows its total
        # from the start; the crawler overwrites it once it fetches its own.
        discovered_by_creator: dict[str, int] = {}
        if creator_scope == "all":
            discovered_by_creator = {
                str(creator_id).strip(): int(total)
                for creator_id, total in config.creator_totals.items()
                if str(creator_id).strip() and int(total) > 0
            }

        account_id = str(config.account_id or "").strip()
        account_name = ""
        if account_id:
            record = platform_auth.get_record(config.platform.value, account_id)
            if record:
                account_name = str(record.get("name") or "")

        return CrawlerProgress(
            run_id=uuid.uuid4().hex[:12],
            started_at=datetime.now().isoformat(timespec="seconds"),
            platform=config.platform.value,
            crawler_type=crawler_type,
            save_option=config.save_option.value,
            origin=config.origin,
            account_id=account_id or None,
            account_name=account_name or None,
            queries=queries,
            tracking=config.save_option.value in TRACKING_SAVE_OPTIONS,
            counting=config.save_option.value in PROGRESS_SAVE_OPTIONS,
            targets=CrawlerProgressTargets(
                unit=unit,
                units=units,
                max_contents=max_contents,
                discovered_contents=sum(discovered_by_creator.values()) or None,
                discovered_by_creator=discovered_by_creator or None,
                max_comments=max_comments,
                max_contents_per_unit=per_unit_limit,
                max_comments_per_content=per_content_comment_limit,
                comments_enabled=comments_enabled,
                creator_scope=creator_scope,
                creator_since_date=config.creator_since_date if creator_scope else None,
                creator_resume=creator_resume,
                creator_boundary=config.creator_boundary if creator_resume else None,
            ),
        ).model_dump() | {
            # Kept for retry; cookies are intentionally not persisted.
            # account_id 存请求原始值（''=自动轮换），重试时重新轮换；
            # progress 顶层的 account_id 才是本次解析出来的实际账号。
            "settings": {
                "login_type": config.login_type.value,
                "headless": config.headless,
                "enable_sub_comments": config.enable_sub_comments,
                "enable_media": config.enable_media,
                "subtitle_langs": config.subtitle_langs,
                "start_page": config.start_page,
                "account_id": str(request_account_id or "").strip(),
                "resume_page": config.resume_page,
                "resume_keyword_index": config.resume_keyword_index,
                # 预览任务不入库，任务队列要能把它和正式采集区分开
                "preview": bool(config.preview_only),
            }
        }

    @staticmethod
    def _merge_resume_checkpoint(progress: dict, resume_checkpoint: Optional[dict], config: "CrawlerStartRequest") -> None:
        """把源任务的 detail 断点并入新进度文件（原地修改 progress）。

        只有 detail→detail 才合并：creator 的 processed 计数是「本轮已走完数」，
        跨代合并会与「只前进不回退」守卫冲突；search 的页码经 CLI 参数传递，
        都不需要文件合并。detail 合并解决两件事——链式重试不丢已处理清单，
        未完成作品的评论游标能跨代存活（子进程经进度文件读取，无需新 CLI 参数）。
        """
        if not isinstance(resume_checkpoint, dict):
            return
        if str(resume_checkpoint.get("mode") or "") != "detail":
            return
        if config.crawler_type.value != "detail":
            return
        processed_ids = [
            str(value)
            for value in (resume_checkpoint.get("processed_ids") or [])
            if str(value)
        ]
        raw_cursors = resume_checkpoint.get("comment_cursors")
        cursors = (
            {str(key): str(value) for key, value in raw_cursors.items() if str(value)}
            if isinstance(raw_cursors, dict)
            else {}
        )
        if not processed_ids and not cursors:
            return
        record = {
            "mode": "detail",
            "processed_ids": processed_ids[-5000:],
            "total": resume_checkpoint.get("total"),
        }
        if cursors:
            record["comment_cursors"] = cursors
        progress["checkpoint"] = record

    def _write_progress(self, data: dict) -> None:
        self.progress_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.progress_path.with_name(self.progress_path.name + ".tmp")
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(temp_path, self.progress_path)

    def _read_progress(self) -> Optional[dict]:
        try:
            with open(self.progress_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        counts = data.get("counts")
        if not isinstance(counts, dict):
            counts = {}
        data["counts"] = {
            "contents": int(counts.get("contents") or 0),
            "comments": int(counts.get("comments") or 0),
        }
        return data

    def _note_risk_control(self, line: str) -> None:
        lower = line.lower()
        if (
            "account blocked" in lower  # 旧版本日志，保留兼容
            or "返回空响应" in line
            or "接口空响应" in line
            or "被风控拦截" in line
            or "blocked by douyin" in lower
            or "触发了人机验证" in line
            or "要求人机验证" in line
            or "搜索页没有渲染出结果卡片" in line
            or "security restriction" in lower
            or "[authexpired]" in lower
            or "登录态已失效" in line
            or "登录凭证已失效" in line
        ):
            self._risk_control_seen = True

    def _note_human_verification(self, line: str) -> None:
        """子进程把验证窗口交给用户时，推送一次「请去窗口里拖滑块」的提示。

        日志控制台一般在后台标签页，用户看不到；窗口突然出现却不知道要干什么，
        就会像之前那样被当成「弹窗乱晃」。一轮只提示一次。
        """
        if self._human_verify_notified or "要求人机验证" not in line:
            return
        self._human_verify_notified = True
        progress = self._progress or self._read_progress() or {}
        run_id = str(progress.get("run_id") or "")
        platform = str(progress.get("platform") or self.platform or "")
        target, target_more = _notification_target(progress)
        notifications.emit(
            type="crawl.human_verify",
            category="crawl",
            level="warn",
            title_key="notification.crawlHumanVerify.title",
            title_params={
                "platform": platform,
                "target": target,
                "target_more": target_more,
            },
            body_key="notification.crawlHumanVerify.body",
            dedupe_key=f"crawl:{platform}:{run_id}:human_verify",
            action={"kind": "crawl_run", "ref": run_id},
            origin=str(progress.get("origin") or "manual"),
            toast=True,
        )

    def _record_exit(self, exit_code: int) -> None:
        existing = self._read_progress() or {}
        if existing.get("stop_reason") in ("login_expired", "login_required", "risk_control", "human_verification", "unavailable"):
            return
        if self._risk_control_seen:
            # "account blocked" / 空响应是平台对当前这个会话的拦截（多半是认出无头），
            # 登录态本身并没有失效。以前这里一律标成 login_expired 并写进平台配置，
            # 结果是把好好的登录态污染成「已失效」，用户被引去重新扫码，扫完照样被拦。
            # 登录态真失效有独立判定路径（整理器自己写 login_expired），不该在这里猜。
            self._set_progress_reason(
                "risk_control",
                "平台把当前会话判定为自动化访问，本次没有取到数据",
            )
        else:
            self._set_progress_reason("error", f"exit_code={exit_code}")

    def _should_fallback_headed(self, reason: str) -> bool:
        """无头跑法被拦住了，值得改用有头重跑一次。

        只在四个条件同时成立时才重跑：这次确实是失败的、上次用的是无头、
        这一轮整理还没降级过、用户没有明确指定无头。有头都拿不到数据就说明
        不是无头的问题，重跑没意义；用户明确选了「无头」时也不该偷偷弹窗。

        ``human_verification`` 必须重跑：滑块只有真人能过，无头窗口里没人能操作。
        """
        if reason == "human_verification" and str(
            getattr(self.current_config, "headless", "auto")
        ) == "headless":
            return False
        return (
            # login_expired 也认：无头下「空响应/拦截」和「凭证真过期」分不清，
            # 先有头跑一次才能证伪；有头仍失败才会在 _finalize_progress 里落成
            # login_expired 并标记平台失效。
            reason in ("risk_control", "login_expired", "human_verification")
            and self._last_headless is True
            and not self._headless_fallback_used
            and self.current_config is not None
        )

    @staticmethod
    async def _release_tracking_browser(reason: str) -> None:
        """卡在验证码 / 风控的跟踪浏览器不能再留着。

        复用模式（追更 / 自动整理）下子进程刻意不关浏览器，等追更调度器一轮结束
        统一关；但一次整理被滑块或风控打断时没有那个调度器，浏览器会一直占着账号
        profile 与 CDP 端口：下一条抖音整理、登录页、追更都会连到那张验证码页上，
        表现成「知识库卡住，别的页面也一起卡住」。
        """
        if reason not in ("human_verification", "risk_control"):
            return
        from tools.cdp_browser import TRACKING_BROWSER_MARKER, close_tracking_browser  # noqa: PLC0415

        if not TRACKING_BROWSER_MARKER.exists():
            return
        await asyncio.to_thread(close_tracking_browser)

    def _progress_stop_reason(self) -> str:
        """这次运行落下的失败原因；没有失败原因就是正常结束。"""
        data = self._read_progress() or {}
        reason = str(data.get("stop_reason") or "")
        return reason if reason in run_history.FAILURE_REASONS else ""

    def _set_progress_reason(self, reason: str, detail: str = "") -> None:
        try:
            data = self._read_progress() or (dict(self._progress) if self._progress else None)
            if data is None:
                return
            data["stop_reason"] = reason
            if detail:
                data["stop_detail"] = detail
            else:
                data.pop("stop_detail", None)
            self._write_progress(data)
            self._progress = data
        except OSError:
            pass

    def _finalize_fallback_progress(self, reason: str, detail: str) -> None:
        """收尾「无头被拦、改用有头重跑」的那一次。

        手动整理没有别的消费者按 run_id 收尾，被接管的这次直接从任务列表删掉：
        留着就是一条 0/1、原因「—」的红色失败，和重跑后的那条并排出现。
        自动追更要靠这条记录把 current 收成「已被接管」（retried_headed），
        否则调度器会按「任务记录缺失」给创作者记一次失败。
        """
        data = self._read_progress() or (dict(self._progress) if self._progress else None)
        if data is None:
            return
        run_id = str(data.get("run_id") or "").strip()
        if str(data.get("origin") or "manual") in ("auto", "knowledge"):
            data["stop_reason"] = reason
            data["stop_detail"] = detail
            data["retried_headed"] = True
            if not data.get("finished_at"):
                data["finished_at"] = datetime.now().isoformat(timespec="seconds")
            try:
                self._write_progress(data)
                self._progress = data
            except OSError:
                pass
            try:
                run_history.record_run(data)
            except OSError:
                pass
            return
        if run_id:
            try:
                run_history.delete_run(run_id)
            except OSError:
                pass

    def _finalize_progress(self) -> None:
        if not self._progress:
            return
        data = self._read_progress() or dict(self._progress)
        counts = data.get("counts") or {}
        total = int(counts.get("contents") or 0) + int(counts.get("comments") or 0)
        skipped = int(data.get("skipped") or 0)
        settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
        targets = data.get("targets") if isinstance(data.get("targets"), dict) else {}
        # 预览模式只出候选、不入库，counts 恒为 0；拿到候选即成功，不能按入库数判失败
        preview_fetched = (
            int(targets.get("discovered_contents") or 0) if settings.get("preview") else 0
        )
        if total > 0:
            # Some content was saved, so a per-page block did not empty the run.
            data.pop("stop_reason", None)
            data.pop("stop_detail", None)
            # 这次真的读到了数据，比任何静态判据都新鲜：撤掉之前失败运行
            # 留下的「登录态已失效」标记，避免页面写着失效、任务却能采集。
            plat = str(data.get("platform") or self.platform or "").strip()
            if plat:
                platform_auth.mark_api_result(plat, True)
        elif preview_fetched > 0 and not data.get("stopped") and not str(data.get("stop_reason") or ""):
            data.pop("stop_detail", None)
        elif not data.get("stopped") and skipped <= 0:
            cur_reason = str(data.get("stop_reason") or "")
            failures = data.get("failures")
            first_failure = (
                failures[0]
                if isinstance(failures, list) and failures and isinstance(failures[0], dict)
                else None
            )
            if (cur_reason == "risk_control" or (not cur_reason and self._risk_control_seen)) and (
                self._last_headless is False or self._headless_fallback_used
            ):
                detail = str(
                    data.get("stop_detail")
                    or "当前平台的登录凭证已失效或触发验证拦截，请前往浏览器重新扫码登录更新凭证"
                )
                data["stop_reason"] = "login_expired"
                data["stop_detail"] = detail
                plat = str(data.get("platform") or self.platform or "").strip()
                if plat:
                    platform_auth.mark_login_expired(
                        plat, detail, run_started_at=data.get("started_at")
                    )
            elif not cur_reason and first_failure is not None:
                f_reason = str(first_failure.get("reason") or "error")
                data["stop_reason"] = (
                    f_reason if f_reason in run_history.FAILURE_REASONS else "error"
                )
                f_detail = str(
                    first_failure.get("detail")
                    or first_failure.get("target")
                    or first_failure.get("query")
                    or ""
                ).strip()
                if f_detail:
                    data["stop_detail"] = f_detail[:180]
            elif not cur_reason and self._last_error_line:
                data["stop_reason"] = "error"
                data["stop_detail"] = self._last_error_line[:180]
            elif data.get("counting") and not cur_reason:
                data["stop_reason"] = "no_results"
        if not data.get("finished_at"):
            data["finished_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            self._write_progress(data)
            self._progress = data
        except OSError:
            pass
        try:
            run_history.record_run(data)
        except OSError:
            pass
        plat = str(data.get("platform") or self.platform or "").strip()
        acc_id = str(settings.get("account_id") or "").strip()
        final_reason = str(data.get("stop_reason") or "")
        if total > 0 or (preview_fetched > 0 and not final_reason):
            record_account_event(plat, acc_id, "ok")
        elif final_reason == "login_expired":
            record_account_event(plat, acc_id, "auth_expired", str(data.get("stop_detail") or ""))
        elif final_reason == "human_verification":
            record_account_event(plat, acc_id, "human_verify", str(data.get("stop_detail") or ""))
        elif final_reason == "risk_control" or self._risk_control_seen:
            record_account_event(plat, acc_id, "risk_control", str(data.get("stop_detail") or ""))

    def _notify_crawl_result(self, reason: str = "") -> None:
        data = self._read_progress() or self._progress
        if not data:
            return
        run_id = str(data.get("run_id") or "").strip()
        platform = str(data.get("platform") or "").strip()
        if not run_id or not platform:
            return
        counts = data.get("counts") or {}
        failures = data.get("failures") if isinstance(data.get("failures"), list) else []
        stop_reason = str(reason or data.get("stop_reason") or "")
        stopped = bool(data.get("stopped"))
        elapsed = 0
        try:
            started = datetime.fromisoformat(str(data.get("started_at") or ""))
            finished = datetime.fromisoformat(str(data.get("finished_at") or ""))
            elapsed = max(0, int((finished - started).total_seconds()))
        except ValueError:
            pass

        body_params = {
            "contents": int(counts.get("contents") or 0),
            "comments": int(counts.get("comments") or 0),
            "failed": len(failures),
            "elapsed": elapsed,
        }
        target, target_more = _notification_target(data)
        if stop_reason in run_history.FAILURE_REASONS:
            event, level, toast = "crawl.failed", "bad", True
            body_params["reason"] = stop_reason
        elif stopped:
            event, level, toast = "crawl.stopped", "warn", False
        else:
            event, level, toast = "crawl.finished", "good", True
        key = {
            "crawl.finished": "crawlFinished",
            "crawl.failed": "crawlFailed",
            "crawl.stopped": "crawlStopped",
        }[event]
        notifications.emit(
            type=event,
            category="crawl",
            level=level,
            title_key=f"notification.{key}.title",
            title_params={
                "platform": platform,
                "target": target,
                "target_more": target_more,
            },
            body_key=f"notification.{key}.body",
            body_params=body_params,
            detail=stop_reason if event == "crawl.failed" else "",
            dedupe_key=f"crawl:{platform}:{run_id}:result",
            action={"kind": "crawl_run", "ref": run_id},
            origin=str(data.get("origin") or "manual"),
            toast=toast,
        )

    def get_log_queue(self) -> asyncio.Queue:
        """Get or create log queue"""
        return _LOG_BUS.get_queue()

    def _create_log_entry(self, message: str, level: str = "info") -> LogEntry:
        """Create log entry（进入共享日志流，同时落盘到本平台当前运行的日志文件）"""
        entry = LogEntry(
            id=_LOG_BUS.next_id(),
            timestamp=datetime.now().strftime("%H:%M:%S"),
            level=level,
            message=message
        )
        _LOG_BUS.append(entry)
        self._persist_log(entry)
        return entry

    def _persist_log(self, entry: LogEntry) -> None:
        if self._log_path is None:
            return
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._log_path, "a", encoding="utf-8") as handle:
                handle.write(entry.model_dump_json() + "\n")
        except OSError:
            pass

    def restore_logs(self) -> None:
        """从日志目录恢复最近一次运行的日志（池在启动时统一调用；测试可单独调）。"""
        self._log_path = _LOG_BUS.restore(self.log_dir)

    async def _push_log(self, entry: LogEntry):
        """Push log to queue"""
        _LOG_BUS.push(entry)

    def _parse_log_level(self, line: str) -> str:
        """Parse log level"""
        line_upper = line.upper()
        if _is_benign_error_line(line):
            return "warning"
        if "ERROR" in line_upper or "FAILED" in line_upper:
            return "error"
        elif "WARNING" in line_upper or "WARN" in line_upper:
            return "warning"
        elif "SUCCESS" in line_upper or "完成" in line or "成功" in line:
            return "success"
        elif "DEBUG" in line_upper:
            return "debug"
        return "info"

    async def start(
        self,
        config: CrawlerStartRequest,
        headless_fallback: bool = False,
        resume_checkpoint: Optional[dict] = None,
    ) -> bool:
        """Start crawler process

        ``headless_fallback=True`` 表示这是「无头被拦之后自动改用有头重跑」的那一次：
        它本身不再触发下一轮降级。
        ``resume_checkpoint`` 是重试链路传入的源任务断点；detail→detail 时并入
        新进度文件，评论游标与已处理清单才能跨代存活。
        """
        async with self._lock:
            if self.process and self.process.poll() is None:
                return False

            # 整理页没填 Cookie 时取平台配置里存的那份，登录方式随之切成 cookie；
            # 没指定账号时这里会做自动轮换，resolved_account 是本次实际采用的账号
            request_account_id = str(config.account_id or "").strip()
            cookies, login_type, login_source, resolved_account = (
                platform_auth.resolve_crawl_login(
                    config.platform.value,
                    config.cookies,
                    config.login_type.value,
                    config.account_id,
                )
            )
            updates = {}
            if cookies != config.cookies:
                updates["cookies"] = cookies
            if login_type != config.login_type.value:
                updates["login_type"] = LoginTypeEnum(login_type)
            if resolved_account != request_account_id:
                updates["account_id"] = resolved_account
            if updates:
                config = config.model_copy(update=updates)

            # Clear old logs（共享日志流随新一次整理重置；WS 队列对象保持不变，
            # 避免广播协程持有旧引用）
            _LOG_BUS._logs = []
            _LOG_BUS._log_id = 0
            self._risk_control_seen = False
            self._human_verify_notified = False
            self._last_error_line = None
            if not headless_fallback:
                self._headless_fallback_used = False
            self._cleanup_skip_file()

            # Drain pending log queue
            log_queue = _LOG_BUS.get_queue()
            try:
                while True:
                    log_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass

            # Build command line arguments
            # settings.account_id 存请求原始值（''=自动轮换），重试时据此重新
            # 轮换而不是把上轮轮换结果钉死；progress 主体记录解析后的账号。
            progress = self._build_progress(config, request_account_id=request_account_id)
            self._merge_resume_checkpoint(progress, resume_checkpoint, config)
            self._progress = progress
            self._log_path = self.log_dir / f"{progress['run_id']}.log"
            progress_file_ready = True

            headless = await self._resolve_headless(
                config, login_source, force_headed=headless_fallback
            )
            self._last_headless = headless
            skip_ids_path = None
            try:
                skip_ids_path, skip_count = await asyncio.to_thread(
                    self._prepare_creator_skip, config, progress["run_id"]
                )
            except OSError as exc:
                skip_count = 0
                entry = self._create_log_entry(
                    f"跳过已整理清单生成失败（{exc}），本次按全量整理", "warning"
                )
                await self._push_log(entry)
            if skip_count:
                entry = self._create_log_entry(
                    f"已跳过本地已整理的 {skip_count} 条作品，本次只整理新增作品", "info"
                )
                await self._push_log(entry)
            preview_path = None
            if config.preview_only:
                preview_kind = (
                    "search" if config.crawler_type.value == "search" else "homefeed"
                )
                preview_path = (
                    RUNTIME_DIR
                    / f"{preview_kind}_preview_{config.platform.value}_{progress['run_id']}.json"
                )
            cmd = self._build_command(config, headless, skip_ids_path, preview_path)

            try:
                # Always seed the file so an untracked run cannot show the previous run's counts.
                await asyncio.to_thread(self._write_progress, progress)
            except OSError as exc:
                self._progress = None
                progress_file_ready = False
                try:
                    self.progress_path.unlink()
                except OSError:
                    pass
                entry = self._create_log_entry(
                    f"Failed to prepare crawl progress file: {exc}", "warning"
                )
                await self._push_log(entry)

            # Log start information
            entry = self._create_log_entry(f"Starting crawler: {' '.join(cmd)}", "info")
            await self._push_log(entry)

            try:
                rt_settings = runtime_settings.get()
                env = {
                    **os.environ,
                    "PYTHONUNBUFFERED": "1",
                    "MW_SLEEP_INTERVAL_SEC": str(rt_settings.get("sleep_interval_sec", 3.5)),
                    "MW_MAX_CONCURRENCY": str(rt_settings.get("max_concurrency", 2)),
                    "MW_PREFERRED_VIDEO_QUALITY": str(rt_settings.get("preferred_video_quality", "1080p")),
                }
                if progress_file_ready:
                    env[PROGRESS_ENV] = str(self.progress_path)
                if config.origin == "auto" and config.platform.value == "dy":
                    # 自动跟踪一轮内复用同一个无头 Chrome，避免每位创作者重开会话
                    env["MW_TRACKING_BROWSER"] = "reuse"
                env.update(self._headed_window_env(headless, config.headless))
                # Start subprocess
                # 按字节而不是 text=True 读：爬虫子进程的中文输出是 GBK，
                # 文本模式会在读取线程里解码并可能把线程打死（日志流静默中断）。
                self.process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    bufsize=-1,
                    cwd=crawler_cwd(),
                    env=env
                )

                self.status = "running"
                self.started_at = datetime.now()
                self.current_config = config
                try:
                    await asyncio.to_thread(run_history.record_run, progress)
                except OSError:
                    pass
                start_target, start_target_more = _notification_target(progress)
                notifications.emit(
                    type="crawl.started",
                    category="crawl",
                    level="info",
                    title_key="notification.crawlStarted.title",
                    title_params={
                        "platform": config.platform.value,
                        "target": start_target,
                        "target_more": start_target_more,
                    },
                    body_key="notification.crawlStarted.body",
                    body_params={
                        "mode": config.crawler_type.value,
                        "targets": len(progress.get("queries") or []),
                    },
                    dedupe_key=f"crawl:{config.platform.value}:{progress['run_id']}:started",
                    action={"kind": "crawl_run", "ref": progress["run_id"]},
                    origin=config.origin or "manual",
                    toast=False,
                )

                entry = self._create_log_entry(
                    f"Crawler started on platform: {config.platform.value}, type: {config.crawler_type.value}",
                    "success"
                )
                await self._push_log(entry)

                # Start log reading task
                self._read_task = asyncio.create_task(self._read_output())

                return True
            except Exception as e:
                self.status = "error"
                self._progress = None
                self._cleanup_skip_file()
                try:
                    self.progress_path.unlink()
                except OSError:
                    pass
                entry = self._create_log_entry(f"Failed to start crawler: {str(e)}", "error")
                await self._push_log(entry)
                return False

    async def enqueue(self, config: CrawlerStartRequest) -> dict:
        """Enqueue a crawler task into the FIFO queue; starts immediately if idle."""
        started = await self.start(config)
        if started:
            return {
                "status": "started",
                "queued": False,
                "queue_size": len(self.pending_queue),
            }
        self.pending_queue.append(config)
        entry = self._create_log_entry(
            f"任务已加入 FIFO 等待队列 (platform={config.platform.value}, 当前排队数={len(self.pending_queue)})",
            "info",
        )
        await self._push_log(entry)
        return {
            "status": "queued",
            "queued": True,
            "queue_size": len(self.pending_queue),
        }

    async def stop(self) -> bool:
        """Stop crawler process"""
        async with self._lock:
            if not self.process or self.process.poll() is not None:
                return False

            self.status = "stopping"
            try:
                data = self._read_progress() or (dict(self._progress) if self._progress else None)
                if data is not None:
                    data["stopped"] = True
                    self._write_progress(data)
                    self._progress = data
            except OSError:
                pass
            entry = self._create_log_entry("Stopping crawler process...", "warning")
            await self._push_log(entry)

            try:
                if os.name == "nt":
                    # uv spawns python (and its CDP browser) as child processes;
                    # terminating uv alone would leave the crawl running.
                    subprocess.run(
                        ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )
                else:
                    self.process.send_signal(signal.SIGTERM)

                # Wait for graceful exit (up to 15 seconds)
                for _ in range(30):
                    if self.process.poll() is not None:
                        break
                    await asyncio.sleep(0.5)

                # If still not exited, force kill
                if self.process.poll() is None:
                    entry = self._create_log_entry("Process not responding, sending SIGKILL...", "warning")
                    await self._push_log(entry)
                    self.process.kill()

                entry = self._create_log_entry("Crawler process terminated", "info")
                await self._push_log(entry)

            except Exception as e:
                entry = self._create_log_entry(f"Error stopping crawler: {str(e)}", "error")
                await self._push_log(entry)

            self.status = "idle"
            self.current_config = None
            self._cleanup_skip_file()
            self._finalize_progress()
            self._notify_crawl_result()

            # Cancel log reading task
            if self._read_task:
                self._read_task.cancel()
                self._read_task = None

            return True

    def get_status(self) -> dict:
        """Get current status"""
        return {
            "status": self.status,
            "platform": self.current_config.platform.value if self.current_config else None,
            "crawler_type": self.current_config.crawler_type.value if self.current_config else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "error_message": None,
            "progress": self._read_progress() if self._progress else None,
        }

    async def _resolve_headless(
        self,
        config: CrawlerStartRequest,
        login_source: str = "none",
        force_headed: bool = False,
    ) -> bool:
        """Resolve the headless setting; when valid credentials exist, run in background headless mode.

        抖音例外：无头一律被下发验证码中间页，`auto` 模式（含手动整理）直接有头离屏。
        ``force_headed`` 用于「无头被平台判定成自动化、拿不到数据」之后的自动重跑：
        这一次不看凭证、不看用户偏好，直接用有头跑，窗口挪到屏幕外。
        """
        if config.platform.value in ("yt", "rdt", "bsy", "dvt", "mst", "feed", "ig", "x", "tk"):
            label = {
                "yt": "YouTube",
                "rdt": "Reddit",
                "bsy": "Bluesky",
                "dvt": "Dev.to",
                "mst": "Mastodon",
                "feed": "RSS",
                "ig": "Instagram",
                "x": "X (Twitter)",
                "tk": "TikTok",
            }[config.platform.value]
            entry = self._create_log_entry(f"{label} 整理不依赖浏览器，本次直接运行（后台无头模式）", "info")
            await self._push_log(entry)
            return True
        if force_headed:
            entry = self._create_log_entry(
                "上一次用无头模式运行被平台判定为自动化访问，本次自动改用有头模式重跑"
                "（窗口默认在屏幕外，不影响正常使用；平台要求人机验证时会自动把窗口显示出来）",
                "warning",
            )
            await self._push_log(entry)
            return False
        if config.platform.value == "dy" and (
            str(config.origin or "") in ("auto", "knowledge")
            or str(config.headless or "auto") != "headless"
        ):
            # 抖音对无头浏览器一律下发「验证码中间页」，一条数据都拿不到：手动整理
            # 也直接从有头开始（与自动追更一致），不再先跑一遍注定被拦的无头、再
            # 改成有头重跑。窗口默认在屏幕外，需要拖滑块时 human_verify 会把它显示
            # 出来；只有用户明确选「无头」才保持无头（_should_fallback_headed 不覆盖）。
            if str(config.headless or "") == "headed":
                text = (
                    "抖音对无头浏览器会直接下发人机验证、拿不到数据：本次按你的选择"
                    "以有头模式运行（窗口可见）"
                )
            else:
                text = (
                    "抖音对无头浏览器会直接下发人机验证、拿不到数据：本次以有头模式在屏幕外运行"
                    "（需要拖滑块时窗口会自动显示出来）"
                )
            entry = self._create_log_entry(text, "info")
            await self._push_log(entry)
            return False
        if config.cookies.strip() or login_source in ("manual", "platform_config", "platform_config_profile"):
            entry = self._create_log_entry(
                "已读取已保存的有效平台登录凭证，本次自动复用（后台静默运行，不弹出浏览器窗口）", "info"
            )
            await self._push_log(entry)
            return True
        if config.headless == "headless":
            return True
        if config.headless == "headed":
            return False

        entry = self._create_log_entry(
            "未检测到平台登录凭证：本次以有头模式在屏幕外运行；"
            "如需登录请在采集页点「登录」扫码，或到「系统管理 › 平台配置」登录后重试",
            "info",
        )
        await self._push_log(entry)
        return False

    @staticmethod
    def _headed_window_env(headless: bool, mode: str = "auto") -> dict:
        """自动 / 降级重跑的有头整理窗口一律挪到屏幕外：这类窗口由自动化控制，用户
        既操作不了也看不清人机验证，弹到面前只会挡住正常使用（AGENTS.md 第 4 条）。
        只有用户明确选了「显示窗口」才留在屏幕上——那是他主动要看，不能藏起来。"""
        if headless or mode == "headed":
            return {}
        return {"MW_HEADED_OFFSCREEN": "1"}

    def _build_command(
        self,
        config: CrawlerStartRequest,
        headless: bool,
        skip_ids_path: Optional[Path] = None,
        preview_path: Optional[Path] = None,
    ) -> list:
        cmd = crawler_command()

        cmd.extend(["--platform", config.platform.value])
        cmd.extend(["--lt", config.login_type.value])
        cmd.extend(["--type", config.crawler_type.value])
        cmd.extend(["--save_data_option", config.save_option.value])

        # Pass different arguments based on crawler type
        if config.crawler_type.value == "search" and config.keywords:
            cmd.extend(["--keywords", config.keywords])
        elif config.crawler_type.value == "detail" and config.specified_ids:
            cmd.extend(["--specified_id", config.specified_ids])
        elif config.crawler_type.value == "creator" and config.creator_ids:
            cmd.extend(["--creator_id", config.creator_ids])

        if config.crawler_type.value == "creator":
            cmd.extend(["--creator_scope", config.creator_scope])
            if config.creator_since_date:
                cmd.extend(["--creator_since_date", config.creator_since_date])
            if config.creator_resume != "none":
                cmd.extend(["--creator_resume", config.creator_resume])
                cmd.extend(["--creator_boundary", str(config.creator_boundary)])
                if config.creator_boundary_id:
                    cmd.extend(["--creator_boundary_id", config.creator_boundary_id])
            if config.platform.value == "dy" and skip_ids_path is not None:
                cmd.extend(["--creator_skip_ids", str(skip_ids_path)])

        if config.start_page != 1:
            cmd.extend(["--start", str(config.start_page)])
        if config.resume_page > 0:
            cmd.extend(["--resume_page", str(config.resume_page)])
            cmd.extend(["--resume_keyword_index", str(config.resume_keyword_index)])
        if config.resume_detail_ids:
            cmd.extend(["--resume_detail_ids", ",".join(config.resume_detail_ids)])

        comments_enabled = (
            config.enable_comments
            and config.platform.value not in NO_COMMENT_PLATFORMS
        )
        cmd.extend(["--get_comment", "true" if comments_enabled else "false"])
        cmd.extend(["--get_sub_comment", "true" if config.enable_sub_comments else "false"])
        cmd.extend(["--get_media", "true" if config.enable_media else "false"])
        if config.platform.value == "yt" and config.subtitle_langs:
            cmd.extend(["--subtitle_langs", config.subtitle_langs])

        if config.max_notes_count is not None:
            cmd.extend(["--crawler_max_notes_count", str(config.max_notes_count)])

        if config.max_comments_count is not None:
            cmd.extend(["--max_comments_count_singlenotes", str(config.max_comments_count)])

        if config.cookies:
            cmd.extend(["--cookies", config.cookies])

        if config.account_id:
            cmd.extend(["--account_id", config.account_id])

        if config.preview_only and preview_path is not None:
            cmd.extend(["--preview_only", "true"])
            cmd.extend(["--homefeed_preview_path", str(preview_path)])

        cmd.extend(["--headless", "true" if headless else "false"])

        return cmd

    async def _read_output(self):
        """Asynchronously read process output"""
        loop = asyncio.get_event_loop()

        try:
            while self.process and self.process.poll() is None:
                # Read a line in thread pool（字节流，逐行解码，GBK 也不会炸）
                raw_line = await loop.run_in_executor(
                    None, self.process.stdout.readline
                )
                line = decode_console(raw_line).strip()
                if line:
                    self._note_risk_control(line)
                    self._note_human_verification(line)
                    level = self._parse_log_level(line)
                    if level == "error" and "event loop is closed" not in line.lower() and "target page, context or browser has been closed" not in line.lower():
                        self._last_error_line = line
                    entry = self._create_log_entry(line, level)
                    await self._push_log(entry)

            # Read remaining output
            if self.process and self.process.stdout:
                remaining = await loop.run_in_executor(
                    None, self.process.stdout.read
                )
                text = decode_console(remaining)
                if text:
                    for line in text.strip().split('\n'):
                        if line.strip():
                            clean_line = line.strip()
                            self._note_risk_control(clean_line)
                            self._note_human_verification(clean_line)
                            level = self._parse_log_level(clean_line)
                            if level == "error" and "event loop is closed" not in clean_line.lower() and "target page, context or browser has been closed" not in clean_line.lower():
                                self._last_error_line = clean_line
                            entry = self._create_log_entry(clean_line, level)
                            await self._push_log(entry)

            # Process ended
            if self.status == "running":
                exit_code = self.process.returncode if self.process else -1
                if exit_code != 0:
                    self._record_exit(exit_code)
                reason = self._progress_stop_reason()
                if not reason and self._risk_control_seen:
                    reason = "risk_control"

                # 无头被拦是这次产品级已知的问题：同一批任务里有的成功有的失败，
                # 差的就是平台那一刻认没认出无头。这里自动改用有头重跑一次，
                # 用户不用自己去点重试，也不会被误导去重新扫码。
                if self._should_fallback_headed(reason):
                    self._headless_fallback_used = True
                    self.status = "idle"
                    self._cleanup_skip_file()
                    if reason == "human_verification":
                        fallback_text = (
                            "抖音要求人工完成滑块验证，无头窗口里没人能操作；正在改用有头模式重跑，"
                            "需要验证时浏览器窗口会自动显示出来，请拖动滑块，完成后会自动继续采集"
                        )
                    else:
                        fallback_text = "无头模式被平台拦截，正在自动改用有头模式重跑本次整理"
                    # 被接管的这次不进任务列表（手动直接删记录、自动标记收尾），
                    # 否则会留下一条没有结束时间、没有原因的红色「失败」，和重跑
                    # 成功的那条并排出现，用户会以为同一条任务既成功又失败。
                    self._finalize_fallback_progress(reason, fallback_text)
                    fallback_entry = self._create_log_entry(fallback_text, "warning")
                    await self._push_log(fallback_entry)
                    asyncio.create_task(
                        self.start(self.current_config, headless_fallback=True)
                    )
                    return

                self._cleanup_skip_file()
                self._finalize_progress()
                self.status = "idle"
                # 整理器自己记下的失败原因（如登录墙、风控）也要体现在日志里，
                # 否则这里写着「成功」，任务列表却是「整理失败」，两处对不上。
                reason = self._progress_stop_reason()
                if exit_code != 0:
                    entry = self._create_log_entry(
                        f"Crawler exited with code: {exit_code}", "warning"
                    )
                elif reason:
                    entry = self._create_log_entry(
                        f"Crawler finished with reason: {reason}", "error"
                    )
                else:
                    entry = self._create_log_entry(
                        "Crawler completed successfully", "success"
                    )
                await self._push_log(entry)

                await self._release_tracking_browser(reason)
                self._notify_crawl_result(reason)

                if self.pending_queue:
                    next_cfg = self.pending_queue.pop(0)
                    asyncio.create_task(self.start(next_cfg))

        except asyncio.CancelledError:
            pass
        except Exception as e:
            entry = self._create_log_entry(f"Error reading output: {str(e)}", "error")
            await self._push_log(entry)


class CrawlerManagerPool:
    """按平台一个整理槽：同平台排队串行，跨平台并行。

    平台之间各有独立的浏览器 profile、登录态与风控策略，互不依赖；
    同一平台的 profile/Cookie 不能被两个整理进程同时使用（会 profile locked），
    所以并发粒度是平台。日志统一进共享 LogBus（日志页是一个控制台）。
    """

    def __init__(self):
        self._managers: Dict[str, CrawlerManager] = {}
        # 兼容槽：老测试/老代码直接给单例塞 process 模拟「在跑/空闲」
        self._compat_process = None
        self._compat_status: Optional[str] = None
        self._compat_config = None
        self._compat_progress = None
        self.restore_logs()

    # ---- 兼容属性：旧单例上的实例字段，现在代理到共享 LogBus / 兼容槽 ----

    @property
    def _logs(self) -> List[LogEntry]:
        return _LOG_BUS._logs

    @_logs.setter
    def _logs(self, value: List[LogEntry]) -> None:
        _LOG_BUS._logs = value

    @property
    def _log_id(self) -> int:
        return _LOG_BUS._log_id

    @_log_id.setter
    def _log_id(self, value: int) -> None:
        _LOG_BUS._log_id = value

    @property
    def _progress(self):
        return self._compat_progress

    @_progress.setter
    def _progress(self, value) -> None:
        self._compat_progress = value

    @property
    def current_config(self):
        return self._compat_config

    @current_config.setter
    def current_config(self, value) -> None:
        self._compat_config = value

    @staticmethod
    def slot_key(platform: str, account_id: str = "") -> str:
        plat = (platform or "").strip().lower() or "dy"
        acc = (account_id or "").strip()
        return f"{plat}::{acc}" if acc else plat

    def get(self, platform: str, account_id: str = "") -> CrawlerManager:
        plat = (platform or "").strip().lower() or "dy"
        key = self.slot_key(plat, account_id)
        mgr = self._managers.get(key)
        if mgr is None:
            mgr = CrawlerManager(plat, slot_key=key)
            self._managers[key] = mgr
        return mgr

    @property
    def managers(self) -> List[CrawlerManager]:
        return list(self._managers.values())

    def restore_logs(self) -> None:
        _LOG_BUS.restore(CRAWLER_LOG_DIR)

    @property
    def logs(self) -> List[LogEntry]:
        return _LOG_BUS.logs

    def get_run_logs(self, run_id: str, limit: int = 500) -> List[LogEntry]:
        """读取指定整理任务 run_id 的专属运行日志（优先从 CRAWLER_LOG_DIR/{run_id}.log 读取）。"""
        safe_id = "".join(
            ch for ch in (run_id or "").strip() if ch.isalnum() or ch in ("-", "_")
        )
        if not safe_id:
            return []
        log_file = CRAWLER_LOG_DIR / f"{safe_id}.log"
        entries: List[LogEntry] = []
        if log_file.is_file():
            try:
                with open(log_file, "r", encoding="utf-8") as handle:
                    for line in handle:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            entries.append(LogEntry.model_validate_json(line))
                        except ValueError:
                            continue
            except OSError:
                pass
        if not entries:
            for mgr in self.managers:
                prog = mgr._progress or mgr._read_progress() or {}
                if str(prog.get("run_id") or "") == safe_id:
                    entries = list(_LOG_BUS.logs)
                    break
        if limit > 0 and len(entries) > limit:
            return entries[-limit:]
        return entries

    def get_log_queue(self) -> asyncio.Queue:
        return _LOG_BUS.get_queue()

    async def start(
        self,
        config: CrawlerStartRequest,
        headless_fallback: bool = False,
        resume_checkpoint: Optional[dict] = None,
    ) -> bool:
        """按平台路由到对应 worker。

        ``headless_fallback`` / ``resume_checkpoint`` 必须原样透传：重试链路
        （``/runs/{run_id}/retry``）要带源任务断点，降级重跑要带 ``True``。
        池这一层不转发的话，调用方传关键字参数会直接 TypeError → 接口 500。
        """
        return await self.get(
            config.platform.value,
            getattr(config, "account_id", "") or "",
        ).start(
            config,
            headless_fallback=headless_fallback,
            resume_checkpoint=resume_checkpoint,
        )

    def _build_progress(
        self, config: CrawlerStartRequest, request_account_id: str = ""
    ) -> dict:
        """兼容老测试：按请求里的平台路由到对应 worker。

        ``request_account_id`` 是采集请求里的原始账号值（''=自动轮换），
        写进 settings 供重试时还原语义。
        """
        return self.get(
            config.platform.value,
            request_account_id or getattr(config, "account_id", "") or "",
        )._build_progress(
            config, request_account_id=request_account_id
        )

    async def enqueue(self, config: CrawlerStartRequest) -> dict:
        return await self.get(
            config.platform.value,
            getattr(config, "account_id", "") or "",
        ).enqueue(config)

    async def stop(self, platform: Optional[str] = None) -> bool:
        """停掉指定平台（含该平台下所有账号槽）；不给平台就停掉所有在跑的整理。"""
        if platform:
            target = (platform or "").strip().lower() or "dy"
            stopped = False
            for mgr in list(self.managers):
                if mgr.platform == target and await mgr.stop():
                    stopped = True
            return stopped
        stopped = False
        for mgr in list(self.managers):
            if await mgr.stop():
                stopped = True
        return stopped

    def is_running(self, platform: Optional[str] = None) -> bool:
        # 兼容槽模拟的是「全局在跑」语义，优先判定（老测试靠它注入运行态）
        compat = self._compat_process
        if compat is not None and compat.poll() is None:
            return True
        if platform:
            target = (platform or "").strip().lower() or "dy"
            return any(mgr.platform == target and mgr.is_running for mgr in self.managers)
        return any(mgr.is_running for mgr in self.managers)

    @property
    def process(self):
        """兼容旧代码的「全局进程」读取：兼容槽优先，其次任一在跑的进程。"""
        if self._compat_process is not None:
            return self._compat_process
        for mgr in self.managers:
            if mgr.is_running:
                return mgr.process
        return None

    @process.setter
    def process(self, value) -> None:
        self._compat_process = value

    @property
    def status(self) -> str:
        if self._compat_status is not None:
            return self._compat_status
        return "running" if self.is_running() else "idle"

    @status.setter
    def status(self, value) -> None:
        self._compat_status = value

    @property
    def pending_queue(self) -> List[CrawlerStartRequest]:
        return [cfg for mgr in self.managers for cfg in mgr.pending_queue]

    def get_status(self) -> dict:
        """聚合状态：顶层字段兼容旧的单任务语义，platforms 带各平台明细。"""
        active = [m for m in self.managers if m.status in ("running", "stopping")]
        with_progress = [m for m in self.managers if m._progress]
        if active:
            primary = max(active, key=lambda m: m.started_at or datetime.min)
        elif with_progress:
            # 有进度快照的优先（最近一次真正跑过的平台）
            primary = max(with_progress, key=lambda m: m.started_at or datetime.min)
        elif self.managers:
            primary = max(self.managers, key=lambda m: m.started_at or datetime.min)
        else:
            primary = None
        legacy = (
            primary.get_status()
            if primary is not None
            else {
                "status": "idle",
                "platform": None,
                "crawler_type": None,
                "started_at": None,
                "error_message": None,
                "progress": None,
            }
        )
        # 兼容槽：老测试直接在单例上注入 status/_progress
        if self._compat_status is not None:
            legacy["status"] = self._compat_status
        if self._compat_progress is not None:
            legacy["progress"] = self.get("dy")._read_progress()
        legacy["platforms"] = {
            key: mgr.get_status() for key, mgr in self._managers.items()
        }
        return legacy


# Global singleton
crawler_manager = CrawlerManagerPool()
