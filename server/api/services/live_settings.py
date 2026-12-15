# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直播设置：并发配额与录制开关（独立于下载通道）。

按 docs/10 §2.1 的红线，直播并发是**新增独立配置项**，不复用
``download_settings.py`` 的 ``concurrency``。设置落数据目录
``.runtime/live_settings.json``，原子写，文件缺失回落默认 4 路。

本轮（M1）只负责配置与 ``apply_settings`` 钩子；真实队列派发与
ffmpeg 会话由 P1 的 ``LiveSessionManager`` 通过 ``on_apply`` 接入。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, List

DEFAULTS: Dict[str, Any] = {
    "max_concurrency": 4,
    "queue_capacity": 20,
    # 自动录**总闸**（不是「每房间要不要录」）：房间级 live_state.auto_record
    # 才是每个房间的录制意图，默认 False，不会替用户录任何东西。
    # 这里默认 True 是「功能可用」：否则用户在房间上打开了自动录，总闸却关着，
    # 表现就是「开了没反应」——那种沉默比多录一段片子更糟。
    # 它的实际用途是**一键暂停全部自动录**（出门/临时腾带宽）。
    "auto_record": True,
    "prefetch_enabled": False,
    "prefetch_max_mb": 96,
    "reconnect_max": 3,
    "record_max_gb": 50,
    # 只看不录的环形缓冲长度（秒）。默认 36 秒 = 播放列表窗口 6 片 + 3 片兜底。
    # 调大只影响观看会话的**临时**磁盘占用（240 秒 × 6 Mbps ≈ 180 MB/路），
    # 换来补录时前面那一段还在盘上——这是「补录丢前段」唯一能用磁盘换回来的兜底。
    "watch_buffer_seconds": 36,
    # 纯观看且源为 FLV 时默认直推秒开、不预写本地分片（开启录制或回退 HLS 时才启动 ffmpeg）
    "watch_flv_direct": True,
    "auto_highlights": False,
    "disk_auto_prune": False,
    "auto_split_minutes": 0,
    "webhook_url": "",
}

_RANGES: Dict[str, tuple[int, int]] = {
    "max_concurrency": (1, 8),
    "queue_capacity": (0, 200),
    "prefetch_max_mb": (0, 512),
    "reconnect_max": (0, 10),
    "record_max_gb": (1, 500),
    "watch_buffer_seconds": (24, 240),
    "auto_split_minutes": (0, 360),
}


def _clamp_int(value: Any, low: int, high: int, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


def _as_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "off", "no", "")
    if isinstance(value, (int, float)):
        return bool(value)
    return fallback


