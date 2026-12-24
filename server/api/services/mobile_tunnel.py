# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""One-click public HTTPS tunnel for mobile viewing outside LAN (via cloudflared quick tunnel)."""

from __future__ import annotations

import asyncio
import atexit
import io
import os
import platform
import re
import shutil
import stat
import subprocess
import tarfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import paths
from tools.httpx_util import make_async_client

from . import private_access, source_runtime

_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
_LOCK = threading.RLock()
_PROC: Optional[subprocess.Popen[str]] = None
_STATE: Dict[str, Any] = {
    "status": "stopped",  # stopped | downloading | starting | running | error
    "base_url": "",
    "public_url": "",
    "port": 8080,
    "started_at": "",
    "error": "",
    "binary_ready": False,
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bin_dir() -> Path:
    d = paths.RUNTIME_DIR / "bin"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _managed_binary_path() -> Path:
    name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    return _bin_dir() / name


def find_cloudflared_binary() -> Optional[Path]:
    found = shutil.which("cloudflared")
    if found:
        return Path(found)
    managed = _managed_binary_path()
    if managed.is_file() and managed.stat().st_size > 1_000_000:
        return managed
    return None


def _download_spec() -> tuple[str, bool]:
    """Return (download_url, is_tgz)."""
    sys_name = platform.system().lower()
    mach = platform.machine().lower()
    is_arm = mach in ("arm64", "aarch64")
    base = "https://github.com/cloudflare/cloudflared/releases/latest/download"
    if sys_name == "windows":
        return f"{base}/cloudflared-windows-amd64.exe", False
    if sys_name == "darwin":
        arch = "arm64" if is_arm else "amd64"
        return f"{base}/cloudflared-darwin-{arch}.tgz", True
    arch = "arm64" if is_arm else "amd64"
    return f"{base}/cloudflared-linux-{arch}", False


async def ensure_cloudflared_binary() -> Path:
    existing = find_cloudflared_binary()
    if existing:
        return existing

    url, is_tgz = _download_spec()
    dest = _managed_binary_path()
    tmp = dest.with_name(dest.name + ".downloading")
    proxy_url = source_runtime.effective_global_proxy_url()

    with _LOCK:
        _STATE["status"] = "downloading"
        _STATE["error"] = ""

    try:
        async with make_async_client(timeout=180.0, proxy_url=proxy_url) as client:
            async with client.stream("GET", url, follow_redirects=True) as resp:
                if resp.status_code >= 400:
                    raise RuntimeError(f"下载 cloudflared 失败（HTTP {resp.status_code}）")
                if is_tgz:
                    chunks: list[bytes] = []
                    async for chunk in resp.aiter_bytes(65536):
                        chunks.append(chunk)
                    buf = io.BytesIO(b"".join(chunks))
                    with tarfile.open(fileobj=buf, mode="r:gz") as tf:
                        member = next((m for m in tf.getmembers() if m.name.endswith("cloudflared")), None)
                        if not member:
                            raise RuntimeError("cloudflared 压缩包内未找到可执行文件")
                        extracted = tf.extractfile(member)
                        if not extracted:
                            raise RuntimeError("无法解压 cloudflared 可执行文件")
                        tmp.write_bytes(extracted.read())
                else:
                    with open(tmp, "wb") as f:
                        async for chunk in resp.aiter_bytes(65536):
                            f.write(chunk)

        if os.name != "nt":
            tmp.chmod(tmp.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(tmp, dest)
        return dest
    except Exception as exc:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        with _LOCK:
            _STATE["status"] = "error"
            _STATE["error"] = f"自动下载外网隧道组件失败：{exc}"
        raise RuntimeError(f"自动下载外网隧道组件失败：{exc}") from exc


def _cleanup_proc_unlocked() -> None:
    global _PROC
    proc = _PROC
    _PROC = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


atexit.register(_cleanup_proc_unlocked)


def get_tunnel_status() -> Dict[str, Any]:
    with _LOCK:
        if _PROC is not None and _PROC.poll() is not None and _STATE["status"] in ("starting", "running"):
            _STATE["status"] = "stopped"
            _STATE["base_url"] = ""
            _STATE["public_url"] = ""
        res = dict(_STATE)
        res["binary_ready"] = find_cloudflared_binary() is not None
        return res


def stop_tunnel() -> Dict[str, Any]:
    with _LOCK:
        _cleanup_proc_unlocked()
        _STATE["status"] = "stopped"
        _STATE["base_url"] = ""
        _STATE["public_url"] = ""
        _STATE["started_at"] = ""
        _STATE["error"] = ""
    return get_tunnel_status()


async def start_tunnel(port: int = 8080, timeout_sec: float = 28.0) -> Dict[str, Any]:
    global _PROC
    with _LOCK:
        if _PROC is not None and _PROC.poll() is None and _STATE["status"] == "running" and _STATE["public_url"]:
            return get_tunnel_status()

    binary = await ensure_cloudflared_binary()

    with _LOCK:
        _cleanup_proc_unlocked()
        _STATE["status"] = "starting"
        _STATE["base_url"] = ""
        _STATE["public_url"] = ""
        _STATE["port"] = int(port)
        _STATE["error"] = ""

    cmd = [
        str(binary),
        "tunnel",
        "--no-autoupdate",
        "--protocol",
        "http2",
        "--url",
        f"http://127.0.0.1:{int(port)}",
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )

    url_event = threading.Event()
    recent_lines: list[str] = []

    def _reader() -> None:
        stream = proc.stdout
        if not stream:
            return
        for line in stream:
            clean = line.strip()
            if clean:
                recent_lines.append(clean)
                if len(recent_lines) > 25:
                    recent_lines.pop(0)
            m = _URL_RE.search(clean)
            if m:
                base_url = m.group(0).rstrip("/")
                with _LOCK:
                    _STATE["base_url"] = base_url
                    _STATE["public_url"] = private_access.build_private_entry_url(base_url)
                    _STATE["status"] = "running"
                    _STATE["started_at"] = _now_iso()
                    _STATE["error"] = ""
                url_event.set()

    with _LOCK:
        _PROC = proc

    threading.Thread(target=_reader, name="cloudflared-reader", daemon=True).start()

    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if url_event.is_set():
            return get_tunnel_status()
        if proc.poll() is not None:
            break
        await asyncio.sleep(0.25)

    with _LOCK:
        if not _STATE["public_url"]:
            _cleanup_proc_unlocked()
            tail = " | ".join(recent_lines[-3:]) if recent_lines else "进程未返回公网地址"
            _STATE["status"] = "error"
            _STATE["error"] = f"启动外网隧道超时或失败：{tail[:240]}"
    return get_tunnel_status()
