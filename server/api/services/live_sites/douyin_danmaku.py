# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音直播间实时弹幕解码与采集（实现 DanmakuProvider）。

采用 PureLive 同款 WebSocket 直连方案：
1. 通过 httpx 拉取直播间页 HTML 提取真实 ``roomId``、``user_unique_id`` 与匿名 ``ttwid``；
2. 本地缓存 ``webmssdk.es5.js`` 并在无头本地路由页面中计算 ``frontierSign``（不打开抖音页面、无任务栏窗口，算完即关）；
3. 通过 ``websockets`` 直连 ``/webcast/im/push/v2/``，发送 ``3a026862`` 心跳（10 秒周期）与 ``need_ack`` 回执，并解码下发的 PushFrame。
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import hashlib
import logging
import re
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple
from urllib import parse

import httpx
from playwright.async_api import async_playwright

from . import signing
from .pb_wire import (
    first_bytes as _first_bytes,
    first_int as _first_int,
    first_str as _first_str,
    parse_fields as _parse_fields,
)

logger = logging.getLogger("media-workbench")

_WS_HOSTS = (
    "wss://webcast100-ws-web-hl.douyin.com/webcast/im/push/v2/",
    "wss://webcast100-ws-web-lq.douyin.com/webcast/im/push/v2/",
)
_DEFAULT_WEBMSSDK_URL = (
    "https://lf-c-flwb.bytetos.com/obj/rc-client-security/c-webmssdk/1.0.0.53/webmssdk.es5.js"
)
_HEARTBEAT_FRAME = bytes.fromhex("3a026862")
_HEARTBEAT_INTERVAL = 10.0
_RECV_TIMEOUT = 45.0

_SDK_CACHE: str = ""
_SDK_LOCK = asyncio.Lock()


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    v = int(value) & 0xFFFFFFFFFFFFFFFF
    while True:
        byte = v & 0x7F
        v >>= 7
        if v:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _encode_varint_field(field_no: int, value: int) -> bytes:
    if not value:
        return b""
    return _encode_varint((field_no << 3) | 0) + _encode_varint(value)


def _encode_bytes_field(field_no: int, data: bytes) -> bytes:
    if not data:
        return b""
    return _encode_varint((field_no << 3) | 2) + _encode_varint(len(data)) + data


def _build_ack_frame(log_id: int, internal_ext: str) -> bytes:
    return (
        _encode_varint_field(2, log_id)
        + _encode_bytes_field(7, b"ack")
        + _encode_bytes_field(8, internal_ext.encode("utf-8"))
    )


def _decode_user(raw: bytes) -> Tuple[str, str]:
    if not raw:
        return "", ""
    uf = _parse_fields(raw)
    uid = str(_first_int(uf, 1) or "")
    nick = _first_str(uf, 3)
    return uid, nick


def _decode_message(method: str, payload: bytes, msg_id: int) -> Optional[Dict[str, Any]]:
    if not payload:
        return None
    pf = _parse_fields(payload)
    now = time.time()
    base_id = str(msg_id or int(now * 1000))

    if method == "WebcastChatMessage":
        uid, nick = _decode_user(_first_bytes(pf, 2))
        content = _first_str(pf, 3)
        if not content:
            return None
        return {
            "id": base_id,
            "type": "chat",
            "user_id": uid,
            "user": nick or "匿名观众",
            "content": content,
            "ts": now,
        }

    if method == "WebcastGiftMessage":
        uid, nick = _decode_user(_first_bytes(pf, 7))
        gift_raw = _first_bytes(pf, 15)
        gift_name = _first_str(_parse_fields(gift_raw), 16) if gift_raw else ""
        count = _first_int(pf, 5) or 1
        return {
            "id": base_id,
            "type": "gift",
            "user_id": uid,
            "user": nick or "匿名观众",
            "content": f"送出 {gift_name or '礼物'} × {count}",
            "ts": now,
        }

    if method == "WebcastLikeMessage":
        uid, nick = _decode_user(_first_bytes(pf, 5))
        count = _first_int(pf, 2) or 1
        return {
            "id": base_id,
            "type": "like",
            "user_id": uid,
            "user": nick or "匿名观众",
            "content": f"点赞 × {count}",
            "ts": now,
        }

    if method == "WebcastMemberMessage":
        uid, nick = _decode_user(_first_bytes(pf, 2))
        if not nick:
            return None
        return {
            "id": base_id,
            "type": "member",
            "user_id": uid,
            "user": nick,
            "content": "进入直播间",
            "ts": now,
        }

    return None


