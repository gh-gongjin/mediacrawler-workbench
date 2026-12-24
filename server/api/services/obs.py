# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""OBS Studio WebSocket v5 客户端、回放/录屏自动入库与弹幕高能触发服务。"""

from __future__ import annotations

import asyncio
import base64
from collections import deque
from datetime import datetime
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Any, Deque, Dict, List, Optional
import uuid

import websockets

import paths
from . import notifications

_SETTINGS_LOCK = threading.RLock()
_RECORDS_LOCK = threading.RLock()
_LYRICS_LOCK = threading.RLock()

_DEFAULT_SETTINGS: Dict[str, Any] = {
    "enabled": False,
    "host": "127.0.0.1",
    "port": 4455,
    "password": "",
    "auto_import_recordings": True,
    "danmaku_replay_enabled": False,
    "danmaku_replay_threshold": 20,
    "danmaku_replay_keywords": ["高能", "名场面", "666"],
    "danmaku_replay_cooldown_sec": 60,
}

_MAX_RECORDS = 100
_DANMAKU_WINDOW_SECONDS = 10.0


def _settings_path() -> Path:
    return paths.RUNTIME_DIR / "obs_settings.json"


def _records_path() -> Path:
    return paths.RUNTIME_DIR / "obs_records.json"


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def compute_obs_auth(password: str, salt: str, challenge: str) -> str:
    """按 OBS WebSocket v5 规范计算 SHA-256 鉴权字符串。"""
    secret_hash = hashlib.sha256(f"{password}{salt}".encode("utf-8")).digest()
    secret_b64 = base64.b64encode(secret_hash).decode("ascii")
    auth_hash = hashlib.sha256(f"{secret_b64}{challenge}".encode("utf-8")).digest()
    return base64.b64encode(auth_hash).decode("ascii")


def load_settings() -> Dict[str, Any]:
    with _SETTINGS_LOCK:
        path = _settings_path()
        data: Dict[str, Any] = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, json.JSONDecodeError):
                data = {}
        merged = dict(_DEFAULT_SETTINGS)
        for key, value in data.items():
            if key in merged and value is not None:
                merged[key] = value
        merged["host"] = str(merged.get("host") or "127.0.0.1").strip() or "127.0.0.1"
        merged["port"] = max(1, min(65535, int(merged.get("port") or 4455)))
        merged["password"] = str(merged.get("password") or "")
        merged["enabled"] = bool(merged.get("enabled"))
        merged["auto_import_recordings"] = bool(merged.get("auto_import_recordings", True))
        merged["danmaku_replay_enabled"] = bool(merged.get("danmaku_replay_enabled"))
        merged["danmaku_replay_threshold"] = max(3, int(merged.get("danmaku_replay_threshold") or 20))
        merged["danmaku_replay_cooldown_sec"] = max(10, int(merged.get("danmaku_replay_cooldown_sec") or 60))
        raw_kw = merged.get("danmaku_replay_keywords") or []
        merged["danmaku_replay_keywords"] = [
            str(k).strip() for k in raw_kw if str(k).strip()
        ]
        return merged


def save_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    with _SETTINGS_LOCK:
        current = load_settings()
        for key, value in updates.items():
            if value is not None and key in current:
                current[key] = value
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        return load_settings()


