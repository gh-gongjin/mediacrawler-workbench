# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""云端虚拟数字人 API 接入服务（路线 B）。

支持两种接入形态：
- ``custom_webhook``：通用 HTTP 网关（兼容火山引擎 / 硅基智能 / 腾讯智影 / 远程 MuseTalk 等自建或三方服务）。
  以 ``multipart/form-data`` 上传 ``audio``（配音 mp3）与 ``avatar_id`` / ``layout``，支持返回：
  1. 直接二进制 ``video/mp4``；
  2. JSON ``{"video_url": "..."}`` 或 ``{"data": {"video_url": "..."}}``；
  3. JSON ``{"poll_url": "..."}``（或 ``status_url``）异步轮询直至返回 ``video_url``。
- ``heygen``：HeyGen 官方 API（上传音频 → 创建 512×512 数字人视频 → 轮询下载）。
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import httpx

import paths

VALID_PROVIDERS = ("custom_webhook", "heygen")
VALID_LAYOUTS = ("pip_circle", "pip_rounded")
DEFAULT_HEYGEN_ENDPOINT = "https://api.heygen.com"
HEYGEN_UPLOAD_URL = "https://upload.heygen.com/v1/asset"

DEFAULT_CONFIG: Dict[str, Any] = {
    "provider": "custom_webhook",
    "endpoint_url": "",
    "api_key": "",
    "avatar_id": "",
    "layout": "pip_circle",
    "timeout_sec": 180,
}


def config_path() -> Path:
    return Path(paths.DATA_DIR) / "briefing_digital_human.json"


def _mask_key(api_key: str) -> str:
    key = str(api_key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}****{key[-4:]}"


def load_config() -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    p = config_path()
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                provider = str(raw.get("provider") or cfg["provider"]).strip()
                if provider in VALID_PROVIDERS:
                    cfg["provider"] = provider
                cfg["endpoint_url"] = str(raw.get("endpoint_url") or "").strip()
                cfg["api_key"] = str(raw.get("api_key") or "").strip()
                cfg["avatar_id"] = str(raw.get("avatar_id") or "").strip()
                layout = str(raw.get("layout") or cfg["layout"]).strip()
                if layout in VALID_LAYOUTS:
                    cfg["layout"] = layout
                try:
                    t = int(raw.get("timeout_sec") or 180)
                except (TypeError, ValueError):
                    t = 180
                cfg["timeout_sec"] = max(30, min(600, t))
        except (OSError, ValueError):
            pass
    if cfg["provider"] == "heygen" and not cfg["endpoint_url"]:
        cfg["endpoint_url"] = DEFAULT_HEYGEN_ENDPOINT
    return cfg


def get_public_config() -> Dict[str, Any]:
    cfg = load_config()
    api_key = cfg.get("api_key", "")
    return {
        "provider": cfg["provider"],
        "endpoint_url": cfg["endpoint_url"],
        "has_api_key": bool(api_key),
        "api_key_masked": _mask_key(api_key),
        "avatar_id": cfg["avatar_id"],
        "layout": cfg["layout"],
        "timeout_sec": cfg["timeout_sec"],
    }


def save_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    if "provider" in patch and patch["provider"] is not None:
        provider = str(patch["provider"]).strip()
        if provider not in VALID_PROVIDERS:
            raise ValueError(f"不支持的数字人服务商：{provider}")
        cfg["provider"] = provider
    if "endpoint_url" in patch and patch["endpoint_url"] is not None:
        endpoint = str(patch["endpoint_url"]).strip()
        if endpoint and not endpoint.startswith(("http://", "https://")):
            raise ValueError("接口地址必须以 http:// 或 https:// 开头")
        cfg["endpoint_url"] = endpoint
    if "avatar_id" in patch and patch["avatar_id"] is not None:
        cfg["avatar_id"] = str(patch["avatar_id"]).strip()
    if "layout" in patch and patch["layout"] is not None:
        layout = str(patch["layout"]).strip()
        if layout not in VALID_LAYOUTS:
            raise ValueError(f"不支持的画中画布局：{layout}")
        cfg["layout"] = layout
    if "timeout_sec" in patch and patch["timeout_sec"] is not None:
        try:
            t = int(patch["timeout_sec"])
        except (TypeError, ValueError) as exc:
            raise ValueError("超时时间必须是整数秒") from exc
        cfg["timeout_sec"] = max(30, min(600, t))
    if patch.get("clear_api_key"):
        cfg["api_key"] = ""
    elif "api_key" in patch and patch["api_key"] is not None:
        incoming_key = str(patch["api_key"]).strip()
        if incoming_key:
            cfg["api_key"] = incoming_key

    if cfg["provider"] == "heygen" and not cfg["endpoint_url"]:
        cfg["endpoint_url"] = DEFAULT_HEYGEN_ENDPOINT

    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return get_public_config()


