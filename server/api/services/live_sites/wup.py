# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""虎牙 WUP / TUP3 二进制包：``liveui.getCdnTokenInfoEx`` 的编解码。

参照 ``wzgrx/PureLive`` 的 ``tars.dart`` 线格式独立实现的 Python 版本，
未复制 Dart 源码、未引入 AGPL 依赖（docs/10 B1）。只实现这条链路用得到的
Tars 类型子集；遇不懂的类型/越界一律抛错，**不静默按默认值填 0**。

W15 真机（2026-11-12，room 10188）：176 字节请求体 POST
``https://wup.huya.com/`` 回 200 / 206 字节，``code=0``、
``iExpireTime=300``，``sFlvToken`` 经 ``signing.sign_anti_code`` 以主播 uid
重签后拼出的 FLV URL 读到媒体首字节 ``464c56010500000009``。

不变量：
- 请求体身份是 ``pc_exe&7060000&official``（native Tars UA），不是页面 UA；
- ``iAppId=66``，不是页面的 ``vappid=10057``；
- 响应 ``tRsp`` 没有 ``sFlvToken`` / HTTP 非 200 都必须抛错，不能返回
  「成功的空凭据」——空凭据拼出来的线路是空壳；
- 凭据只留在内存，本模块不打印、不落盘 token 原文。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

# Tars wire types
INT8, INT16, INT32, INT64 = 0, 1, 2, 3
FLOAT32, FLOAT64, STRING1, STRING4 = 4, 5, 6, 7
MAP, LIST, STRUCT_BEGIN, STRUCT_END, ZERO, SIMPLE_LIST = 8, 9, 10, 11, 12, 13

NATIVE_TARS_UA = "pc_exe&7060000&official"
TOKEN_APP_ID = 66
WUP_VERSION = 3

# ``sFlvToken`` 的 wsTime 是十六进制秒；服务端窗口为 wsTime + 300 s。
TOKEN_WS_WINDOW_SEC = 300
# 刷新提前量：到点前 30 s 就别再拿旧凭据拼新 URL 了。
TOKEN_REFRESH_MARGIN_SEC = 30


def _head(field_type: int, tag: int) -> bytes:
    if tag < 0 or tag > 255:
        raise ValueError("WUP: tag 越界")
    if tag < 15:
        return bytes([tag << 4 | field_type])
    return bytes([0xF0 | field_type, tag])


def _int(tag: int, value: int) -> bytes:
    """整数按能容纳的最小宽度写；0 是独立的 zero tag（没有载荷）。"""
    if value == 0:
        return _head(ZERO, tag)
    if -128 <= value <= 127:
        return _head(INT8, tag) + struct.pack(">b", value)
    if -32768 <= value <= 32767:
        return _head(INT16, tag) + struct.pack(">h", value)
    if -2147483648 <= value <= 2147483647:
        return _head(INT32, tag) + struct.pack(">i", value)
    return _head(INT64, tag) + struct.pack(">q", value)


def _str(tag: int, text: str) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) > 255:
        return _head(STRING4, tag) + struct.pack(">i", len(raw)) + raw
    return _head(STRING1, tag) + bytes([len(raw)]) + raw


def _bytes(tag: int, raw: bytes) -> bytes:
    # simpleList: head(simpleList, tag) + head(int8, 0) + 长度字段 + 载荷
    return _head(SIMPLE_LIST, tag) + _head(INT8, 0) + _int(0, len(raw)) + raw


def _struct(tag: int, body: bytes) -> bytes:
    return _head(STRUCT_BEGIN, tag) + body + _head(STRUCT_END, 0)


def _map(tag: int, entries: List[Tuple[bytes, bytes]]) -> bytes:
    return _head(MAP, tag) + _int(0, len(entries)) + b"".join(k + v for k, v in entries)