def load_records() -> List[Dict[str, Any]]:
    with _RECORDS_LOCK:
        path = _records_path()
        if not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _save_records(records: List[Dict[str, Any]]) -> None:
    with _RECORDS_LOCK:
        path = _records_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(records[:_MAX_RECORDS], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def delete_record(record_id: str) -> bool:
    with _RECORDS_LOCK:
        records = load_records()
        filtered = [item for item in records if item.get("id") != record_id]
        if len(filtered) == len(records):
            return False
        _save_records(filtered)
        return True


def _import_to_library(file_path: str, kind: str, scene: str = "") -> Dict[str, Any]:
    """将 OBS 输出的视频登记到 obs_records 并自动导入素材库。"""
    p = Path(file_path)
    size = 0
    try:
        if p.is_file():
            size = p.stat().st_size
    except OSError:
        pass
    record = {
        "id": f"obs_{uuid.uuid4().hex[:10]}",
        "kind": kind,
        "path": str(p),
        "title": p.stem or "OBS 录制",
        "scene": scene,
        "size": size,
        "created_at": _now_iso(),
        "imported": False,
    }
    try:
        from . import library_extensions

        tag = "OBS回放" if kind == "replay" else "OBS录屏"
        res = library_extensions.import_local_paths([str(p)], tags=[tag])
        record["imported"] = bool(res.get("added") or res.get("existing"))
    except Exception:
        pass

    with _RECORDS_LOCK:
        records = load_records()
        # 同路径去重
        records = [item for item in records if item.get("path") != str(p)]
        records.insert(0, record)
        _save_records(records)

    try:
        from ..routers.library import invalidate_collect_cache

        invalidate_collect_cache()
    except Exception:
        pass

    kind_label = "高光回放" if kind == "replay" else "录屏文件"
    notifications.emit(
        type="obs.saved",
        category="live",
        level="success",
        title_key="notification.obsSaved.title",
        title_params={"kind": kind_label, "title": record["title"]},
        body_key="notification.obsSaved.body",
        body_params={"path": str(p)},
        dedupe_key=f"obs:saved:{record['id']}",
        toast=True,
    )
    return record


class ObsService:
    """管理与本机 OBS Studio 的 WebSocket v5 连接、控制与自动触发。"""

    def __init__(self) -> None:
        self._ws: Any = None
        self._runner_task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._pending: Dict[str, asyncio.Future] = {}
        self._connected = False
        self._connecting = False
        self._last_error = ""
        self._obs_version = ""
        self._streaming = False
        self._recording = False
        self._replay_buffer_active = False
        self._current_scene = ""
        self._scenes: List[str] = []
        self._danmaku_times: Deque[float] = deque()
        self._last_auto_replay_at = 0.0
        self._lyrics_state: Dict[str, Any] = {
            "playing": False,
            "title": "",
            "artist": "",
            "current_time": 0.0,
            "line_text": "",
            "line_trans": "",
            "line_roma": "",
            "next_text": "",
            "lines": [],
            "updated_at": 0.0,
        }

    def start(self) -> None:
        settings = load_settings()
        if not settings["enabled"]:
            return
        if self._runner_task is not None and not self._runner_task.done():
            return
        self._stop_event = asyncio.Event()
        self._runner_task = asyncio.create_task(self._connection_loop())

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        task = self._runner_task
        self._runner_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await self._close_ws()

    async def reconnect(self) -> None:
        await self.stop()
        settings = load_settings()
        if settings["enabled"]:
            self.start()

    async def connect_once(self) -> Dict[str, Any]:
        """手动立即连接（若未开启 enabled，也会打开保持连接）。"""
        save_settings({"enabled": True})
        await self.stop()
        self.start()
        # 给握手留出短暂窗口
        for _ in range(20):
            if self._connected or self._last_error:
                break
            await asyncio.sleep(0.1)
        return self.get_status()

    async def disconnect(self) -> Dict[str, Any]:
        save_settings({"enabled": False})
        await self.stop()
        self._last_error = ""
        return self.get_status()

    async def _close_ws(self) -> None:
        ws = self._ws
        self._ws = None
        self._connected = False
        self._connecting = False
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.cancel()
        self._pending.clear()
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    async def _connection_loop(self) -> None:
        backoff = 2.0
        while self._stop_event is not None and not self._stop_event.is_set():
            settings = load_settings()
            if not settings["enabled"]:
                break
            uri = f"ws://{settings['host']}:{settings['port']}"
            self._connecting = True
            self._last_error = ""
            try:
                async with websockets.connect(uri, open_timeout=5, close_timeout=2) as ws:
                    self._ws = ws
                    await self._handshake(ws, settings["password"])
                    self._connected = True
                    self._connecting = False
                    self._last_error = ""
                    backoff = 2.0
                    asyncio.create_task(self._sync_initial_state())
                    await self._recv_loop(ws)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = str(exc) or exc.__class__.__name__
            finally:
                await self._close_ws()

            if self._stop_event is None or self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                break
            except asyncio.TimeoutError:
                backoff = min(30.0, backoff * 1.5)

    async def _handshake(self, ws: Any, password: str) -> None:
        raw_hello = await asyncio.wait_for(ws.recv(), timeout=5)
        hello = json.loads(raw_hello)
        if hello.get("op") != 0:
            raise RuntimeError("OBS WebSocket 握手异常：未收到 Hello")
        d = hello.get("d") or {}
        self._obs_version = str(d.get("obsStudioVersion") or "")
        identify_d: Dict[str, Any] = {
            "rpcVersion": 1,
            # Outputs(64) | Scenes(4)
            "eventSubscriptions": 64 | 4,
        }
        auth = d.get("authentication")
        if isinstance(auth, dict) and auth.get("challenge") and auth.get("salt"):
            if not password:
                raise RuntimeError("OBS 已开启密码验证，请在设置中填写 WebSocket 密码")
            identify_d["authentication"] = compute_obs_auth(
                password, str(auth["salt"]), str(auth["challenge"])
            )
        await ws.send(json.dumps({"op": 1, "d": identify_d}))
        raw_identified = await asyncio.wait_for(ws.recv(), timeout=5)
        identified = json.loads(raw_identified)
        if identified.get("op") != 2:
            raise RuntimeError("OBS WebSocket 鉴权失败，请检查密码")

    async def _recv_loop(self, ws: Any) -> None:
        async for raw in ws:
            msg = json.loads(raw)
            op = msg.get("op")
            d = msg.get("d") or {}
            if op == 7:
                req_id = str(d.get("requestId") or "")
                fut = self._pending.pop(req_id, None)
                if fut is not None and not fut.done():
                    fut.set_result(d)
            elif op == 5:
                self._handle_event(str(d.get("eventType") or ""), d.get("eventData") or {})

    async def _request(self, request_type: str, request_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not self._connected or self._ws is None:
            raise RuntimeError("未连接到 OBS Studio，请确认 OBS 已启动并开启 WebSocket 服务器")
        req_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[req_id] = fut
        payload: Dict[str, Any] = {
            "op": 6,
            "d": {
                "requestType": request_type,
                "requestId": req_id,
            },
        }
        if request_data:
            payload["d"]["requestData"] = request_data
        try:
            await self._ws.send(json.dumps(payload))
            resp = await asyncio.wait_for(fut, timeout=8)
        except Exception:
            self._pending.pop(req_id, None)
            raise
        status = resp.get("requestStatus") or {}
        if not status.get("result"):
            comment = status.get("comment") or f"code={status.get('code')}"
            raise RuntimeError(f"OBS 指令执行失败 ({request_type}): {comment}")
        return resp.get("responseData") or {}

    async def _sync_initial_state(self) -> None:
        try:
            stream = await self._request("GetStreamStatus")
            self._streaming = bool(stream.get("outputActive"))
        except Exception:
            pass
        try:
            rec = await self._request("GetRecordStatus")
            self._recording = bool(rec.get("outputActive"))
        except Exception:
            pass
        try:
            rep = await self._request("GetReplayBufferStatus")
            self._replay_buffer_active = bool(rep.get("outputActive"))
        except Exception:
            self._replay_buffer_active = False
        try:
            scenes_resp = await self._request("GetSceneList")
            self._current_scene = str(scenes_resp.get("currentProgramSceneName") or "")
            raw_scenes = scenes_resp.get("scenes") or []
            self._scenes = [
                str(s.get("sceneName"))
                for s in reversed(raw_scenes)
                if isinstance(s, dict) and s.get("sceneName")
            ]
        except Exception:
            pass

    def _handle_event(self, event_type: str, data: Dict[str, Any]) -> None:
        if event_type == "StreamStateChanged":
            self._streaming = bool(data.get("outputActive"))
        elif event_type == "RecordStateChanged":
            self._recording = bool(data.get("outputActive"))
            state = str(data.get("outputState") or "")
            output_path = str(data.get("outputPath") or "").strip()
            if state == "OBS_WEBSOCKET_OUTPUT_STOPPED" and output_path:
                settings = load_settings()
                if settings["auto_import_recordings"]:
                    threading.Thread(
                        target=_import_to_library,
                        args=(output_path, "recording", self._current_scene),
                        daemon=True,
                    ).start()
        elif event_type == "ReplayBufferStateChanged":
            self._replay_buffer_active = bool(data.get("outputActive"))
        elif event_type == "ReplayBufferSaved":
            saved_path = str(data.get("savedReplayPath") or "").strip()
            if saved_path:
                settings = load_settings()
                if settings["auto_import_recordings"]:
                    threading.Thread(
                        target=_import_to_library,
                        args=(saved_path, "replay", self._current_scene),
                        daemon=True,
                    ).start()
        elif event_type == "CurrentProgramSceneChanged":
            self._current_scene = str(data.get("sceneName") or "")

    async def set_stream(self, action: str) -> Dict[str, Any]:
        await self._request("StartStream" if action == "start" else "StopStream")
        self._streaming = action == "start"
        return self.get_status()

    async def set_record(self, action: str) -> Dict[str, Any]:
        await self._request("StartRecord" if action == "start" else "StopRecord")
        self._recording = action == "start"
        return self.get_status()

    async def replay_buffer(self, action: str) -> Dict[str, Any]:
        if action == "start":
            await self._request("StartReplayBuffer")
            self._replay_buffer_active = True
        elif action == "stop":
            await self._request("StopReplayBuffer")
            self._replay_buffer_active = False
        elif action == "save":
            await self._request("SaveReplayBuffer")
        return self.get_status()

    async def set_scene(self, scene_name: str) -> Dict[str, Any]:
        await self._request("SetCurrentProgramScene", {"sceneName": scene_name})
        self._current_scene = scene_name
        return self.get_status()

    def on_danmaku_event(self, event: Dict[str, Any]) -> None:
        """收到实时弹幕时检查是否满足高能自动保存回放条件。"""
        if not self._connected or not self._replay_buffer_active:
            return
        settings = load_settings()
        if not settings["danmaku_replay_enabled"]:
            return
        now = time.monotonic()
        if now - self._last_auto_replay_at < settings["danmaku_replay_cooldown_sec"]:
            return

        self._danmaku_times.append(now)
        cutoff = now - _DANMAKU_WINDOW_SECONDS
        while self._danmaku_times and self._danmaku_times[0] < cutoff:
            self._danmaku_times.popleft()

        text = str(event.get("text") or event.get("content") or "").lower()
        keywords = settings["danmaku_replay_keywords"]
        hit_keyword = any(kw.lower() in text for kw in keywords) if text else False
        hit_burst = len(self._danmaku_times) >= settings["danmaku_replay_threshold"]

        if hit_keyword or hit_burst:
            self._last_auto_replay_at = now
            self._danmaku_times.clear()
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._safe_auto_save_replay())
            except RuntimeError:
                pass

    async def _safe_auto_save_replay(self) -> None:
        try:
            await self.replay_buffer("save")
        except Exception:
            pass

    def update_lyrics_state(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with _LYRICS_LOCK:
            self._lyrics_state = {
                "playing": bool(payload.get("playing")),
                "title": str(payload.get("title") or ""),
                "artist": str(payload.get("artist") or ""),
                "current_time": float(payload.get("current_time") or 0.0),
                "line_text": str(payload.get("line_text") or ""),
                "line_trans": str(payload.get("line_trans") or ""),
                "line_roma": str(payload.get("line_roma") or ""),
                "next_text": str(payload.get("next_text") or ""),
                "lines": list(payload.get("lines") or [])[:5],
                "updated_at": time.time(),
            }
            return dict(self._lyrics_state)

    def get_lyrics_state(self) -> Dict[str, Any]:
        with _LYRICS_LOCK:
            return dict(self._lyrics_state)

    def get_status(self) -> Dict[str, Any]:
        settings = load_settings()
        return {
            "connected": self._connected,
            "connecting": self._connecting,
            "last_error": self._last_error,
            "obs_version": self._obs_version,
            "streaming": self._streaming,
            "recording": self._recording,
            "replay_buffer_active": self._replay_buffer_active,
            "current_scene": self._current_scene,
            "scenes": list(self._scenes),
            "settings": settings,
            "recent_records": load_records()[:20],
        }


obs_service = ObsService()