async def test_connection() -> Dict[str, Any]:
    cfg = load_config()
    provider = cfg["provider"]
    if provider == "heygen":
        if not cfg["api_key"]:
            return {"ok": False, "message": "请先填写 HeyGen API Key"}
        base = (cfg["endpoint_url"] or DEFAULT_HEYGEN_ENDPOINT).rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                resp = await client.get(
                    f"{base}/v2/avatars",
                    headers={"X-Api-Key": cfg["api_key"], "Accept": "application/json"},
                )
            if resp.status_code == 200:
                return {"ok": True, "message": "HeyGen API 连接成功，鉴权有效"}
            if resp.status_code in (401, 403):
                return {"ok": False, "message": f"HeyGen 鉴权失败（HTTP {resp.status_code}），请检查 API Key"}
            return {"ok": False, "message": f"HeyGen 返回异常状态（HTTP {resp.status_code}）"}
        except httpx.HTTPError as exc:
            return {"ok": False, "message": f"无法连接 HeyGen API：{exc}"}

    endpoint = cfg["endpoint_url"].strip()
    if not endpoint:
        return {"ok": False, "message": "请先填写云端数字人接口地址（Endpoint URL）"}
    headers: Dict[str, str] = {}
    if cfg["api_key"]:
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.head(endpoint, headers=headers)
            if resp.status_code == 405:
                resp = await client.get(endpoint, headers=headers)
        if resp.status_code < 500:
            return {
                "ok": True,
                "message": f"接口地址可达（HTTP {resp.status_code}）。实际合成将在生成视频时通过 POST 上传音频。",
            }
        return {"ok": False, "message": f"接口返回服务端错误（HTTP {resp.status_code}）"}
    except httpx.HTTPError as exc:
        return {"ok": False, "message": f"无法连接接口地址：{exc}"}


async def _download_video(client: httpx.AsyncClient, url: str, out_mp4: Path, max_bytes: int = 120 * 1024 * 1024) -> Path:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_mp4.with_name(out_mp4.name + ".tmp")
    total = 0
    async with client.stream("GET", url) as resp:
        if resp.status_code >= 400:
            raise RuntimeError(f"下载数字人视频失败（HTTP {resp.status_code}）")
        with open(tmp, "wb") as fh:
            async for chunk in resp.aiter_bytes(chunk_size=65536):
                total += len(chunk)
                if total > max_bytes:
                    raise RuntimeError("数字人视频文件过大（超过 120MB）")
                fh.write(chunk)
    if total < 1024:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("下载到的数字人视频为空或损坏")
    os.replace(tmp, out_mp4)
    return out_mp4


async def _generate_heygen(
    cfg: Dict[str, Any],
    audio_path: Path,
    out_mp4: Path,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Path:
    api_key = cfg["api_key"]
    avatar_id = cfg["avatar_id"]
    if not api_key:
        raise RuntimeError("未配置 HeyGen API Key")
    if not avatar_id:
        raise RuntimeError("未配置 HeyGen Avatar ID")
    base = (cfg["endpoint_url"] or DEFAULT_HEYGEN_ENDPOINT).rstrip("/")
    timeout_sec = int(cfg.get("timeout_sec") or 180)
    deadline = time.monotonic() + timeout_sec

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=120.0), follow_redirects=True) as client:
        if on_progress:
            on_progress("正在上传配音音频到 HeyGen...")
        audio_bytes = audio_path.read_bytes()
        up_resp = await client.post(
            HEYGEN_UPLOAD_URL,
            headers={"X-Api-Key": api_key, "Content-Type": "audio/mpeg"},
            content=audio_bytes,
        )
        if up_resp.status_code >= 400:
            raise RuntimeError(f"HeyGen 上传音频失败（HTTP {up_resp.status_code}）：{up_resp.text[:200]}")
        up_data = up_resp.json()
        asset_id = str(((up_data.get("data") or {}).get("id")) or "").strip()
        if not asset_id:
            raise RuntimeError("HeyGen 未返回音频 asset_id")

        if on_progress:
            on_progress("正在提交 HeyGen 数字人渲染任务...")
        gen_payload = {
            "video_inputs": [
                {
                    "character": {
                        "type": "avatar",
                        "avatar_id": avatar_id,
                        "avatar_style": "normal",
                    },
                    "voice": {
                        "type": "audio",
                        "audio_asset_id": asset_id,
                    },
                }
            ],
            "dimension": {"width": 512, "height": 512},
        }
        gen_resp = await client.post(
            f"{base}/v2/video/generate",
            headers={"X-Api-Key": api_key, "Content-Type": "application/json"},
            json=gen_payload,
        )
        if gen_resp.status_code >= 400:
            raise RuntimeError(f"HeyGen 创建任务失败（HTTP {gen_resp.status_code}）：{gen_resp.text[:200]}")
        gen_data = gen_resp.json()
        video_id = str(((gen_data.get("data") or {}).get("video_id")) or "").strip()
        if not video_id:
            raise RuntimeError("HeyGen 未返回 video_id")

        while time.monotonic() < deadline:
            if on_progress:
                on_progress("等待 HeyGen 渲染数字人口播视频...")
            st_resp = await client.get(
                f"{base}/v1/video_status.get",
                params={"video_id": video_id},
                headers={"X-Api-Key": api_key},
            )
            if st_resp.status_code >= 400:
                raise RuntimeError(f"HeyGen 查询状态失败（HTTP {st_resp.status_code}）")
            st_data = (st_resp.json().get("data") or {})
            status = str(st_data.get("status") or "").lower()
            if status == "completed":
                video_url = str(st_data.get("video_url") or "").strip()
                if not video_url:
                    raise RuntimeError("HeyGen 返回 completed 但缺少 video_url")
                if on_progress:
                    on_progress("正在下载数字人视频...")
                return await _download_video(client, video_url, out_mp4)
            if status == "failed":
                err = st_data.get("error") or "未知错误"
                raise RuntimeError(f"HeyGen 渲染失败：{err}")
            await asyncio.sleep(3.0)

    raise RuntimeError(f"HeyGen 数字人渲染超时（超过 {timeout_sec} 秒）")


