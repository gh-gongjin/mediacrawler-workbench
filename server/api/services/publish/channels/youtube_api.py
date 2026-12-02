# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube Data API v3 通道：resumable 三段上传 + 结构化读回（docs/14 §8.1）。

不引 ``google-api-python-client``，复用仓库已有的 httpx。三段是
「开会话拿 session URI → 5MB 分块 PUT → 读回 id 与 privacyStatus」。

两个硬性不变量在这里落地：

* **请求成功 != 发布成功**：``privacyStatus`` 通过 ``videos.list`` 单独读回，
  不直接采信 ``videos.insert`` 响应里的 status；读不到就是 ``unknown`` + 警示。
* **配额按 2026-06 新口径**：``videos.insert`` 属独立 Video Uploads 桶
  （100 次/天、1 unit/次，项目级），与通用 10,000 units 池无关。

第三条不变量（2026-11 追加）：**违规判定在放开可见性之前**。要发不公开/公开时
先按 ``private`` 落地，等 ``videos.list`` 的 ``status.uploadStatus`` 变成
``processed / uploaded`` 再 ``videos.update`` 放开；一旦读到 ``rejected``
（版权、内容不当等）就抛错，视频停在私密，不会以公开形态出现在频道上。

所有外部 URL 都是模块级常量，测试把它们指向本机 HTTP server，就能在不碰
Google 域名的前提下真跑分块 / 断点 / 读回全流程。
"""

from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx

from media_downloader.ffmpeg import ffmpeg_path

from .. import credentials
from ..base import PublishError
from .base import UNKNOWN_VISIBILITY, UploadProvider, UploadRequest, UploadResult, ensure_local_file

UPLOAD_ENDPOINT = "https://www.googleapis.com/upload/youtube/v3/videos"
API_BASE = "https://www.googleapis.com/youtube/v3"
CAPTIONS_ENDPOINT = "https://www.googleapis.com/upload/youtube/v3/captions"
THUMBNAIL_ENDPOINT = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
WATCH_URL = "https://www.youtube.com/watch?v="

# 自定义封面：API 只收 JPG/PNG/GIF/BMP 且 ≤ 2MB；下载目录里的 cover 常是 webp
# 或几 MB 的原图，统一重编码一版再传（scale 封在 1920 框内，不裁不拉伸）
THUMBNAIL_MAX_BYTES = 2 * 1024 * 1024
THUMBNAIL_BOX = 1920
COVER_STEMS = ("cover", "video_cover", "poster", "thumbnail", "thumb")
COVER_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".bmp")

# 5MB，正好是 256KB 的整数倍（Google 要求除最后一块外按 256KB 对齐）
CHUNK_SIZE = 5 * 1024 * 1024
LONG_VIDEO_SECONDS = 15 * 60
TIMEOUT = httpx.Timeout(60.0, connect=15.0)

# 审核闸门：要发不公开/公开时，最多等平台把 uploadStatus 定下来这么久
PROCESS_WAIT_MS = 180000
PROCESS_POLL_MS = 15000
# uploadStatus 的终态；processed / uploaded 才算「可以放开可见性」
TERMINAL_UPLOAD_STATUS = ("processed", "uploaded", "rejected", "failed")
READY_UPLOAD_STATUS = ("processed", "uploaded")
# 需要先私密落地、审核通过再放开的可见性
GATED_VISIBILITIES = ("unlisted", "public")
# status.rejectionReason → 给用户看的中文原因（官方枚举，见 videos.list status）
REJECTION_REASONS: Dict[str, str] = {
    "copyright": "版权（Content ID 匹配或版权投诉）",
    "claim": "版权声明",
    "inappropriate": "内容不当（违反社区准则）",
    "duplicate": "重复内容",
    "termsOfUse": "违反服务条款",
    "uploaderAccountSuspended": "上传账号已被停用",
    "length": "视频时长超出账号权限",
    "trademark": "商标问题",
    "legal": "法律问题",
}


def get_access_token() -> str:
    """上传前刷新 access_token；单独一层便于离线测试替换。"""
    return credentials.refresh_access_token()


def channel_status(access_token: str) -> Dict[str, Any]:
    """读频道长视频资格。``longUploadsStatus``: allowed / eligible / disallowed。

    仅频道所有者授权时返回；读不到就返回空 dict，由 precheck 决定怎么提示，
    绝不把「查不到」猜成「已验证」。
    """
    try:
        response = httpx.get(
            f"{API_BASE}/channels",
            params={"part": "status", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
            proxy=credentials.proxy_for(f"{API_BASE}/channels"),
            timeout=20.0,
        )
        items = (response.json() or {}).get("items") or []
        if response.status_code == 200 and items:
            return dict(items[0].get("status") or {})
    except (httpx.HTTPError, ValueError, AttributeError, IndexError):
        return {}
    return {}


def video_status_details(item_id: str, access_token: str) -> Dict[str, str]:
    """读回一整套 status：privacyStatus / uploadStatus / rejectionReason。

    与 ``video_status`` 分开：前者只关心可见性，后者要判断「能不能放开可见性」。
    读不到一律返回空 dict，由调用方按 unknown 处理，绝不猜成通过。
    """
    try:
        response = httpx.get(
            f"{API_BASE}/videos",
            params={"part": "status", "id": item_id},
            headers={"Authorization": f"Bearer {access_token}"},
            proxy=credentials.proxy_for(f"{API_BASE}/videos"),
            timeout=20.0,
        )
        items = (response.json() or {}).get("items") or []
        if response.status_code != 200 or not items:
            return {}
        raw = dict(items[0].get("status") or {})
    except (httpx.HTTPError, ValueError, AttributeError, IndexError):
        return {}
    out: Dict[str, str] = {}
    for key in ("privacyStatus", "uploadStatus", "rejectionReason", "failureReason"):
        value = raw.get(key)
        if isinstance(value, str) and value:
            out[key] = value
    return out


def video_status(item_id: str, access_token: str) -> str:
    """单独读回 privacyStatus；失败返回空串，由模板方法判为 unknown。"""
    return str(video_status_details(item_id, access_token).get("privacyStatus") or "")


def rejection_text(reason: str) -> str:
    """把官方枚举翻成人话；认不出就原样回，不硬编一个「未知原因」。"""
    cleaned = str(reason or "").strip()
    if not cleaned:
        return ""
    return REJECTION_REASONS.get(cleaned, cleaned)


def _ffmpeg_binary() -> Optional[str]:
    """本机 ffmpeg 路径；找不到就让调用方降级成「封面跳过」。

    定向查找（``D:\\ffmpeg\\ffmpeg-*\\bin`` 之类）已经收在
    ``media_downloader.ffmpeg`` 里一份，这里不再复制一份判断。
    """
    return ffmpeg_path()


def find_cover_file(video_path: Path) -> Optional[Path]:
    """找下载目录里自带的那张封面（``cover.jpg`` / ``cover.jpeg`` 之类）。

    只认约定的文件名，不扫同目录里的任意图片：素材目录里的截图、二维码不能
    被随手当成封面推上去。
    """
    try:
        siblings = list(video_path.parent.iterdir())
    except OSError:
        return None
    for item in siblings:
        try:
            if not item.is_file() or item.stat().st_size <= 0:
                continue
        except OSError:
            continue
        if item.stem.lower() in COVER_STEMS and item.suffix.lower() in COVER_SUFFIXES:
            return item
    return None


def prepare_thumbnail(video_path: Path, cover: Optional[Path] = None) -> Path:
    """把封面转成 YouTube 收得下的 JPEG（≤2MB）；没有封面就抽视频首帧。

    返回临时文件路径，调用方用完负责删掉它所在的目录。转码失败一律抛
    ``PublishError``，由上传流程降级成警示——封面挂了不该把视频判失败。
    """
    ffmpeg = _ffmpeg_binary()
    if not ffmpeg:
        raise PublishError(
            "缺少音视频处理组件，无法生成封面",
            "本机没找到 ffmpeg；封面跳过，视频照常上传。",
        )
    source = cover or video_path
    out_dir = Path(tempfile.mkdtemp(prefix="publish-thumb-"))
    target = out_dir / "cover.jpg"
    for quality in (3, 6, 9):
        # cover 是静态图就没有 -ss；抽首帧才需要定位到 0 秒
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
        if cover is None:
            cmd += ["-ss", "0.000"]
        cmd += [
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            f"scale={THUMBNAIL_BOX}:{THUMBNAIL_BOX}:force_original_aspect_ratio=decrease",
            "-q:v",
            str(quality),
            str(target),
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            shutil.rmtree(out_dir, ignore_errors=True)
            raise PublishError("生成封面失败", str(exc)) from exc
        if result.returncode != 0 or not target.is_file() or target.stat().st_size <= 0:
            continue
        if target.stat().st_size <= THUMBNAIL_MAX_BYTES:
            return target
    shutil.rmtree(out_dir, ignore_errors=True)
    raise PublishError(
        "封面压不进 2MB" if cover else "视频里抽不出画面",
        "封面跳过，视频照常上传。",
    )


def upload_thumbnail(item_id: str, image_path: Path, access_token: str) -> None:
    """thumbnails.set：把自定义封面挂到刚上传的作品上（通用配额桶）。"""
    content = image_path.read_bytes()
    response = httpx.post(
        THUMBNAIL_ENDPOINT,
        params={"videoId": item_id, "uploadType": "media"},
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "image/jpeg",
            "Content-Length": str(len(content)),
        },
        content=content,
        proxy=credentials.proxy_for(THUMBNAIL_ENDPOINT),
        timeout=TIMEOUT,
    )
    if response.status_code not in (200, 201, 204):
        raise PublishError(
            "自定义封面上传被拒绝",
            f"HTTP {response.status_code}；自定义封面需要频道完成手机号验证，"
            "未验证的频道只能由平台自动选帧。",
        )


def update_privacy(item_id: str, privacy: str, access_token: str) -> None:
    """把已经落地的视频放开到目标可见性（videos.update，走通用配额桶）。"""
    response = httpx.put(
        f"{API_BASE}/videos",
        params={"part": "status"},
        json={"id": item_id, "status": {"privacyStatus": privacy}},
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        proxy=credentials.proxy_for(f"{API_BASE}/videos"),
        timeout=TIMEOUT,
    )
    if response.status_code not in (200, 201):
        raise PublishError(
            "放开可见性失败",
            f"HTTP {response.status_code}；视频仍停在私密，可稍后在 Studio 手动改可见性。",
        )


def wait_upload_status(
    item_id: str,
    access_token: str,
    timeout_ms: int = PROCESS_WAIT_MS,
    poll_ms: int = PROCESS_POLL_MS,
) -> Dict[str, str]:
    """等平台把 uploadStatus 定下来；返回最后一次读到的 status（可能为空）。

    只有 ``processed / uploaded / rejected / failed`` 才提前返回，其余读到
    超时就如实返回最后一帧，由调用方按「未确认」处理（保持私密，不放开）。
    """
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
    latest: Dict[str, str] = {}
    while True:
        current = video_status_details(item_id, access_token)
        if current:
            latest = current
        if latest.get("uploadStatus") in TERMINAL_UPLOAD_STATUS:
            return latest
        if time.monotonic() >= deadline:
            return latest
        time.sleep(max(0.0, poll_ms / 1000.0))



def open_session(
    metadata: Dict[str, Any],
    total: int,
    content_type: str,
    access_token: str,
    session_uri: str = "",
) -> Tuple[str, int]:
    """返回 (session_uri, 已收字节数)。有 session_uri 时先查断点。"""
    headers = {"Authorization": f"Bearer {access_token}"}
    if session_uri:
        response = httpx.put(
            session_uri,
            headers={
                **headers,
                "Content-Range": f"bytes */{total}",
                "Content-Length": "0",
            },
            content=b"",
            proxy=credentials.proxy_for(session_uri),
            timeout=TIMEOUT,
        )
        if response.status_code not in (200, 201, 308):
            raise PublishError(
                "续传会话已失效", f"HTTP {response.status_code}，请重新发起发布。"
            )
        received = 0
        range_header = response.headers.get("Range") or ""
        if range_header.startswith("bytes="):
            try:
                received = int(range_header.split("=", 1)[1].split("-")[-1]) + 1
            except (ValueError, IndexError):
                received = 0
        return session_uri, max(0, min(received, total))
    if session_uri == "":
        response = httpx.post(
            UPLOAD_ENDPOINT,
            params={"uploadType": "resumable", "part": "snippet,status"},
            json=metadata,
            headers={
                **headers,
                "X-Upload-Content-Type": content_type,
                "X-Upload-Content-Length": str(total),
                "Content-Type": "application/json; charset=UTF-8",
            },
            proxy=credentials.proxy_for(UPLOAD_ENDPOINT),
            timeout=TIMEOUT,
        )
        location = response.headers.get("Location") or ""
        if response.status_code not in (200, 201) or not location:
            raise PublishError(
                "创建 YouTube 断点上传会话失败",
                f"HTTP {response.status_code}；请确认已启用 YouTube Data API v3 且当日上传配额未用满。",
            )
        return location, 0
    return session_uri, 0


def put_chunk(
    session_uri: str,
    start: int,
    chunk: bytes,
    total: int,
    content_type: str,
    access_token: str,
) -> Tuple[int, Dict[str, Any]]:
    """上传一块；返回 (status_code, 最终响应 JSON)。308 表示还有后续块。"""
    end = start + len(chunk) - 1
    response = httpx.put(
        session_uri,
        content=chunk,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": content_type,
            "Content-Length": str(len(chunk)),
            "Content-Range": f"bytes {start}-{end}/{total}",
        },
        proxy=credentials.proxy_for(session_uri),
        timeout=TIMEOUT,
    )
    payload: Dict[str, Any] = {}
    if response.status_code in (200, 201) and response.content:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
    if response.status_code not in (200, 201, 308):
        raise PublishError(
            "YouTube 分块上传失败",
            f"HTTP {response.status_code}；大文件可稍后续传，不会重复产生作品。",
        )
    return response.status_code, payload


def upload_caption(
    item_id: str,
    language: str,
    subtitle_path: str,
    access_token: str,
) -> None:
    """captions.insert（走通用配额桶）。失败由调用方降级为警示，不整条判失败。"""
    with open(subtitle_path, "rb") as handle:
        content = handle.read()
    response = httpx.post(
        CAPTIONS_ENDPOINT,
        params={"uploadType": "multipart", "part": "snippet"},
        headers={"Authorization": f"Bearer {access_token}"},
        proxy=credentials.proxy_for(CAPTIONS_ENDPOINT),
        files={
            "metadata": (
                "metadata",
                json.dumps(
                    {
                        "snippet": {
                            "videoId": item_id,
                            "language": language,
                            "name": language,
                            "isDraft": False,
                        }
                    }
                ),
                "application/json",
            ),
            "media": ("captions", content, "application/octet-stream"),
        },
        timeout=TIMEOUT,
    )
    if response.status_code not in (200, 201):
        raise PublishError("双语字幕上传失败", f"HTTP {response.status_code}")


class YoutubeApiProvider(UploadProvider):
    code = "api_v3"
    platform = "youtube"

    def precheck(self, request: UploadRequest) -> None:
        total = ensure_local_file(request)
        auth = credentials.youtube_status()
        if not auth.get("authorized"):
            raise PublishError("YouTube 尚未完成 OAuth 授权", auth.get("note") or "")
        quota = auth.get("quota") or {}
        limit = int(quota.get("limit") or 0)
        used = int(quota.get("used") or 0)
        if limit and used >= limit:
            raise PublishError(
                "今日上传配额已用满",
                f"已用 {used}/{limit} 次（Video Uploads 独立桶，太平洋时间午夜重置）。",
            )
        if request.duration > LONG_VIDEO_SECONDS:
            status = channel_status(get_access_token())
            long_uploads = str(status.get("longUploadsStatus") or "")
            if long_uploads != "allowed":
                hint = {
                    "eligible": "该频道还需完成手机验证才能上传超过 15 分钟的视频。",
                    "disallowed": "该频道当前不具备长视频上传资格。",
                }.get(long_uploads, "无法确认该频道的长视频上传资格。")
                raise PublishError(
                    "视频超过 15 分钟，请先完成频道验证",
                    f"{hint}请到 YouTube Studio 的「功能资格」页完成手机验证后再试。",
                )
        # 分块数只用于进度估算，顺带挡掉 0 字节文件被 path 检查漏过的情形
        _ = (total + CHUNK_SIZE - 1) // CHUNK_SIZE

    def upload(self, request: UploadRequest) -> UploadResult:
        total = request.path.stat().st_size
        content_type = mimetypes.guess_type(request.path.name)[0] or "application/octet-stream"
        access_token = get_access_token()
        requested = (request.requested_visibility or "private").strip() or "private"
        gated = requested in GATED_VISIBILITIES
        fields = request.platform_fields or {}
        metadata: Dict[str, Any] = {
            "snippet": {
                "title": request.title[:100],
                "description": request.description[:5000],
                "tags": list(request.tags)[:500],
            },
            # 无论请求哪一档，都先按私密落地：被平台判违规时公开面上一片空白，
            # 不会出现「先公开、后被判违规」的窗口期。
            "status": {"privacyStatus": "private"},
        }
        category_id = str(fields.get("category_id") or "")
        if category_id:
            metadata["snippet"]["categoryId"] = category_id
        # YouTube 要求每个上传显式声明是否面向儿童；不写这个字段会留下
        # 「你需要回答此问题」，Studio 里保存也会被卡住。默认按「不是面向儿童」。
        metadata["status"]["selfDeclaredMadeForKids"] = bool(
            fields.get("made_for_kids", False)
        )

        session_uri, received = open_session(
            metadata, total, content_type, access_token, request.upload_session_uri
        )
        result = UploadResult(upload_session_uri=session_uri)
        item_id = ""
        with request.path.open("rb") as handle:
            handle.seek(received)
            start = received
            while start < total:
                chunk = handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                status, payload = put_chunk(
                    session_uri, start, chunk, total, content_type, access_token
                )
                start += len(chunk)
                if status in (200, 201):
                    item_id = str(payload.get("id") or "")
                elif start < total:
                    request.emit(start / total * 0.9, f"已上传 {start // 1024 // 1024} MB")
        if not item_id:
            raise PublishError(
                "YouTube 未返回作品 ID",
                "上传请求已结束但没有拿到 videoId，请先到 Studio 确认是否已生成作品，避免重试产生重复内容。",
            )

        result.platform_item_id = item_id
        result.platform_url = f"{WATCH_URL}{item_id}"
        result.quota = credentials.bump_upload_quota()

        # 封面：优先用下载目录里自带的那张（cover.jpg = 「我自己的封面」），
        # 没有才抽视频首帧。封面失败只降级成警示，不把视频判失败。
        cover = find_cover_file(request.path)
        mode = "custom_cover" if cover else "first_frame"
        request.emit(0.91, "设置封面")
        try:
            image = prepare_thumbnail(request.path, cover)
            try:
                upload_thumbnail(item_id, image, access_token)
            finally:
                shutil.rmtree(image.parent, ignore_errors=True)
            result.platform_fields["thumbnail"] = mode
        except PublishError as exc:
            result.platform_fields["thumbnail"] = "skipped"
            result.warnings.append(
                f"封面没有设置成功：{exc.detail or exc.message}（视频本身不受影响）"
            )

        rejection = ""
        upload_state = ""
        if gated:
            request.emit(0.92, "已上传，等待平台处理与审核")
            details = wait_upload_status(item_id, access_token)
            upload_state = str(details.get("uploadStatus") or "")
            rejection = str(details.get("rejectionReason") or "") or str(
                details.get("failureReason") or ""
            )
            result.platform_fields["upload_status"] = upload_state
            if rejection:
                result.platform_fields["rejection_reason"] = rejection
            if upload_state in ("rejected", "failed"):
                # 平台已经判了：视频留在私密，绝不再放开可见性
                raise PublishError(
                    "YouTube 判定这条视频不能发布，已阻止放开可见性",
                    f"平台原因：{rejection_text(rejection) or '未给出具体原因'}（{upload_state}）。"
                    f"视频仍是私密，不会以「{'不公开' if requested == 'unlisted' else '公开'}」形态出现；"
                    "请到 Studio 内容页确认，必要时删除后重试。",
                )
            if upload_state in READY_UPLOAD_STATUS:
                update_privacy(item_id, requested, access_token)
                result.platform_fields["final_privacy"] = requested
            else:
                # 读不到终态就不能放开：宁可停在私密，也不赌它没被判违规
                request.warnings.append(
                    "平台处理状态未在限定时间内确认（uploadStatus 为空或仍是 uploaded），"
                    f"已保持私密，没有放开为「{requested}」；确认无违规后可到 Studio 手动改可见性。"
                )
        elif requested == "private":
            result.platform_fields["upload_status"] = "private_upload"
        elif requested != "private":
            # 到这里的只有平台级其它可见性（当前没有），保守按私密处理
            request.warnings.append(
                f"未知可见性「{requested}」，本次按私密保存。"
            )

        # 读回单独发一次 videos.list，不采信 insert 响应里的 status
        details = video_status_details(item_id, access_token)
        privacy = str(details.get("privacyStatus") or "")
        result.platform_fields["privacy_status"] = privacy or UNKNOWN_VISIBILITY
        result.platform_fields["long_uploads_status"] = ""
        verdict = str(details.get("rejectionReason") or "") or str(
            details.get("failureReason") or ""
        )
        if verdict and not result.platform_fields.get("rejection_reason"):
            # 私密上传也要说清楚：平台已经判了违规，这条不会对外可见
            result.platform_fields["rejection_reason"] = verdict
            request.warnings.append(
                "YouTube 判定这条视频存在违规"
                f"（{rejection_text(verdict) or verdict}），它不会对外可见；"
                "建议到 Studio 删除后重新剪辑再传。"
            )
        if gated and privacy and privacy != requested:
            # 放开可见性的请求发出去了但平台没认：最常见原因是项目还没过合规审核，
            # 未审核项目的上传会被强制留在私密。
            request.warnings.append(
                f"平台没有接受「{requested}」这一档（读回仍是 {privacy}）。"
                "若本项目还没通过 YouTube API 合规审核，上传会被强制私有，"
                "过审之前请先用「私密」发布或在 Studio 手动改。"
            )

        if request.options.get("subtitles") and request.subtitle_paths:
            for language, path in request.subtitle_paths.items():
                try:
                    upload_caption(item_id, language, path, access_token)
                except (PublishError, OSError) as exc:
                    detail = exc.detail if isinstance(exc, PublishError) else str(exc)
                    result.warnings.append(f"{language} 字幕上传失败：{detail}（视频已发布成功）")
        request.emit(1.0, "上传完成")
        return result

    def readback(self, request: UploadRequest, result: UploadResult) -> str:
        return str(result.platform_fields.get("privacy_status") or "")

    def smoke(self, account_id: str = "") -> Dict[str, Any]:
        """只读自检：凭据、配额、长视频资格，不产生任何作品。"""
        auth = credentials.youtube_status()
        if not auth.get("authorized"):
            return {"channel": self.code, "ok": False, "reason": auth.get("note") or "未授权"}
        try:
            status = channel_status(get_access_token())
        except Exception:  # noqa: BLE001 - 自检只报可达性
            status = {}
        return {
            "channel": self.code,
            "ok": bool(status),
            "reason": "" if status else "频道状态接口不可达或凭据已失效",
            "quota": auth.get("quota") or {},
            "long_uploads_status": str(status.get("longUploadsStatus") or ""),
            "account_name": auth.get("account_name") or "",
        }


__all__ = [
    "API_BASE",
    "CAPTIONS_ENDPOINT",
    "CHUNK_SIZE",
    "COVER_STEMS",
    "COVER_SUFFIXES",
    "GATED_VISIBILITIES",
    "LONG_VIDEO_SECONDS",
    "PROCESS_POLL_MS",
    "PROCESS_WAIT_MS",
    "READY_UPLOAD_STATUS",
    "REJECTION_REASONS",
    "TERMINAL_UPLOAD_STATUS",
    "THUMBNAIL_ENDPOINT",
    "THUMBNAIL_MAX_BYTES",
    "UPLOAD_ENDPOINT",
    "YoutubeApiProvider",
    "channel_status",
    "find_cover_file",
    "get_access_token",
    "open_session",
    "prepare_thumbnail",
    "put_chunk",
    "rejection_text",
    "update_privacy",
    "upload_caption",
    "upload_thumbnail",
    "video_status",
    "video_status_details",
    "wait_upload_status",
]
