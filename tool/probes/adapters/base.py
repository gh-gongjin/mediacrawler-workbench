# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""探针最小契约（docs/10 §9 / §16.2-4/8）。

不变量：
- ``PlayCandidate.url`` / ``headers`` **只在内存**，绝不进入 ``ProbeOutcome``、
  报告 JSON、stdout 或日志（B11）。
- 传输层注入式：离线断言可以给 fake transport，单测禁止联网。
- 平台差异只收敛在各自适配器；主干按 ``PROBE_ADAPTERS`` 注册表分派，
  不写按平台 id 硬编码的分支判断。
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol, Tuple
from urllib.parse import urlparse

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS: Dict[str, str] = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "zh-CN,zh;q=0.9",
}
FIRST_BYTE_LIMIT = 4096

# 探针状态：只有 media_first_byte 算「走到媒体首字节」
STATUS_MEDIA_FIRST_BYTE = "media_first_byte"
STATUS_BLOCKED_BY_POLICY = "blocked_by_policy"
STATUS_ANONYMOUS_NO_STREAM = "anonymous_no_stream"
STATUS_AUTH_REQUIRED = "auth_required"
STATUS_PARSE_FAILED = "parse_failed"
STATUS_HTTP_ERROR = "http_error"
STATUS_NETWORK_ERROR = "network_error"
# 名单里有、但还没写适配器的平台（例如 jdlive）：批次扫描照实标注，不能崩
STATUS_NOT_IMPLEMENTED = "not_implemented"

FAILED_STATUSES = frozenset(
    {
        STATUS_BLOCKED_BY_POLICY,
        STATUS_ANONYMOUS_NO_STREAM,
        STATUS_AUTH_REQUIRED,
        STATUS_PARSE_FAILED,
        STATUS_HTTP_ERROR,
        STATUS_NETWORK_ERROR,
        STATUS_NOT_IMPLEMENTED,
    }
)


@dataclass
class Response:
    status_code: int
    text: str = ""
    headers: Dict[str, str] = field(default_factory=dict)
    payload: Any = None

    def json(self) -> Any:
        if self.payload is not None:
            return self.payload
        import json

        return json.loads(self.text)

    @property
    def content_type(self) -> str:
        return (self.headers.get("content-type") or "").split(";")[0].strip().lower()


@dataclass
class StreamResult:
    status_code: int
    data: bytes = b""
    content_type: str = ""


@dataclass
class PlayCandidate:
    """一条真实播放线路。``url`` 与 ``headers`` 只在内存。"""

    url: str
    headers: Dict[str, str] = field(default_factory=dict)
    protocol: str = "flv"
    quality: str = ""

    @property
    def cdn_host(self) -> str:
        return cdn_host_of(self.url)


@dataclass
class ProbeOutcome:
    platform: str
    status: str
    room_ref: str = "<redacted>"
    cdn_host: str = ""
    http_status: int = 0
    bytes_read: int = 0
    magic_hex: str = ""
    content_type: str = ""
    elapsed_ms: int = 0
    reason: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.status == STATUS_MEDIA_FIRST_BYTE

    def to_dict(self) -> Dict[str, Any]:
        """只导出脱敏字段；绝不含 url / headers / cookie / 房间号。"""
        return {
            "platform": self.platform,
            "status": self.status,
            "room_ref": self.room_ref,
            "cdn_host": self.cdn_host,
            "http_status": self.http_status,
            "bytes_read": self.bytes_read,
            "magic_hex": self.magic_hex,
            "content_type": self.content_type,
            "elapsed_ms": self.elapsed_ms,
            "reason": self.reason,
            "evidence": dict(self.evidence),
        }


class Transport(Protocol):
    """注入式传输层。实现可以是 httpx，也可以是离线 fake。

    ``post`` 是签名播放接口（斗鱼 ``getH5PlayV1``）需要的表单通道；
    多个 ``set-cookie`` 在 ``Response.headers["set-cookie"]`` 里以换行分隔，
    供抖音取匿名 ``ttwid``。这些值只在内存，绝不进报告。
    """

    def get(self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 10.0) -> Response: ...

    def post(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Dict[str, str]] = None,
        timeout: float = 10.0,
        content: Optional[bytes] = None,
    ) -> Response: ...

    def stream(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        limit: int = FIRST_BYTE_LIMIT,
        timeout: float = 8.0,
    ) -> StreamResult: ...


def cdn_host_of(url: str) -> str:
    """只取域名；路径、查询参数与签名一律不导出。"""
    return (urlparse(url or "").hostname or "").lower()


def is_media_magic(data: bytes) -> bool:
    """FLV / HLS playlist / MPEG-TS 首字节判定。"""
    if not data:
        return False
    return (
        data.startswith(b"FLV")
        or data.startswith(b"#EXTM3U")
        or b"#EXTINF" in data[:2048]
        or data.startswith(b"G")
        or (len(data) > 188 and data[0] == 0x47 and data[188] == 0x47)
    )


