# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布任务队列（docs/14 v2 §9 M3）。

一次多平台拆成 N 条任务，每条任务绑定**一个平台 + 一条通道**；同一作品对
YouTube 只生成一条（通道单选，禁止自动 failover，否则会产生重复作品）。

状态机 ``queued → preparing → uploading → verifying → succeeded``，任意阶段
可转 ``failed`` / ``canceled``。单并发由 ``ThreadPoolExecutor(max_workers=1)``
保证；上传 provider 是同步阻塞的（Playwright / httpx），因此在线程里跑，不占
FastAPI 的事件循环。

范式照 ``link_download.py:747`` 的 ``LinkDownloadManager``：原子写、
``paths.RUNTIME_DIR`` 跟随数据目录热切换、重启收编。收编策略是**把残留的
活跃任务标 failed 并保留 upload_session_uri**，不假装它还在跑；用户用
「重试」显式重发，且重试沿用原通道。

幂等键 = ``file_hash : platform : channel``。切通道后不算重复；失败/取消的
任务不占用幂等键，可以重试。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import paths

from .. import notifications
from . import channels, registry
from .base import PublishError
from .channels.base import UploadRequest

STORE_NAME = "publish_tasks.json"
ACTIVE = ("queued", "preparing", "uploading", "verifying")
TERMINAL = ("succeeded", "failed", "canceled")


def _now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _parse_scheduled_at(raw: str) -> Optional[datetime]:
    text = str(raw or "").strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise PublishError("定时发布时间格式无效", "请选择有效的日期和时间。") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    now = datetime.now().astimezone()
    if dt.timestamp() <= now.timestamp() - 30:
        raise PublishError("定时发布时间已过期", "请选择晚于当前时间的发布时间。")
    return dt.astimezone()


def _store_path() -> Path:
    # 运行时取，不缓存：用户在设置里换数据目录时任务记录要跟着搬家。
    return Path(paths.RUNTIME_DIR) / STORE_NAME


def _file_hash(path: Path) -> str:
    stat = path.stat()
    raw = f"{path.resolve()}|{stat.st_size}|{int(stat.st_mtime)}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


