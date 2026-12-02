# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""B站创作中心投稿通道（docs/14 §8.3）：分片上传 → 保存草稿 → 读回草稿。

B站没有官方开放投稿 API，这套是创作中心自己的 Web 接口，改版风险高。因此：

* 凭据必须同时有 ``SESSDATA`` 与 ``bili_jct``（csrf）；只有 SESSDATA 直接判
  「凭证不完整」，提示重新扫码，**不许提示等冷却**。
* 失败文案按来源分开：``-101`` / ``-111`` / ``-403`` 是凭据失效；其它业务码是
  「接口变更待适配」；HTTP / 网络错误是接口不可达。不许一律说「等冷却」。
* 上传走网页投稿同款 ``preupload`` → upos 元数据登记 → 分片 PUT →
  结束上传。``multipart/*`` 只把对象传到存储桶，B站不一定会送入转码流水线；
  2026-11-23 真机表现为时长 00:00:00、一直转码中。投稿 ``cid`` 就是
  ``preupload`` 返回的 ``biz_id``。
* 提交的是 **草稿** 接口 ``/x/vupre/web/draft/add``，不是正式投稿
  ``/x/vu/web/add/v3``，符合原型「落草稿箱」。该接口成功时只回
  ``code=0``，没有 aid / bvid，作品身份用 ``cid`` 认领。
* 可见性不假设：提交成功后到草稿列表按 ``cid`` 读回，读不到就是 ``unknown``。

若凭据失效需要人工重新扫码，``open_scan_browser()`` 与 YouTube Studio 共用
发布侧唯一一份有头屏外启动常量，不另起一份（AGENTS.md §4）。
"""

from __future__ import annotations

import base64
import hashlib
import logging
import math
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from media_downloader.ffmpeg import ffmpeg_path

from .. import browser_args, credentials
from ..base import PublishError
from .base import UploadProvider, UploadRequest, UploadResult, ensure_local_file
from .youtube_api import find_cover_file

API_BASE = "https://api.bilibili.com"
MEMBER_BASE = "https://member.bilibili.com"
NAV_URL = f"{API_BASE}/x/web-interface/nav"
PREUPLOAD_URL = f"{MEMBER_BASE}/preupload"
DRAFT_ADD_URL = f"{MEMBER_BASE}/x/vupre/web/draft/add"
DRAFT_LIST_URL = f"{MEMBER_BASE}/x/vupre/web/draft/list"
ARCHIVE_ADD_URL = f"{MEMBER_BASE}/x/vu/web/add/v3"
ARCHIVES_URL = f"{MEMBER_BASE}/x/web/archives"
COVER_UP_URL = f"{MEMBER_BASE}/x/vu/web/cover/up"
LOGIN_URL = "https://passport.bilibili.com/login"
UPLOAD_FRAME_REFERER = f"{MEMBER_BASE}/platform/upload/video/frame"
# 草稿不进「稿件管理」视频列表，用户点「查看」要直接落到草稿箱页
DRAFT_BOX_URL = f"{MEMBER_BASE}/platform/upload-manager/article?group=draft"
DRAFT_LIST_REFERER = f"{DRAFT_BOX_URL}&page=1"

PROFILE = "ugcfx/bup"
DEFAULT_CHUNK_SIZE = 10 * 1024 * 1024
TIMEOUT = httpx.Timeout(120.0, connect=15.0)
# 封面：B站要求 16:10、建议 ≥1146x717、≤5MB；统一重编码成 1280x800 JPEG
COVER_SIZE = (1280, 800)
COVER_MAX_BYTES = 5 * 1024 * 1024
COVER_SEEKS = (1.0, 0.0)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_LOG = logging.getLogger(__name__)


def cookie_header(data: Dict[str, str]) -> str:
    """只拼投稿必需的三个字段，不把 store 里别的字段带出去。"""
    parts = [
        ("SESSDATA", data.get("sessdata") or ""),
        ("bili_jct", data.get("bili_jct") or ""),
        ("DedeUserID", data.get("dede_user_id") or ""),
    ]
    return "; ".join(f"{name}={value}" for name, value in parts if value)


def _headers(data: Dict[str, str], content_type: str = "", referer: str = "") -> Dict[str, str]:
    headers = {
        "Cookie": cookie_header(data),
        "User-Agent": USER_AGENT,
        "Referer": referer or UPLOAD_FRAME_REFERER,
        "Origin": MEMBER_BASE,
        "Accept": "application/json, text/plain, */*",
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def bilibili_error(code: Any, message: str = "") -> PublishError:
    """按业务码区分「凭据失效」与「接口变更」，不许一律说等冷却。"""
    text = str(code)
    if text in ("-101", "-111", "-403"):
        return PublishError(
            "B站投稿凭据已失效，请重新扫码或粘贴 Cookie",
            "需要同时包含 SESSDATA 与 bili_jct；只有 SESSDATA 会导致 CSRF 校验失败。",
        )
    detail = f"接口返回 code={text} {message}".strip()
    return PublishError(
        "B站投稿接口返回业务错误，可能是接口变更待适配",
        detail + "；这不是频控，重试不会解决，需要适配新版创作中心接口。",
    )


