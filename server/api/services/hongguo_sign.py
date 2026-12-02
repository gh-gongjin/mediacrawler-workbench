# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""红果短剧匿名请求的签名算法（纯函数移植）。

算法来自官方播放器内的 TTNet 签名套件：SM3 摘要、f13 分支哈希、
自研 AES-v3 分组加密、x-gorgon（RC4 变体）、x-helios（Feistel 扩散）、
x-medusa（protobuf 消息 + 自研 AES）。全部是可移植的纯算法重建，
不含设备凭据，也不依赖任何原生库。

参考实现：beilunyang/openhongguo（Go），行为已对该项目 2026-10-24
的线上抓包验证。逐个函数与 Go 源一一对应；uint32 语义用 M 掩码模拟。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import struct
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qsl

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

M = 0xFFFFFFFF
M64 = 0xFFFFFFFFFFFFFFFF

# ------------------------------------------------------------------- 基础位运算


def rol32(value: int, count: int) -> int:
    n = count & 31
    if n == 0:
        return value & M
    return ((value << n) | (value >> (32 - n))) & M


def ror32(value: int, count: int) -> int:
    n = count & 31
    if n == 0:
        return value & M
    return ((value >> n) | (value << (32 - n))) & M


def ror64(value: int, count: int) -> int:
    n = count & 63
    if n == 0:
        return value & M64
    return ((value >> n) | (value << (64 - n))) & M64


def reverse_bits(value: int) -> int:
    result = 0
    for i in range(8):
        result = (result << 1) | ((value >> i) & 1)
    return result


def le32(value: int) -> bytes:
    return struct.pack("<I", value & M)


def be32(value: int) -> bytes:
    return struct.pack(">I", value & M)


def md5_raw(data: bytes) -> bytes:
    return hashlib.md5(data).digest()


def get_iv(iv: int, data: bytes) -> int:
    value = iv & M
    for i, b in enumerate(data):
        if i % 2 == 0:
            value = ((value >> 4) ^ value ^ ((value << 6) & M) ^ b) & M
        else:
            inner = ((value >> 7) ^ value ^ (b | ((value << 12) & M))) & M
            value = (~inner) & M
    return value


def sum_md5(data: bytes) -> int:
    check = 0x20220420
    for i in range(12):
        if i % 2 == 0:
            temp = (check >> 3) ^ check
            check = data[i] ^ ((check << 7) & M)
        else:
            temp = (check >> 5) ^ check
            check = (data[i] | ((check << 11) & M)) & M
            check = (~check) & M
        check ^= temp
    return ((check | 4) & M) ^ 0x01000000


# ------------------------------------------------------------------- SM3 (GM/T 0004-2012)


def sm3_sum(msg: bytes) -> bytes:
    h = [
        0x7380166F, 0x4914B2B9, 0x172442D7, 0xDA8A0600,
        0xA96F30BC, 0x163138AA, 0xE38DEE4D, 0xB0FB0E4E,
    ]

    def p0(x: int) -> int:
        return x ^ rol32(x, 9) ^ rol32(x, 17)

    def p1(x: int) -> int:
        return x ^ rol32(x, 15) ^ rol32(x, 23)

    bit_len = len(msg) * 8
    padded = bytearray(msg)
    padded.append(0x80)
    while (len(padded) + 8) % 64 != 0:
        padded.append(0)
    padded += struct.pack(">Q", bit_len)

    for off in range(0, len(padded), 64):
        block = padded[off:off + 64]
        w = [struct.unpack_from(">I", block, i * 4)[0] for i in range(16)]
        for j in range(16, 68):
            x = w[j - 16] ^ w[j - 9] ^ rol32(w[j - 3], 15)
            w.append(p1(x) ^ rol32(w[j - 13], 7) ^ w[j - 6])
        wp = [w[j] ^ w[j + 4] for j in range(64)]
        a, b, c, d = h[0], h[1], h[2], h[3]
        e, f, g, hh = h[4], h[5], h[6], h[7]
        for j in range(64):
            tj = 0x79CC4519 if j < 16 else 0x7A879D8A
            ss1 = rol32((rol32(a, 12) + e + rol32(tj, j)) & M, 7)
            ss2 = ss1 ^ rol32(a, 12)
            if j < 16:
                ff = a ^ b ^ c
                gg = e ^ f ^ g
            else:
                ff = (a & b) | (a & c) | (b & c)
                gg = (e & f) | ((~e & M) & g)
            tt1 = (ff + d + ss2 + wp[j]) & M
            tt2 = (gg + hh + ss1 + w[j]) & M
            d = c
            c = rol32(b, 9)
            b = a
            a = tt1
            hh = g
            g = rol32(f, 19)
            f = e
            e = p0(tt2)
        h = [(h[i] ^ v) & M for i, v in enumerate((a, b, c, d, e, f, g, hh))]
    return b"".join(struct.pack(">I", v) for v in h)


# ------------------------------------------------------------------- f13 分支哈希

_BRANCH0_IV = (0xC4A78580, 0xB3C0FD39, 0xC58C5686, 0xC9AA3BA7, 0xF5A7ADF2, 0x963C2ED1)

_BRANCH0_TT = (
    0xEBB64FAF, 0x07AADCC2, 0xCF3187BF, 0xE01138FF, 0x6D0BFCFF, 0x5A30A3BE, 0xB41AD638, 0x34180EB8,
    0xF233EB6F, 0xB1A584CC, 0xCCC30DC7, 0x47D1DB51, 0xD55653DE, 0x70A84FA1, 0x57473C12, 0xF76F0288,
    0x2C077F0A, 0xDA0DCAD0, 0xFBB86F6C, 0xFDC4CF00, 0x688A020D, 0xE676C6A6, 0x8CD6338B, 0x1A3C8D0E,
    0xCCE8B06B, 0x6AD0ED0B, 0xA0522717, 0xDC71AC83, 0x2285DB71, 0xD5B4DDA6, 0x736F8650, 0x6560306C,
    0x617CE2A6, 0xE423417E, 0x0A40E143, 0x544E4032, 0x88DFFB2A, 0x716C1AE0, 0x4C467A88, 0x05B23BB3,
    0xE1D0B866, 0xBAA3DCB8, 0xAE3374D3, 0xC3381A50, 0x1702F75B, 0xFE6DA368, 0xF0B4CF48, 0x4E0FFBB8,
    0x72AAD10D, 0x26C53A3D, 0xF2BCE0F6, 0xB4557581, 0x4A257FDD, 0x8C3182A2, 0xAB0B3B86, 0x3D5DFB14,
    0x4F103634, 0xD37B52D7, 0x444EFF16, 0xEB0A33D1, 0x6CA86F6E, 0x00284BA7, 0x08387CFA, 0x5FB37586,
)

_BRANCH0_INIT = (
    0x7ABA4FC8, 0x67166507, 0x6403FA00, 0x340F512F,
    984304912, 3005047866, 2874125293, 2152413264,
)

_BRANCH0_ROUNDS = (
    (101, 5, 7, 6, 3, 2, 1, 0, 5, 4, 3),
    (96, 0, 6, 7, 5, 3, 2, 1, 5, 4, 4),
    (96, 7, 6, 2, 1, 4, 0, 5, 4, 3, 5),
    (99, 3, 6, 2, 4, 5, 1, 0, 0, 7, 6),
    (96, 0, 5, 6, 7, 3, 1, 2, 5, 4, 4),
    (100, 2, 0, 3, 5, 4, 6, 7, 2, 1, 5),
)

_BRANCH2_SV = (
    0xA7AEFE20, 0x7149F1D6, 0x47E4CA07, 0xE9B58F67, 0x93B924DE, 0xC614D0F5, 0x38AFE0EF, 0xB2BBAD73,
    0xE24444C3, 0x9D3AEC9B, 0xDF7B37E4, 0xD8B16D40, 0xF8AC31B8, 0x76B9A90B, 0x31D833EE, 0x953FCE64,
    0x353595A4, 0x4609C13B, 0x36925008, 0x8C6D0925, 0x5DF5C177, 0x1CFBF52B, 0x8A4FA7F0, 0x114CA35E,
    0x8193F984, 0x7A7A8733, 0x316AB4D5, 0x3C20CFC9, 0xA6D84453, 0x3A18500C, 0x798EC47A, 0x97A76B28,
    0x66C4FF96, 0x51716443, 0x0DD2FC3B, 0xB5696DA7, 0xBBEB3AC5, 0x5C53D204, 0xD32608CE, 0x7279B9EC,
    0xF4188ECF, 0xF7D793DB, 0x332CC491, 0xAB76AE15, 0x9BEBE727, 0x18A01384, 0x5BE9F8A7, 0x5F90A754,
    0x39B663C0, 0x36673C83, 0x7C92F514, 0x9D7D94D7, 0xE2E8D9AA, 0x5F7E9EA9, 0x7ABD4551, 0x569E05DA,
    0x40A25632, 0x3DF5A9A5, 0xBAB37D80, 0x454286DC, 0x3F5D4E78, 0x03D7B75D, 0xB1FE4AF7, 0xA5AB26A3,
)

_BRANCH2_ORDERS = binascii.unhexlify(
    "0f0704000908030a060b050d0e010c020f05080c0009020103070e060b0a0d04060500070c000a04080f010b0d09020e"
    "060b02050403080101070a000d0c090e0d070e0f0b0208030c0509010004060a0d0902060f0b0a040807000c0503010e"
    "0c090f07060f030e020d0405010b0a000c050a090e0802040407030f01060b000b0f0408020a0700090d06010e03050c"
    "0b060a0508020c03070f0e090d0001040906080f050800040a0b030d01020c0e090d0c0604070a03030f00080105020e"
    "01000d0f090a0b0e0402080703060c0501080a0c0f0905060b000304020e070d04080f000c0f0e0d0a01060207090503"
    "040205080d0b0a0606000e0f070c09030a08040f000b01060d0c0709030e05020a070b050f00020e0108030d0c060904"
    "0d070f08050f06040b0a0e0c090002030d0c020704010b0e0e08060f09050003"
)


def branch_of(query: bytes, body_md5: bytes, ts: bytes) -> int:
    iv = get_iv(get_iv(get_iv(0x20230928, query), body_md5), ts)
    low = iv & 15
    return low - ((low * 171) >> 9) * 3


