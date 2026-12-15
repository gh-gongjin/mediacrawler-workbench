# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""斗鱼直播间实时弹幕（STT 协议，实现 DanmakuProvider）。

协议口径（2026-12-06 用浏览器抓真机流量核对过）
==============================================

入口 ``wss://danmuproxy.douyu.com:8504/``（8505 同用，页面会换着连）。

帧结构：**12 字节头** = 长度(4, 小端) + 同值(4) + 类型(4) + 载荷 + ``\\0``，
其中「长度」= 载荷长 + 8。两个踩过的坑：

1. **类型字段是 4 字节，不是老教程里的 2 字节。** 按 2 字节组包服务端一句话
   都不回，连接不断、也没有报错——``loginres`` 一直等不到，极难排查；
2. ``joingroup`` 的 ``gid`` 要填 ``1``（老教程写的 ``-9999`` 现在收不到弹幕）。

序列：``loginreq``(roomid/dfl/username/uid/ver/aver/ct) → ``joingroup``(rid/gid=1)
→ 每 40 秒一次 ``mrkl``；服务端下发的 ``pingreq`` 要立刻回一个 ``mrkl``。
``uid`` 填任意数字即可，服务端会在 ``loginres`` 里回一个真 ``userid``。

载荷是 ``key@=value/`` 串联，``@`` 是转义符：``@A``=``@``、``@S``=``/``、
``@=``=``=``。**必须按转义规则逐字符解**，直接 replace 会在 ``@AS`` 这类
嵌套上解错顺序。

TLS：该边缘只提供**非前向保密**套件（RSA 密钥交换）。OpenSSL 3 的默认套件表
（Python 3.11 的 ``create_default_context``）里一个都没有，握手直接被
``handshake failure`` 打回；解决办法是**在默认表基础上追加**三个标准强度的
RSA 套件（见 :func:`tls_context`），不动 ``SECLEVEL``、不关证书校验、
不关主机名校验。

