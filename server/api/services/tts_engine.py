# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""主进程这一侧的 worker 协议封装：启动、加载、逐句合成、取消、空闲退出。

worker 用独立运行时的解释器跑（见 ``tts_runtime``），模型常驻内存；空闲 10 分钟
自动退出释放约 5GB 内存，下次任务再加载。
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import paths
from tools import utils

from . import tts_runtime

WORKER_SCRIPT = Path(__file__).with_name("tts_worker.py")
IDLE_SECONDS = 10 * 60
LOAD_TIMEOUT = 240
SYNTH_TIMEOUT = 60 * 30


class TtsEngineError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class TtsEngine:
    def __init__(self) -> None:
        self._process: Optional[subprocess.Popen] = None
        self._lines: "queue.Queue[Optional[str]]" = queue.Queue()
        self._reader: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_used = 0.0
        self._watchdog: Optional[threading.Thread] = None
        self._loaded = False
        self._busy_id: Optional[str] = None
        self._device = "cpu"
        self._sample_rate = 24000
        self._instruct: Optional[bool] = None
        self._log_path = Path(paths.RUNTIME_DIR) / "logs" / "tts_worker.log"

    # ------------------------------------------------------------------ 状态

    @property
    def loaded(self) -> bool:
        return self._loaded and self._process is not None and self._process.poll() is None

    @property
    def device(self) -> str:
        return self._device

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    @property
    def instruct_supported(self) -> Optional[bool]:
        """None = 还没加载过模型，探测不出来；False = 这个引擎没有 instruct2。"""
        return self._instruct

    @property
    def log_path(self) -> Path:
        return self._log_path

    @property
    def alive(self) -> bool:
        """只问进程还在不在；加载中（未 ready）也算存活，避免模型报错被当成崩溃重试。"""
        process = self._process
        return process is not None and process.poll() is None

    def log_tail(self, lines: int = 20) -> str:
        try:
            content = self._log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return ""
        return "\n".join(content[-lines:])

    # ------------------------------------------------------------------ 进程

    def _spawn(self) -> None:
        if not tts_runtime.is_ready():
            raise TtsEngineError(
                "语音引擎未安装",
                "请先安装语音引擎（约 1GB）并下载语音模型（约 5.1GB）",
                status_code=409,
            )
        python = tts_runtime.python_path()
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle = open(self._log_path, "a", encoding="utf-8")
        log_handle.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start worker =====\n")
        log_handle.flush()
        self._process = subprocess.Popen(
            [str(python), "-u", str(WORKER_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log_handle,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=tts_runtime.python_env(),
        )
        self._lines = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, name="tts-worker-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        process = self._process
        if process is None or process.stdout is None:
            self._lines.put(None)
            return
        try:
            for line in process.stdout:
                self._lines.put(line)
        except Exception as exc:  # noqa: BLE001 - 读线程一死，调用方只能等到超时
            utils.logger.warning(f"[TtsEngine] worker 输出读取失败: {exc}")
        self._lines.put(None)

    def _send(self, payload: Dict[str, Any]) -> None:
        process = self._process
        if process is None or process.stdin is None or process.poll() is not None:
            raise TtsEngineError("语音引擎已退出", self.log_tail(), status_code=500)
        try:
            process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            process.stdin.flush()
        except OSError as exc:
            raise TtsEngineError("语音引擎通信失败", str(exc), status_code=500) from exc

    def _wait(self, types: tuple[str, ...], timeout: float, task_id: str = "") -> Dict[str, Any]:
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise TtsEngineError(
                    "语音引擎响应超时", self.log_tail(), status_code=504
                )
            try:
                line = self._lines.get(timeout=min(1.0, remaining))
            except queue.Empty:
                process = self._process
                if process is None or process.poll() is not None:
                    raise TtsEngineError(
                        "语音引擎异常退出", self.log_tail() or "worker 无输出", status_code=500
                    )
                continue
            if line is None:
                raise TtsEngineError("语音引擎异常退出", self.log_tail(), status_code=500)
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = str(message.get("type") or "")
            if kind == "warning":
                utils.logger.warning(f"[TtsEngine] {message.get('message')}")
                continue
            if kind == "error":
                detail = str(message.get("traceback") or message.get("message") or "")
                raise TtsEngineError(
                    str(message.get("message") or "语音合成失败"),
                    detail[-2000:] or self.log_tail(),
                    status_code=500,
                )
            if kind in types:
                if task_id and message.get("id") not in (None, task_id):
                    continue
                return message

    def ensure_loaded(self, device: str = "cpu") -> Dict[str, Any]:
        with self._lock:
            if self.loaded:
                return {"device": self._device, "sample_rate": self._sample_rate, "load_seconds": 0}
            self._spawn()
            self._send(
                {"cmd": "load", "model_dir": str(tts_models_dir()), "device": device}
            )
            try:
                ready = self._wait(("ready",), LOAD_TIMEOUT)
            except TtsEngineError:
                # 加载失败/超时的 worker 会一直挂在 stdin 上，留着会让下一次尝试再起一个
                self.shutdown()
                raise
            self._loaded = True
            self._device = str(ready.get("device") or device)
            self._sample_rate = int(ready.get("sample_rate") or 24000)
            self._instruct = bool(ready.get("instruct")) if ready.get("instruct") is not None else None
            self._last_used = time.time()
            utils.logger.info(
                f"[TtsEngine] worker ready device={self._device} "
                f"load={ready.get('load_seconds')}s sample_rate={self._sample_rate} "
                f"instruct={self._instruct}"
            )
            self._start_watchdog()
            return ready

    def synthesize(
        self,
        task_id: str,
        text: str,
        prompt_text: str,
        prompt_wav: Path,
        out_path: Path,
        speed: float = 1.0,
        instruct: str = "",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "cmd": "synthesize",
            "id": task_id,
            "text": text,
            "prompt_text": prompt_text,
            "prompt_wav": str(prompt_wav),
            "out": str(out_path),
            "speed": speed,
        }
        if instruct:
            payload["instruct"] = instruct
        with self._lock:
            self._send(payload)
            self._last_used = time.time()
            self._busy_id = task_id
            try:
                return self._wait(("done", "canceled"), SYNTH_TIMEOUT, task_id=task_id)
            finally:
                self._busy_id = None

    def cancel(self, task_id: str) -> None:
        """先礼后兵：发 cancel 让 worker 在句间退出；3 秒没停下就终止进程。"""
        try:
            self._send({"cmd": "cancel", "id": task_id})
        except TtsEngineError:
            return
        if self._busy_id != task_id:
            return

        def escalate() -> None:
            deadline = time.time() + 3
            while time.time() < deadline:
                if self._busy_id != task_id or not self.loaded:
                    return
                time.sleep(0.1)
            if self._busy_id != task_id:
                return
            utils.logger.warning(f"[TtsEngine] 取消 3 秒未响应，终止 worker ({task_id})")
            process = self._process
            if process is not None and process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass

        threading.Thread(target=escalate, name="tts-cancel-escalate", daemon=True).start()

    def shutdown(self) -> None:
        process = self._process
        self._process = None
        self._loaded = False
        self._instruct = None
        if process is None:
            return
        try:
            if process.poll() is None and process.stdin is not None:
                process.stdin.write('{"cmd":"shutdown"}\n')
                process.stdin.flush()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        finally:
            for stream in (process.stdin, process.stdout):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass

    # ------------------------------------------------------------------ 空闲

    def _start_watchdog(self) -> None:
        if self._watchdog is not None and self._watchdog.is_alive():
            return

        def watch() -> None:
            while True:
                time.sleep(30)
                if not self.loaded:
                    return
                if time.time() - self._last_used < IDLE_SECONDS:
                    continue
                utils.logger.info("[TtsEngine] 空闲超时，释放 worker")
                self.shutdown()
                return

        self._watchdog = threading.Thread(target=watch, name="tts-engine-idle", daemon=True)
        self._watchdog.start()


def tts_models_dir() -> Path:
    from . import tts_models

    return tts_models.model_dir()


tts_engine = TtsEngine()
