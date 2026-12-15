# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""哔哩哔哩直播间实时弹幕（实现 DanmakuProvider）。

为什么走 WebSocket 而不是扒 DOM
================================

虎牙只能扒 DOM 是因为弹幕分片的 ``wsSecret`` 在页面里算、CDN 域名又直连被挡
（见 ``huya_danmaku``）。哔哩哔哩相反：官方聊天通道对匿名开放，拿到 token
就能连，帧结构固定，比 DOM 稳得多。所以这里走原生 WebSocket。

鉴权三步（2026-12-06 实测，全部匿名可走）
=========================================

=========================================  ==================================
``GET x/frontend/finger/spi``             取 ``buvid3``（缺了下一步直接 -352）
``GET x/web-interface/nav``               ``wbi_img`` 的两个文件名拼出 mixin key
``GET .../getDanmuInfo``                  带 wbi 签名 + ``buvid3`` Cookie → token
=========================================  ==================================

wbi 签名：参数按字典序摊成 query，去掉 ``!'()*`` 四种字符，追加 ``wts``，
``w_rid = md5(query + mixin_key)``；mixin key 是把 ``img_key + sub_key`` 按
固定的 64 位 ``WBI_TAB`` 重排后取前 32 位。算法写死在 :data:`WBI_TAB`。

帧格式
======

头 16 字节，大端 ``>IHHII`` = (总长, 头长, 协议版本, 操作码, 序号)：

- 操作码 7 鉴权、8 鉴权回执、2 心跳、3 心跳回执、5 消息
- 协议版本 2 = 整包 zlib 压缩，解压后是**多个** op5 子包
  （协议版本 3 是 brotli，本进程按 ``protover=2`` 鉴权，服务端不会下发）

op5 的载荷可能是**数组**（批量）也可能直接是**一个对象**（单条）——
这一点踩过：只按数组解会让单条消息变成一串 key。

事件字段
========

``DANMU_MSG``：``info[1]`` 是正文，``info[2][0]/[2][1]`` 是 uid / 昵称，
``info[0][4]`` 是毫秒时间戳。

``INTERACT_WORD_V2``：字段是 base64 的裸 protobuf，``pb`` 里
字段 1 = uid、字段 2 = 昵称、字段 5 = 动作（1 进房 / 2 关注 / 3 分享）。
老版本明文 ``INTERACT_WORD`` 目前不再下发，所以只解 V2。

边界：``SEND_GIFT`` / ``SUPER_CHAT_MESSAGE`` 在 35 秒、33 万在线的样本里
一次都没出现过，**没有实测样本就不写解码**，免得凭协议文档编出一套字段号。
收到未识别的 ``cmd`` 一律忽略，不影响其它事件。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import struct
import time
import zlib
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlencode, urlsplit

from .errors import ApiChanged, NetworkFailure
from .pb_wire import first_int, first_str, parse_fields
from .transport import AsyncTransport, DEFAULT_UA, HttpxAsyncTransport

API_FINGER_SPI = "https://api.bilibili.com/x/frontend/finger/spi"
API_NAV = "https://api.bilibili.com/x/web-interface/nav"
API_DANMU_INFO = "https://api.live.bilibili.com/xlive/web-room/v1/index/getDanmuInfo"

_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Referer": "https://live.bilibili.com/",
    "Origin": "https://live.bilibili.com",
}

OP_HEARTBEAT = 2
OP_HEARTBEAT_REPLY = 3
OP_MESSAGE = 5
OP_AUTH = 7
OP_AUTH_REPLY = 8

PROTO_PLAIN = 0
PROTO_ZLIB = 2
PROTO_BROTLI = 3

PACKET_HEADER = struct.Struct(">IHHII")
HEARTBEAT_SECONDS = 30.0
# 鉴权包协议版本固定 2：服务端据此决定用 zlib 压整包（3 = brotli，本进程没装解压器）
AUTH_PROTOVER = 2

# 服务端 64 位混淆表，用来把 img_key+sub_key 重排成 mixin key。
WBI_TAB = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)

# 进房/关注/分享共用 ``member`` 类型：前端只认 chat/gift/like/member 四种，
# 多造类型会让这些事件落到没有样式的分支里看不见。
_INTERACT_TEXT = {1: "进入直播间", 2: "关注了主播", 3: "分享了直播间"}


def wbi_file_stem(url: Any) -> str:
    """``https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png``
    → ``7cd084941338484aae1ad9425b84077c``。"""
    text = str(url or "").strip()
    if not text:
        return ""
    name = urlsplit(text).path.rsplit("/", 1)[-1]
    return name.split(".", 1)[0]