def _unpack_push_frame(raw: bytes) -> Tuple[int, str, int, List[Dict[str, Any]]]:
    """解析 PushFrame，返回 ``(log_id, internal_ext, need_ack, events)``。"""
    if not raw or not isinstance(raw, (bytes, bytearray)):
        return 0, "", 0, []
    push_fields = _parse_fields(bytes(raw))
    log_id = _first_int(push_fields, 2)
    payload = _first_bytes(push_fields, 8)
    if not payload:
        return log_id, "", 0, []
    if payload[:2] == b"\x1f\x8b":
        try:
            payload = gzip.decompress(payload)
        except Exception:
            return log_id, "", 0, []
    resp_fields = _parse_fields(payload)
    internal_ext = _first_str(resp_fields, 5)
    need_ack = _first_int(resp_fields, 9)
    events: List[Dict[str, Any]] = []
    for wt, msg_bytes in resp_fields.get(1, ()):
        if wt != 2 or not isinstance(msg_bytes, (bytes, bytearray)):
            continue
        mf = _parse_fields(bytes(msg_bytes))
        method = _first_str(mf, 1)
        msg_payload = _first_bytes(mf, 2)
        msg_id = _first_int(mf, 3)
        event = _decode_message(method, msg_payload, msg_id)
        if event is not None:
            events.append(event)
    return log_id, internal_ext, need_ack, events


def decode_danmaku_frame(raw: bytes) -> List[Dict[str, Any]]:
    """解码一条抖音 WebSocket 二进制 PushFrame，返回标准化弹幕事件列表。"""
    return _unpack_push_frame(raw)[3]


async def _get_webmssdk(sdk_url: str = _DEFAULT_WEBMSSDK_URL) -> str:
    global _SDK_CACHE
    if _SDK_CACHE:
        return _SDK_CACHE
    async with _SDK_LOCK:
        if _SDK_CACHE:
            return _SDK_CACHE
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            resp = await client.get(sdk_url, headers={"User-Agent": signing.DOUYIN_UA})
            resp.raise_for_status()
            _SDK_CACHE = resp.text
        return _SDK_CACHE


async def _fetch_room_session_info(room_id: str) -> Dict[str, str]:
    headers = {
        "User-Agent": signing.DOUYIN_UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": signing.DOUYIN_ORIGIN + "/",
    }
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        resp = await client.get(f"{signing.DOUYIN_ORIGIN}/{room_id}", headers=headers)
        resp.raise_for_status()
        html = resp.text
        cookie_str = "; ".join(f"{k}={v}" for k, v in resp.cookies.items())

    uid_matches = re.findall(r'user_unique_id\\?":\\?"(\d+)\\?"', html)
    rid_matches = re.findall(r'roomId\\?":\\?"(\d+)\\?"', html)
    sdk_matches = re.findall(r'(?:https?:)?//[^\s\'"<>]*webmssdk[^\s\'"<>]*\.js', html)

    real_room_id = rid_matches[0] if rid_matches else ""
    user_unique_id = uid_matches[0] if uid_matches else str(int(time.time() * 1000))
    sdk_url = sdk_matches[0] if sdk_matches else _DEFAULT_WEBMSSDK_URL
    if sdk_url.startswith("//"):
        sdk_url = "https:" + sdk_url

    if not real_room_id:
        raise RuntimeError(f"douyin danmaku: 页面未找到 roomId (web_rid={room_id})")

    return {
        "real_room_id": real_room_id,
        "user_unique_id": user_unique_id,
        "cookie": cookie_str,
        "sdk_url": sdk_url,
    }


async def _compute_frontier_signature(x_ms_stub: str, sdk_js: str) -> str:
    """在无头本地路由页中执行 ``byted_acrawler.frontierSign``，不打开真实抖音页面、无可见窗口。"""
    sign_url = f"{signing.DOUYIN_ORIGIN}/__sign"
    html = f"<html><body><script>{sdk_js}</script></body></html>"

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(user_agent=signing.DOUYIN_UA)
        try:
            page = await context.new_page()

            async def _route(route) -> None:  # noqa: ANN001
                if route.request.url == sign_url:
                    await route.fulfill(status=200, content_type="text/html", body=html)
                else:
                    await route.abort()

            await page.route("**/*", _route)
            await page.goto(sign_url, wait_until="load")
            res = await page.evaluate(
                "(stub) => window.byted_acrawler && window.byted_acrawler.frontierSign "
                "&& window.byted_acrawler.frontierSign({'X-MS-STUB': stub})",
                x_ms_stub,
            )
            return str((res or {}).get("X-Bogus") or "")
        finally:
            with contextlib.suppress(Exception):
                await context.close()
            with contextlib.suppress(Exception):
                await browser.close()