def _expand_words(data: bytes) -> List[int]:
    di = [struct.unpack_from(">I", data, off)[0] for off in range(0, len(data) - 3, 4)]
    di0 = di[0]
    for i in range(112):
        di1 = di[i + 1]
        di14 = di[i + 14]
        r1 = rol32(di1, 14) ^ rol32(di1, 25) ^ (di1 >> 3)
        r2 = rol32(di14, 13) ^ rol32(di14, 15) ^ (di14 >> 10)
        di.append((di0 + di[i + 9] + r1 + r2) & M)
        di0 = di1
    return di


def _mix_rounds(state: List[int], rounds: Sequence[int], di: List[int], tt: List[int], iv_v1: int) -> List[int]:
    for i in range(rounds[0]):
        base = (iv_v1 + i) & M
        w = di[base & 127]
        n1 = (((state[rounds[3]] ^ state[rounds[4]]) & state[rounds[1]]) ^ state[rounds[3]]) & M
        n2 = rol32(state[rounds[1]], 26) ^ rol32(state[rounds[1]], 21) ^ rol32(state[rounds[1]], 7)
        n4 = (w + n1 + n2 + tt[base & 63] + state[rounds[5]]) & M
        n5 = rol32(state[rounds[2]], 30) ^ rol32(state[rounds[2]], 19) ^ rol32(state[rounds[2]], 10)
        n6 = ((state[rounds[2]] & state[rounds[6]]) | ((state[rounds[2]] | state[rounds[6]]) & state[rounds[7]])) & M
        n7 = (n5 + n6) & M
        old = state[rounds[9]]
        last = state[-1]
        state = [last] + state[:-1]
        state[rounds[10]] = (n7 + n4) & M
        state[rounds[8]] = (old + n4) & M
    return state


def _branch0_f13(query_sm3: bytes, body_md5: bytes, ts: bytes, khronos: int, iv_v0: int) -> bytes:
    iv_v1 = _BRANCH0_IV[min(iv_v0, len(_BRANCH0_IV) - 1)]
    count_v1 = (iv_v1 + khronos + 1) & 255
    count_v2 = (iv_v1 + khronos) & M
    tt = [ror32(v, count_v1) for v in _BRANCH0_TT]
    n0 = (count_v2 + 2) & 7
    seed = b"\xfa\x45\x61\xd7"
    pad = bytes(((v | (v << 8)) >> n0) & 255 for v in seed)
    data = query_sm3 + body_md5 + ts + pad + binascii.unhexlify("00000000000001a0")
    di = _expand_words(data)
    init = [ror32(v, count_v2 & 31) for v in _BRANCH0_INIT]
    d = _mix_rounds(list(init), _BRANCH0_ROUNDS[iv_v0], di, tt, iv_v1)
    ret = bytearray()
    for i in range(8):
        ret += struct.pack(">I", (d[i] + init[i]) & M)
    for i in range(16):
        ret[i] ^= ret[16 + i]
    return bytes(ret[:16]) + le32(sum_md5(bytes(ret[:16])))


def _md5_v3_step(kind: int, a: int, b: int, c: int, d: int, m: int, shift: int, constant: int) -> int:
    if kind == 0:
        f = (b & c) | ((~b & M) & d)
    elif kind == 1:
        f = (b & d) | (c & (~d & M))
    elif kind == 2:
        f = b ^ c ^ d
    else:
        f = c ^ (b | (~d & M))
    return (b + rol32((a + f + m + constant) & M, shift)) & M


def _md5_sum_v3(message: bytes, count_v2: int, orders: bytes, count_v1: int) -> bytes:
    sv = [ror32(v, count_v1) for v in _BRANCH2_SV]
    start = [
        ror32(0x79E0F2FB, count_v2),
        ror32(0xC8B52570, count_v2),
        ror32(0xEBC2F8CD, count_v2),
        ror32(0x7C104D93, count_v2),
    ]
    end_count = (count_v2 + 6) & 255
    end = [
        ror32(0x19BE4866, end_count),
        ror32(0xE85986B4, end_count),
        ror32(0xE19B326E, end_count),
        ror32(0x71D1D7D4, end_count),
    ]
    m = [struct.unpack_from("<I", message, i * 4)[0] for i in range(16)]
    a, b, c, d = start

    def run(kind: int, shifts: Sequence[int], offset: int) -> None:
        nonlocal a, b, c, d
        for i in range(16):
            phase = i & 3
            w = m[orders[offset + i]]
            k = sv[offset + i]
            if phase == 0:
                a = _md5_v3_step(kind, a, b, c, d, w, shifts[i], k)
            elif phase == 1:
                d = _md5_v3_step(kind, d, a, b, c, w, shifts[i], k)
            elif phase == 2:
                c = _md5_v3_step(kind, c, d, a, b, w, shifts[i], k)
            else:
                b = _md5_v3_step(kind, b, c, d, a, w, shifts[i], k)

    run(0, (7, 12, 17, 22) * 4, 0)
    run(1, (5, 9, 14, 20) * 4, 16)
    run(2, (4, 11, 16, 23) * 4, 32)
    run(3, (6, 10, 15, 21) * 4, 48)
    ret = bytearray()
    for i, v in enumerate((a, b, c, d)):
        ret += le32(((start[i] + v) & M) ^ end[i])
    ret += le32(sum_md5(bytes(ret)))
    return bytes(ret)


def _branch2_f13(iv: int, query_sm3: bytes, body_md5: bytes, ts: bytes, khronos: int) -> bytes:
    v = (iv & 13) * 86
    iv_v0 = ((v >> 15) & 255) + ((v >> 8) & 255)
    n1s = (0x8980F29B, 0xEB549C7F, 0xB08726DB, 0xD40CB5E6, 0xE8F559E4)
    n1 = n1s[min(iv_v0, len(n1s) - 1)]
    count_v1 = (n1 + khronos + 1) & 255
    count_v2 = (n1 + khronos) & M
    shift = (count_v2 + 5) & 7
    seed = b"\x84\x96\x77\x9d\xd4\x15\x0b\xf8"
    pad = bytes(((v2 | (v2 << 8)) >> shift) & 255 for v2 in seed)
    data = query_sm3 + body_md5 + ts + pad + binascii.unhexlify("a0010000")
    begin = iv_v0 << 6
    return _md5_sum_v3(data, count_v2, _BRANCH2_ORDERS[begin:begin + 64], count_v1)


def hash_f13(query_sm3: bytes, body_md5: bytes, ts: bytes, khronos: int) -> bytes:
    iv = get_iv(get_iv(get_iv(0x20230928, query_sm3), body_md5), ts)
    low = iv & 15
    iv_v0 = (low * 171) >> 9
    branch = low - iv_v0 * 3
    if branch == 2:
        return _branch2_f13(iv, query_sm3, body_md5, ts, khronos)
    if branch != 0:
        out = query_sm3[:16] + body_md5
        return out + le32(sum_md5(query_sm3 + body_md5))
    return _branch0_f13(query_sm3, body_md5, ts, khronos, iv_v0)


# ------------------------------------------------------------------- 自研 AES-v3

_AES_CON2 = ((1, 0, 2, 3), (2, 0, 3, 1), (0, 1, 3, 2), (1, 0, 2, 3))

_AES_ORDER = (
    (0, 9, 14, 11, 4, 13, 2, 7, 8, 1, 6, 15, 12, 5, 10, 3),
    (0, 9, 14, 15, 4, 13, 2, 7, 8, 1, 6, 3, 12, 5, 10, 11),
    (0, 9, 14, 7, 4, 13, 2, 11, 8, 1, 6, 3, 12, 5, 10, 15),
    (0, 9, 14, 11, 4, 13, 2, 7, 8, 1, 6, 15, 12, 5, 10, 3),
)

_AES_INIT_WORD = (0xCA025DDC, 0x823DC546, 0xC9420583, 0xC298225F)

_SBOX = base64.b64decode(
    "+n0Ia5xZs0sEXznQOEqRmQBnpiCf9U2Ccybu3xhmgzOAAxn72f6uqqmwUsYL83klTni0NqxdGieeiNu9PGPsSRXBMB/cuFbUbM3KCUPINaPvHvSW0vwOcnuUhNHqRVpiAj/TEoE0K91+5ijypUYTATsh9mE3KSoN7Yyvv51cuyR2D3XkU4nhmI2xmmVwT1RMWKtub4sjxAcRDLrPoKSO2AU9FLLadMPX577Wf95IFj6FkKFVt3dCIsmGUC4X+WQxLJvxbRxEaOPpqJOXyzJX6+Vxaq3AzMfF/WAdoi1Hp+JRaV56zgpBtpWP97mH4DoGEIq1+FvV8LyS/3wvwugbQOwb2r26mJEMsiuDQTRn+wrYdrVGBVlhI3WQhyrjUBVMrLF5667llUcEaPCGPVGLD8qO5LlO8hKCvA7V9+8oJc9bXelqVQLhM76T5/WtnT45JKji+hdX0HoNCDDWuKON/QeaxB5uImSX0h2wv0VmP2zd2yeApxHcpsVS+MC2yFwAc2B7oBkTqsk1SEvTpM2fmfMQREBUfin0Bh+iq6EvPPavhWI2IX9e3yAas7Tm/3KEj2UmlFp36kN4x0rMLBRrxuh0U/zUHM4xcAMYjJY4MonxOl/X+alpt2M3WMI7w3HLnpIBigtNiJu7T21v4P6lSd5WFgntnMEt7oF92XzRLkJbTcGmXepE/UVOG6E/0YnhfS+q26utWcuxzpooyeD2cDlK1/8w9d28VzsRjbLuALbmGlp8+d7EzS6Au7lMpZ+ECMZvQmzwJ+eLOpxR+2chdUExp8ogQyq3v9l68rX4jCwjg0+PYKAEEzcU4wHFY2ZcdIHfWL1okD3SszT0GZMyKdZJrg1L2AeerB4tC0C4crp2EHGo5FYdSP7lwkeR2ocmnR+Ia8CYviUJlzOjhRZef9xuVOn3qcjow3fQgivsAmKKkg4+sA8F8/GWeDiGNhg8JM8KtFPMYWWkx5TVFX5t73kiNRJqjlIGVXtGZFCV4gzt0xcDopuZ6xz8r9Rzafpf9ywev8jh8592gHFIqpStZPuJxmDDMrNN0uBE3V+oscdoIzTJbRJ/t+sVvqnReJOgDJKk10fjisJwqyZBmnmn2BSFj8BvVtCMEbkuPOKdzw7eA11GPs04Qw8zWtkaZWwiO/wwpojqN6K0jY5RnNZA7vn4hPSul+nKCkVnVwQvg1zVxcSCtqORmB9KrJaBbssbCQivGJVJfVTt+hYxOtq4ZvWl8f4QAQZ0zGPffCgl9s6yT4vlvIdpu4YhBwA25wtQWZsc6GJYGWHyvSdeuh3mmUI9DSq13Fsp8C1MU3tqc04/df9LoTUXVXI5INOw/e8C7Hd+5CvbkMEFnnrUUmskEw=="
)


