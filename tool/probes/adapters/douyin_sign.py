# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音 Web 请求签名（a_bogus）——按参照项目的算法口径独立实现的 Python 版本。

接口形态与参数口径借鉴 ``wzgrx/PureLive`` 的 ``douyin_sign.dart``；本文件是
本项目自己的 Python 实现，未复制 Dart 源码、未引入 AGPL 依赖（docs/10 B1）。

链路：首页匿名 ``ttwid`` → ``signed_url()`` 给 ``/webcast/room/web/enter/``
拼固定浏览器参数 + ``msToken`` + ``a_bogus`` → 服务端才下发 ``stream_url``。

不变量：
- 签名对**最终发送的 query 串**计算，任何参数顺序变化都必须重签；
- 随机量（``rng``）与时钟（``now_ms``）可注入，便于离线断言；
- 签名值只在内存，绝不写进报告或日志。
"""

from __future__ import annotations

import random
import time
from typing import Dict, Iterable, List
from urllib.parse import urlencode

ALPHABET0 = "Dkdpgh2ZmsQB80/MfvV36XI1R45-WUAlEixNLwoqYTOPuzKFjJnry79HbGcaStCe"
ALPHABET1 = "ckdp1h4ZKsUB80/Mfvw36XIgR25+WQAlEi7NLboqYTOPuzmFjJnryx9HVGDaStCe"
MS_TOKEN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789="

AID = 6383
PAGE_ID = 0
SALT = "cus"
OPTIONS = (0, 1, 14)
UA_KEY = (0, 1, 14)

SM3_IV = (
    0x7380166F, 0x4914B2B9, 0x172442D7, 0xDA8A0600,
    0xA96F30BC, 0x163138AA, 0xE38DEE4D, 0xB0FB0E4E,
)
ORDER = (
    18, 20, 52, 26, 30, 34, 58, 38, 40, 53, 42, 21, 27, 54, 55, 31, 35, 57,
    39, 41, 43, 22, 28, 32, 60, 36, 23, 29, 33, 37, 44, 45, 59, 46, 47, 48,
    49, 50, 24, 25, 65, 66, 70, 71,
)
CHECK_ORDER = (
    18, 20, 26, 30, 34, 38, 40, 42, 21, 27, 31, 35, 39, 41, 43, 22, 28, 32,
    36, 23, 29, 33, 37, 44, 45, 46, 47, 48, 49, 50, 24, 25, 52, 53, 54, 55,
    57, 58, 59, 60, 65, 66, 70, 71,
)
TABLE = (
    121, 243, 55, 234, 103, 36, 47, 228, 30, 231, 106, 6, 115, 95, 78, 101,
    250, 207, 198, 50, 139, 227, 220, 105, 97, 143, 34, 28, 194, 215, 18, 100,
    159, 160, 43, 8, 169, 217, 180, 120, 247, 45, 90, 11, 27, 197, 46, 3,
    84, 72, 5, 68, 62, 56, 221, 75, 144, 79, 73, 161, 178, 81, 64, 187, 134,
    117, 186, 118, 16, 241, 130, 71, 89, 147, 122, 129, 65, 40, 88, 150, 110,
    219, 199, 255, 181, 254, 48, 4, 195, 248, 208, 32, 116, 167, 69, 201,
    17, 124, 125, 104, 96, 83, 80, 127, 236, 108, 154, 126, 204, 15, 20, 135,
    112, 158, 13, 1, 188, 164, 210, 237, 222, 98, 212, 77, 253, 42, 170, 202,
    26, 22, 29, 182, 251, 10, 173, 152, 58, 138, 54, 141, 185, 33, 157, 31,
    252, 132, 233, 235, 102, 196, 191, 223, 240, 148, 39, 123, 92, 82, 128, 109,
    57, 24, 38, 113, 209, 245, 2, 119, 153, 229, 189, 214, 230, 174, 232, 63,
    52, 205, 86, 140, 66, 175, 111, 171, 246, 133, 238, 193, 99, 60, 74, 91,
    225, 51, 76, 37, 145, 211, 166, 151, 213, 206, 0, 200, 244, 176, 218, 44,
    184, 172, 49, 216, 93, 168, 53, 21, 183, 41, 67, 85, 224, 155, 226, 242,
    87, 177, 146, 70, 190, 12, 162, 19, 137, 114, 25, 165, 163, 192, 23, 59,
    9, 94, 179, 107, 35, 7, 142, 131, 239, 203, 149, 136, 61, 249, 14, 156,
)

_MASK = 0xFFFFFFFF


def _rotl(value: int, n: int) -> int:
    shift = n % 32
    if shift == 0:
        return value & _MASK
    return ((value << shift) | (value >> (32 - shift))) & _MASK


def _p0(x: int) -> int:
    return x ^ _rotl(x, 9) ^ _rotl(x, 17)


def _p1(x: int) -> int:
    return x ^ _rotl(x, 15) ^ _rotl(x, 23)


def sm3(data: bytes) -> bytes:
    """GB/T 32905-2016 摘要，32 字节。纯函数，可用标准测试向量离线断言。"""
    padded = bytearray(data)
    padded.append(0x80)
    padded.extend(b"\x00" * ((56 - (len(data) + 1) % 64) % 64))
    padded.extend((len(data) * 8).to_bytes(8, "big"))

    v = list(SM3_IV)
    for offset in range(0, len(padded), 64):
        block = padded[offset:offset + 64]
        w = [int.from_bytes(block[4 * j:4 * j + 4], "big") for j in range(16)]
        for j in range(16, 68):
            w.append(
                _p1(w[j - 16] ^ w[j - 9] ^ _rotl(w[j - 3], 15))
                ^ _rotl(w[j - 13], 7) ^ w[j - 6]
            )
        w1 = [w[j] ^ w[j + 4] for j in range(64)]
        a, b, c, d, e, f, g, h = v
        for j in range(64):
            constant = 0x79CC4519 if j < 16 else 0x7A879D8A
            ss1 = _rotl((_rotl(a, 12) + e + _rotl(constant, j)) & _MASK, 7)
            ss2 = ss1 ^ _rotl(a, 12)
            ff = a ^ b ^ c if j < 16 else (a & b) | (a & c) | (b & c)
            gg = e ^ f ^ g if j < 16 else (e & f) | ((~e & _MASK) & g)
            tt1 = (ff + d + ss2 + w1[j]) & _MASK
            tt2 = (gg + h + ss1 + w[j]) & _MASK
            d, c, b, a = c, _rotl(b, 9), a, tt1
            h, g, f, e = g, _rotl(f, 19), e, _p0(tt2)
        for i, value in enumerate((a, b, c, d, e, f, g, h)):
            v[i] ^= value
    return b"".join(value.to_bytes(4, "big") for value in v)


def _rc4(key: Iterable[int], data: bytes) -> bytes:
    key_bytes = list(key)
    box = list(range(256))
    j = 0
    for i in range(256):
        j = (j + box[i] + key_bytes[i % len(key_bytes)]) % 256
        box[i], box[j] = box[j], box[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + box[i]) % 256
        box[i], box[j] = box[j], box[i]
        out.append(byte ^ box[(box[i] + box[j]) % 256])
    return bytes(out)


def _custom_base64(data: bytes, alphabet: str) -> str:
    out: List[str] = []
    for i in range(0, len(data), 3):
        remaining = len(data) - i
        n = (data[i] << 16) | (data[i + 1] << 8 if remaining > 1 else 0) | (data[i + 2] if remaining > 2 else 0)
        chars = 4 if remaining > 2 else remaining + 1
        for j in range(chars):
            out.append(alphabet[(n >> (18 - 6 * j)) & 0x3F])
        if remaining < 3:
            out.append("=" * (3 - remaining))
    return "".join(out)


def _encode(data: bytes) -> str:
    return _custom_base64(data, ALPHABET0)


def _transform(values: List[int]) -> List[int]:
    table = list(TABLE)
    length = len(table)
    output: List[int] = []
    index_b = table[1]
    initial = 0
    value_e = 0
    for index, byte in enumerate(values):
        if index == 0:
            initial = table[index_b]
            total = index_b + initial
            table[1] = initial
            table[index_b] = index_b
        else:
            total = initial + value_e
        output.append(byte ^ table[total % length])
        nxt = (index + 2) % length
        value_e = table[nxt]
        total = (index_b + value_e) % length
        initial = table[total]
        table[total] = table[nxt]
        table[nxt] = initial
        index_b = total
    return output


def ms_token(rng: random.Random, length: int = 184) -> str:
    return "".join(rng.choice(MS_TOKEN_ALPHABET) for _ in range(length))


def browser_fingerprint(rng: random.Random) -> str:
    between = lambda low, high: low + rng.randrange(high - low + 1)  # noqa: E731
    inner_w, inner_h = between(1024, 1920), between(768, 1080)
    outer_w, outer_h = inner_w + between(24, 32), inner_h + between(75, 90)
    size_w, size_h = between(1024, 1920), between(768, 1080)
    avail_w, avail_h = between(1280, 1920), between(800, 1080)
    screen_y = (0, 30)[rng.randrange(2)]
    return (
        f"{inner_w}|{inner_h}|{outer_w}|{outer_h}|0|{screen_y}|0|0|{size_w}|{size_h}|"
        f"{avail_w}|{avail_h}|{inner_w}|{inner_h}|24|24|Win32"
    )


def _random_prefix(rng: random.Random) -> List[int]:
    out: List[int] = []
    for _ in range(3):
        value = rng.randrange(10000)
        out.extend(
            (
                (value & 255 & 170) | 1,
                (value & 255 & 85) | 2,
                ((value >> 8) & 170) | 5,
                ((value >> 8) & 85) | 40,
            )
        )
    return out


def a_bogus(
    query: str,
    user_agent: str,
    *,
    rng: random.Random,
    fingerprint: str,
    now_ms: int,
    body: str = "",
) -> str:
    """对**最终发送的 query** 计算 a_bogus。随机量与时钟必须可注入。"""
    start = now_ms
    params_hash = sm3(sm3((query + SALT).encode("utf-8")))
    body_hash = sm3(sm3((body + SALT).encode("utf-8")))
    ua_hash = sm3(
        _custom_base64(_rc4(UA_KEY, user_agent.encode("utf-8")), ALPHABET1).encode("utf-8")
    )
    end = now_ms

    fields: Dict[int, int] = {
        8: 3, 18: 44, 66: 0, 69: 0, 70: 0, 71: 0,
        20: (start >> 24) & 255, 21: (start >> 16) & 255,
        22: (start >> 8) & 255, 23: start & 255, 24: 0, 25: 0,
        26: (OPTIONS[0] >> 24) & 255, 27: (OPTIONS[0] >> 16) & 255,
        28: (OPTIONS[0] >> 8) & 255, 29: OPTIONS[0] & 255,
        30: (OPTIONS[1] // 256) & 255, 31: (OPTIONS[1] % 256) & 255,
        32: (OPTIONS[1] >> 24) & 255, 33: (OPTIONS[1] >> 16) & 255,
        34: (OPTIONS[2] >> 24) & 255, 35: (OPTIONS[2] >> 16) & 255,
        36: (OPTIONS[2] >> 8) & 255, 37: OPTIONS[2] & 255,
        38: params_hash[21], 39: params_hash[22],
        40: body_hash[21], 41: body_hash[22],
        42: ua_hash[23], 43: ua_hash[24],
        44: (end >> 24) & 255, 45: (end >> 16) & 255,
        46: (end >> 8) & 255, 47: end & 255,
        48: 3, 49: 0, 50: 0,
        51: (PAGE_ID >> 24) & 255, 52: (PAGE_ID >> 16) & 255,
        53: (PAGE_ID >> 8) & 255, 54: PAGE_ID & 255, 55: PAGE_ID,
        56: AID, 57: AID & 255, 58: (AID >> 8) & 255,
        59: (AID >> 16) & 255, 60: (AID >> 24) & 255,
        64: len(fingerprint), 65: len(fingerprint),
    }
    values = [fields.get(index, 0) for index in ORDER]
    values.extend(ord(char) for char in fingerprint)
    check = 0
    for index in CHECK_ORDER:
        check ^= fields.get(index, 0)
    values.append(check)
    return _encode(bytes(_random_prefix(rng) + _transform(values)))


def signed_url(
    base: str,
    params: Dict[str, str],
    *,
    user_agent: str,
    rng: random.Random | None = None,
    now_ms: int | None = None,
) -> str:
    """给 API URL 拼固定浏览器参数、``msToken`` 与 ``a_bogus``。

    顺序即签名口径：params 顺序 → 固定字段 → msToken（缺席时追加）→ a_bogus。
    """
    generator = rng or random.Random()
    clock = int(time.time() * 1000) if now_ms is None else now_ms
    pairs = list(params.items())
    pairs.extend(
        (
            ("aid", str(AID)),
            ("compress", "gzip"),
            ("device_platform", "web"),
            ("browser_language", "zh-CN"),
            ("browser_platform", "Win32"),
            ("browser_name", "Edge"),
            ("browser_version", "125.0.0.0"),
        )
    )
    if not any(key == "msToken" for key, _ in pairs):
        pairs.append(("msToken", ms_token(generator)))
    query = urlencode(pairs)
    signature = a_bogus(
        query,
        user_agent,
        rng=generator,
        fingerprint=browser_fingerprint(generator),
        now_ms=clock,
    )
    return f"{base}?{query}&a_bogus={signature}"