def _build_ws_url(
    host: str,
    *,
    real_room_id: str,
    user_unique_id: str,
    signature: str,
    now_ms: int,
) -> str:
    sig_enc = signature.replace("+", "%2B").replace("/", "%2F").replace("=", "%3D")
    bv = parse.quote(signing.DOUYIN_UA.split("Mozilla/", 1)[-1], safe="();,/")
    return (
        f"{host}"
        f"?app_name=douyin_web&version_code=180800&webcast_sdk_version=1.0.15&update_version_code=1.0.15"
        f"&compress=gzip&device_platform=web&cookie_enabled=true&screen_width=1920&screen_height=1080"
        f"&browser_language=zh-CN&browser_platform=Win32&browser_name=Mozilla&browser_version={bv}"
        f"&browser_online=true&tz_name=Asia/Shanghai"
        f"&cursor=h-1_t-{now_ms}_r-1_d-1_u-1"
        f"&internal_ext=internal_src:dim|wss_push_room_id:{real_room_id}|wss_push_did:{user_unique_id}"
        f"|first_req_ms:{now_ms}|fetch_time:{now_ms}|seq:1|wss_info:0-{now_ms}-0-0"
        f"&host={signing.DOUYIN_ORIGIN}&aid=6383&live_id=1&did_rule=3&endpoint=live_pc&support_wrds=1"
        f"&user_unique_id={user_unique_id}&im_path=/webcast/im/fetch/&identity=audience"
        f"&need_persist_msg_count=15&insert_task_id=&live_reason=&room_id={real_room_id}"
        f"&heartbeatDuration=0&signature={sig_enc}"
    )


async def stream_douyin_danmaku(
    room_id: str,
    stop_event: Optional[asyncio.Event] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """直连抖音 WebSocket 弹幕网关（``/webcast/im/push/v2/``）并实时产出弹幕事件。"""
    import websockets

    info = await _fetch_room_session_info(room_id)
    real_room_id = info["real_room_id"]
    uid = info["user_unique_id"]
    cookie = info["cookie"]
    sdk_js = await _get_webmssdk(info["sdk_url"])

    stub_str = ",".join([
        "live_id=1",
        "aid=6383",
        "version_code=180800",
        "webcast_sdk_version=1.0.15",
        f"room_id={real_room_id}",
        "sub_room_id=",
        "sub_channel_id=",
        "did_rule=3",
        f"user_unique_id={uid}",
        "device_platform=web",
        "device_type=",
        "ac=",
        "identity=audience",
    ])
    x_ms_stub = hashlib.md5(stub_str.encode("utf-8")).hexdigest()
    signature = await _compute_frontier_signature(x_ms_stub, sdk_js)
    if not signature:
        raise RuntimeError("douyin danmaku: frontierSign 返回空签名")

    headers = {
        "User-Agent": signing.DOUYIN_UA,
        "Cookie": cookie,
        "Origin": signing.DOUYIN_ORIGIN,
        "Referer": f"{signing.DOUYIN_ORIGIN}/{room_id}",
    }

    host_idx = 0
    while stop_event is None or not stop_event.is_set():
        host = _WS_HOSTS[host_idx % len(_WS_HOSTS)]
        host_idx += 1
        ws_url = _build_ws_url(
            host,
            real_room_id=real_room_id,
            user_unique_id=uid,
            signature=signature,
            now_ms=int(time.time() * 1000),
        )
        try:
            async with websockets.connect(
                ws_url,
                additional_headers=headers,
                open_timeout=10,
                max_size=None,
            ) as ws:
                await ws.send(_HEARTBEAT_FRAME)

                async def _heartbeat() -> None:
                    while stop_event is None or not stop_event.is_set():
                        await asyncio.sleep(_HEARTBEAT_INTERVAL)
                        await ws.send(_HEARTBEAT_FRAME)

                hb_task = asyncio.create_task(_heartbeat())
                try:
                    while stop_event is None or not stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=_RECV_TIMEOUT)
                        except asyncio.TimeoutError:
                            break
                        if not isinstance(raw, (bytes, bytearray)):
                            continue
                        log_id, internal_ext, need_ack, events = _unpack_push_frame(bytes(raw))
                        if need_ack and internal_ext:
                            with contextlib.suppress(Exception):
                                await ws.send(_build_ack_frame(log_id, internal_ext))
                        for event in events:
                            yield event
                finally:
                    hb_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await hb_task
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("[DouyinDanmaku] WebSocket 连接断开准备重连 (%s): %s", room_id, exc)
            if stop_event is not None and stop_event.is_set():
                break
            await asyncio.sleep(2.0)