class AesV3:
    """medusa 的自研分组加密：1024 字节表按 khronos&3 取 256 字节子表。"""

    def __init__(
        self,
        key: bytes,
        khronos: int,
        *,
        box: Optional[bytes] = None,
        con2: Optional[Sequence[int]] = None,
        order: Optional[Sequence[int]] = None,
        init: Optional[int] = None,
    ) -> None:
        word = khronos & 3
        self.box = box if box is not None else _SBOX[word * 256:(word + 1) * 256]
        self.con2 = tuple(con2) if con2 is not None else _AES_CON2[word]
        self.order = tuple(order) if order is not None else _AES_ORDER[word]
        self.keys = self._expand(
            key,
            word,
            init=init if init is not None else _AES_INIT_WORD[word],
            box=self.box,
        )

    @staticmethod
    def _expand(
        key: bytes,
        word: int,
        *,
        init: Optional[int] = None,
        box: Optional[bytes] = None,
    ) -> List[Tuple[int, int, int, int]]:
        if init is None:
            init = _AES_INIT_WORD[word]
        if box is None:
            box = _SBOX[word * 256:(word + 1) * 256]
        le = struct.pack("<I", init)
        initial = le * 4
        expanded = bytearray(initial)
        for i in range(16):
            expanded[i] ^= key[i % len(key)]
        expanded += bytes(32)
        rounds = 8
        for i in range(4, 12):
            at = 4 * (i - 1)
            a, b, c, d = expanded[at], expanded[at + 1], expanded[at + 2], expanded[at + 3]
            if i % 4 == 0:
                t = (((init >> (rounds & 24)) ^ box[b]) & 255)
                b, c, d, a = box[c], box[d], box[a], t
            rounds += 2
            expanded[at + 4] = (a ^ expanded[at - 12]) & 255
            expanded[at + 5] = (b ^ expanded[at - 11]) & 255
            expanded[at + 6] = (c ^ expanded[at - 10]) & 255
            expanded[at + 7] = (d ^ expanded[at - 9]) & 255
        return [tuple(expanded[i * 4:i * 4 + 4]) for i in range(12)]

    def _block(self, value: bytes) -> bytes:
        state = [list(value[i * 4:i * 4 + 4]) for i in range(4)]
        keys = self.keys

        def add_con(base: int) -> None:
            for i in range(4):
                for j in range(4):
                    state[i][j] ^= keys[base + i][self.con2[j]]

        def sub() -> None:
            for i in range(4):
                for j in range(4):
                    state[i][j] = self.box[state[i][j]]
            old = [row[:] for row in state]
            for i in range(4):
                state[i] = old[self.con2[i]]

        def shift() -> None:
            flat = [state[i][j] for i in range(4) for j in range(4)]
            for i in range(16):
                state[i // 4][i % 4] = flat[self.order[i]]

        def shift_con() -> None:
            old = [row[:] for row in state]
            for i in range(4):
                for j in range(4):
                    state[i][j] = old[i][self.con2[j]]

        def mix_columns() -> None:
            def xt(x: int) -> int:
                v = x << 1
                if x & 128:
                    v ^= 0x1B
                return v & 255

            for i in range(4):
                t = state[0][i] ^ state[1][i] ^ state[2][i] ^ state[3][i]
                u = state[0][i]
                state[0][i] ^= t ^ xt(state[0][i] ^ state[1][i])
                state[1][i] ^= t ^ xt(state[1][i] ^ state[2][i])
                state[2][i] ^= t ^ xt(state[2][i] ^ state[3][i])
                state[3][i] ^= t ^ xt(state[3][i] ^ u)

        add_con(0)
        for i in range(1, 3):
            sub()
            shift()
            if i == 1:
                shift_con()
                mix_columns()
            add_con(i * 4)
        for i in range(4):
            for j in range(4):
                state[i][j] ^= keys[4 + i][j]
        out = bytearray()
        for i in range(4):
            out += bytes(state[i])
        return bytes(out)

    def encrypt(self, data: bytes, iv: bytes) -> bytes:
        source = bytearray(data)
        plaintext = bytearray(32)
        for i in range(31):
            at = i * 8
            n0 = (source[at] >> 4) & 2
            n1 = n0 | (source[at + 1] & 64)
            n2 = n1 | ((source[at + 2] >> 2) & 1)
            n3 = n2 | ((source[at + 3] << 3) & 128)
            n4 = n3 | ((source[at + 4] >> 1) & 4)
            n5 = n4 | ((source[at + 5] << 3) & 16)
            n6 = n5 | ((source[at + 6] << 5) & 32)
            plaintext[i] = n6 | ((source[at + 7] >> 4) & 8)
        plaintext[31] = 1
        blocks = bytearray()
        previous = iv
        for off in (0, 16):
            chunk = bytes(plaintext[off:off + 16])
            xored = bytes(chunk[i] ^ previous[i] for i in range(16))
            value = self._block(xored)
            blocks += value
            previous = value
        for i in range(31):
            at = i * 8
            k = blocks[i]
            source[at] = (source[at] & 0xDF) | ((k << 4) & 32)
            source[at + 1] = (source[at + 1] & 0xBF) | (k & 64)
            source[at + 2] = (source[at + 2] & 0xFB) | ((k << 2) & 4)
            source[at + 3] = (source[at + 3] & 0xEF) | ((k >> 3) & 16)
            source[at + 4] = (source[at + 4] & 0xF7) | ((k + k) & 8)
            source[at + 5] = (source[at + 5] & 0xFD) | ((k >> 3) & 2)
            source[at + 6] = (source[at + 6] & 0xFE) | ((k >> 5) & 1)
            source[at + 7] = (source[at + 7] & 0x7F) | ((k << 4) & 128)
        return bytes([blocks[31]]) + bytes(source)


# ------------------------------------------------------------------- x-gorgon


def _rc4_gorgon(data: bytes, key: bytes) -> bytes:
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 255
        s[i] = s[j]
    out = bytearray()
    i = j = 0
    for value in data:
        i += 1
        x = s[i & 255]
        j += x
        y = s[j & 255]
        s[i & 255] = y
        out.append(value ^ s[((y + y) & 255)])
    return bytes(out)


def x_gorgon(
    query: str,
    body: bytes,
    has_body: bool,
    khronos: int,
    random: int,
    flags: bytes = b"\x40\x01",
    sdk_version: int = 67503104,
) -> str:
    """x-gorgon：flags 是 medusa 消息字段 10 的前两字节。

    v04.06.04 用 ``40 01``，v04.10.03 在模拟器下用 ``08 00``、真机用 ``04 05``。
    """
    query_md5 = md5_raw(query.encode("utf-8"))
    body_md5 = md5_raw(body) if has_body else bytes(16)
    data = query_md5[:4] + body_md5[:4] + bytes(4) + le32(sdk_version) + be32(khronos)
    key = bytes([0x4A, flags[0], 0x16, (random >> 8) & 255, 0x47, 0x6C, flags[1], random & 255])
    out = bytearray(_rc4_gorgon(data, key))
    n = len(out)
    for i in range(n):
        value = out[i]
        swapped = ((value >> 4) | (value << 4)) & 255
        nxt = out[i + 1] if i + 1 < n else out[0]
        out[i] = (~reverse_bits(nxt ^ swapped) ^ 20) & 255
    result = bytes([0x84, 0x04, random & 255, (random >> 8) & 255, flags[0], flags[1]]) + bytes(out)
    return result.hex()


# ------------------------------------------------------------------- x-helios

_CHANNEL_ID = "1588093228"
_APP_ID = "8662"


def _helios_pad(khronos: int) -> bytes:
    text = f"{khronos}-{_CHANNEL_ID}-{_APP_ID}".encode("ascii")
    fill = 16 - (len(text) % 16)
    size = ((len(text) + 1 + 15) // 16) * 16
    out = bytearray([fill]) * size
    out[:len(text)] = text
    return bytes(out)


def assemble_helios(khronos: int, random: int) -> str:
    digest = md5_raw(le32(random) + _APP_ID.encode("ascii"))
    ascii_hex = digest.hex().encode("ascii")
    words = [struct.unpack_from("<Q", ascii_hex, i * 8)[0] for i in range(4)]
    table = [words[0]]
    b0 = words[0]
    b8 = words[1]
    queue = list(words[2:])
    for i in range(34):
        x8 = ((ror64(b8, 8) + b0) & M64) ^ i
        queue.append(x8)
        x8 ^= ror64(b0, 61)
        table.append(x8)
        b0 = x8
        b8 = queue.pop(0)
    padded = _helios_pad(khronos)
    output = bytearray()
    for off in range(0, len(padded), 16):
        chunk = padded[off:off + 16]
        a = struct.unpack_from("<Q", chunk, 0)[0]
        b = struct.unpack_from("<Q", chunk, 8)[0]
        for t in table[:34]:
            b = t ^ ((a + ror64(b, 8)) & M64) & M64
            a = b ^ ror64(a, 61)
        output += struct.pack("<QQ", a, b)
    return base64.b64encode(le32(random) + bytes(output)).decode("ascii")


# ------------------------------------------------------------------- protobuf 编码


def zigzag(value: int) -> int:
    v = value & M64
    sign = M64 if v >> 63 else 0
    return ((v << 1) & M64) ^ sign


def varint(value: int) -> bytes:
    out = bytearray()
    value &= M64
    while value > 127:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def proto_key(tag: int, wire: int) -> bytes:
    return varint((tag << 3) | wire)


def proto_bytes(tag: int, body: bytes) -> bytes:
    if not body:
        return b""
    return proto_key(tag, 2) + varint(len(body)) + body


def proto_string(tag: int, s: str) -> bytes:
    return proto_bytes(tag, s.encode("utf-8"))


def proto_sint(tag: int, value: int) -> bytes:
    return proto_key(tag, 0) + varint(zigzag(value))


def proto_float(tag: int, value: float) -> bytes:
    return proto_key(tag, 5) + struct.pack("<f", value)


# ------------------------------------------------------------------- x-medusa

_MEDUSA_SIGN_KEY = binascii.unhexlify("8ebdfa3806ecc5cee79423e6029ed82540bc2218bb7eaef71cb691f7aa8aa2f5")
_MEDUSA_AES_KEY = binascii.unhexlify("f1593376766ea98d34f31b057a9d5be4")
_MEDUSA_AES_IV = binascii.unhexlify("1fe109a4125283f418de9e051a969e12")
_FIXED1 = binascii.unhexlify("f7e85ffad7d7dc3bd62ac87057cf6118")
_FIXED2 = binascii.unhexlify("4001000000000000")


def _xmxor(data: bytes, key: bytes) -> bytes:
    n = len(data)
    encoded = bytearray(n)
    for i in range(n):
        at = (i * 4) & 28
        d0 = key[at]
        d1 = key[at + 1]
        d2 = (((data[i] << 4) | (data[i] >> 4)) + d0) & 255
        d2 = ((~d2 & 255) ^ d1) & 255
        d2 = ((d2 << 3) | (d2 >> 5)) & 255
        d2 = (d2 + d1) & 255
        d2 ^= d0
        encoded[n - i - 1] = (~d2) & 255
    last = encoded[n - 1] ^ encoded[n - 2]
    first = encoded[0]
    encoded[0] = (((~last & 255)) + first) & 255
    encoded[1] = ((encoded[0] ^ encoded[n - 1] ^ 254) + encoded[1]) & 255
    shifted = ((encoded[1] << 3) | (encoded[1] >> 5)) & 255
    fix2 = ((last - first) & 255) ^ (shifted ^ 2)
    encoded[2] = (encoded[2] + fix2) & 255
    for i in range(n - 4):
        sh = ((encoded[i + 2] << 3) | (encoded[i + 2] >> 5)) & 255
        temp = sh ^ encoded[i + 1] ^ ((i + 3) & 255)
        encoded[i + 3] = ((~temp & 255) + encoded[i + 3]) & 255
    encoded[n - 1] ^= encoded[n - 2]
    total = sum(encoded[1:]) & M
    encoded[0] = ((encoded[0] ^ encoded[1]) + (total & 255)) & 255
    return bytes(encoded)


def _key_hash(sign_key: bytes, random: int) -> Tuple[bytes, bytes]:
    buf = sign_key + le32(random) + sign_key
    digest = sm3_sum(buf)
    d1 = (random >> 16) & 255
    d2 = ((d1 << 11) | (random >> 24)) & M
    d2 ^= d1 >> 5
    d2 ^= d1
    d2 = (~d2) & M
    return digest, le32(d2)


def _device_proto(device_id: str) -> bytes:
    out = b""
    out += proto_sint(1, 1)
    out += proto_sint(2, 2)
    out += proto_string(3, _APP_ID)
    out += proto_string(4, device_id)
    out += proto_string(5, "Ai6svO3PyrwDOUSmO6ZcResxu")
    out += proto_string(6, "!noperm!")
    out += proto_sint(7, -888888)
    out += proto_sint(8, -888888)
    out += proto_sint(9, 3)
    out += proto_sint(10, -888888)
    out += proto_string(11, "!notset!")
    out += proto_string(12, "Asia/Shanghai,8")
    out += proto_string(13, "zh_CN")
    out += proto_sint(14, 4)
    out += proto_float(16, 255.24993896484375)
    out += proto_float(17, 35.58599090576172)
    out += proto_float(18, 3.467449188232422)
    out += proto_float(19, 3.467449188232422)
    out += proto_float(20, 255.1754913330078)
    out += proto_float(21, 42.17544174194336)
    out += proto_string(22, "16")
    out += proto_sint(23, 41)
    out += proto_sint(24, 36)
    out += proto_sint(25, 1728388016635)
    out += proto_sint(26, 1728388016635)
    out += proto_sint(27, 1728388016635)
    out += proto_sint(28, 1728388016637)
    out += proto_sint(29, -1)
    out += proto_string(30, "25053RT47C")
    out += proto_string(31, "Redmi")
    out += proto_string(32, "25053RT47C")
    out += proto_string(33, "25053RT47C")
    out += proto_string(34, "Xiaomi")
    out += proto_string(35, "Redmi")
    out += proto_string(36, "Redmi")
    out += proto_sint(38, 31)
    return out


def assemble_medusa(
    raw_url: str,
    body: bytes,
    has_body: bool,
    khronos: int,
    device_id: str,
    version_name: str,
    entropy: Dict[str, int],
) -> str:
    body_md5 = md5_raw(body) if has_body else bytes(16)
    query_raw = raw_url[raw_url.index("?") + 1:] if "?" in raw_url else ""
    query_sm3 = sm3_sum(query_raw.encode("utf-8"))
    ts = le32(khronos)
    query_body_ts = hash_f13(query_sm3, body_md5, ts, khronos)
    check = ((query_sm3[0] & 63) << 14) | 0x18000001 | ((query_body_ts[0] & 63) << 8)

    nested = proto_sint(1, 111) + proto_sint(2, 10)
    nested += proto_sint(3, 694367)
    nested += proto_sint(5, 586952199)
    nested13 = proto_sint(1, entropy["now_secs"]) + proto_sint(2, -2)
    nested13 += proto_sint(4, 200)
    env = proto_sint(1, entropy["env_launch"]) + proto_sint(2, 146331399)
    env += proto_sint(3, 146331396)
    env += proto_sint(5, 7)
    env += proto_string(6, "v04.06.04.03-bugfix")
    env += proto_sint(7, entropy["env_pid"])
    env += proto_bytes(12, _device_proto(device_id))
    env += proto_bytes(13, nested13)
    env += proto_string(14, version_name)

    qh = query_raw.encode("utf-8") + body_md5 + b"none"
    query_hash = sm3_sum(qh)

    message = proto_bytes(1, _FIXED1)
    message += proto_sint(2, 3)
    message += proto_sint(3, entropy["message_random"])
    message += proto_string(4, _APP_ID)
    message += proto_string(5, device_id)
    message += proto_string(6, _CHANNEL_ID)
    message += proto_string(7, version_name)
    message += proto_string(8, "v04.06.04-ml-android")
    message += proto_sint(9, 67503104)
    message += proto_bytes(10, _FIXED2)
    message += proto_sint(12, khronos)
    message += proto_bytes(13, query_body_ts)
    message += proto_bytes(14, query_sm3[:6])
    message += proto_bytes(15, nested)
    message += proto_string(16, "AXYQOS6n2m60x1fVZHIrH3iol")
    message += proto_sint(17, khronos)
    message += proto_bytes(19, query_hash)
    message += proto_string(20, "none")
    message += proto_sint(21, 312)
    message += proto_bytes(23, env)
    message += proto_string(
        24,
        '{"cmr":16777216,"cmr2":16777216,"un_h":1879194040,"vpn":0,"kd":0,'
        '"fkd":3672518972,"pd":-1872573247,"dyn":"","do":0,"tk":true}',
    )

    digest, seed = _key_hash(_MEDUSA_SIGN_KEY, entropy["random"])
    transformed = bytearray(_FIXED2 + _xmxor(message, digest))
    transformed.reverse()
    for i in range(len(transformed)):
        transformed[i] ^= seed[(~i) & 3]
    packed = bytearray([0x35])
    packed += le32(entropy["packed_random"])
    packed += le32(check)
    packed += transformed
    packed += bytes([(entropy["random"] >> 16) & 255, (entropy["random"] >> 24) & 255])

    encrypted = AesV3(_MEDUSA_AES_KEY, khronos).encrypt(bytes(packed), _MEDUSA_AES_IV)
    version = binascii.unhexlify("03000000f7e85ffad7d7dc3bd62ac87057cf6118")
    prefix = bytearray()
    for i in range(5):
        v = struct.unpack_from("<I", version, i * 4)[0]
        prefix += le32(v ^ khronos)
    out = bytes(prefix)
    out += bytes([entropy["random"] & 255, (entropy["random"] >> 8) & 255, 0, 1])
    out += encrypted
    return base64.b64encode(out).decode("ascii")


# ------------------------------------------------------------------- 请求签名入口


def draw_entropy(now_millis: int) -> Dict[str, int]:
    buf = os.urandom(16)
    n = struct.unpack_from("<Q", buf, 0)[0]
    return {
        "env_launch": 100 + n % 21,
        "env_pid": 10001 + struct.unpack_from("<H", buf, 8)[0] % 2000,
        "now_secs": now_millis // 1000,
        "message_random": struct.unpack_from("<I", buf, 0)[0],
        "random": struct.unpack_from("<I", buf, 4)[0],
        "packed_random": struct.unpack_from("<I", buf, 8)[0],
        "gorgon_random": struct.unpack_from("<H", buf, 12)[0],
        "helios_random": struct.unpack_from("<I", buf, 12)[0],
    }


_UNRESERVED = frozenset(b"-_.!~*'()")


def encode_component(s: str) -> str:
    out = []
    for c in s.encode("utf-8"):
        if 65 <= c <= 90 or 97 <= c <= 122 or 48 <= c <= 57 or c in _UNRESERVED:
            out.append(chr(c))
        else:
            out.append(f"%{c:02X}")
    return "".join(out)


def encode_query(pairs: Sequence[Tuple[str, str]]) -> str:
    return "&".join(
        encode_component(k) + "=" + encode_component(v) for k, v in pairs
    )


def sign_request(
    path: str,
    pairs: Sequence[Tuple[str, str]],
    now_millis: int,
    device_id: str,
    version_name: str,
    body: Optional[bytes] = None,
    entropy: Optional[Dict[str, int]] = None,
) -> Tuple[str, Dict[str, str]]:
    """构造已签名的查询串与签名头。返回 (query, headers)。"""
    ent = dict(entropy) if entropy else draw_entropy(now_millis)
    has_body = body is not None
    body_md5 = md5_raw(body) if has_body else bytes(16)
    base = now_millis & M64
    query = ""
    ticket = base
    khronos = 0
    for offset in range(32):
        ticket = base + offset
        khronos = (ticket // 1000) & M
        with_ticket = list(pairs) + [
            ("ts", str(khronos)),
            ("_rticket", str(ticket)),
        ]
        query = encode_query(with_ticket)
        sum3 = sm3_sum(query.encode("utf-8"))
        if branch_of(sum3, body_md5, le32(khronos)) != 1:
            break
    if not ent.get("now_secs"):
        ent["now_secs"] = khronos
    raw_url = "https://reading.snssdk.com" + path + "?" + query
    headers = {
        "Accept": "application/json; charset=utf-8,application/x-protobuf",
        "x-xs-from-web": "0",
        "x-ss-req-ticket": str(ticket),
        "x-tt-request-tag": "t=0;n=0",
        "sdk-version": "2",
        "passport-sdk-version": "50561",
        "x-vc-bdturing-sdk-version": "3.7.2.cn",
        "x-khronos": str(khronos),
        "x-ladon": base64.b64encode(be32(khronos)).decode("ascii"),
        "x-argus": base64.b64encode(le32(khronos)).decode("ascii"),
        "x-gorgon": x_gorgon(query, body, has_body, khronos, ent["gorgon_random"]),
        "x-helios": assemble_helios(khronos, ent["helios_random"]),
        "x-medusa": assemble_medusa(
            raw_url, body if has_body else b"", has_body, khronos, device_id, version_name, ent
        ),
        "x-tt-dt": "",
    }
    if has_body:
        headers["Content-Type"] = "application/json; charset=UTF-8"
        headers["x-ss-stub"] = md5_raw(body).hex().upper()
    return query, headers


# ------------------------------------------------------------------- 播放签名
#
# 服务端从 2026-11-10 起在 /novel/player/video_model/v1/ 上校验 x-argus 与
# x-ladon：仍是四字节时间戳占位时只回 HTTP 200 + 空 body，而搜索和剧集详情
# 继续接受占位头。这里补公开的 Argus 551 信封（protobuf bean → Simon 64/128
# → 掩码翻转帧 → AES-128-CBC）与 34 轮 Ladon。
#
# 2026-11-23 起该路径的要求再次翻转：x-medusa 必须带（且必须是 v04.10.03 的
# 设备布局），删掉 medusa 会稳定复现空 body；同时 x-helios 也要换 v04.10.03
# 版本（2026-11-26 本地实网对照，带 medusa 19046 字节 / 不带 0 字节）。
#
# 算法对应 beilunyang/openhongguo internal/protocol/sign/playback.go。

_PLAYBACK_LICENSE_ID = "1611921764"
_ARGUS_SIGN_KEY = binascii.unhexlify(
    "fc78e0a9657a0c748ce51559903ccf03510e51d3cff232d71343e88a321c5304"
)
_ARGUS_AES_KEY = binascii.unhexlify("d31e3718288a1027baab59f146a09a9c")
_ARGUS_AES_IV = binascii.unhexlify("ea180a0336ed352fcd24e4d50018ae54")
_ARGUS_MASK = binascii.unhexlify("f2f7fcfff2f7fcff")
_ARGUS_TAIL = binascii.unhexlify("eafb2cfe8568519154")


def rol64(value: int, count: int) -> int:
    n = count & 63
    if n == 0:
        return value & M64
    return ((value << n) | (value >> (64 - n))) & M64


def _rand_u32() -> int:
    return struct.unpack("<I", os.urandom(4))[0]


def _pkcs7(data: bytes) -> bytes:
    pad = 16 - len(data) % 16
    return data + bytes([pad]) * pad


def _pb_varint(tag: int, value: int) -> bytes:
    return proto_key(tag, 0) + varint(value & M64)


def _pb_bytes(tag: int, body: bytes) -> bytes:
    return proto_key(tag, 2) + varint(len(body)) + body


def _pb_string(tag: int, text: str) -> bytes:
    return _pb_bytes(tag, text.encode("utf-8"))


def _simon_keys() -> List[int]:
    keys = [struct.unpack_from("<Q", _ARGUS_SIGN_KEY, i * 8)[0] for i in range(4)]
    z = 0x3DC94C3A046D678B
    for i in range(4, 72):
        x = ror64(keys[i - 1], 3) ^ keys[i - 3]
        x ^= ror64(x, 1)
        keys.append((~keys[i - 4] ^ x ^ ((z >> ((i - 4) % 62)) & 1) ^ 3) & M64)
    return keys


def _simon_encrypt(plain: bytearray) -> None:
    keys = _simon_keys()
    for at in range(0, len(plain), 16):
        a = struct.unpack_from("<Q", plain, at)[0]
        b = struct.unpack_from("<Q", plain, at + 8)[0]
        for round_key in keys:
            a, b = b, (a ^ (rol64(b, 1) & rol64(b, 8)) ^ rol64(b, 2) ^ round_key) & M64
        struct.pack_into("<Q", plain, at, a)
        struct.pack_into("<Q", plain, at + 8, b)


def _query_values(query: str) -> Dict[str, str]:
    return dict(parse_qsl(query, keep_blank_values=True))


def argus_header(
    query: str,
    body_md5: bytes,
    ts: int,
    nonce: int,
    aid: str,
    device_id: str,
    install_id: str,
) -> str:
    """构造 x-argus：Argus 551 信封，绑定实际发送的 query 与 body。"""
    body_hash = sm3_sum(body_md5)
    query_hash = sm3_sum(query.encode("utf-8") if query else bytes(16))
    values = _query_values(query)

    counters = (
        _pb_varint(1, 1)
        + _pb_varint(2, 1)
        + _pb_varint(3, 1)
        + _pb_varint(7, 0xC792ECCC)
    )
    device = _pb_string(1, "NX551J") + _pb_varint(2, 8196) + _pb_varint(4, 0x80E0D800)
    bean = b"".join(
        (
            _pb_varint(1, 1077940818),
            _pb_varint(2, 2),
            _pb_varint(3, nonce),
            _pb_string(4, aid),
            _pb_string(5, device_id),
            _pb_string(6, _PLAYBACK_LICENSE_ID),
            _pb_string(7, values.get("version_name", "")),
            _pb_string(8, "v04.04.05-ov-android"),
            _pb_varint(9, 134744640),
            _pb_bytes(10, bytes(8)),
            _pb_varint(11, 0),
            _pb_varint(12, (ts << 1) & M),
            _pb_bytes(13, body_hash[:6]),
            _pb_bytes(14, query_hash[:6]),
            _pb_bytes(15, counters),
            _pb_string(16, install_id),
            _pb_string(20, "none"),
            _pb_varint(21, 738),
            _pb_bytes(23, device),
            _pb_varint(25, 2),
        )
    )

    plain = bytearray(_pkcs7(bean))
    _simon_encrypt(plain)

    frame = bytearray(_ARGUS_MASK + plain + _ARGUS_TAIL)
    for i in range(len(_ARGUS_MASK), len(frame)):
        frame[i] ^= _ARGUS_MASK[i % len(_ARGUS_MASK)]
    frame.reverse()
    padded = _pkcs7(bytes(frame) + b"ao")

    encryptor = Cipher(algorithms.AES(_ARGUS_AES_KEY), modes.CBC(_ARGUS_AES_IV)).encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(b"\xf2\x81" + encrypted).decode("ascii")


def ladon_header(ts: int, nonce: int, aid: str) -> str:
    """构造 x-ladon：34 轮 ARX，密钥为 md5(LE32(nonce) + aid)。"""
    seed = le32(nonce)
    hex_key = md5_raw(seed + aid.encode("utf-8")).hex().encode("ascii")

    keys: List[int] = []
    current = struct.unpack_from("<Q", hex_key, 0)[0]
    pending = [struct.unpack_from("<Q", hex_key, off)[0] for off in (8, 16, 24)]
    for i in range(34):
        keys.append(current)
        x = ((ror64(pending[0], 8) + current) & M64) ^ i
        pending = [pending[1], pending[2], x]
        current = x ^ rol64(current, 3)

    plain = bytearray(_pkcs7(f"{ts}-{_PLAYBACK_LICENSE_ID}-{aid}".encode("ascii")))
    for at in range(0, len(plain), 16):
        a = struct.unpack_from("<Q", plain, at)[0]
        b = struct.unpack_from("<Q", plain, at + 8)[0]
        for round_key in keys:
            b = (round_key ^ ((a + ror64(b, 8)) & M64)) & M64
            a = (b ^ rol64(a, 3)) & M64
        struct.pack_into("<Q", plain, at, a)
        struct.pack_into("<Q", plain, at + 8, b)
    return base64.b64encode(seed + bytes(plain)).decode("ascii")


def sign_playback(
    path: str,
    pairs: Sequence[Tuple[str, str]],
    now_millis: int,
    device_id: str,
    version_name: str,
    body: Optional[bytes] = None,
    entropy: Optional[Dict[str, int]] = None,
) -> Tuple[str, Dict[str, str]]:
    """旧播放路径的签名：551 信封 Argus/Ladon + v04.10.03 的 helios/medusa。

    ``_rticket`` 逐毫秒步进，直到请求命中本包实现的 medusa 字段 13 变体；
    返回的 query 依次追加 ``ts`` 与 ``_rticket``。
    """
    ent = dict(entropy) if entropy else draw_entropy(now_millis)
    has_body = body is not None
    body_md5 = md5_raw(body) if has_body else bytes(16)
    base = now_millis & M64
    query = ""
    ticket = base
    ts = 0
    inp: Optional[Dict[str, Any]] = None
    for offset in range(1024):
        ticket = base + offset
        ts = (ticket // 1000) & M
        with_ticket = list(pairs) + [("ts", str(ts)), ("_rticket", str(ticket))]
        query = encode_query(with_ticket)
        inp = _new_medusa_v5_input(query, body, ts)
        if inp is not None:
            break
    if inp is None:
        raise ValueError("playback medusa branch unavailable")
    if not ent.get("now_secs"):
        ent["now_secs"] = ts
    values = _query_values(query)
    aid = values.get("aid") or "1967"
    ident = values.get("device_id", "") or device_id
    env = _request_medusa_env(query, ident)
    rnd = {
        "message": ent["message_random"] & 0x7FFFFFFF,
        "key": ent["random"] & 0x7FFFFFFF,
        "packed": ent["packed_random"] & 0x7FFFFFFF,
    }
    headers = {
        "Accept": "application/json; charset=utf-8,application/x-protobuf",
        "x-xs-from-web": "0",
        "x-ss-req-ticket": str(ticket),
        "x-tt-request-tag": "t=0;n=0",
        "sdk-version": "2",
        "passport-sdk-version": "50561",
        "x-vc-bdturing-sdk-version": "3.7.2.cn",
        "x-khronos": str(ts),
        "x-argus": argus_header(
            query, body_md5, ts, _rand_u32(), aid, ident, values.get("iid", "")
        ),
        "x-ladon": ladon_header(ts, _rand_u32(), aid),
        "x-gorgon": x_gorgon(
            query, body, has_body, ts, ent["gorgon_random"], _medusa_flags(env)
        ),
        "x-helios": helios_v5(ts, ent["helios_random"]),
        "x-medusa": _seal_medusa_v5(
            _medusa_v5_message(inp, ident, env, rnd), inp, rnd, _medusa_flags(env)
        ),
        "x-tt-dt": "",
    }
    if has_body:
        headers["Content-Type"] = "application/json; charset=UTF-8"
        headers["x-ss-stub"] = body_md5.hex().upper()
    return query, headers


# ------------------------------------------------------------------- 播放协议 V5
#
# 服务端从 2026-11-23 起对带模拟器状态值（x-medusa 消息字段 21 = 377）的播放
# 签名只回 HTTP 200 + 空 body，换设备也不能恢复；播放也已改到 7.4.3.32 客户端的
# /novel/player/multi_video_model/player/v1。这里按 beilunyang/openhongguo 0.4.1
# 移植 v04.10.03 签名库：字段 13 的 16 个变体只实现 5 / 12，_rticket 逐毫秒调整到
# 命中其中之一；设备环境按真机布局上报（状态 369）。
#
# 测试向量放在 tests/fixtures/hongguo_sign/，取自同一项目（Apache-2.0）用
# unidbg 调用 App 自带签名库得到的输出。

_PLAYBACK_V5_PATH = "/novel/player/multi_video_model/player/v1"
_PLAYBACK_V5_VERSION_NAME = "7.4.3.32"
_PLAYBACK_V5_VERSION_CODE = 74332
_PLAYBACK_V5_LICENSE = "646637794"
_PLAYBACK_V5_SDK_VERSION = "v04.10.03-ml-android"
_PLAYBACK_V5_SDK_CODE = 0x040A0300
_PLAYBACK_V5_ENV_VERSION = "v04.10.03.04-bugfix"
_PLAYBACK_V5_MAGIC = binascii.unhexlify("2d4b4fca49750d433fb5ae2c226dcc56")
_PLAYBACK_V5_SIGN_KEY = binascii.unhexlify(
    "b23c2a470a20d105dc3f8c4438f8272ed46d6c89ffdcdedd5108698d26e9489d"
)
_PLAYBACK_V5_SBOX = binascii.unhexlify(
    "53290fe9e51f316f90f74a7e034d367784ab49237cd0135cdc632c322fd3be0e2624a417ecd9151a7ff64f60730a87f9"
    "445ec6ada2f865d22b696c4188f24c0df37b75510b939f6bc2fe6883e68bc8c722181ba0bdb08c9871b50c9a16b46eea"
    "8eed20ba4b8a14e0fcf1468dbbef05a93e5a9d7dcf06898635c1fd99f5de287a80c594daaab19b6279fbd75070cb52eb"
    "2555c456e39e7839853874e2f0013ac0b64742d8ca10e4b79c955de8b843ce4ed464a6a72ed508091c92e7b3eedd1e1d"
    "d12afac321618fa3d65f9167c982f43d66a53c6a1997585b346dbf9672ff37cdbc073b2dae11453304df00815476b2a1"
    "3fccdb30b957a8acafe127400248591238922563e36406d37a24100b7902a028044e218453c2a399199c9d13dc40c55b"
    "a67e502273850ebdc1a2e2188b8f2d9e3cb909b8c46a2a9f4a6dd93007eafa65b7b3a881aa908cc74f0ad76bbbb58617"
    "c37012ca05a469fd44e62eecf1e4272ce860c0ae5eadf99b20d8f0234174006f3f110d7657d01645d4eff8f71471cbfe"
    "1cb2f52648727bf3c9de55153e031b4d61757db63dbf7782eeafe9018a8891362fb14759ac32bab03b349aeb5a377c51"
    "56be4c8dfbe13a684bda39cf836697c894545fe0f2491acea9fc6252f4ff1e0fe72bd2df6e67a7f635e5bcc6d1a5dd95"
    "1d89960887a18eb40c785cdb1f80ed42299333ab98cdd67f316cd54346585dccd759fb722789b08807cc0fda293f7e5e"
    "1819bb0353517020b31d3d00374952bea2c421e862040a9ec892a05b266b7a0d0cc316f483b81af39715657ffe32ad8d"
    "e0c13077646035236ee5363e5f900e9a7cf850a81cd9960b6df73317226f99eaa6fff15cec34acb98246639b918ab285"
    "1466a7cdfc4ad1b52c2ae95a58d3734e47ddd5b7560193f644ef9c408b7dee39b4d6aabf4de761e3252d4c7ba3843187"
    "745d55e6a5db05d42b45caed43c0c5d0b64bfa9d94a4a9d8f2f0e1a108dcfd288fd2bc1fc7bd675412138169cb092498"
    "75ba3b68cfb11180afae104fc9789571c6dfce02413886796ae21e3c488cc21b9f423a066c2eabf98e2fdeeb5776e4f5"
    "d09a515ba58cbbab3e37b09fd4f6d9244df80512e84cd7956be301cf64f1429d58577cc241f3a2c655144f81aaf95a4e"
    "108da894b38970561ae9002619fbbac91fa922ed202bfc62cb08e0de2a7f3631435f8b47c8a3c563b4db4071ce74c46d"
    "a6fa696a9e282d1e825d663b93bfd56c48dce1884bb10fccea063929f746443fd830a4232e53da21a1f2d1bdfebc3a02"
    "c10a1b8ad31d04fd616590d272ac737e98eb33af60528716bee78ec0ee8699031177277d9cff32542c67caf5f4459168"
    "1335ae0e178f3409a7803db83892dde5b9b7f0c750e24aef077badd678a09b850b84ec1597e4963cb5e675df1c0d6fb6"
    "18496ecd76c35c798325590c2fb27a5e"
)

_F13_V5_SUPPORTED = (5, 12)
_F13_V5_IV = (0x79E0F2FB, 0xC8B52570, 0xEBC2F8CD, 0x7C104D93)
_F13_V5_FINAL = (0x19BE4866, 0xE85986B4, 0xE19B326E, 0x71D1D7D4)
_F13_V5_PAD = (0x84, 0x96, 0x77, 0x9D, 0xD4, 0x15, 0x0B, 0xF8)
_F13_V5_K = (
    0xA7AEFE20, 0x7149F1D6, 0x47E4CA07, 0xE9B58F67, 0x93B924DE, 0xC614D0F5, 0x38AFE0EF, 0xB2BBAD73,
    0xE24444C3, 0x9D3AEC9B, 0xDF7B37E4, 0xD8B16D40, 0xF8AC31B8, 0x76B9A90B, 0x31D833EE, 0x953FCE64,
    0x6A6B2B48, 0x8C138276, 0x6D24A010, 0x18DA124B, 0xBBEB82EE, 0x39F7EA56, 0x149F4FE1, 0x229946BC,
    0x0327F309, 0xF4F50E66, 0x62D569AA, 0x78419F92, 0x4DB088A7, 0x7430A018, 0xF31D88F4, 0x2F4ED651,
    0x9B13FE59, 0x45C5910D, 0x374BF0EC, 0xD5A5B69E, 0xEFACEB16, 0x714F4811, 0x4C98233B, 0xC9E6E7B1,
    0xD0623B3F, 0xDF5E4F6F, 0xCCB31244, 0xADDAB856, 0x6FAF9C9E, 0x62804E10, 0x6FA7E29D, 0x7E429D51,
    0xCDB31E01, 0xB339E419, 0xE497A8A3, 0xEBECA6BC, 0x1746CD57, 0xFBF4F54A, 0xD5EA2A8B, 0xB4F02ED2,
    0x0512B192, 0xEFAD4D29, 0xD59BEC05, 0x2A1436E2, 0xFAEA73C1, 0x1EBDBaE8, 0x8FF257BD, 0x2D59351D,
)
_F13_V5_ORDER = (
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
    0, 10, 5, 14, 3, 4, 15, 13, 6, 1, 12, 8, 9, 7, 11, 2,
    8, 10, 3, 1, 14, 3, 7, 2, 5, 0, 13, 9, 11, 4, 15, 12,
    8, 9, 15, 10, 2, 6, 5, 13, 13, 1, 7, 3, 11, 14, 4, 12,
)
_F13_V5_SHIFT = (
    7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
    5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
    4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
    6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
)


def _ror8(value: int, count: int) -> int:
    n = count & 7
    if n == 0:
        return value & 255
    return ((value >> n) | (value << (8 - n))) & 255


def f13_v5_variant(query_sm3: bytes, body_md5: bytes, ts: int) -> int:
    iv = get_iv(get_iv(get_iv(0x20230928, query_sm3), body_md5), le32(ts))
    return iv & 15


def _f13_v5_tail(head: bytes) -> bytes:
    h = 0x20220420
    for i, cb in enumerate(head[:8]):
        if i % 2 == 0:
            h = (((h << 7) & M) ^ cb ^ (h >> 3) ^ h) & M
        else:
            h = (~((((h << 11) & M) | cb) ^ (h >> 5) ^ h)) & M
    out = bytearray(le32(h))
    out[0] &= 0xDB
    out[3] ^= 1
    return bytes(out)


def _f13_v5_head_md5(query_sm3: bytes, body_md5: bytes, ts: int) -> bytes:
    data = query_sm3 + body_md5 + le32(ts)

    def word(at: int) -> int:
        return struct.unpack_from("<I", data, at)[0]

    pad = bytes(_ror8(b, (ts - 1) & 7) for b in _F13_V5_PAD)
    m = (
        word(36), word(32), struct.unpack_from("<I", pad, 0)[0], word(24),
        word(40), word(28), struct.unpack_from("<I", pad, 4)[0], word(44),
        word(0), word(4), word(8), 0x1A0,
        word(48), word(16), word(20), word(12),
    )
    iv = [ror32(v, (ts + 2) & 31) for v in _F13_V5_IV]
    a, b, c, d = iv
    for i in range(64):
        phase = i // 16
        if phase == 0:
            f = d ^ (b & (c ^ d))
        elif phase == 1:
            f = c ^ (d & (b ^ c))
        elif phase == 2:
            f = b ^ c ^ d
        else:
            f = c ^ (b | (~d & M))
        k = ror32(_F13_V5_K[i], (ts + 3 + phase) & 31)
        x = (a + f + m[_F13_V5_ORDER[i]] + k) & M
        a, b, c, d = d, (b + rol32(x, _F13_V5_SHIFT[i])) & M, b, c
    out = bytearray()
    for i, v in enumerate((a, b, c, d)):
        out += le32((((iv[i] + v) & M) ^ ror32(_F13_V5_FINAL[i], (ts + 8) & 31)) & M)
    return bytes(out)


def _f13_v5_head_sha(query_sm3: bytes, body_md5: bytes, ts: int) -> bytes:
    seed = 0x9D4A97C2
    count = (seed + ts) & M
    table = [ror32(v, (count + 1) & 31) for v in _BRANCH0_TT]
    pad = bytes(
        ((v | (v << 8)) >> ((count + 2) & 7)) & 255 for v in (0xFA, 0x45, 0x61, 0xD7)
    )
    data = query_sm3 + body_md5 + le32(ts) + pad + b"\x00\x00\x00\x00\x00\x00\x01\xa0"
    words = _expand_words(data)
    initial = [ror32(v, count & 31) for v in _BRANCH0_INIT]
    state = _mix_rounds(
        list(initial), (96, 1, 3, 4, 0, 6, 5, 2, 0, 7, 7), words, table, seed
    )
    result = b"".join(struct.pack(">I", (v + initial[i]) & M) for i, v in enumerate(state))
    return bytes(result[i] ^ result[i + 16] for i in range(16))


def f13_v5(query_sm3: bytes, body_md5: bytes, ts: int) -> Optional[bytes]:
    """SDK 字段 13 的摘要；所属变体未实现时返回 None，调用方换 _rticket 重试。"""
    variant = f13_v5_variant(query_sm3, body_md5, ts)
    if variant == 5:
        head = _f13_v5_head_md5(query_sm3, body_md5, ts)
    elif variant == 12:
        head = _f13_v5_head_sha(query_sm3, body_md5, ts)
    else:
        return None
    return head + _f13_v5_tail(head)


_PLAYBACK_V5_CON2 = ((2, 0, 3, 1), (1, 3, 2, 0), (3, 2, 1, 0), (2, 3, 1, 0))
_PLAYBACK_V5_AES_ORDER = (
    (0, 9, 14, 15, 4, 13, 2, 7, 8, 1, 6, 3, 12, 5, 10, 11),
    (0, 9, 14, 11, 4, 13, 2, 3, 8, 1, 6, 15, 12, 5, 10, 7),
    (0, 9, 14, 3, 4, 13, 2, 15, 8, 1, 6, 11, 12, 5, 10, 7),
    (0, 9, 14, 15, 4, 13, 2, 3, 8, 1, 6, 11, 12, 5, 10, 7),
)
_PLAYBACK_V5_AES_INIT = (0xBBB5DE72, 0xD4638D5B, 0x92A5F73B, 0x89F8A1C9)


def encrypt_playback_v5(data: bytes, key: bytes, iv: bytes, ts: int) -> bytes:
    word = ts & 3
    cipher = AesV3(
        key,
        word,
        box=_PLAYBACK_V5_SBOX[word * 256:(word + 1) * 256],
        con2=_PLAYBACK_V5_CON2[word],
        order=_PLAYBACK_V5_AES_ORDER[word],
        init=_PLAYBACK_V5_AES_INIT[word],
    )
    wire = (6, 5, 3, 4, 2, 7, 1, 0)
    compact = (1, 7, 3, 6, 2, 0, 4, 5)
    plain = bytearray(32)
    for i in range(31):
        for j in range(8):
            at = i * 8 + j
            if at < len(data):
                plain[i] |= ((data[at] >> wire[j]) & 1) << compact[j]
    plain[31] = 1
    first = cipher._block(bytes(plain[i] ^ iv[i] for i in range(16)))
    bits = first + cipher._block(bytes(plain[16 + i] ^ first[i] for i in range(16)))
    out = bytearray(data)
    for i in range(31):
        for j in range(8):
            at = i * 8 + j
            if at < len(out):
                out[at] = (out[at] & ~(1 << wire[j])) | (((bits[i] >> compact[j]) & 1) << wire[j])
    return bytes([bits[31]]) + bytes(out)


def helios_v5(ts: int, random: int) -> str:
    """x-helios：v04.10.03 的 34 轮 ARX 扩散，随机数明文放在前 4 字节。"""
    digest = md5_raw(le32(random) + _APP_ID.encode("ascii"))
    ascii_hex = digest.hex().encode("ascii")
    words = [struct.unpack_from("<Q", ascii_hex, i * 8)[0] for i in range(4)]
    table = [words[0]]
    b0, b8 = words[0], words[1]
    queue = list(words[2:])
    for i in range(34):
        x8 = (((ror64(b8, 8) + b0) & M64) ^ i) & M64
        queue.append(x8)
        x8 ^= ror64(b0, 61)
        table.append(x8)
        b0, b8 = x8, queue.pop(0)
    text = f"{ts}-{_PLAYBACK_V5_LICENSE}-{_APP_ID}".encode("ascii")
    pad = 16 - len(text) % 16
    text += bytes([pad]) * pad
    out = bytearray(le32(random))
    for at in range(0, len(text), 16):
        a = struct.unpack_from("<Q", text, at)[0]
        b = struct.unpack_from("<Q", text, at + 8)[0]
        for k in table[:34]:
            b = (k ^ ((a + ror64(b, 8)) & M64)) & M64
            a = b ^ ror64(a, 61)
        out += struct.pack("<QQ", a, b)
    return base64.b64encode(bytes(out)).decode("ascii")


# x-medusa：v04.10.03 的消息结构。设备环境有「真机」和「模拟器」两种布局；
# 服务端只接受真机状态值（369），所以默认按 query 里的机型生成真机环境。

_MEDUSA_V5_VERSION = 5
_MEDUSA_V5_PACKED_HEAD = 0xCA
_MEDUSA_V5_STATUS_DEVICE = 369
_MEDUSA_V5_STATUS_EMULATOR = 377
_MEDUSA_V5_FLAGS_DEVICE = bytes((0x04, 0x05, 0, 0, 0, 0, 0, 0))
_MEDUSA_V5_FLAGS_EMULATOR = bytes((0x08, 0, 0, 0, 0, 0, 0, 0))
_MEDUSA_V5_UNSET = 694367
_MEDUSA_V5_NOT_SET = "!notset!"
_MEDUSA_V5_UNSET_INT = -999999
_MEDUSA_V5_NO_PERM = "!noperm!"
_MEDUSA_V5_NO_PERM_INT = -888888
# 抓包当天（2026-11-23 13:33 UTC）往前推；装机时间在之前 20 天内按设备 id 散布。
_MEDUSA_INSTALL_ANCHOR = 1795440816000

_MEDUSA_LOCK = threading.Lock()
_MEDUSA_PROCESS_ENV: Optional[Dict[str, Any]] = None
_MEDUSA_COUNTER = 0


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _medusa_process_env() -> Dict[str, Any]:
    """进程级设备环境：PID/PPID 与启动时间只取一次，同一进程内保持一致。"""
    global _MEDUSA_PROCESS_ENV
    with _MEDUSA_LOCK:
        if _MEDUSA_PROCESS_ENV is None:
            ns = time.time_ns()
            _MEDUSA_PROCESS_ENV = {
                "pid": 3000 + ns % 25000,
                "ppid": 500 + (ns // 25000) % 700,
                "launch_ms": int(time.time() * 1000),
                "clock18": 766353820,
                "clock19": 16,
                "clock20": -1072050540,
                "channel": "xiaomi_8662_64",
                "un_h": 2398682137,
                "sts": 27,
                "fkd": 1963693275,
                "pd": 1442983616,
                "lp": "2|520830913092|521433182354|2078052786776|1081701896",
                "fl": "0|0|2523408538|2586339478|997724116|0|0|0|0|606600138",
                "status": _MEDUSA_V5_STATUS_DEVICE,
                "device": None,
            }
        return dict(_MEDUSA_PROCESS_ENV)


def _next_medusa_count() -> int:
    global _MEDUSA_COUNTER
    with _MEDUSA_LOCK:
        if _MEDUSA_COUNTER == 0:
            _MEDUSA_COUNTER = 20 + time.time_ns() % 100
        _MEDUSA_COUNTER += 1
        return _MEDUSA_COUNTER


def medusa_device_of(query: str, device_id: str) -> Optional[Dict[str, Any]]:
    """从签名 query 读出这次上报的机型；存储/内存/装机时间按设备 id 稳定派生。"""
    values = _query_values(query)
    model = values.get("device_type", "")
    if not model:
        return None
    digest = hashlib.sha256(b"medusa-device\x00" + device_id.encode("utf-8")).digest()

    def pick(index: int, n: int) -> int:
        return struct.unpack_from("<I", digest, index * 4)[0] % n

    storage = _f32([106.83, 108.57, 229.36, 233.91, 487.62][pick(0, 5)] + _f32(pick(1, 400) / 1000))
    memory = _f32([5.37, 7.42, 11.18, 15.07][pick(2, 4)] + _f32(pick(3, 90) / 1000))
    free = _f32(0.25 + _f32(pick(5, 500) / 1000))
    return {
        "app_version": values.get("version_name", ""),
        "model": model,
        "brand": values.get("device_brand", ""),
        "os_version": values.get("os_version", ""),
        "install_ms": _MEDUSA_INSTALL_ANCHOR - 86400000 - pick(4, 20 * 86400000),
        "storage_gb": storage,
        "storage_free_gb": _f32(storage * free),
        "memory_gb": memory,
        "memory_free_gb": _f32(0.35 + _f32(pick(6, 900) / 1000)),
    }


def _request_medusa_env(query: str, device_id: str) -> Dict[str, Any]:
    env = _medusa_process_env()
    env["device"] = medusa_device_of(query, device_id)
    return env


def _medusa_flags(env: Dict[str, Any]) -> bytes:
    return _MEDUSA_V5_FLAGS_DEVICE if env["device"] else _MEDUSA_V5_FLAGS_EMULATOR


def _proto_empty(tag: int) -> bytes:
    return proto_key(tag, 2) + b"\x00"


def _medusa_v5_device(device_id: str, env: Dict[str, Any]) -> bytes:
    """环境字段 12 的模拟器布局：取不到的字段写 SDK 的占位值。"""
    out = proto_sint(1, 1) + proto_string(3, _APP_ID) + proto_string(4, device_id)
    for tag in range(5, 41):
        if tag in (2, 39):
            continue
        if tag in (5, 6) or 11 <= tag <= 13 or tag == 15 or tag == 22 or 30 <= tag <= 37:
            out += proto_string(tag, _MEDUSA_V5_NOT_SET)
        elif 7 <= tag <= 10 or tag in (14, 29, 38) or 23 <= tag <= 25 or tag == 27:
            out += proto_sint(tag, _MEDUSA_V5_UNSET_INT)
        elif 16 <= tag <= 21:
            out += proto_float(tag, float(_MEDUSA_V5_UNSET_INT))
        elif tag in (26, 28, 40):
            out += proto_sint(tag, env["launch_ms"])
    return out


def _medusa_v5_device_block(device_id: str, env: Dict[str, Any], now_ms: int) -> bytes:
    """环境字段 12 的真机布局（取自 7.4.5.32 客户端解码）。"""
    d = env["device"]

    def text(tag: int, value: str) -> bytes:
        return proto_string(tag, value or _MEDUSA_V5_NOT_SET)

    return (
        proto_sint(1, 1)
        + proto_string(3, _APP_ID)
        + proto_string(4, device_id)
        + proto_string(5, _MEDUSA_V5_NOT_SET)
        + proto_string(6, _MEDUSA_V5_NO_PERM)
        + proto_sint(7, _MEDUSA_V5_NO_PERM_INT)
        + proto_sint(8, _MEDUSA_V5_NO_PERM_INT)
        + proto_sint(9, 2)
        + proto_sint(10, _MEDUSA_V5_NO_PERM_INT)
        + proto_string(11, _MEDUSA_V5_NOT_SET)
        + proto_string(12, "Asia/Shanghai,8")
        + proto_string(13, "zh_CN")
        + proto_sint(14, 8)
        + proto_float(16, d["storage_gb"])
        + proto_float(17, d["storage_free_gb"])
        + proto_float(18, d["memory_gb"])
        + proto_float(19, d["memory_free_gb"])
        + proto_float(20, _f32(d["storage_gb"] * 2))
        + proto_float(21, _f32(d["storage_free_gb"] * 2))
        + text(22, d["os_version"])
        + proto_sint(23, 60)
        + proto_sint(24, 10)
        + proto_sint(25, d["install_ms"])
        + proto_sint(26, env["launch_ms"] + 540)
        + proto_sint(27, d["install_ms"])
        + proto_sint(28, now_ms)
        + proto_sint(29, 1)
        + text(30, d["model"])
        + text(31, d["brand"])
        + proto_string(32, _MEDUSA_V5_NOT_SET)
        + proto_string(33, _MEDUSA_V5_NOT_SET)
        + proto_string(34, _MEDUSA_V5_NOT_SET)
        + text(35, d["brand"])
        + proto_string(36, _MEDUSA_V5_NOT_SET)
        + proto_sint(38, 3)
        + proto_sint(40, env["launch_ms"])
    )


def _medusa_v5_env(ts: int, device_id: str, env: Dict[str, Any], rnd: Dict[str, int]) -> bytes:
    common = (
        proto_sint(18, ts + env["clock18"])
        + proto_sint(19, ts + env["clock19"])
        + proto_sint(20, ts + env["clock20"])
    )
    device = env["device"]
    if device:
        uptime = max(1, ts - env["launch_ms"] // 1000)
        return (
            proto_sint(1, uptime)
            + proto_string(6, _PLAYBACK_V5_ENV_VERSION)
            + proto_sint(7, env["pid"])
            + proto_string(8, env["channel"])
            + proto_bytes(12, _medusa_v5_device_block(device_id, env, ts * 1000 + rnd["message"] % 1000))
            + _proto_empty(13)
            + proto_string(14, device["app_version"] or _MEDUSA_V5_NOT_SET)
            + proto_sint(15, env["ppid"])
            + common
        )
    return (
        proto_string(6, _PLAYBACK_V5_ENV_VERSION)
        + proto_sint(7, env["pid"])
        + proto_string(8, env["channel"])
        + proto_bytes(12, _medusa_v5_device(device_id, env))
        + _proto_empty(13)
        + proto_string(14, _MEDUSA_V5_NOT_SET)
        + proto_sint(15, env["ppid"])
        + common
    )


def _medusa_v5_json(env: Dict[str, Any]) -> str:
    return (
        '{"cmr":16777216,"cmr2":16777216,"un_h":%d,"vpn":0,"sts":%d,"kd":0,'
        '"fkd":%d,"pd":%d,"lp":%s,"fl":%s,"dyn":"","do":0,"tk":true}'
        % (
            env["un_h"],
            env["sts"],
            env["fkd"],
            env["pd"],
            json.dumps(env["lp"]),
            json.dumps(env["fl"]),
        )
    )


def _medusa_v5_message(
    inp: Dict[str, Any], device_id: str, env: Dict[str, Any], rnd: Dict[str, int]
) -> bytes:
    ts = inp["ts"]
    device = env["device"]
    counters = (
        proto_sint(1, _MEDUSA_V5_UNSET)
        + proto_sint(2, _MEDUSA_V5_UNSET)
        + proto_sint(3, _MEDUSA_V5_UNSET)
        + proto_sint(5, _MEDUSA_V5_UNSET)
    )
    app_version = b""
    if device:
        counters = (
            proto_sint(1, _next_medusa_count())
            + proto_sint(2, 5)
            + proto_sint(3, _MEDUSA_V5_UNSET)
            + proto_sint(5, _MEDUSA_V5_UNSET)
        )
        app_version = proto_string(7, device["app_version"])
    return (
        proto_bytes(1, _PLAYBACK_V5_MAGIC)
        + proto_sint(2, _MEDUSA_V5_VERSION)
        + proto_sint(3, rnd["message"])
        + proto_string(4, _APP_ID)
        + proto_string(5, device_id)
        + proto_string(6, _PLAYBACK_V5_LICENSE)
        + app_version
        + proto_string(8, _PLAYBACK_V5_SDK_VERSION)
        + proto_sint(9, _PLAYBACK_V5_SDK_CODE)
        + proto_bytes(10, _medusa_flags(env))
        + proto_sint(12, ts)
        + proto_bytes(13, inp["digest"])
        + proto_bytes(14, inp["query_sm3"][:6])
        + proto_bytes(15, counters)
        + proto_sint(17, ts)
        + proto_string(20, "none")
        + proto_sint(21, env["status"])
        + proto_bytes(23, _medusa_v5_env(ts, device_id, env, rnd))
        + proto_string(24, _medusa_v5_json(env))
    )


def _seal_medusa_v5(
    message: bytes, inp: Dict[str, Any], rnd: Dict[str, int], flags: bytes
) -> str:
    ts = inp["ts"]
    digest, seed = _key_hash(_PLAYBACK_V5_SIGN_KEY, rnd["key"])
    transformed = bytearray(flags + _xmxor(message, digest))
    transformed.reverse()
    for i in range(len(transformed)):
        transformed[i] ^= seed[(~i) & 3]
    check = (
        0x18000001
        | ((inp["query_sm3"][0] & 63) << 14)
        | ((inp["digest"][0] & 63) << 8)
    ) & M
    packed = bytearray([_MEDUSA_V5_PACKED_HEAD])
    packed += le32(rnd["packed"])
    packed += le32(check)
    packed += transformed
    packed += bytes(((rnd["key"] >> 16) & 255, (rnd["key"] >> 24) & 255))
    key = md5_raw(_PLAYBACK_V5_SIGN_KEY[:16])
    iv = md5_raw(_PLAYBACK_V5_SIGN_KEY[16:])
    encrypted = encrypt_playback_v5(bytes(packed), key, iv, ts)
    prefix = bytearray(le32(_MEDUSA_V5_VERSION) + _PLAYBACK_V5_MAGIC)
    for i in range(len(prefix)):
        prefix[i] ^= (ts >> ((i & 3) * 8)) & 255
    out = bytes(prefix) + bytes((rnd["key"] & 255, (rnd["key"] >> 8) & 255, 0, 1)) + encrypted
    return base64.b64encode(out).decode("ascii")


def _new_medusa_v5_input(query: str, body: Optional[bytes], ts: int) -> Optional[Dict[str, Any]]:
    query_sm3 = sm3_sum(query.encode("utf-8"))
    body_md5 = md5_raw(body) if body is not None else bytes(16)
    digest = f13_v5(query_sm3, body_md5, ts)
    if digest is None:
        return None
    return {"query_sm3": query_sm3, "body_md5": body_md5, "digest": digest, "ts": ts}


def assemble_medusa_v5(
    query: str,
    body: Optional[bytes],
    ts: int,
    device_id: str,
    env: Optional[Dict[str, Any]] = None,
    rnd: Optional[Dict[str, int]] = None,
) -> Optional[str]:
    inp = _new_medusa_v5_input(query, body, ts)
    if inp is None:
        return None
    if env is None:
        env = _request_medusa_env(query, device_id)
    if rnd is None:
        rnd = {"message": 0, "key": 0, "packed": 0}
    message = _medusa_v5_message(inp, device_id, env, rnd)
    return _seal_medusa_v5(message, inp, rnd, _medusa_flags(env))


def sign_playback_v5(
    pairs: Sequence[Tuple[str, str]],
    now_millis: int,
    body: Optional[bytes],
    entropy: Optional[Dict[str, int]] = None,
) -> Tuple[str, Dict[str, str]]:
    """V5 播放签名：_rticket 逐毫秒调整，直到字段 13 命中已实现的变体。

    ``body`` 必须是实际发送的那份（已 gzip 压缩）；返回的 query 保持调用方给的
    参数顺序，只有 _rticket 槽位被填上。
    """
    ent = dict(entropy) if entropy else draw_entropy(now_millis)
    ts = (now_millis // 1000) & M
    rnd = {
        "message": ent["message_random"] & 0x7FFFFFFF,
        "key": ent["random"] & 0x7FFFFFFF,
        "packed": ent["packed_random"] & 0x7FFFFFFF,
    }
    with_ticket = list(pairs)
    slot = next((i for i, kv in enumerate(with_ticket) if kv[0] == "_rticket"), -1)
    if slot < 0:
        with_ticket.append(("_rticket", ""))
        slot = len(with_ticket) - 1
    for offset in range(1024):
        stamped = list(with_ticket)
        stamped[slot] = ("_rticket", str((now_millis + offset) & M64))
        query = encode_query(stamped)
        inp = _new_medusa_v5_input(query, body, ts)
        if inp is None:
            continue
        device_id = _query_values(query).get("device_id", "")
        env = _request_medusa_env(query, device_id)
        headers = {
            "x-khronos": str(ts),
            "x-helios": helios_v5(ts, ent["helios_random"]),
            "x-medusa": _seal_medusa_v5(
                _medusa_v5_message(inp, device_id, env, rnd), inp, rnd, _medusa_flags(env)
            ),
        }
        if body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            headers["x-ss-stub"] = hashlib.md5(body).hexdigest().upper()
        return query, headers
    raise ValueError("playback V5 signing branch unavailable")