async def _generate_custom_webhook(
    cfg: Dict[str, Any],
    audio_path: Path,
    out_mp4: Path,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Path:
    endpoint = cfg["endpoint_url"].strip()
    if not endpoint:
        raise RuntimeError("未配置云端数字人接口地址（Endpoint URL）")
    timeout_sec = int(cfg.get("timeout_sec") or 180)
    deadline = time.monotonic() + timeout_sec
    headers: Dict[str, str] = {}
    if cfg["api_key"]:
        headers["Authorization"] = f"Bearer {cfg['api_key']}"

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=float(min(timeout_sec, 180))), follow_redirects=True) as client:
        if on_progress:
            on_progress("正在调用云端数字人接口生成口播视频...")
        audio_bytes = audio_path.read_bytes()
        resp = await client.post(
            endpoint,
            headers=headers,
            files={"audio": (audio_path.name, audio_bytes, "audio/mpeg")},
            data={
                "avatar_id": cfg.get("avatar_id") or "",
                "layout": cfg.get("layout") or "pip_circle",
            },
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"云端数字人接口失败（HTTP {resp.status_code}）：{resp.text[:200]}")

        ctype = (resp.headers.get("content-type") or "").lower()
        if "video/" in ctype or "application/octet-stream" in ctype:
            if len(resp.content) < 1024:
                raise RuntimeError("云端数字人接口返回的视频内容过小或无效")
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(resp.content)
            return out_mp4

        try:
            payload = resp.json()
        except ValueError as exc:
            raise RuntimeError("云端数字人接口既未返回 mp4 也未返回有效 JSON") from exc

        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        direct_url = str(payload.get("video_url") or data.get("video_url") or "").strip()
        if direct_url:
            if on_progress:
                on_progress("正在下载云端数字人视频...")
            return await _download_video(client, direct_url, out_mp4)

        poll_url = str(
            payload.get("poll_url")
            or payload.get("status_url")
            or data.get("poll_url")
            or data.get("status_url")
            or ""
        ).strip()
        if not poll_url:
            raise RuntimeError("云端数字人响应中缺少 video_url 或 poll_url")

        while time.monotonic() < deadline:
            if on_progress:
                on_progress("等待云端数字人渲染完成...")
            await asyncio.sleep(3.0)
            st_resp = await client.get(poll_url, headers=headers)
            if st_resp.status_code >= 400:
                raise RuntimeError(f"轮询数字人状态失败（HTTP {st_resp.status_code}）")
            st_json = st_resp.json()
            st_data = st_json.get("data") if isinstance(st_json.get("data"), dict) else {}
            status = str(st_json.get("status") or st_data.get("status") or "").lower()
            vurl = str(st_json.get("video_url") or st_data.get("video_url") or "").strip()
            if vurl and status in ("", "completed", "done", "success", "succeeded"):
                if on_progress:
                    on_progress("正在下载云端数字人视频...")
                return await _download_video(client, vurl, out_mp4)
            if status in ("failed", "error", "cancelled"):
                err = st_json.get("error") or st_data.get("error") or "未知错误"
                raise RuntimeError(f"云端数字人渲染失败：{err}")

    raise RuntimeError(f"云端数字人渲染超时（超过 {timeout_sec} 秒）")


async def generate_avatar_video(
    audio_path: Path,
    out_mp4: Path,
    *,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Path:
    cfg = load_config()
    if not audio_path.is_file():
        raise RuntimeError("配音音频不存在，无法驱动数字人")
    if cfg["provider"] == "heygen":
        return await _generate_heygen(cfg, audio_path, out_mp4, on_progress=on_progress)
    return await _generate_custom_webhook(cfg, audio_path, out_mp4, on_progress=on_progress)