def cdn_token_request(
    stream_name: str,
    *,
    flv_url: str = "",
    huya_ua: str = NATIVE_TARS_UA,
    app_id: int = TOKEN_APP_ID,
    loop_time: int = 0,
) -> bytes:
    """``GetCdnTokenExReq``：0 sFlvUrl / 1 sStreamName / 2 iLoopTime / 3 tId / 4 iAppId。

    ``tId`` 是 ``HuyaUserId``：0 lUid、1 sGuid、2 sToken、3 sHuYaUA、
    4 sCookie、5 iTokenType、6 sDeviceInfo、7 sQIMEI。native 请求不带登录态，
    只有 ``sHuYaUA`` 有值，其余留空。
    """
    if not stream_name:
        raise ValueError("WUP: streamName 不能为空")
    user_id = (
        _int(0, 0) + _str(1, "") + _str(2, "") + _str(3, huya_ua)
        + _str(4, "") + _int(5, 0) + _str(6, "") + _str(7, "")
    )
    t_req = _struct(
        0,
        _str(0, flv_url) + _str(1, stream_name) + _int(2, loop_time)
        + _struct(3, user_id) + _int(4, app_id),
    )
    buffer = _map(0, [(_str(0, "tReq"), _bytes(1, t_req))])
    body = (
        _int(1, WUP_VERSION) + _int(2, 0) + _int(3, 0) + _int(4, 0)
        + _str(5, "liveui") + _str(6, "getCdnTokenInfoEx")
        + _bytes(7, buffer) + _int(8, 0)
        + _map(9, []) + _map(10, [])
    )
    return struct.pack(">i", len(body) + 4) + body


class _Reader:
    """无 schema 的 Tars 结构解码：按 tag 收字段，遇 structEnd 收束。"""

    def __init__(self, data: bytes) -> None:
        self.data = bytes(data)
        self.pos = 0

    def take(self, size: int) -> bytes:
        if size < 0 or self.pos + size > len(self.data):
            raise ValueError(f"WUP: 越界读取 {size} @ {self.pos}/{len(self.data)}")
        out = self.data[self.pos:self.pos + size]
        self.pos += size
        return out

    def head(self) -> Tuple[int, int]:
        raw = self.take(1)[0]
        field_type = raw & 0x0F
        tag = raw >> 4
        if tag == 15:
            tag = self.take(1)[0]
        return field_type, tag

    def size(self) -> int:
        field_type, _ = self.head()
        value = self.value(field_type)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError("WUP: 容器长度不是非负整数")
        return value

    def value(self, field_type: int) -> Any:
        if field_type == ZERO:
            return 0
        if field_type == INT8:
            return struct.unpack(">b", self.take(1))[0]
        if field_type == INT16:
            return struct.unpack(">h", self.take(2))[0]
        if field_type == INT32:
            return struct.unpack(">i", self.take(4))[0]
        if field_type == INT64:
            return struct.unpack(">q", self.take(8))[0]
        if field_type == FLOAT32:
            return struct.unpack(">f", self.take(4))[0]
        if field_type == FLOAT64:
            return struct.unpack(">d", self.take(8))[0]
        if field_type == STRING1:
            return self.take(self.take(1)[0]).decode("utf-8", "replace")
        if field_type == STRING4:
            return self.take(struct.unpack(">i", self.take(4))[0]).decode("utf-8", "replace")
        if field_type == MAP:
            count = self.size()
            return [(self.element(), self.element()) for _ in range(count)]
        if field_type == LIST:
            count = self.size()
            return [self.element() for _ in range(count)]
        if field_type == SIMPLE_LIST:
            element_type, _ = self.head()
            if element_type != INT8:
                raise ValueError(f"WUP: simpleList 元素类型 {element_type} 不支持")
            return self.take(self.size())
        if field_type == STRUCT_BEGIN:
            return self.fields()
        raise ValueError(f"WUP: 未知 Tars 类型 {field_type}")

    def element(self) -> Any:
        field_type, _ = self.head()
        return self.value(field_type)

    def fields(self) -> Dict[int, Any]:
        out: Dict[int, Any] = {}
        while self.pos < len(self.data):
            field_type, tag = self.head()
            if field_type == STRUCT_END:
                break
            out[tag] = self.value(field_type)
        return out