def room_ref(platform: str, room_id: str) -> str:
    """房间号用不可逆短摘要代替，报告里不出现真实房间号。"""
    digest = hashlib.sha256(f"{platform}:{room_id}".encode("utf-8")).hexdigest()[:12]
    return f"{platform}:{digest}"


_SECRET_MARKERS = (
    "http://",
    "https://",
    "set-cookie",
    "cookie=",
    "authorization",
    "wsecret",
    "wstime",
    "mstoken",
    "verifyfp",
    "&sign=",
    "?sign=",
    "sk=",
)


def assert_no_secrets(text: str) -> None:
    """报告落盘前机械兜底：命中任一凭证/URL 痕迹就拒绝写入。"""
    lowered = text.lower()
    for marker in _SECRET_MARKERS:
        if marker in lowered:
            raise ValueError(f"探针报告含未脱敏内容: {marker!r}")


def redact_report(report: Dict[str, Any]) -> Dict[str, Any]:
    """把任意报告对象序列化后做脱敏校验，原样返回（不改写字段）。"""
    import json

    assert_no_secrets(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return report


class BaseProbeAdapter:
    id: str = ""
    name: str = ""

    def __init__(
        self,
        transport: Transport,
        now: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.transport = transport
        self.now = now
        self.sleep = sleep

    # -- 子类可覆盖 ----------------------------------------------------
    def discover_room(self) -> str:
        """自动发现一个在播房间；不支持时返回空串，由 CLI 的 --room 提供。"""
        return ""

    def discover_rooms(self) -> List[str]:
        """发现候选房间池（按优先级）。默认只给 ``discover_room()`` 那一条。

        长跑工具会按顺序试每个候选、真拿到播放线路才用：某家第一条主播下播时，
        不必把整场判成 ``no_live_room``。探针层只负责给候选，**不碰运行时**。
        """
        try:
            room = self.discover_room()
        except Exception:  # noqa: BLE001  单家发现失败不该炸整批
            return []
        return [room] if room else []

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        raise NotImplementedError

    def diagnose(self, room_id: str) -> Optional[Tuple[str, str, Dict[str, Any]]]:
        """受阻平台返回 ``(status, reason, evidence)``；正常平台返回 None。

        诊断阶段只允许请求页面/API，**绝不允许请求媒体 CDN**。
        """
        return None

    # -- 主干 ----------------------------------------------------------
    def probe(self, room_id: str) -> ProbeOutcome:
        ref = room_ref(self.id, room_id or self.id)
        blocked = self.diagnose(room_id)
        if blocked is not None:
            status, reason, evidence = blocked
            return ProbeOutcome(
                platform=self.id,
                status=status,
                room_ref=ref,
                reason=reason,
                evidence=evidence,
            )

        try:
            lines = self.candidates(room_id)
        except Exception as exc:  # noqa: BLE001
            return ProbeOutcome(
                platform=self.id,
                status=STATUS_PARSE_FAILED,
                room_ref=ref,
                reason=f"{type(exc).__name__}: {exc}"[:200],
            )
        if not lines:
            return ProbeOutcome(
                platform=self.id,
                status=STATUS_PARSE_FAILED,
                room_ref=ref,
                reason="未解析出播放线路",
            )

        last_status = 0
        last_host = ""
        last_error = ""
        http_answered = False
        for line in lines:
            last_host = line.cdn_host
            started = self.now()
            try:
                result = self.transport.stream(line.url, {**DEFAULT_HEADERS, **line.headers})
            except Exception as exc:  # noqa: BLE001
                # 单条 CDN 被网络层拦住不是全平台失败：按线路游标继续试下一条。
                # 斗鱼默认线路常因本机代理 TLS 握手失败，线路7/13 却可用。
                last_error = f"{type(exc).__name__}: {exc}"[:200]
                continue
            elapsed = int((self.now() - started) * 1000)
            last_status = result.status_code
            http_answered = True
            if result.status_code == 200 and is_media_magic(result.data):
                return ProbeOutcome(
                    platform=self.id,
                    status=STATUS_MEDIA_FIRST_BYTE,
                    room_ref=ref,
                    cdn_host=last_host,
                    http_status=result.status_code,
                    bytes_read=len(result.data),
                    magic_hex=result.data[:8].hex(),
                    content_type=result.content_type,
                    elapsed_ms=elapsed,
                    evidence={"protocol": line.protocol, "quality": line.quality},
                )
        # 一条都没连上 → 网络层；连上了但都不是媒体 → HTTP 层。两者不能混。
        status = STATUS_HTTP_ERROR if http_answered else STATUS_NETWORK_ERROR
        return ProbeOutcome(
            platform=self.id,
            status=status,
            room_ref=ref,
            cdn_host=last_host,
            http_status=last_status,
            reason=last_error if status == STATUS_NETWORK_ERROR else "所有线路均未返回媒体首字节",
            evidence={"lines_tried": len(lines)},
        )