class PublishManager:
    def __init__(
        self,
        store_path: Optional[Path] = None,
        autostart: bool = True,
        max_workers: int = 1,
    ) -> None:
        self._store = store_path
        self._autostart = autostart
        self._lock = threading.RLock()
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._timers: Dict[str, threading.Timer] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="publish"
        )
        self._load()

    # ------------------------------------------------------------------ 持久化

    @property
    def path(self) -> Path:
        return self._store if self._store is not None else _store_path()

    def _load(self) -> None:
        path = self.path
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        items = payload.get("tasks", []) if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            return
        rearm: List[tuple[str, float]] = []
        now_ts = datetime.now().astimezone().timestamp()
        with self._lock:
            for item in items:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                scheduled_ts = float(item.get("scheduled_ts") or 0.0)
                if item.get("status") == "queued" and scheduled_ts > now_ts:
                    self._tasks[str(item["id"])] = item
                    rearm.append((str(item["id"]), max(0.1, scheduled_ts - now_ts)))
                    continue
                if item.get("status") in ACTIVE:
                    item["status"] = "failed"
                    item["error"] = "服务重启时任务未完成，请用「重试」重新发起"
                    item["finished_at"] = _now()
                self._tasks[str(item["id"])] = item
        self._persist()
        if self._autostart:
            for task_id, delay in rearm:
                self._schedule_timer(task_id, delay)

    def _persist(self) -> None:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        with self._lock:
            payload = {"version": 1, "tasks": list(self._tasks.values())}
            temp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        os.replace(temp, path)

    def _update(self, task_id: str, **changes: Any) -> Optional[Dict[str, Any]]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            task.update(changes)
            self._persist()
            return dict(task)

    # ------------------------------------------------------------------ 建单

    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        work_id = str(payload.get("work_id") or "").strip()
        if not work_id:
            raise PublishError("缺少作品 ID", "请先在待发布列表里选一个作品。")

        # 延迟导入，避免 manager ↔ works 循环依赖。
        from . import works

        try:
            path = works.work_file(work_id)
        except PublishError:
            raise
        except Exception as exc:  # pragma: no cover - 防御性
            raise PublishError("作品文件不可读", str(exc)) from exc
        if not path.is_file():
            raise PublishError(
                "作品文件不在本机", "素材可能已被移动或删除，请回到素材库确认。"
            )

        platforms = [str(item).strip() for item in (payload.get("platforms") or [])]
        if not platforms:
            raise PublishError("请至少选择一个发布平台", "发布任务没有目标平台。")
        if len(set(platforms)) != len(platforms):
            raise PublishError("平台重复", "同一平台一次只能发布一条作品。")

        channel_map = {
            str(key): str(value)
            for key, value in dict(payload.get("channels") or {}).items()
        }
        visibility_map = {
            str(key): str(value)
            for key, value in dict(payload.get("visibilities") or {}).items()
        }
        data = registry.list_platforms()
        by_platform = {item["code"]: item for item in data["platforms"]}
        channel_index = {
            channel["code"]: (platform, channel)
            for platform in data["platforms"]
            for channel in platform["channels"]
        }

        selected = []
        for platform_code in platforms:
            platform = by_platform.get(platform_code)
            if platform is None or platform.get("planned"):
                raise PublishError(
                    "平台尚不支持发布", f"平台码 {platform_code!r} 不在可发布清单里。"
                )
            codes = [item["code"] for item in platform["channels"]]
            chosen = channel_map.get(platform_code, "").strip()
            if not chosen:
                chosen = next(
                    (
                        item["code"]
                        for item in platform["channels"]
                        if item.get("default")
                    ),
                    codes[0] if codes else "",
                )
            if chosen not in codes:
                raise PublishError(
                    "发布通道不存在",
                    f"通道 {chosen!r} 不属于 {platform['name']}。",
                )
            channel = channel_index[chosen][1]
            if not channel["ready"]:
                raise PublishError(
                    "发布通道尚未就绪",
                    str(channel.get("reason") or "请到「发布设置」完成授权配置。"),
                )
            platform_codes = [
                str(item.get("code") if isinstance(item, dict) else item)
                for item in (platform.get("visibilities") or [])
            ]
            visibility = (
                visibility_map.get(platform_code, "").strip()
                or str(platform.get("default_visibility") or "private")
            )
            if platform_codes and visibility not in platform_codes:
                raise PublishError(
                    "可见性不支持",
                    f"{platform['name']} 没有 {visibility!r} 这一档。",
                )
            channel_codes = [
                str(item) for item in (channel.get("visibilities") or [])
            ] or platform_codes
            if channel_codes and visibility not in channel_codes:
                raise PublishError(
                    f"「{channel['name']}」不支持该可见性",
                    f"{platform['name']} 的「{channel['name']}」通道只能选 "
                    f"{'/'.join(channel_codes)}"
                    + ("，公开请改用「Data API v3」通道。" if platform_code == "youtube" else "。"),
                )
            selected.append((platform_code, chosen, platform, channel, visibility))

        scheduled_dt = _parse_scheduled_at(str(payload.get("scheduled_at") or ""))
        scheduled_display = (
            scheduled_dt.strftime("%Y-%m-%d %H:%M:%S") if scheduled_dt else ""
        )
        scheduled_ts = scheduled_dt.timestamp() if scheduled_dt else 0.0
        delay_seconds = (
            max(0.0, scheduled_ts - datetime.now().astimezone().timestamp())
            if scheduled_dt
            else 0.0
        )

        file_hash = _file_hash(path)
        common = {
            "work_id": work_id,
            "file_path": str(path),
            "file_hash": file_hash,
            "title": str(payload.get("title") or path.stem)[:100],
            "description": str(payload.get("description") or ""),
            "tags": [str(tag) for tag in (payload.get("tags") or [])][:20],
            "platform_fields": dict(payload.get("platform_fields") or {}),
            "options": dict(payload.get("options") or {}),
            "subtitle_paths": {
                str(key): str(value)
                for key, value in dict(payload.get("subtitle_paths") or {}).items()
            },
            "account_id": str(payload.get("account_id") or ""),
            "duration": float(payload.get("duration") or 0.0),
        }

        created: List[Dict[str, Any]] = []
        duplicates: List[Dict[str, Any]] = []
        with self._lock:
            for platform_code, code, platform, channel, visibility in selected:
                key = f"{file_hash}:{platform_code}:{code}"
                existing = next(
                    (
                        item
                        for item in self._tasks.values()
                        if item.get("idempotency_key") == key
                        and item.get("status") not in ("failed", "canceled")
                    ),
                    None,
                )
                if existing is not None:
                    duplicates.append(self._public(existing))
                    continue
                task: Dict[str, Any] = {
                    "id": uuid.uuid4().hex[:16],
                    "idempotency_key": key,
                    "platform": platform_code,
                    "platform_name": platform["name"],
                    "channel": code,
                    "channel_label": channel.get("name") or channel.get("label") or code,
                    "capability_snapshot": dict(channel.get("capabilities") or {}),
                    "requested_visibility": visibility,
                    "actual_visibility": "unknown",
                    "platform_item_id": "",
                    "platform_url": "",
                    "warnings": [],
                    "verified": False,
                    "status": "queued",
                    "stage": f"定时 {scheduled_display}" if scheduled_display else "排队中",
                    "progress": 0.0,
                    "error": "",
                    "retry_count": 0,
                    "created_at": _now(),
                    "finished_at": "",
                    "scheduled_at": scheduled_display,
                    "scheduled_ts": scheduled_ts,
                    "upload_session_uri": "",
                    **common,
                }
                self._tasks[task["id"]] = task
                created.append(task["id"])
            self._persist()

        if created and self._autostart:
            for task_id in created:
                if delay_seconds > 0:
                    self._schedule_timer(task_id, delay_seconds)
                else:
                    self._executor.submit(self.run_sync, task_id)
        return {
            "task_ids": created,
            "tasks": [self._public(self._tasks[item]) for item in created],
            "duplicates": duplicates,
        }

    def _schedule_timer(self, task_id: str, delay: float) -> None:
        with self._lock:
            old = self._timers.pop(task_id, None)
            if old is not None:
                old.cancel()
            timer = threading.Timer(delay, self._on_timer_fire, args=(task_id,))
            timer.daemon = True
            self._timers[task_id] = timer
            timer.start()

    def _on_timer_fire(self, task_id: str) -> None:
        with self._lock:
            self._timers.pop(task_id, None)
            task = self._tasks.get(task_id)
            if task is None or task.get("status") != "queued":
                return
            task["stage"] = "排队中"
            self._persist()
        if self._autostart:
            self._executor.submit(self.run_sync, task_id)

    # ------------------------------------------------------------------ 执行

    def run_sync(self, task_id: str) -> None:
        """同步跑一条任务。生产由线程池调用；测试可直接调，避开线程时序。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task["status"] != "queued":
                return
            task["status"] = "preparing"
            task["stage"] = "准备上传"
            self._persist()
            snapshot = dict(task)

        last_written = {"value": -1.0}

        def progress(ratio: float, message: str = "") -> None:
            with self._lock:
                current = self._tasks.get(task_id)
                if current is None or current["status"] in TERMINAL:
                    return
                value = round(max(0.0, min(1.0, float(ratio))) * 100, 1)
                current["progress"] = value
                current["status"] = "uploading" if value < 99 else "verifying"
                if message:
                    current["stage"] = message
                # 进度每 5% 才落一次盘，避免大文件上传时疯狂写 JSON。
                if value - last_written["value"] < 5 and value < 100:
                    return
                last_written["value"] = value
                self._persist()

        request = UploadRequest(
            platform=snapshot["platform"],
            channel=snapshot["channel"],
            work_id=snapshot["work_id"],
            file_path=snapshot["file_path"],
            title=snapshot["title"],
            description=snapshot["description"],
            tags=tuple(snapshot["tags"]),
            requested_visibility=snapshot["requested_visibility"],
            platform_fields=dict(snapshot["platform_fields"]),
            subtitle_paths=dict(snapshot.get("subtitle_paths") or {}),
            duration=float(snapshot.get("duration") or 0.0),
            options=dict(snapshot.get("options") or {}),
            account_id=str(snapshot.get("account_id") or ""),
            upload_session_uri=str(snapshot.get("upload_session_uri") or ""),
            progress=progress,
        )
        try:
            result = channels.run(request)
        except PublishError as exc:
            message = f"{exc.message} {exc.detail}".strip()
            self._update(
                task_id,
                status="failed",
                stage="失败",
                error=message,
                # 失败也要把过程警示留下：否则「上传未确认完成」这类原因跟着异常消失
                warnings=list(getattr(exc, "warnings", []) or request.warnings),
                finished_at=_now(),
                upload_session_uri=request.upload_session_uri,
            )
            self._notify_failed(snapshot, message)
            return
        except Exception as exc:  # pragma: no cover - 第三方异常的兜底
            message = f"上传过程发生未预期错误：{exc}"
            self._update(
                task_id,
                status="failed",
                stage="失败",
                error=message,
                warnings=list(request.warnings),
                finished_at=_now(),
            )
            self._notify_failed(snapshot, message)
            return

        payload = result.as_dict()
        self._update(
            task_id,
            status="succeeded" if result.platform_item_id else "failed",
            stage="已完成" if result.platform_item_id else "读回失败",
            progress=100.0,
            error="" if result.platform_item_id else "平台未返回作品 ID，无法确认发布结果",
            platform_item_id=result.platform_item_id,
            platform_url=result.platform_url,
            requested_visibility=result.requested_visibility
            or snapshot["requested_visibility"],
            actual_visibility=result.actual_visibility,
            warnings=list(result.warnings),
            verified=bool(result.verified),
            platform_fields=dict(result.platform_fields),
            upload_session_uri=result.upload_session_uri,
            finished_at=_now(),
        )
        if result.platform_item_id:
            self._notify_succeeded(snapshot, result)
        else:
            self._notify_failed(snapshot, "平台未返回作品 ID，无法确认发布结果")

    # ------------------------------------------------------------------ 通知

    @staticmethod
    def _notify_failed(snapshot: Dict[str, Any], message: str) -> None:
        """发布失败（含平台判违规）推一条应用内通知，失败本身不受影响。"""
        notifications.emit(
            type="publish.failed",
            category="publish",
            level="bad",
            title_key="notification.publishFailed.title",
            title_params={
                "platform": str(
                    snapshot.get("platform_name") or snapshot.get("platform") or ""
                ),
                "title": str(snapshot.get("title") or ""),
            },
            body_key="notification.publishFailed.body",
            body_params={
                "title": str(snapshot.get("title") or ""),
                "reason": message[:200],
            },
            detail=message,
            dedupe_key=f"publish:{snapshot.get('id')}:failed",
            action={"kind": "publish", "ref": str(snapshot.get("id") or "")},
            origin="manual",
            toast=True,
        )

    @staticmethod
    def _notify_succeeded(snapshot: Dict[str, Any], result: Any) -> None:
        notifications.emit(
            type="publish.completed",
            category="publish",
            level="good",
            title_key="notification.publishCompleted.title",
            title_params={
                "platform": str(
                    snapshot.get("platform_name") or snapshot.get("platform") or ""
                ),
                "title": str(snapshot.get("title") or ""),
            },
            body_key="notification.publishCompleted.body",
            body_params={
                "title": str(snapshot.get("title") or ""),
                "platform": str(
                    snapshot.get("platform_name") or snapshot.get("platform") or ""
                ),
                "visibility": str(result.actual_visibility or "unknown"),
                "url": str(result.platform_url or ""),
            },
            detail=str(result.platform_url or ""),
            dedupe_key=f"publish:{snapshot.get('id')}:completed",
            action={"kind": "publish", "ref": str(snapshot.get("id") or "")},
            origin="manual",
            toast=True,
        )

    # ------------------------------------------------------------------ 操作

    def _public(self, task: Dict[str, Any]) -> Dict[str, Any]:
        # 不下发本机绝对路径与凭据相关字段，前端只拿展示需要的。
        hidden = {
            "file_path",
            "file_hash",
            "idempotency_key",
            "subtitle_paths",
            "account_id",
            "scheduled_ts",
        }
        view = {key: value for key, value in task.items() if key not in hidden}
        # 草稿没有 BV 链接，历史任务里也只存了空串；「查看」统一落到平台草稿箱，
        # 否则用户点不到、以为没上传成功（2026-11-23 B 站实测反馈）。
        if not view.get("platform_url") and view.get("actual_visibility") == "draft":
            view["platform_url"] = channels.draft_box_url(str(view.get("platform") or ""))
        return view

    def list_tasks(self, status: str = "") -> Dict[str, Any]:
        with self._lock:
            items = [self._public(dict(item)) for item in self._tasks.values()]
        items.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        counts = {
            "all": len(items),
            "running": sum(1 for item in items if item["status"] in ACTIVE),
            "done": sum(1 for item in items if item["status"] == "succeeded"),
            "failed": sum(
                1 for item in items if item["status"] in ("failed", "canceled")
            ),
        }
        if status in ("running", "done", "failed"):
            if status == "running":
                items = [item for item in items if item["status"] in ACTIVE]
            elif status == "done":
                items = [item for item in items if item["status"] == "succeeded"]
            else:
                items = [
                    item for item in items if item["status"] in ("failed", "canceled")
                ]
        elif status and status != "all":
            items = [item for item in items if item["status"] == status]
        return {"items": items, "total": len(items), "counts": counts}

    def get(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise PublishError("发布任务不存在", f"任务 {task_id!r} 未找到。", status_code=404)
            return self._public(dict(task))

    def retry(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise PublishError("发布任务不存在", status_code=404)
            if task["status"] not in ("failed", "canceled"):
                raise PublishError(
                    "只有失败或已取消的任务可以重试", "进行中或已成功的任务不支持重试。"
                )
            # 重试沿用原通道，绝不自动 failover 到另一条通道。
            task.update(
                status="queued",
                stage="重新排队",
                progress=0.0,
                error="",
                warnings=[],
                retry_count=int(task.get("retry_count") or 0) + 1,
                finished_at="",
                scheduled_at="",
                scheduled_ts=0.0,
            )
            self._persist()
        if self._autostart:
            self._executor.submit(self.run_sync, task_id)
        return self.get(task_id)

    def cancel(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise PublishError("发布任务不存在", status_code=404)
            if task["status"] != "queued":
                raise PublishError(
                    "只能取消排队中的任务", "上传已经开始，请在完成后到平台侧处理。"
                )
            timer = self._timers.pop(task_id, None)
            if timer is not None:
                timer.cancel()
            task.update(status="canceled", stage="已取消", error="", finished_at=_now())
            self._persist()
        return self.get(task_id)

    def delete(self, task_id: str) -> Dict[str, Any]:
        """删掉一条本地发布记录。

        只动本机的任务记录：平台上已经发出去的作品、Studio 里的草稿、本地视频
        文件都不碰——没有可靠的平台侧删除入口，假装能撤销会更危险。
        活跃任务（排队/上传中）不允许删，避免线程池里跑着的任务留下无主写入。
        """
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise PublishError(
                    "发布任务不存在", f"任务 {task_id!r} 未找到。", status_code=404
                )
            if task["status"] in ACTIVE:
                raise PublishError(
                    "任务还在进行中，不能删除记录",
                    "排队中的可以先用「取消」，上传已经开始的请等它结束再删。",
                )
            self._tasks.pop(task_id, None)
            self._persist()
        return {"ok": True, "id": task_id}

    def published_work_ids(self) -> Set[str]:
        """给 works.py 的「已发布」筛选与计数用。"""
        with self._lock:
            return {
                str(item.get("work_id") or "")
                for item in self._tasks.values()
                if item.get("status") == "succeeded" and item.get("platform_item_id")
            }

    def published_work_counts(self) -> Dict[str, int]:
        """每条成品成功发过几次：发布页行内显示「已发 N 次」。"""
        with self._lock:
            counts: Dict[str, int] = {}
            for item in self._tasks.values():
                if item.get("status") != "succeeded" or not item.get("platform_item_id"):
                    continue
                key = str(item.get("work_id") or "")
                if key:
                    counts[key] = counts.get(key, 0) + 1
            return counts

    def wait_idle(self) -> None:
        """测试辅助：单线程池里排一个空任务，它跑完即代表前面任务都结束了。"""
        self._executor.submit(lambda: None).result()


publish_manager = PublishManager()

__all__ = ["PublishManager", "publish_manager"]