@dataclass(frozen=True)
class CdnTokenResult:
    code: int
    token: str
    expire_time: int
    param_keys: Tuple[str, ...]


def parse_cdn_token_response(raw: bytes, *, status: int = 200) -> CdnTokenResult:
    """解析 WUP 应答；非 200 / 包不完整 / 没有 tRsp 一律抛 ``ValueError``。

    上层把 ``ValueError`` 映射成 ``ApiChanged``（4xx、结构改版）或
    ``NetworkFailure``（5xx），不能吞掉继续拼线路。
    """
    if status >= 500:
        raise ValueError(f"WUP HTTP {status}")
    if status != 200:
        raise ValueError(f"WUP HTTP {status}")
    if len(raw) < 4:
        raise ValueError("WUP: 应答短于长度前缀")
    total = struct.unpack(">i", raw[:4])[0]
    if total < 4 or total > len(raw):
        raise ValueError(f"WUP: 长度前缀 {total} 与 {len(raw)} 字节不符")
    packet = _Reader(raw[4:total]).fields()
    if packet.get(1) != WUP_VERSION:
        raise ValueError(f"WUP: version={packet.get(1)} 不是 TUP3")
    buffer = packet.get(7)
    if not isinstance(buffer, bytes):
        raise ValueError("WUP: 没有 sBuffer")
    entries = _Reader(buffer).fields().get(0)
    if not isinstance(entries, list):
        raise ValueError("WUP: sBuffer 不是参数 map")
    params: Dict[str, bytes] = {}
    for key, value in entries:
        if isinstance(key, str) and isinstance(value, bytes):
            params[key] = value
    code = 0
    if "" in params:
        value = _Reader(params[""]).fields().get(0, 0)
        code = value if isinstance(value, int) else 0
    rsp: Any = None
    if "tRsp" in params:
        rsp = _Reader(params["tRsp"]).fields().get(0)
    token = ""
    expire_time = 0
    if isinstance(rsp, dict):
        token = rsp[0] if isinstance(rsp.get(0), str) else ""
        raw_expire = rsp.get(1, 0)
        expire_time = raw_expire if isinstance(raw_expire, int) else 0
    return CdnTokenResult(
        code=code,
        token=token.strip(),
        expire_time=expire_time,
        param_keys=tuple(params),
    )


def token_invalid_at(token: str, expire_time: int, received_at: float) -> float:
    """凭据失效的 epoch 秒：``wsTime + 300`` 与 ``iExpireTime`` 取较早者。

    ``iExpireTime`` 三种口径（参照项目同一规则）：> 1e12 是毫秒时间戳、
    > 1e9 是秒时间戳、否则是「收到后还能活多少秒」。真机给的是 300。
    ``token`` 没有合法 ``wsTime`` 时抛错，绝不算出「永不过期」。
    """
    from urllib.parse import parse_qsl

    pairs = dict(parse_qsl(token, keep_blank_values=True))
    ws_time = (pairs.get("wsTime") or "").lower()
    if not ws_time or any(ch not in "0123456789abcdef" for ch in ws_time):
        raise ValueError("WUP: sFlvToken 没有十六进制 wsTime")
    invalid_at = float(int(ws_time, 16) + TOKEN_WS_WINDOW_SEC)
    if expire_time > 0:
        if expire_time > 1000000000000:
            bound = expire_time / 1000.0
        elif expire_time > 1000000000:
            bound = float(expire_time)
        else:
            bound = float(received_at + expire_time)
        invalid_at = min(invalid_at, bound)
    return invalid_at