消息类型：``chatmsg``（聊天）、``dgb``（礼物）、``uenter``（进房），三种都有
实测样本；``ssd``/``upgrade`` 等没抓到样本就不解，收到也不报错。
"""

from __future__ import annotations

import asyncio
import hashlib
import ssl
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

DANMU_HOSTS = (
    "wss://danmuproxy.douyu.com:8504/",
    "wss://danmuproxy.douyu.com:8505/",
)
# 客户端上行 / 服务端下行，实测固定这两个值
CLIENT_TYPE = 689
SERVER_TYPE = 690
FRAME_TYPE_BYTES = 4
FRAME_HEADER_BYTES = 12
KEEPALIVE_SECONDS = 40.0
CLIENT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
# 追加到默认套件表上的 RSA 密钥交换套件：斗鱼边缘不支持 ECDHE。
_RSA_KX_CIPHERS = "AES256-GCM-SHA384:AES128-GCM-SHA256"

_ESCAPE = {"A": "@", "S": "/", "=": "="}


def tls_context() -> "ssl.SSLContext":
    """默认校验全开，只把斗鱼缺的那几个 RSA 套件补进表里。"""
    context = ssl.create_default_context()
    # DEFAULT@SECLEVEL=2 是 Python 默认上下文的口径；后面追加的是额外允许，
    # 不是放宽 —— 安全等级与证书校验都保持原样。
    context.set_ciphers(f"DEFAULT@SECLEVEL=2:{_RSA_KX_CIPHERS}")
    return context


def pack_frame(text: str, kind: int = CLIENT_TYPE) -> bytes:
    """组一帧：长度 = 载荷长 + 8，类型占 4 字节，载荷以 ``\\0`` 收尾。"""
    body = text.encode("utf-8") + b"\0"
    length = len(body) + 8
    return b"".join(
        (
            length.to_bytes(4, "little"),
            length.to_bytes(4, "little"),
            int(kind).to_bytes(FRAME_TYPE_BYTES, "little"),
            body,
        )
    )


def iter_payloads(buffer: bytes) -> Tuple[List[bytes], bytes]:
    """切出缓冲里所有完整帧的载荷，返回 ``(载荷列表, 剩余缓冲)``。

    按 12 字节头 + 「长度」字段定位，切不动就原样留在缓冲里等下一段。
    """
    payloads: List[bytes] = []
    while len(buffer) >= FRAME_HEADER_BYTES:
        # 服务端下发的口径是「长度 = 载荷长 + 8，整帧 = 长度 + 4」：
        # 实测 338 字节的一帧，前两个 4 字节都是 334。
        total = int.from_bytes(buffer[0:4], "little") + 4
        if total < FRAME_HEADER_BYTES or total > len(buffer):
            break
        payloads.append(buffer[FRAME_HEADER_BYTES:total].rstrip(b"\0"))
        buffer = buffer[total:]
    return payloads, buffer


def stt_unescape(text: str) -> str:
    """按 ``@A``/``@S``/``@=`` 逐字符反转义；认不出的 ``@x`` 原样保留。"""
    out: List[str] = []
    index = 0
    size = len(text)
    while index < size:
        char = text[index]
        if char == "@" and index + 1 < size:
            mapped = _ESCAPE.get(text[index + 1])
            if mapped is not None:
                out.append(mapped)
                index += 2
                continue
        out.append(char)
        index += 1
    return "".join(out)


def parse_stt(payload: Any) -> Dict[str, str]:
    """``type@=chatmsg/rid@=9999/txt@=…/`` → ``{type: chatmsg, rid: 9999, …}``。"""
    text = payload.decode("utf-8", "replace") if isinstance(payload, (bytes, bytearray)) else str(payload or "")
    fields: Dict[str, str] = {}
    for chunk in text.split("/"):
        if not chunk:
            continue
        key, sep, value = chunk.partition("@=")
        if not sep:
            continue
        key = key.strip()
        if key:
            fields[key] = stt_unescape(value)
    return fields


def _digest(payload: Any) -> str:
    raw = payload if isinstance(payload, (bytes, bytearray)) else str(payload).encode("utf-8")
    return hashlib.md5(bytes(raw)).hexdigest()[:12]


def decode_douyu_message(payload: Any, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """一条 STT 载荷 → 标准弹幕事件；不是弹幕（心跳/榜单）就返回 ``None``。"""
    fields = parse_stt(payload)
    kind = fields.get("type") or ""
    stamp = float(now if now is not None else time.time())
    uid = str(fields.get("uid") or "").strip()
    nick = str(fields.get("nn") or "").strip()

    if kind == "chatmsg":
        text = str(fields.get("txt") or "").strip()
        if not text:
            return None
        return {
            # cid 是平台给的消息号，重连补发也只算一条
            "id": str(fields.get("cid") or "").strip() or _digest(payload),
            "type": "chat",
            "user_id": uid,
            "user": nick or "匿名观众",
            "content": text,
            "ts": stamp,
        }

    if kind == "dgb":
        name = str(fields.get("gfn") or "").strip() or "礼物"
        count = max(1, int(fields.get("bcnt") or 0))
        return {
            "id": _digest(payload),
            "type": "gift",
            "user_id": uid,
            "user": nick or "匿名观众",
            "content": f"送出 {name} × {count}",
            "ts": stamp,
        }

    if kind == "uenter":
        if not uid and not nick:
            return None
        return {
            "id": f"{uid}-{_digest(payload)}",
            "type": "member",
            "user_id": uid,
            "user": nick or "匿名观众",
            "content": "进入直播间",
            "ts": stamp,
        }

    return None


async def stream_douyu_danmaku(
    room_id: str,
    stop_event: Optional[asyncio.Event] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """连聊天服并产出弹幕事件；``stop_event`` 置位后收尾退出。"""
    import websockets

    room = str(room_id or "").strip()
    if not room:
        return
    # uid 用房间号派生：服务端只要求是数字（会回自己的 userid），
    # 固定派生值便于把日志和房间对上
    suffix = int(hashlib.md5(room.encode()).hexdigest()[:8], 16) % 900000000 + 100000000
    visitor = f"visitor{suffix}"

    async with websockets.connect(
        DANMU_HOSTS[0],
        additional_headers={"User-Agent": CLIENT_UA, "Origin": "https://www.douyu.com"},
        ssl=tls_context(),
        max_size=None,
        open_timeout=10,
    ) as socket:
        await socket.send(
            pack_frame(
                f"type@=loginreq/roomid@={room}/dfl@=/username@={visitor}/uid@={suffix}"
                "/ver@=20220825/aver@=218101901/ct@=0/"
            )
        )
        await socket.send(pack_frame(f"type@=joingroup/rid@={room}/gid@=1/"))
        deadline = time.monotonic() + KEEPALIVE_SECONDS
        buffer = b""
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            timeout = max(0.2, deadline - time.monotonic())
            try:
                raw = await asyncio.wait_for(socket.recv(), timeout=timeout)
            except asyncio.TimeoutError:
                await socket.send(pack_frame("type@=mrkl/"))
                deadline = time.monotonic() + KEEPALIVE_SECONDS
                continue
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 被服务端断开，交给上层重启
                return
            buffer += raw if isinstance(raw, bytes) else raw.encode("utf-8")
            payloads, buffer = iter_payloads(buffer)
            for payload in payloads:
                if b"pingreq" in payload:
                    await socket.send(pack_frame("type@=mrkl/"))
                    deadline = time.monotonic() + KEEPALIVE_SECONDS
                    continue
                event = decode_douyu_message(payload)
                if event is not None:
                    yield event