def nav_login(data: Dict[str, str]) -> bool:
    """读登录态；失败返回 False，由上层给「重新扫码」而不是「等冷却」。"""
    try:
        response = httpx.get(NAV_URL, headers=_headers(data), timeout=20.0, trust_env=False)
        payload = response.json()
        return bool((payload.get("data") or {}).get("isLogin"))
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def _data_of(response: httpx.Response, stage: str) -> Dict[str, Any]:
    """校验 code/data 外壳；``code`` 为 0 才是成功，缺字段按接口变更处理。"""
    if response.status_code != 200:
        raise PublishError(f"B站{stage}接口不可达", f"HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError as exc:
        raise PublishError(f"B站{stage}接口返回内容异常，待适配", "响应不是 JSON") from exc
    code = body.get("code")
    # 注意：code=0 是成功，用 `or -1` 会把 0 吞成 -1，这里必须显式判 None
    if code is None or int(code) != 0:
        raise bilibili_error(code, str(body.get("message") or ""))
    data = body.get("data")
    return data if isinstance(data, dict) else {}


def _upos_headers(auth: str, content_type: str = "") -> Dict[str, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Referer": UPLOAD_FRAME_REFERER,
        "X-Upos-Auth": auth,
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _upos_data(response: httpx.Response, stage: str) -> Dict[str, Any]:
    if response.status_code != 200:
        raise PublishError(f"B站{stage}接口不可达", f"HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError as exc:
        raise PublishError(f"B站{stage}接口返回内容异常，待适配", "响应不是 JSON") from exc
    if not isinstance(body, dict):
        raise PublishError(f"B站{stage}接口返回内容异常，待适配", "upos 响应不是 JSON 对象")
    raw_ok = body.get("OK")
    try:
        if isinstance(raw_ok, bool) or not isinstance(raw_ok, (int, str)):
            raise ValueError
        ok = int(raw_ok)
    except (TypeError, ValueError) as exc:
        raise PublishError(
            f"B站{stage}接口返回内容异常，待适配", "upos 响应缺少有效的 OK=1"
        ) from exc
    if ok != 1:
        message = str(body.get("message") or "")
        raise PublishError(f"B站{stage}失败", f"upos 返回 OK={raw_ok} {message}".strip())
    return body


def preupload(name: str, size: int, data: Dict[str, str]) -> Dict[str, Any]:
    """按网页投稿协议预上传，返回 auth / biz_id / chunk_size / upos_uri。"""
    response = httpx.get(
        PREUPLOAD_URL,
        params={"name": name, "r": "upos", "profile": PROFILE, "size": size},
        headers=_headers(data),
        timeout=30.0,
        trust_env=False,
    )
    info = _data_of(response, "上传初始化")
    if not info.get("auth") or not info.get("upos_uri") or not info.get("biz_id"):
        raise PublishError("B站上传初始化失败，待适配", "未拿到 auth / upos_uri / biz_id")
    return info


def upos_url(info: Dict[str, Any]) -> str:
    endpoint = str(info.get("endpoint") or "").strip()
    endpoints = info.get("endpoints")
    if not endpoint and isinstance(endpoints, list) and endpoints:
        endpoint = str(endpoints[0] or "").strip()
    uri = str(info.get("upos_uri") or "")
    if not endpoint or not uri:
        raise PublishError("B站上传初始化失败，待适配", "未拿到 endpoint / upos_uri")
    if endpoint.startswith("//"):
        endpoint = f"https:{endpoint}"
    elif "://" not in endpoint:
        endpoint = f"https://{endpoint}"
    try:
        parsed = urlsplit(endpoint)
    except ValueError as exc:
        raise PublishError("B站上传地址异常，已停止上传", f"endpoint={endpoint}") from exc
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    ):
        raise PublishError("B站上传地址不安全，已停止上传", "upos endpoint 必须使用 HTTPS")
    if not parsed.hostname or parsed.username or parsed.password:
        raise PublishError("B站上传地址异常，已停止上传", f"endpoint={endpoint}")
    return f"{endpoint.rstrip('/')}/{uri.removeprefix('upos://').lstrip('/')}"


def register_upload(
    url: str,
    auth: str,
    size: int,
    chunk_size: int,
    biz_id: Any,
) -> str:
    """向 upos 登记视频元数据，这一步才会把文件接入 B站转码流水线。"""
    response = httpx.post(
        url,
        params={
            "uploads": "",
            "output": "json",
            "profile": PROFILE,
            "filesize": size,
            "partsize": chunk_size,
            "biz_id": biz_id,
        },
        headers=_upos_headers(auth),
        timeout=30.0,
        trust_env=False,
    )
    info = _upos_data(response, "上传元数据登记")
    upload_id = str(info.get("upload_id") or "")
    if not upload_id:
        raise PublishError("B站上传元数据登记失败，待适配", "未拿到 upload_id")
    return upload_id


def put_part(
    url: str,
    auth: str,
    chunk: bytes,
    *,
    part_number: int,
    upload_id: str,
    chunk_index: int,
    chunks: int,
    start: int,
    total: int,
) -> str:
    """PUT 一个分片，返回结束上传时要用的 etag。"""
    response = httpx.put(
        url,
        params={
            "partNumber": part_number,
            "uploadId": upload_id,
            "chunk": chunk_index,
            "chunks": chunks,
            "size": len(chunk),
            "start": start,
            "end": start + len(chunk),
            "total": total,
        },
        content=chunk,
        headers=_upos_headers(auth, "application/octet-stream"),
        timeout=TIMEOUT,
        trust_env=False,
    )
    if response.status_code != 200:
        raise PublishError("B站分片上传失败", f"HTTP {response.status_code}")
    etag = response.headers.get("etag") or ""
    if not etag:
        raise PublishError("B站分片上传没有返回 etag，待适配", f"partNumber={part_number}")
    return etag


def end_upload(
    url: str,
    auth: str,
    name: str,
    upload_id: str,
    biz_id: Any,
    parts: List[Dict[str, Any]],
) -> Dict[str, Any]:
    response = httpx.post(
        url,
        params={
            "output": "json",
            "name": name,
            "profile": PROFILE,
            "uploadId": upload_id,
            "biz_id": biz_id,
        },
        json={"parts": parts},
        headers=_upos_headers(auth, "application/json"),
        timeout=60.0,
        trust_env=False,
    )
    return _upos_data(response, "结束上传")


def _local_range_digest(path: Path, start: int, length: int) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        handle.seek(start)
        remaining = length
        while remaining:
            chunk = handle.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()


def _remote_range_digest(url: str, auth: str, start: int, end: int, total: int) -> str:
    expected = end - start + 1
    digest = hashlib.sha256()
    received = 0
    headers = _upos_headers(auth)
    headers["Range"] = f"bytes={start}-{end}"
    try:
        with httpx.stream(
            "GET", url, headers=headers, timeout=TIMEOUT, trust_env=False
        ) as response:
            if response.status_code != 206:
                raise PublishError(
                    "B站上传完整性校验失败",
                    f"CDN 未按 Range 返回已上传文件：HTTP {response.status_code}",
                )
            content_range = response.headers.get("content-range") or ""
            try:
                unit, span = content_range.split(" ", 1)
                bounds, remote_total = span.split("/", 1)
                remote_start, remote_end = (int(value) for value in bounds.split("-", 1))
                remote_total = int(remote_total)
            except (ValueError, TypeError) as exc:
                raise PublishError(
                    "B站上传完整性校验失败", f"CDN 返回的 Content-Range 异常：{content_range}"
                ) from exc
            if (
                unit != "bytes"
                or remote_start != start
                or remote_end != end
                or remote_total != total
            ):
                raise PublishError(
                    "B站上传完整性校验失败",
                    f"CDN 文件区间与本地不一致：{content_range}",
                )
            for chunk in response.iter_bytes():
                received += len(chunk)
                if received > expected:
                    raise PublishError("B站上传完整性校验失败", "CDN 返回字节数超出请求区间")
                digest.update(chunk)
    except httpx.HTTPError as exc:
        raise PublishError("B站上传完整性校验失败", f"{type(exc).__name__}: {exc}") from exc
    if received != expected:
        raise PublishError(
            "B站上传完整性校验失败", f"CDN 返回 {received} 字节，本地该区间应有 {expected} 字节"
        )
    return digest.hexdigest()


def verify_upload_ranges(path: Path, url: str, auth: str, chunk_size: int) -> int:
    """抽验首尾分片的 SHA-256，避免把损坏对象提交成无法转码的稿件。"""
    total = path.stat().st_size
    sample_size = min(max(chunk_size, 1024 * 1024), total)
    ranges = [(0, sample_size - 1)]
    if total > sample_size:
        ranges.append((total - sample_size, total - 1))
    for start, end in ranges:
        local = _local_range_digest(path, start, end - start + 1)
        remote = _remote_range_digest(url, auth, start, end, total)
        if remote != local:
            raise PublishError(
                "B站上传文件校验不一致",
                f"字节区间 {start}-{end} 与本地文件不一致；已停止提交，避免产生无法转码的稿件。",
            )
    return len(ranges)


def filename_of(uri: str) -> str:
    """草稿接口要的 filename：去掉 ``upos://``、bucket 与扩展名。"""
    tail = str(uri or "").replace("upos://", "").split("/")[-1]
    return tail.rsplit(".", 1)[0] if "." in tail else tail


def prepare_cover(video_path: Path) -> Path:
    """素材自带封面优先，没有就抽视频帧，统一成 B站收得下的 16:10 JPEG。

    返回临时文件，调用方负责删所在目录。失败抛 ``PublishError``，由
    ``attach_cover`` 降级成警示——封面挂了不该把视频判失败。
    """
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise PublishError(
            "缺少音视频处理组件，无法生成封面",
            "本机没找到 ffmpeg；封面跳过，视频照常上传。",
        )
    cover = find_cover_file(video_path)
    source = cover or video_path
    width, height = COVER_SIZE
    out_dir = Path(tempfile.mkdtemp(prefix="bili-cover-"))
    target = out_dir / "cover.jpg"
    # 静态封面没有 -ss；抽帧依次试 1s / 片头，避开黑场
    seeks: tuple[Optional[float], ...] = (None,) if cover else COVER_SEEKS
    for seek in seeks:
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
        if seek is not None:
            cmd += ["-ss", f"{seek:.3f}"]
        cmd += [
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}",
            "-q:v",
            "3",
            str(target),
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            shutil.rmtree(out_dir, ignore_errors=True)
            raise PublishError("生成封面失败", str(exc)) from exc
        if (
            result.returncode == 0
            and target.is_file()
            and 0 < target.stat().st_size <= COVER_MAX_BYTES
        ):
            return target
        target.unlink(missing_ok=True)
    shutil.rmtree(out_dir, ignore_errors=True)
    raise PublishError("封面生成失败", "视频里抽不出可用画面；封面跳过，视频照常上传。")


def cover_payload(image_path: Path) -> str:
    """封面接口只认 data URL；纯 base64 会回 ``-400 请求错误``。"""
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def upload_cover(image_path: Path, data: Dict[str, str]) -> str:
    """上传封面到 B站图床，返回稿件 ``cover`` 字段要用的 URL。"""
    csrf = str(data.get("bili_jct") or "")
    try:
        response = httpx.post(
            COVER_UP_URL,
            params={"csrf": csrf},
            data={"csrf": csrf, "cover": cover_payload(image_path)},
            headers=_headers(data, referer=UPLOAD_FRAME_REFERER),
            timeout=TIMEOUT,
            trust_env=False,
        )
    except httpx.HTTPError as exc:
        raise PublishError("B站封面上传接口不可达", f"{type(exc).__name__}: {exc}") from exc
    info = _data_of(response, "封面上传")
    url = str(info.get("url") or "")
    if not url:
        raise PublishError("B站封面上传没有返回图片地址，待适配", f"keys={sorted(info)}")
    return url


def attach_cover(request: UploadRequest, data: Dict[str, str]) -> str:
    """生成并上传封面；任何失败只记警示，返回空串让稿件用平台默认封面。"""
    try:
        image = prepare_cover(request.path)
    except PublishError as exc:
        request.warnings.append(
            f"封面没有设置成功：{exc.detail or exc.message}（视频本身不受影响）"
        )
        return ""
    try:
        return upload_cover(image, data)
    except PublishError as exc:
        request.warnings.append(
            f"封面没有设置成功：{exc.detail or exc.message}（视频本身不受影响）"
        )
        return ""
    finally:
        shutil.rmtree(image.parent, ignore_errors=True)


def draft_payload(
    filename: str,
    cid: Any,
    request: UploadRequest,
    data: Dict[str, str],
    cover_url: str = "",
) -> Dict[str, Any]:
    """草稿接口的真实字段集（2026-11-15 真机对齐，缺字段会回 -500）。"""
    fields = request.platform_fields or {}
    tags = list(request.tags) or [tag for tag in str(fields.get("tags") or "").split(",") if tag]
    title = request.title[:80]
    return {
        "videos": [
            {
                "filename": filename,
                "title": title,
                "desc": "",
                "cid": int(cid or 0),
                "is_4k": False,
                "is_8k": False,
                "is_hdr": False,
            }
        ],
        "cover": cover_url,
        "cover43": "",
        "ai_cover": 0,
        "is_ab_cover": 0,
        "ab_cover_info": None,
        "title": title,
        "copyright": int(fields.get("copyright") or 1),
        "tid": int(fields.get("tid") or 21),
        "tag": ",".join(tags[:12]),
        "desc": request.description[:2000],
        "recreate": -1,
        "dynamic": "",
        "is_only_self": 0,
        "space_hidden": 2,
        "watermark": {"state": 1},
        "no_reprint": 1,
        "subtitle": {"open": 0, "lan": ""},
        "dolby": 0,
        "lossless_music": 0,
        "up_selection_reply": False,
        "up_close_reply": False,
        "up_close_danmu": False,
        "csrf": str(data.get("bili_jct") or ""),
    }


def submit_draft(payload: Dict[str, Any], data: Dict[str, str]) -> Dict[str, Any]:
    """保存草稿；成功只回 ``code=0``，没有 aid / bvid。"""
    csrf = str(data.get("bili_jct") or "")
    response = httpx.post(
        f"{DRAFT_ADD_URL}?t={int(time.time() * 1000)}&csrf={csrf}",
        json=payload,
        headers=_headers(data, "application/json"),
        timeout=30.0,
        trust_env=False,
    )
    return _data_of(response, "草稿提交")


def archive_payload(
    filename: str,
    request: UploadRequest,
    data: Dict[str, str],
    cover_url: str = "",
    cid: Any = 0,
) -> Dict[str, Any]:
    """正式投稿（公开）字段集：``/x/vu/web/add/v3``。"""
    fields = request.platform_fields or {}
    tags = list(request.tags) or [tag for tag in str(fields.get("tags") or "").split(",") if tag]
    title = request.title[:80]
    return {
        "copyright": int(fields.get("copyright") or 1),
        "source": "",
        "tid": int(fields.get("tid") or 21),
        "title": title,
        "desc_format_id": 9999,
        "desc": request.description[:2000],
        "dynamic": "",
        "tag": ",".join(tags[:12]),
        "videos": [{"filename": filename, "title": title, "desc": "", "cid": int(cid or 0)}],
        "cover": cover_url or str(fields.get("cover") or ""),
        "recreate": -1,
        "interactive": 0,
        "act_reserve_create": 0,
        "no_disturbance": 0,
        "no_reprint": 1,
        "subtitle": {"open": 0, "lan": ""},
        "dolby": 0,
        "lossless_music": 0,
        "up_selection_reply": False,
        "up_close_reply": False,
        "up_close_danmu": False,
        "web_os": 3,
        "csrf": str(data.get("bili_jct") or ""),
    }


def submit_archive(payload: Dict[str, Any], data: Dict[str, str]) -> Dict[str, Any]:
    """正式投稿；成功回 ``data.aid`` / ``data.bvid``，稿件先进审核。

    审核期间作品在公网不可见，但创作中心稿件列表里能看到，所以读回走
    ``/x/web/archives``，不用 ``/x/web-interface/view``。
    """
    csrf = str(data.get("bili_jct") or "")
    response = httpx.post(
        f"{ARCHIVE_ADD_URL}?t={int(time.time() * 1000)}&csrf={csrf}",
        json=payload,
        headers=_headers(data, "application/json"),
        timeout=30.0,
        trust_env=False,
    )
    info = _data_of(response, "投稿提交")
    if not (info.get("bvid") or info.get("aid")):
        raise PublishError("B站投稿接口没有返回 bvid / aid，待适配", f"data={info}")
    return info


def list_archives(data: Dict[str, str], limit: int = 20) -> List[Dict[str, Any]]:
    """创作中心稿件列表（含审核中）；``data`` 里的数组键名是 ``archives``。"""
    try:
        response = httpx.get(
            ARCHIVES_URL,
            params={"status": "all", "pn": 1, "ps": max(1, min(limit, 50))},
            headers=_headers(data, referer=DRAFT_LIST_REFERER),
            timeout=20.0,
            trust_env=False,
        )
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return []
    code = body.get("code")
    if code is None or int(code) != 0:
        return []
    payload = body.get("data") or {}
    for key in ("archives", "vlist"):
        items = payload.get(key)
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    return []


def readback_archive(bvid: str, data: Dict[str, str], attempts: int = 3) -> Optional[Dict[str, Any]]:
    """按 bvid 在稿件列表里认领；刚提交时列表可能还没刷新，短暂重试后记 None。"""
    if not bvid:
        return None
    for index in range(max(1, attempts)):
        for item in list_archives(data):
            if str(item.get("bvid") or "") == str(bvid):
                return item
        if index + 1 < attempts:
            time.sleep(2)
    return None


def list_drafts(data: Dict[str, str]) -> List[Dict[str, Any]]:
    """草稿列表；``data`` 直接就是数组，不是 ``{list: []}``。"""
    try:
        response = httpx.get(
            DRAFT_LIST_URL,
            headers=_headers(data, referer=DRAFT_LIST_REFERER),
            timeout=20.0,
            trust_env=False,
        )
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return []
    code = body.get("code")
    if code is None or int(code) != 0:
        return []
    payload = body.get("data")
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    items = (payload or {}).get("list")
    return [item for item in items or [] if isinstance(item, dict)]


def readback_draft(cid: Any, data: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """按 cid 在草稿列表里认领；查不到返回 None（调用方记 unknown，不算成功）。"""
    if not str(cid or ""):
        return None
    for item in list_drafts(data):
        if str(item.get("cid") or "") == str(cid):
            return item
    return None


def open_scan_browser() -> Dict[str, Any]:
    """凭据失效时打开 B站登录页供人工扫码；与 Studio 共用同一份启动常量。

    只开页面，不抓 Cookie、不自动提交。发布侧所有需要起浏览器的路径都从
    ``browser_args.PUBLISH_HEADFUL_ARGS`` 取参数，不复制字面量。
    """
    from playwright.sync_api import sync_playwright

    driver = sync_playwright().start()
    try:
        browser = driver.chromium.launch(
            headless=browser_args.PUBLISH_HEADFUL,
            args=list(browser_args.PUBLISH_HEADFUL_ARGS),
            executable_path=browser_args.chrome_executable() or None,
        )
        page = browser.new_page()
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
        return {"ok": True, "url": LOGIN_URL, "browser": browser, "driver": driver}
    except Exception as exc:  # noqa: BLE001
        driver.stop()
        raise PublishError("打开 B站扫码页失败", f"{type(exc).__name__}: {exc}") from exc


class BilibiliStudioProvider(UploadProvider):
    code = "bili_studio"
    platform = "bilibili"

    def _credentials(self) -> Dict[str, str]:
        status = credentials.bilibili_status()
        if not status.get("authorized"):
            raise PublishError("B站投稿凭据不完整", status.get("note") or "")
        return credentials.bilibili_credentials()

    def precheck(self, request: UploadRequest) -> None:
        ensure_local_file(request)
        data = self._credentials()
        if not data.get("sessdata") or not data.get("bili_jct"):
            raise PublishError(
                "B站投稿凭据不完整", "必须同时包含 SESSDATA 与 bili_jct，请重新扫码。"
            )
        if not nav_login(data):
            raise PublishError(
                "B站投稿凭据已失效，请重新扫码或粘贴 Cookie",
                "登录态校验未通过；重试不会解决，需要更新 SESSDATA 与 bili_jct。",
            )

    def upload(self, request: UploadRequest) -> UploadResult:
        data = self._credentials()
        total = request.path.stat().st_size
        name = request.path.name
        info = preupload(name, total, data)
        uri = str(info.get("upos_uri") or "")
        url = upos_url(info)
        auth = str(info.get("auth") or "")
        biz_id = info.get("biz_id") or ""
        try:
            chunk_size = int(info.get("chunk_size") or DEFAULT_CHUNK_SIZE)
        except (TypeError, ValueError):
            chunk_size = DEFAULT_CHUNK_SIZE
        chunk_size = max(chunk_size, 1024 * 1024)

        upload_id = register_upload(url, auth, total, chunk_size, biz_id)
        chunks = max(1, math.ceil(total / chunk_size))
        parts: List[Dict[str, Any]] = []
        with request.path.open("rb") as handle:
            for index in range(chunks):
                chunk = handle.read(chunk_size)
                if not chunk:
                    break
                start = index * chunk_size
                etag = put_part(
                    url,
                    auth,
                    chunk,
                    part_number=index + 1,
                    upload_id=upload_id,
                    chunk_index=index,
                    chunks=chunks,
                    start=start,
                    total=total,
                )
                parts.append({"partNumber": index + 1, "eTag": etag})
                request.emit((index + 1) / chunks * 0.75, f"已上传第 {index + 1}/{chunks} 片")

        request.emit(0.78, "正在结束上传")
        completed = end_upload(url, auth, name, upload_id, biz_id, parts)
        cid = biz_id
        if not str(cid or ""):
            raise PublishError("B站预上传没有返回 biz_id，待适配", f"preupload={info}")

        filename = filename_of(uri)
        request.emit(0.81, "正在校验上传完整性")
        verified_ranges = verify_upload_ranges(request.path, url, auth, chunk_size)
        # 封面：素材自带 cover.* 优先，没有才抽帧；失败只警示，不影响稿件
        request.emit(0.85, "正在设置封面")
        cover_url = attach_cover(request, data)
        public = str(request.requested_visibility or "").strip() == "public"
        result = UploadResult()
        if public:
            request.emit(0.85, "上传完成，正在提交稿件")
            archive = submit_archive(
                archive_payload(filename, request, data, cover_url, cid), data
            )
            bvid = str(archive.get("bvid") or "")
            aid = str(archive.get("aid") or "")
            item = readback_archive(bvid, data)
            result.platform_item_id = bvid or aid
            # 投稿后先进审核，公网还打不开；给 BV 链接便于自己在页面里看状态
            result.platform_url = f"https://www.bilibili.com/video/{bvid}" if bvid else ""
            result.platform_fields = {
                "cid": str(cid),
                "aid": aid,
                "bvid": bvid,
                "filename": filename,
                "upload_uri": uri,
                "upload_verified": True,
                "upload_verified_ranges": verified_ranges,
                "cover": cover_url,
                "visibility": "public",
                "archive_readback": bool(item),
                "archive_state": str((item or {}).get("state") or ""),
                "archive_state_desc": str((item or {}).get("state_desc") or ""),
            }
            if not item:
                result.warnings.append(
                    "已提交投稿，但创作中心稿件列表暂未读回，审核状态请手动确认"
                )
            request.emit(1.0, "稿件已提交，等待审核")
            return result

        request.emit(0.85, "上传完成，正在保存草稿")
        submitted = submit_draft(draft_payload(filename, cid, request, data, cover_url), data)
        draft = readback_draft(cid, data)
        # 草稿接口不回 aid/bvid，作品身份用 cid；草稿箱里没有 BV 号，只能给草稿箱页
        result.platform_item_id = str(cid)
        result.platform_url = DRAFT_BOX_URL
        result.platform_fields = {
            "cid": str(cid),
            "filename": filename,
            "upload_uri": uri,
            "biz_id": str(biz_id),
            "upload_verified": True,
            "upload_verified_ranges": verified_ranges,
            "upload_complete": completed,
            "cover": cover_url,
            "visibility": "draft",
            "draft_id": str((draft or {}).get("id") or ""),
            "draft_readback": bool(draft),
            "draft_response": {k: v for k, v in (submitted or {}).items() if k != "csrf"},
        }
        request.emit(1.0, "草稿已保存")
        return result

    def readback(self, request: UploadRequest, result: UploadResult) -> str:
        if result.platform_fields.get("visibility") == "public":
            if result.platform_fields.get("archive_readback"):
                return "public"
            return ""
        if result.platform_fields.get("draft_readback"):
            return "draft"
        return ""

    def smoke(self, account_id: str = "") -> Dict[str, Any]:
        status = credentials.bilibili_status()
        if not status.get("authorized"):
            return {"channel": self.code, "ok": False, "reason": status.get("note") or "凭据不完整"}
        data = credentials.bilibili_credentials()
        ok = nav_login(data)
        return {
            "channel": self.code,
            "ok": ok,
            "reason": "" if ok else "登录态校验未通过，请重新扫码或粘贴 Cookie",
            "account_name": status.get("account_name") or "",
        }


__all__ = [
    "API_BASE",
    "ARCHIVE_ADD_URL",
    "ARCHIVES_URL",
    "COVER_SIZE",
    "COVER_UP_URL",
    "DEFAULT_CHUNK_SIZE",
    "DRAFT_ADD_URL",
    "DRAFT_BOX_URL",
    "DRAFT_LIST_URL",
    "LOGIN_URL",
    "MEMBER_BASE",
    "NAV_URL",
    "PREUPLOAD_URL",
    "BilibiliStudioProvider",
    "archive_payload",
    "attach_cover",
    "bilibili_error",
    "cookie_header",
    "cover_payload",
    "draft_payload",
    "filename_of",
    "end_upload",
    "list_archives",
    "list_drafts",
    "nav_login",
    "open_scan_browser",
    "preupload",
    "prepare_cover",
    "put_part",
    "readback_archive",
    "readback_draft",
    "register_upload",
    "submit_archive",
    "submit_draft",
    "upos_url",
    "upload_cover",
    "verify_upload_ranges",
]
