# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""本地中继（docs/10 §4 / §5.1 / §6 / §8）。

**它不是开放代理**——这是本模块唯一重要的安全约束：

- 对外端点只有 ``/api/live/hls/{sid}/{name}``，``name`` 只能是 ``[a-f0-9]{16}.<ext>``，
  由中继自己登记过的对象；**任何接口都不接受 ``url`` 入参**，杜绝「传任意地址帮忙转发」。
- 上游地址与 headers 只存在内存的租约表里，不落盘、不进日志、不进响应。
- 播放列表里的分段 / KEY / MAP / PART 一律改写成同源 token 地址，relay 不解密，
  播放器自己取 key（§6）。

播放数据有两个来源，优先本地：

1. **本地分片（首选）**：录制本来就在按 4 秒切 mpegts，顺手让 ffmpeg 写一份
   ``#EXT-X-MEDIA-SEQUENCE`` 递增的 live 播放列表。播放器读的就是**正在录的那份**，
   与录制天然同步、零额外进程、与源协议无关（FLV 源同样可播）。分片文件仍以
   token 登记，路径不出现在响应里。
2. **远程播放列表（兜底）**：会话刚开始、本地还没切出第一个分片时，HLS 源仍可
   直接改写上游列表让播放器先起播。

平台差异不在这里：线路、headers、租约全由适配器通过 ``LivePlayInfo`` 给出，
本模块不写任何按平台 id 的分支。
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from .live_sites.base import LiveLine, PROTOCOL_FLV, PROTOCOL_HLS, pick_headers
from .live_sites.transport import AsyncTransport, HttpxAsyncTransport

# 只允许这些扩展名作为中继对象（防止借 token 路径穿越到别的文件）
_ALLOWED_EXTS = ("ts", "m4s", "mp4", "aac", "key", "m4v")
_NAME_RE = re.compile(r"^([a-f0-9]{16})\.(%s)$" % "|".join(_ALLOWED_EXTS))
_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')
# ffmpeg segment muxer 的分片命名；只认这个形态
_SEGMENT_FILE_RE = re.compile(r"^seg_\d{5}\.ts$")

# 本地分片在对象表里的标记前缀：值形如 ``local::<绝对路径>``。
# 用前缀而不是另开一张表，``resolve_object`` 的「必须登记过」语义保持不变。
LOCAL_PREFIX = "local::"
SEGMENT_GLOB = "seg_*.ts"

PLAYLIST_NAME = "index.m3u8"
PLAYLIST_TYPE = "application/vnd.apple.mpegurl"
SEGMENT_TYPE = "video/mp2t"

MAX_PLAYLIST_BYTES = 2 * 1024 * 1024
MAX_OBJECT_BYTES = 24 * 1024 * 1024

# 空窗口播放列表的 TARGETDURATION，必须与 ``live_session.SEGMENT_SECONDS`` 一致
# （那边是 ffmpeg ``-segment_time``）；这里不 import 它是为了不让 relay 反向依赖会话层。
EMPTY_PLAYLIST_TARGET_SECONDS = 4


def build_empty_playlist(target_seconds: int = EMPTY_PLAYLIST_TARGET_SECONDS) -> bytes:
    """还没切出第一个分片时的占位播放列表：合法、空窗口、可反复轮询。

    为什么不能继续返回 404：hls.js 把 404 当网络失败累计重试，``manifestLoadingMaxRetry``
    用完就报 ``fatal``，播放器停在「播放失败」不再自愈——而这时后端只是还没写完第一片
    （抖音 enter + 首片要十几秒）。空列表是**合法**的直播状态，播放器会一直等下去，
    分片一出现就接着播（docs/10 §36）。
    """
    return (
        "#EXTM3U\n"
        "#EXT-X-VERSION:3\n"
        f"#EXT-X-TARGETDURATION:{int(target_seconds)}\n"
        "#EXT-X-MEDIA-SEQUENCE:0\n"
        "#EXT-X-ALLOW-CACHE:NO\n"
    ).encode("utf-8")


