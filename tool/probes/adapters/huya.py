# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""虎牙 A 批探针：按参照项目的 anticode 重签链路取流（docs/10 §26）。

2026-11-10 的旧记录把「媒体 CDN 请求被拒」记成 ``blocked_by_policy``，并让
适配器 ``network_requests=0`` 直接固定返回——实际是**拿页面里未重签的
``sFlvAntiCode`` 裸请求**，CDN 自然拒绝。参照项目 ``huya_api.dart`` 的做法：

- ``fm`` 查询参数是 base64 的签名模板，含 ``$0..$3`` 四个占位符；
- ``$0`` = rotateUid(uid)、``$1`` = sStreamName、``$2`` = md5(seqid|ctype|t)、
  ``$3`` = wsTime；``wsSecret = md5(模板)``；
- 输出剔除 ``wsSecret/seqid/u/uid/uuid/fm``，再补
  ``wsSecret/wsTime/seqid/ctype/ver/fs/t/u``，参数位置保持服务端原样；
- ``wsTime + 300s`` 过期即失败，不延长（租约由上层刷新）。

原生 FLV 还要 ``wup.huya.com`` 的 ``getCdnTokenInfoEx``，本轮先走 web 线路；
多 CDN 线路（AL/TX/HS24）按 ``multiLine`` 顺序逐条试，由主干游标推进。
"""

from __future__ import annotations

import base64
import hashlib
import re
import time
from typing import Any, Dict, List
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .base import DEFAULT_HEADERS, BaseProbeAdapter, PlayCandidate

LIVE_LIST_API = "https://www.huya.com/cache.php"
ROOM_PAGE = "https://www.huya.com/{room_id}"
ORIGIN = "https://www.huya.com"

_UID_RE = re.compile(r"""["']?lPresenterUid["']?\s*:\s*"?(\d+)""")
_CHANNEL_RE = re.compile(r"""["']?lChannelId["']?\s*:\s*"?(\d+)""")
_DROP_KEYS = frozenset({"wsSecret", "seqid", "u", "uid", "uuid", "fm"})


def secure_base(url: str) -> str:
    """huya.com 域的 http:// 升 https；其它 CDN host 保持原样。"""
    parsed = urlparse(url)
    if parsed.scheme == "http" and parsed.hostname and parsed.hostname.endswith("huya.com"):
        return urlunparse(("https",) + tuple(parsed)[1:])
    return url


def _field(html: str, name: str) -> str:
    pattern = re.compile(r"""["']?""" + re.escape(name) + r"""["']?\s*:\s*["']([^"']*)["']""")
    match = pattern.search(html or "")
    return (match.group(1) if match else "").replace("\\/", "/")


def parse_stream_fields(html: str) -> Dict[str, Any]:
    """纯函数：页面是 JS 对象字面量，按字段抽，不做整体 JSON 解析。"""
    uid_match = _UID_RE.search(html or "") or _CHANNEL_RE.search(html or "")
    return {
        "sFlvUrl": _field(html, "sFlvUrl"),
        "sStreamName": _field(html, "sStreamName"),
        "sFlvAntiCode": _field(html, "sFlvAntiCode"),
        "uid": int(uid_match.group(1)) if uid_match else 0,
    }


def rotate_uid(uid: int) -> int:
    """低 32 位循环左移 8 位，高 32 位不动（匿名 uid 可能大于 2^32）。"""
    low = uid & 0xFFFFFFFF
    return (uid - low) | (((low << 8) | (low >> 24)) & 0xFFFFFFFF)


def sign_anti_code(
    anti_code: str,
    *,
    stream_name: str,
    uid: int,
    now_ms: int,
) -> str:
    """纯函数：重签 ``sFlvAntiCode``，返回可直接拼到线路后的查询串。"""
    digest = lambda text: hashlib.md5(text.encode("utf-8")).hexdigest()  # noqa: E731
    pairs = parse_qsl(anti_code, keep_blank_values=True)
    query = dict(pairs)
    fm = query.get("fm") or ""
    if not fm:
        return anti_code  # 服务端没有模板，保持原样
    if uid <= 0:
        raise ValueError("signAntiCode: 缺少可用的签名 uid")
    ctype = query.get("ctype") or "huya_webh5"
    platform = query.get("t") or "100"
    ws_time = (query.get("wsTime") or "").lower()
    if not re.fullmatch(r"[0-9a-f]+", ws_time):
        raise ValueError("signAntiCode: wsTime 不是十六进制")
    ws_seconds = int(ws_time, 16)
    if now_ms // 1000 > ws_seconds + 300:
        raise ValueError("signAntiCode: wsTime 已过期")
    try:
        template = base64.b64decode(fm + "=" * (-len(fm) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("signAntiCode: fm 无法解码") from exc
    if not all(f"${i}" in template for i in range(4)):
        raise ValueError("signAntiCode: fm 模板缺少占位符")

    seq_id = uid + now_ms
    rotated = uid if platform == "103" else rotate_uid(uid)
    secret = (
        template.replace("$0", str(rotated))
        .replace("$1", stream_name)
        .replace("$2", digest(f"{seq_id}|{ctype}|{platform}"))
        .replace("$3", ws_time)
    )
    ws_secret = digest(secret)
    output = [(key, value) for key, value in pairs if key not in _DROP_KEYS]
    replacements = {
        "wsSecret": ws_secret,
        "wsTime": ws_time,
        "seqid": str(seq_id),
        "ctype": ctype,
        "ver": "1",
        "fs": "bgct",
        "t": platform,
    }
    for key, value in replacements.items():
        index = next((i for i, pair in enumerate(output) if pair[0] == key), -1)
        if index >= 0:
            output[index] = (key, value)
        else:
            output.append((key, value))
    return urlencode(output)


def parse_lines(html: str, *, now_ms: int) -> List[PlayCandidate]:
    """纯函数：页面字段 → 一条已重签的 FLV 线路。"""
    fields = parse_stream_fields(html)
    base, name, anti = fields["sFlvUrl"], fields["sStreamName"], fields["sFlvAntiCode"]
    if not (base and name and anti):
        return []
    query = sign_anti_code(anti, stream_name=name, uid=fields["uid"], now_ms=now_ms)
    url = f"{secure_base(base).rstrip('/')}/{name.lstrip('/')}.flv?{query}"
    return [
        PlayCandidate(
            url=url,
            headers={"Referer": ORIGIN + "/", "Origin": ORIGIN},
            protocol="flv",
        )
    ]


class HuyaProbeAdapter(BaseProbeAdapter):
    id = "huya"
    name = "虎牙"

    def discover_room(self) -> str:
        response = self.transport.get(
            LIVE_LIST_API + "?" + urlencode({"m": "LiveList", "do": "getLiveListByPage",
                                            "tagAll": "0", "page": "1"}),
            {**DEFAULT_HEADERS, "Referer": ORIGIN + "/"},
        )
        rows = (response.json().get("data") or {}).get("datas") or []
        return str(rows[0]["profileRoom"]) if rows and rows[0].get("profileRoom") else ""

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        response = self.transport.get(
            ROOM_PAGE.format(room_id=room_id),
            {**DEFAULT_HEADERS, "Referer": ORIGIN + "/"},
        )
        lines = parse_lines(response.text, now_ms=int(time.time() * 1000))
        return lines