class LiveSettings:
    def __init__(self, runtime_dir: Path | None = None) -> None:
        self._runtime_dir = runtime_dir
        self._data: Dict[str, Any] = dict(DEFAULTS)
        self._loaded = False
        self._callbacks: List[Callable[[Dict[str, Any]], None]] = []

    @property
    def path(self) -> Path:
        if self._runtime_dir is not None:
            return self._runtime_dir / "live_settings.json"
        import paths

        return paths.RUNTIME_DIR / "live_settings.json"

    def load(self) -> Dict[str, Any]:
        if self._loaded:
            return dict(self._data)
        self._loaded = True
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return dict(self._data)
        if isinstance(raw, dict):
            self._data = self._normalize(raw)
        return dict(self._data)

    def get(self) -> Dict[str, Any]:
        return self.load()

    def update(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        merged = {**self.load(), **(payload or {})}
        self._data = self._normalize(merged)
        self._save()
        return dict(self._data)

    def reload(self) -> Dict[str, Any]:
        """数据目录切换后重新读取新目录下的设置。"""
        self._loaded = False
        self._data = dict(DEFAULTS)
        return self.load()

    def on_apply(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        """P1 的队列派发挂这里；M1 无订阅者时只更新配置本身。"""
        self._callbacks.append(callback)

    def apply_settings(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """保存并通知订阅者；照 link_download.apply_settings 的三段式留接口。"""
        data = self.update(payload)
        for callback in list(self._callbacks):
            callback(dict(data))
        return data

    def _normalize(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        for key, default in DEFAULTS.items():
            if isinstance(default, bool):
                data[key] = _as_bool(raw.get(key, default), default)
                continue
            if isinstance(default, str):
                text = str(raw.get(key, default) or "").strip()[:512]
                if text and not text.startswith(("http://", "https://")):
                    text = ""
                data[key] = text
                continue
            low, high = _RANGES[key]
            data[key] = _clamp_int(raw.get(key, default), low, high, default)
        return data

    def _save(self) -> None:
        path = self.path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = path.with_name(path.name + ".tmp")
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, ensure_ascii=False, indent=2)
            os.replace(temp_path, path)
        except OSError:
            pass


live_settings = LiveSettings()


# 模块级便捷函数：与 model_settings / download_settings 的调用风格一致
def get() -> Dict[str, Any]:
    return live_settings.get()


def apply_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    return live_settings.apply_settings(payload)


def on_apply(callback: Callable[[Dict[str, Any]], None]) -> None:
    live_settings.on_apply(callback)


def reload() -> Dict[str, Any]:
    return live_settings.reload()


def _build_webhook_payload(
    target_url: str, event: str, title: str, text: str, data: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    lower = target_url.lower()
    content = f"[{title}] {text}".strip() if title else text
    if "dingtalk" in lower:
        return {"msgtype": "text", "text": {"content": content}}
    if "feishu" in lower or "larksuite" in lower:
        return {"msg_type": "text", "content": {"text": content}}
    return {
        "event": event,
        "title": title,
        "message": text,
        "data": data or {},
    }


async def emit_webhook(
    event: str,
    title: str,
    text: str,
    data: Optional[Dict[str, Any]] = None,
    url: str = "",
) -> bool:
    """发送开播/录完外部通知（兼容钉钉、飞书与通用 JSON Webhook）；失败静默记录。"""
    target = str(url or get().get("webhook_url") or "").strip()
    if not target or not target.startswith(("http://", "https://")):
        return False
    payload = _build_webhook_payload(target, event, title, text, data)
    try:
        import httpx

        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(target, json=payload)
            return 200 <= resp.status_code < 300
    except Exception:  # noqa: BLE001
        return False


def export_backup() -> Dict[str, Any]:
    """导出直播设置与关注房间列表（含录制规则），便于本地备份或 WebDAV 同步。"""
    from . import live_state

    return {
        "version": 1,
        "settings": get(),
        "rooms": live_state.rooms(),
    }


def restore_backup(payload: Dict[str, Any]) -> Dict[str, Any]:
    """从备份 JSON 恢复直播设置与关注房间列表。"""
    from . import live_state

    if not isinstance(payload, dict):
        raise ValueError("备份格式无效")
    settings_raw = payload.get("settings")
    if isinstance(settings_raw, dict):
        apply_settings(settings_raw)
    rooms_raw = payload.get("rooms")
    restored_rooms = 0
    if isinstance(rooms_raw, list):
        existing_map = {
            (r.get("platform"), r.get("room_id")): r for r in live_state.rooms()
        }
        for item in rooms_raw:
            if not isinstance(item, dict):
                continue
            platform = str(item.get("platform") or "").strip()
            room_id = str(item.get("room_id") or "").strip()
            if not platform or not room_id:
                continue
            saved, _code = live_state.add_room(
                platform,
                room_id,
                name=str(item.get("name") or ""),
            )
            if saved is None:
                saved = existing_map.get((platform, room_id))
            if not saved:
                continue
            rid = str(saved.get("id") or "")
            if rid:
                live_state.set_watch(rid, bool(item.get("watch", True)))
                live_state.set_auto_record(rid, bool(item.get("auto_record", False)))
                if item.get("preferred_quality") is not None:
                    live_state.set_preferred_quality(rid, str(item.get("preferred_quality") or ""))
                live_state.set_record_rules(
                    rid,
                    record_keywords=str(item.get("record_keywords") or ""),
                    record_schedule=str(item.get("record_schedule") or ""),
                )
            restored_rooms += 1
    return {"settings_restored": isinstance(settings_raw, dict), "rooms_restored": restored_rooms}


def sync_webdav(
    action: str,
    url: str,
    username: str = "",
    password: str = "",
) -> Dict[str, Any]:
    """推送或拉取直播配置备份到 WebDAV。"""
    import httpx

    target = (url or "").strip()
    if not target.startswith(("http://", "https://")):
        raise ValueError("WebDAV 地址必须以 http:// 或 https:// 开头")
    if target.endswith("/"):
        target = target + "media-workbench-live-backup.json"
    auth = (username, password) if username or password else None
    with httpx.Client(timeout=15.0, auth=auth) as client:
        if action == "push":
            data = json.dumps(export_backup(), ensure_ascii=False, indent=2)
            resp = client.put(
                target,
                content=data.encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"WebDAV 上传失败: HTTP {resp.status_code}")
            return {"action": "push", "status": resp.status_code, "url": target}
        if action == "pull":
            resp = client.get(target)
            if resp.status_code >= 400:
                raise RuntimeError(f"WebDAV 下载失败: HTTP {resp.status_code}")
            summary = restore_backup(resp.json())
            return {"action": "pull", "status": resp.status_code, "url": target, **summary}
    raise ValueError(f"不支持的同步操作: {action}")