@dataclass
class Lease:
    sid: str
    platform: str
    room_id: str
    url: str
    protocol: str = PROTOCOL_HLS
    headers: Dict[str, str] = field(default_factory=dict)
    # 录制分片目录：有它就能「边录边看」，与源协议无关
    segment_dir: str = ""
    opened_at: float = 0.0
    refresh_at: float = 0.0
    invalid_at: float = 0.0

    def expired(self, now: Optional[float] = None) -> bool:
        if not self.invalid_at:
            return False
        return (now if now is not None else time.time()) >= self.invalid_at


def extension_of(url: str) -> str:
    path = urlsplit(url).path
    tail = path.rsplit("/", 1)[-1]
    if "." not in tail:
        return "ts"
    ext = tail.rsplit(".", 1)[-1].lower()
    return ext if ext in _ALLOWED_EXTS else "ts"


class LiveRelay:
    def __init__(self, transport: Optional[AsyncTransport] = None, now: Any = None) -> None:
        self._transport = transport
        self._now = now or time.time
        self._leases: Dict[str, Lease] = {}
        self._objects: Dict[Tuple[str, str], str] = {}

    @property
    def transport(self) -> AsyncTransport:
        if self._transport is None:
            self._transport = HttpxAsyncTransport()
        return self._transport

    # ------------------------------------------------------------ 租约
    def open_lease(
        self,
        sid: str,
        *,
        platform: str,
        room_id: str,
        line: LiveLine,
        lease: Optional[Dict[str, Any]] = None,
        segment_dir: Optional[Path] = None,
    ) -> Lease:
        meta = lease or {}
        record = Lease(
            sid=sid,
            platform=platform,
            room_id=room_id,
            url=line.url,
            protocol=line.protocol or PROTOCOL_HLS,
            headers=pick_headers({**(line.headers or {})}),
            segment_dir=str(segment_dir) if segment_dir else "",
            opened_at=float(self._now()),
            refresh_at=float(meta.get("refresh_at") or 0.0),
            invalid_at=float(meta.get("invalid_at") or 0.0),
        )
        self._leases[sid] = record
        return record

    def get_lease(self, sid: str) -> Optional[Lease]:
        return self._leases.get(sid)

    def close_lease(self, sid: str) -> None:
        self._leases.pop(sid, None)
        for key in [k for k in self._objects if k[0] == sid]:
            self._objects.pop(key, None)

    def leases(self) -> Dict[str, Lease]:
        return dict(self._leases)

    # ------------------------------------------------------------ 改写
    def _token_for(self, sid: str, absolute_url: str) -> str:
        ext = extension_of(absolute_url)
        digest = hashlib.sha256(f"{sid}|{absolute_url}".encode("utf-8")).hexdigest()[:16]
        name = f"{digest}.{ext}"
        self._objects[(sid, name)] = absolute_url
        return name

    def rewrite_playlist(self, sid: str, text: str, base_url: str) -> str:
        """把播放列表里的 URI 全部换成同源 token 地址（不含上游地址/签名）。"""
        lines = (text or "").splitlines()
        output: list[str] = []
        for raw in lines:
            line = raw.strip()
            if not line:
                output.append(raw)
                continue
            if line.startswith("#"):
                def replace_attr(match: re.Match[str]) -> str:
                    target = urljoin(base_url, match.group(1))
                    return f'URI="{self._token_for(sid, target)}"'

                output.append(_URI_ATTR_RE.sub(replace_attr, raw))
                continue
            target = urljoin(base_url, line)
            output.append(self._token_for(sid, target))
        return "\n".join(output) + "\n"

    def resolve_object(self, sid: str, name: str) -> Optional[str]:
        """``name`` → 上游地址或 ``local::`` 本地分片；非法形态或未登记一律 None。"""
        if not sid or not name or ".." in name or "/" in name or "\\" in name:
            return None
        if not _NAME_RE.match(name):
            return None
        return self._objects.get((sid, name))

    # ------------------------------------------------------------ 本地分片
    def _token_for_local(self, sid: str, segment_path: Path) -> str:
        """本地分片的同源 token：确定性生成，同一分片反复取到同一地址。"""
        digest = hashlib.sha256(
            f"{sid}|local|{segment_path.name}".encode("utf-8")
        ).hexdigest()[:16]
        name = f"{digest}.ts"
        self._objects[(sid, name)] = LOCAL_PREFIX + str(segment_path)
        return name

    def local_playlist(self, sid: str) -> Optional[bytes]:
        """把 ffmpeg 写的 live 播放列表改写成同源 token；还没切出分片时返回 None。

        只认 ffmpeg 自己的 ``seg_%05d.ts`` 命名：出现别的形态说明这份列表不是
        它写的，整份弃用而不是照抄（宁可让播放器多等一个分片）。
        """
        lease = self._leases.get(sid)
        if lease is None or not lease.segment_dir:
            return None
        root = Path(lease.segment_dir)
        try:
            raw = (root / PLAYLIST_NAME).read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > MAX_PLAYLIST_BYTES:
            return None
        text = raw.decode("utf-8", errors="replace")
        output: list[str] = []
        for line in text.splitlines():
            item = line.strip()
            if not item or item.startswith("#"):
                output.append(line)
                continue
            if not _SEGMENT_FILE_RE.match(item):
                return None
            output.append(self._token_for_local(sid, root / item))
        return ("\n".join(output) + "\n").encode("utf-8")

    # ------------------------------------------------------------ 取数据
    async def fetch_playlist(self, sid: str) -> Tuple[str, bytes]:
        lease = self._leases.get(sid)
        if lease is None:
            raise KeyError(sid)
        if lease.protocol != PROTOCOL_HLS:
            # FLV 源的「播放列表」就是流本身，去取它没有意义
            raise KeyError(sid)
        response = await self.transport.get(lease.url, headers=lease.headers)
        if getattr(response, "status_code", 0) >= 400:
            raise ValueError(f"upstream {response.status_code}")
        raw = getattr(response, "content", b"") or b""
        if len(raw) > MAX_PLAYLIST_BYTES:
            raise ValueError("playlist_too_large")
        text = raw.decode("utf-8", errors="replace")
        return PLAYLIST_TYPE, self.rewrite_playlist(sid, text, lease.url).encode("utf-8")

    async def fetch_object(self, sid: str, name: str) -> Tuple[str, bytes]:
        target = self.resolve_object(sid, name)
        if target is None:
            raise KeyError(name)
        content_type = SEGMENT_TYPE if name.endswith(".ts") else "application/octet-stream"
        if target.startswith(LOCAL_PREFIX):
            # 本地分片：只读已登记的绝对路径，不走网络，也不回显路径
            try:
                raw = Path(target[len(LOCAL_PREFIX) :]).read_bytes()
            except OSError as error:
                raise KeyError(name) from error
            if len(raw) > MAX_OBJECT_BYTES:
                raise ValueError("object_too_large")
            return content_type, raw
        lease = self._leases.get(sid)
        headers = lease.headers if lease else {}
        response = await self.transport.get(target, headers=headers)
        if getattr(response, "status_code", 0) >= 400:
            raise ValueError(f"upstream {response.status_code}")
        raw = getattr(response, "content", b"") or b""
        if len(raw) > MAX_OBJECT_BYTES:
            raise ValueError("object_too_large")
        return content_type, raw


relay = LiveRelay()


def protocol_needs_relay(protocol: str) -> bool:
    """FLV 直接交给 ffmpeg 拉；播放端一律走本地分片，与源协议无关。"""
    return str(protocol or "").strip().lower() == PROTOCOL_HLS