def wbi_mixin_key(img_url: Any, sub_url: Any) -> str:
    """两个 key 拼一起按 :data:`WBI_TAB` 重排取前 32 位；缺一个就返回空串。"""
    img = wbi_file_stem(img_url)
    sub = wbi_file_stem(sub_url)
    if not img or not sub:
        return ""
    raw = img + sub
    return "".join(raw[index] for index in WBI_TAB if index < len(raw))[:32]


def wbi_sign(
    params: Dict[str, Any], mixin_key: str, ts: Optional[int] = None
) -> Dict[str, Any]:
    """按 wbi 规则补 ``wts`` 与 ``w_rid``，返回可直接拼 query 的字典。

    先排序再拼串：服务端对**排序后的 query** 校验，参数顺序一变签名就废。
    ``!'()*`` 四种字符在 urlencode 后与服务端的清洗口径不一致，直接剔除。
    """
    stamp = int(time.time() if ts is None else ts)
    payload = {**{str(k): v for k, v in params.items()}, "wts": stamp}
    clean = {
        key: "".join(ch for ch in str(value) if ch not in "!'()*")
        for key, value in sorted(payload.items())
    }
    query = urlencode(clean)
    digest = hashlib.md5((query + str(mixin_key or "")).encode("utf-8")).hexdigest()
    return {**clean, "w_rid": digest}


def pack_packet(op: int, body: bytes, proto: int = PROTO_PLAIN) -> bytes:
    """组一个 16 字节头的包；``sequence`` 恒为 1（服务端不校验）。"""
    return PACKET_HEADER.pack(PACKET_HEADER.size + len(body), PACKET_HEADER.size, proto, op, 1) + body


def iter_packets(raw: bytes, depth: int = 0) -> Iterator[Tuple[int, bytes]]:
    """把一段字节拆成 ``(操作码, 载荷)``；zlib 整包会递归展开。

    ``depth`` 只做保险：真出现自我嵌套的畸形流就停手，不无限递归。
    """
    if depth > 4:
        return
    pos = 0
    total_size = len(raw)
    while pos + PACKET_HEADER.size <= total_size:
        total, head_len, proto, op, _seq = PACKET_HEADER.unpack_from(raw, pos)
        if total < head_len or pos + total > total_size:
            break
        body = raw[pos + head_len : pos + total]
        pos += total
        if proto == PROTO_ZLIB:
            try:
                yield from iter_packets(zlib.decompress(body), depth + 1)
            except zlib.error:
                continue
        elif proto == PROTO_BROTLI:
            # 本进程按 protover=2 鉴权，理论上收不到 brotli；真收到了也不猜
            continue
        else:
            yield op, body


def decode_bilibili_cmd(payload: Any, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """一条 op5 消息（已 json 化）→ 标准弹幕事件；认不出返回 ``None``。"""
    if not isinstance(payload, dict):
        return None
    cmd = str(payload.get("cmd") or "")
    stamp = float(now if now is not None else time.time())
    data = payload.get("data")

    if cmd == "DANMU_MSG":
        info = payload.get("info")
        if not isinstance(info, list) or len(info) < 3:
            return None
        text = info[1].strip() if isinstance(info[1], str) else ""
        if not text:
            return None
        user_block = info[2] if isinstance(info[2], list) else []
        uid = str(user_block[0]) if len(user_block) > 0 else ""
        nick = str(user_block[1]).strip() if len(user_block) > 1 else ""
        meta = info[0] if isinstance(info[0], list) else []
        # info[0][4] 是毫秒时间戳，正好当同一条消息的幂等键
        millis = 0
        if len(meta) > 4 and isinstance(meta[4], (int, float)):
            millis = int(meta[4])
        return {
            "id": f"{uid}-{millis}" if millis else f"{uid}-{text[:16]}",
            "type": "chat",
            "user_id": uid,
            "user": nick or "匿名观众",
            "content": text,
            "ts": stamp,
        }

    if cmd == "INTERACT_WORD_V2":
        if not isinstance(data, dict):
            return None
        raw = str(data.get("pb") or "")
        try:
            fields = parse_fields(base64.b64decode(raw))
        except Exception:  # noqa: BLE001 base64 或 protobuf 畸形都当没收到
            return None
        uid = str(first_int(fields, 1) or "")
        nick = first_str(fields, 2).strip()
        action = first_int(fields, 5)
        text = _INTERACT_TEXT.get(action)
        if not text or (not uid and not nick):
            return None
        # 字段 7 是秒级时间戳
        seconds = first_int(fields, 7)
        return {
            "id": f"{uid}-{action}-{seconds}",
            "type": "member",
            "user_id": uid,
            "user": nick or "匿名观众",
            "content": text,
            "ts": stamp,
        }

    return None


def parse_message_body(body: bytes) -> List[Any]:
    """op5 载荷 → 若干条消息字典。

    服务端单条消息时直接发**一个对象**，批量时发**数组**；只按数组解会让
    单条消息被 ``extend`` 成一串 key。
    """
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return []
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, list):
        return parsed
    return []


async def _json_of(transport: AsyncTransport, url: str, headers: Dict[str, str]) -> Dict[str, Any]:
    response = await transport.get(url, headers=headers)
    if response.status_code >= 500:
        raise NetworkFailure(f"bilibili {url.rsplit('/', 1)[-1]} HTTP {response.status_code}")
    if response.status_code >= 400:
        raise ApiChanged(f"bilibili {url.rsplit('/', 1)[-1]} HTTP {response.status_code}")
    try:
        payload = json.loads(response.text)
    except (TypeError, ValueError) as error:
        raise ApiChanged("bilibili 返回非 JSON") from error
    if not isinstance(payload, dict):
        raise ApiChanged("bilibili 返回的不是对象")
    return payload


async def fetch_danmu_endpoint(
    room_id: str, transport: Optional[AsyncTransport] = None
) -> Dict[str, str]:
    """三步拿到 ``(url, token, buvid3)``。任一环节结构不对都抛 ``ApiChanged``。"""
    http = transport or HttpxAsyncTransport()
    room = str(room_id or "").strip()
    if not room:
        raise ApiChanged("bilibili 弹幕缺少房间号")

    finger = await _json_of(http, API_FINGER_SPI, _HEADERS)
    finger_data = finger.get("data") if isinstance(finger.get("data"), dict) else {}
    buvid = str(finger_data.get("b_3") or "").strip()
    if not buvid:
        raise ApiChanged(f"bilibili finger/spi 没给 buvid3（code={finger.get('code')}）")

    nav = await _json_of(http, API_NAV, _HEADERS)
    nav_data = nav.get("data") if isinstance(nav.get("data"), dict) else {}
    wbi = nav_data.get("wbi_img") if isinstance(nav_data.get("wbi_img"), dict) else {}
    mixin = wbi_mixin_key(wbi.get("img_url"), wbi.get("sub_url"))
    if not mixin:
        raise ApiChanged("bilibili nav 没给 wbi_img，wbi 签名做不了")

    signed = wbi_sign({"id": room, "type": 0}, mixin)
    # getDanmuInfo 认 Cookie 里的 buvid3：不带就 -352（风控），不是「房间不存在」
    info = await _json_of(
        http,
        f"{API_DANMU_INFO}?{urlencode(signed)}",
        {**_HEADERS, "Cookie": f"buvid3={buvid}"},
    )
    if info.get("code") not in (0, "0", None):
        raise ApiChanged(f"bilibili getDanmuInfo code={info.get('code')}")
    data = info.get("data") if isinstance(info.get("data"), dict) else {}
    hosts = data.get("host_list") or []
    token = str(data.get("token") or "")
    if not hosts or not token:
        raise ApiChanged("bilibili getDanmuInfo 没给 host_list/token")
    host = hosts[0] if isinstance(hosts[0], dict) else {}
    hostname = str(host.get("host") or "").strip()
    port = host.get("wss_port") or 443
    if not hostname:
        raise ApiChanged("bilibili getDanmuInfo 的 host 为空")
    return {"url": f"wss://{hostname}:{port}/sub", "token": token, "buvid": buvid}


async def stream_bilibili_danmaku(
    room_id: str,
    stop_event: Optional[asyncio.Event] = None,
    transport: Optional[AsyncTransport] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """连上聊天频道，逐个产出弹幕事件；``stop_event`` 置位后收尾退出。"""
    import websockets

    endpoint = await fetch_danmu_endpoint(room_id, transport)
    auth = {
        "uid": 0,
        "roomid": int(str(room_id).strip() or 0),
        "protover": AUTH_PROTOVER,
        "platform": "web",
        "type": 2,
        "key": endpoint["token"],
        "buvid": endpoint["buvid"],
    }

    async with websockets.connect(
        endpoint["url"],
        additional_headers={"User-Agent": DEFAULT_UA},
        max_size=None,
        open_timeout=15,
    ) as socket:
        await socket.send(pack_packet(OP_AUTH, json.dumps(auth).encode("utf-8")))
        deadline = time.monotonic() + HEARTBEAT_SECONDS
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            timeout = max(0.2, deadline - time.monotonic())
            try:
                raw = await asyncio.wait_for(socket.recv(), timeout=timeout)
            except asyncio.TimeoutError:
                await socket.send(pack_packet(OP_HEARTBEAT, b"[object Object]"))
                deadline = time.monotonic() + HEARTBEAT_SECONDS
                continue
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 连接被服务端关掉，交给上层重启
                return
            if isinstance(raw, str):
                # 鉴权失败时服务端只回一行文本
                continue
            for op, body in iter_packets(raw):
                if op != OP_MESSAGE:
                    continue
                for message in parse_message_body(body):
                    event = decode_bilibili_cmd(message)
                    if event is not None:
                        yield event
