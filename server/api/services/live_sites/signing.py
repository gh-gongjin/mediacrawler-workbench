# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""运行时共享签名层：三家 A 批平台的接口解析 / 签名 / 线路摊平。

按参照项目 ``wzgrx/PureLive`` 的接口与算法口径独立实现的 Python 版本，
未复制 Dart 源码、未引入 AGPL 依赖（docs/10 B1）。

运行时主干**不得 import 研发探针包**（``check_live_deps.py`` 把守），所以
探针层与运行时各持一份纯函数；两层的关键常量由该守卫逐项比对，防止漂移。
所有函数只返回普通数据结构（线路 URL / headers / 状态），由调用方包装成
``PlayCandidate`` 或 ``LiveLine``；签名与地址只在内存，绝不落盘。

抖音 Web 请求签名（a_bogus）：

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

import html as html_module
import random
import time
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import unquote, urlencode, urlparse

from . import wup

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


# ---------------------------------------------------------------------------
# 斗鱼：getEncryption 描述符 → 11 字段签名表单 → 多 CDN 线路
# ---------------------------------------------------------------------------

import base64  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse  # noqa: E402

DOUYU_DIRECTORY_API = "https://www.douyu.com/gapi/rkc/directory/mixList/2_1/1"
DOUYU_ENCRYPTION_API = "https://www.douyu.com/wgapi/livenc/liveweb/websec/getEncryption"
DOUYU_PLAY_API = "https://www.douyu.com/lapi/live/getH5PlayV1/{room_id}"
DOUYU_ORIGIN = "https://www.douyu.com"
DESCRIPTOR_FIELDS = ("key", "rand_str", "enc_data", "enc_time", "expire_at")
MAX_HASH_ROUNDS = 4096


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def generate_device_id(rng: random.Random | None = None) -> str:
    generator = rng or random.Random()
    return "".join(format(generator.randrange(16), "x") for _ in range(32))


def parse_descriptor(payload: Dict[str, Any]) -> Dict[str, Any]:
    data = (payload or {}).get("data")
    if not isinstance(data, dict):
        raise ValueError("getEncryption: data 不是对象（接口改版）")
    missing = [key for key in DESCRIPTOR_FIELDS if data.get(key) in (None, "")]
    if missing:
        raise ValueError(f"getEncryption: 缺字段 {','.join(missing)}")
    rounds = int(data["enc_time"])
    if not 1 <= rounds <= MAX_HASH_ROUNDS:
        raise ValueError(f"getEncryption: enc_time 越界 {rounds}")
    return {
        "key": str(data["key"]),
        "rand_str": str(data["rand_str"]),
        "enc_data": str(data["enc_data"]),
        "enc_time": rounds,
        "expire_at": int(data["expire_at"]),
        "is_special": int(data.get("is_special") or 0) == 1,
    }


def build_auth(descriptor: Dict[str, Any], room_id: str, tt: int) -> str:
    secret = descriptor["rand_str"]
    for _ in range(descriptor["enc_time"]):
        secret = _md5(secret + descriptor["key"])
    salt = "" if descriptor["is_special"] else f"{room_id}{tt}"
    return _md5(secret + descriptor["key"] + salt)


def signed_form(descriptor: Dict[str, Any], *, room_id: str, tt: int,
                did: str, rate: int = -1, cdn: str = "") -> Dict[str, str]:
    return {
        "enc_data": descriptor["enc_data"], "tt": str(tt), "did": did,
        "auth": build_auth(descriptor, room_id, tt), "cdn": cdn,
        "rate": str(rate), "hevc": "0", "fa": "0", "ive": "0",
        "ver": "Douyu_new", "iar": "0",
    }


def cdn_choices(payload: Dict[str, Any]) -> List[str]:
    data = (payload or {}).get("data") or {}
    choices: List[str] = []
    for item in (data.get("cdnsWithName") or []) if isinstance(data, dict) else []:
        value = str((item or {}).get("cdn") or "") if isinstance(item, dict) else ""
        if value and value not in choices:
            choices.append(value)
    return choices


def douyu_play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    if (payload or {}).get("error") not in (0, "0", None):
        return []
    data = payload.get("data") or {}
    base = str(data.get("rtmp_url") or "").rstrip("/") if isinstance(data, dict) else ""
    live = str(data.get("rtmp_live") or "") if isinstance(data, dict) else ""
    if not base or not live or "://" not in base:
        return []
    return [{
        "url": f"{base}/{live.lstrip('/')}",
        "protocol": "flv",
        "headers": {"Referer": DOUYU_ORIGIN + "/", "Origin": DOUYU_ORIGIN},
    }]


# ---------------------------------------------------------------------------
# 虎牙：页面字段 → fm 模板重签 → 播放线路
# ---------------------------------------------------------------------------

HUYA_LIVE_LIST_API = "https://www.huya.com/cache.php"
HUYA_ROOM_PAGE = "https://www.huya.com/{room_id}"
HUYA_ORIGIN = "https://www.huya.com"
_HUYA_UID_RE = re.compile(r"""["']?lPresenterUid["']?\s*:\s*"?(\d+)""")
_HUYA_CHANNEL_RE = re.compile(r"""["']?lChannelId["']?\s*:\s*"?(\d+)""")
# 房间页不下发 sRoomName，只有 <title>主播-分类-虎牙直播</title> 与
# TT_PROFILE_INFO.nick。真机录制时素材库只能落「虎牙 · 10188」，就是缺这两个。
_HUYA_TITLE_RE = re.compile(r"<title>\s*(.*?)\s*</title>", re.S | re.I)
_HUYA_NICK_RE = re.compile(r"""["']nick["']\s*:\s*["']([^"']{1,80})["']""")
_HUYA_DROP = frozenset({"wsSecret", "seqid", "u", "uid", "uuid", "fm"})


def huya_secure_base(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme == "http" and parsed.hostname and parsed.hostname.endswith("huya.com"):
        return urlunparse(("https",) + tuple(parsed)[1:])
    return url


def _huya_field(html: str, name: str) -> str:
    pattern = re.compile(r"""["']?""" + re.escape(name) + r"""["']?\s*:\s*["']([^"']*)["']""")
    match = pattern.search(html or "")
    return (match.group(1) if match else "").replace("\\/", "/")


def _huya_title(html: str) -> str:
    match = _HUYA_TITLE_RE.search(html or "")
    if not match:
        return ""
    text = re.sub(r"\s+", " ", match.group(1)).strip()
    for suffix in ("-虎牙直播", "_虎牙直播", "虎牙直播-"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    return text.strip(" -_")


def parse_stream_fields(html: str) -> Dict[str, Any]:
    uid_match = _HUYA_UID_RE.search(html or "") or _HUYA_CHANNEL_RE.search(html or "")
    nick_match = _HUYA_NICK_RE.search(html or "")
    return {
        "sFlvUrl": _huya_field(html, "sFlvUrl"),
        "sStreamName": _huya_field(html, "sStreamName"),
        "sFlvAntiCode": _huya_field(html, "sFlvAntiCode"),
        "uid": int(uid_match.group(1)) if uid_match else 0,
        # 素材库的标题/主播名靠这两个字段；取不到就留空，由上层回落到
        # 「平台 · 房间号」，不编造。
        "title": _huya_title(html),
        "nick": (nick_match.group(1) if nick_match else "").strip(),
    }


def rotate_uid(uid: int) -> int:
    low = uid & 0xFFFFFFFF
    return (uid - low) | (((low << 8) | (low >> 24)) & 0xFFFFFFFF)


def sign_anti_code(anti_code: str, *, stream_name: str, uid: int, now_ms: int) -> str:
    pairs = parse_qsl(anti_code, keep_blank_values=True)
    query = dict(pairs)
    fm = query.get("fm") or ""
    if not fm:
        return anti_code
    if uid <= 0:
        raise ValueError("signAntiCode: 缺少可用的签名 uid")
    ctype = query.get("ctype") or "huya_webh5"
    platform = query.get("t") or "100"
    ws_time = (query.get("wsTime") or "").lower()
    if not re.fullmatch(r"[0-9a-f]+", ws_time):
        raise ValueError("signAntiCode: wsTime 不是十六进制")
    if now_ms // 1000 > int(ws_time, 16) + 300:
        raise ValueError("signAntiCode: wsTime 已过期")
    try:
        template = base64.b64decode(fm + "=" * (-len(fm) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("signAntiCode: fm 无法解码") from exc
    if not all(f"${i}" in template for i in range(4)):
        raise ValueError("signAntiCode: fm 模板缺少占位符")
    seq_id = uid + now_ms
    rotated = uid if platform == "103" else rotate_uid(uid)
    secret = (template.replace("$0", str(rotated)).replace("$1", stream_name)
              .replace("$2", _md5(f"{seq_id}|{ctype}|{platform}")).replace("$3", ws_time))
    output = [(key, value) for key, value in pairs if key not in _HUYA_DROP]
    for key, value in {
        "wsSecret": _md5(secret), "wsTime": ws_time, "seqid": str(seq_id),
        "ctype": ctype, "ver": "1", "fs": "bgct", "t": platform,
    }.items():
        index = next((i for i, pair in enumerate(output) if pair[0] == key), -1)
        if index >= 0:
            output[index] = (key, value)
        else:
            output.append((key, value))
    return urlencode(output)


def huya_play_lines(html: str, *, now_ms: int) -> List[Dict[str, Any]]:
    fields = parse_stream_fields(html)
    base, name, anti = fields["sFlvUrl"], fields["sStreamName"], fields["sFlvAntiCode"]
    if not (base and name and anti):
        return []
    query = sign_anti_code(anti, stream_name=name, uid=fields["uid"], now_ms=now_ms)
    return [{
        "url": f"{huya_secure_base(base).rstrip('/')}/{name.lstrip('/')}.flv?{query}",
        "protocol": "flv",
        "headers": {"Referer": HUYA_ORIGIN + "/", "Origin": HUYA_ORIGIN},
    }]


# ---------------------------------------------------------------------------
# 虎牙：profileRoom → FLV / HLS 各自一条线路 → 逐条重签 → 媒体地址
# ---------------------------------------------------------------------------
# 2026-11-11 长跑实测把「房间页解析」这条路的底摸清了：页面只下发
# ``sFlvUrl / sFlvAntiCode``，于是适配器只建**一条 FLV 线**，首字节 359 ms 就
# PASS，但连续拉 12 s（3~5 MB）必被 CDN EOF，且备线为零、换线无处可换。
# 参照项目走的是移动端 ``cache.php?do=profileRoom``：一次拿到
# ``stream.flv.multiLine`` 与 ``stream.hls.multiLine``（三家 CDN：AL / TX / HS），
# 每条 CDN 在 ``baseSteamInfoList`` 里自带自己的 FLV 与 HLS anticode。
# 关键口径（与参照项目一致，不能凭感觉改）：
# - FLV 用 ``sFlvAntiCode``、HLS 用 ``sHlsAntiCode``，**两者不通用**；
# - 媒体请求头是 HYSDK 的 UA + **房间页** Referer，不是站点根 + 浏览器 UA；
# - 媒体 query 必须补 ``codec=264``；``ratio`` 是码率档，源画质（0）要去掉，
#   不能把页面/接口里带的那一档原样透传。
HUYA_PROFILE_API = "https://mp.huya.com/cache.php"
# profileRoom 的 UA 是参照项目用的移动端 Chrome；换成桌面 UA 服务端仍回 200，
# 但下发的是 PC 线路（无 multiLine），所以这里必须保持移动端。
HUYA_PROFILE_UA = (
    "Mozilla/5.0 (Linux; Android 11; Pixel 5) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/90.0.4430.91 Mobile Safari/537.36 Edg/117.0.0.0"
)
# 拉流 UA：虎牙 PC 客户端。实测换成浏览器 UA 会被 CDN 提前关连接。
HUYA_MEDIA_UA = (
    "HYSDK(Windows,30000002)_APP(pc_exe&7100004&official)_SDK(trans&2.40.0.6448)"
)
HUYA_ANON_LOGIN_API = "https://udblgn.huya.com/web/anonymousLogin"
HUYA_ANON_APP_ID = 5002
HUYA_ANON_VERSION = "2.4"
# 匿名登录失败时的临时观众 uid：1400000000000 + 小于 10^11 的随机量。
HUYA_FALLBACK_VIEWER_BASE = 1400000000000
HUYA_MEDIA_CODEC = "264"
_HUYA_LIVE_STATUS = {
    "ON": "live",
    "REPLAY": "replay",
    "OFF": "offline",
    "OFFLINE": "offline",
    "CLOSED": "offline",
}


def huya_profile_params(room_id: str, millis: int) -> Dict[str, str]:
    """``profileRoom`` 的 query；``_`` 是毫秒时间戳（绕过约 30 s 公共缓存）。"""
    return {
        "m": "Live",
        "do": "profileRoom",
        "roomid": str(room_id),
        "showSecret": "1",
        "_": str(int(millis)),
    }


def huya_profile_headers() -> Dict[str, str]:
    return {
        "accept": "*/*",
        "origin": HUYA_ORIGIN,
        "referer": HUYA_ORIGIN + "/",
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
        "user-agent": HUYA_PROFILE_UA,
        "cache-control": "no-cache",
        "pragma": "no-cache",
    }


def huya_media_headers(room_id: str) -> Dict[str, str]:
    """拉流请求头：HYSDK 的 UA + 房间页 Referer（站点根 Referer 会被 CDN 拒）。"""
    room = str(room_id or "").strip()
    referer = f"{HUYA_ORIGIN}/{room}" if room else HUYA_ORIGIN + "/"
    return {"user-agent": HUYA_MEDIA_UA, "origin": HUYA_ORIGIN, "referer": referer}


# --------------------------------------------------------------- 昵称搜索
def _rank_candidates(
    items: List[Dict[str, Any]], needle: str
) -> List[Dict[str, Any]]:
    """候选排序：精确同名优先（哪怕没开播），其余在播优先。

    虎牙/哔哩哔哩/斗鱼的候选结构一致，排序口径只留这一份 —— 三个平台
    各写一遍时，改一处漏两处是迟早的事。
    """
    key = str(needle or "").strip().casefold()

    def rank(item: Dict[str, Any]) -> tuple:
        exact = 0 if not key or item["nickname"].casefold() == key else 1
        live = 0 if item["is_live"] else 1
        return (exact, live)

    return sorted(items, key=rank)


# 按昵称模糊搜直播间。**不用** ``www.huya.com/cache.php?m=Search``（那支已被
# 改成返回 HTML 页），走搜索专用域名上的同一个 ``getSearchContent``：
# 只有 ``typ=-5`` 那一路带直播间（``response.1.docs``），``typ=-7`` 是联想词，
# ``response.122`` 是视频、``response.3`` 是分类，都不是「直播间候选」。
# 每条 doc 的房间号在 ``room_id``（不是 ``profileRoom``），可直接喂 profileRoom。
HUYA_SEARCH_API = "https://search.cdn.huya.com/"
HUYA_SEARCH_ROWS = 20


def huya_search_params(keyword: str, rows: int = HUYA_SEARCH_ROWS) -> Dict[str, Any]:
    return {
        "m": "Search",
        "do": "getSearchContent",
        "q": keyword,
        "uid": 0,
        "v": 4,
        "typ": -5,
        "livestate": 0,
        "rows": int(rows),
    }


def huya_search_headers() -> Dict[str, str]:
    return {
        "accept": "application/json, text/plain, */*",
        "referer": HUYA_ORIGIN + "/",
        "user-agent": HUYA_MEDIA_UA,
    }


def _huya_alias(live_link: Any) -> str:
    """``http://www.huya.com/dank1ng`` → ``dank1ng``（只用于显示，不拿去请求）。

    别名喂 ``profileRoom`` 会 KeyError：接口只认数字房间号。
    """
    text = str(live_link or "").strip()
    if not text:
        return ""
    text = text.split("?", 1)[0].rstrip("/")
    return text.rsplit("/", 1)[-1] if "/" in text else text


def parse_huya_search(payload: Any, keyword: str = "") -> List[Dict[str, Any]]:
    """把 ``getSearchContent`` 的响应摊成直播间候选，按「贴题 → 在播 → 热度」排。

    字段缺口一律留空：这一支不给关注数/作品数，不拿热度冒充粉丝数。
    """
    if not isinstance(payload, dict):
        return []
    response = payload.get("response")
    if not isinstance(response, dict):
        return []
    block = response.get("1")
    if not isinstance(block, dict):
        return []
    docs = block.get("docs")
    if not isinstance(docs, list):
        return []

    needle = str(keyword or "").strip().casefold()
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        room_id = str(doc.get("room_id") or "").strip()
        if not room_id or room_id in seen:
            continue
        nickname = str(doc.get("game_nick") or "").strip()
        seen.add(room_id)
        items.append(
            {
                "sec_uid": room_id,
                "nickname": nickname,
                "unique_id": _huya_alias(doc.get("game_liveLink")),
                "short_id": "",
                "follower_count": 0,
                "aweme_count": 0,
                "avatar": str(doc.get("game_avatarUrl180") or "").strip(),
                "is_live": bool(doc.get("gameLiveOn")),
                "web_rid": room_id,
                "live_room_id": room_id,
                "live_title": str(doc.get("live_intro") or "").strip(),
            }
        )

    return _rank_candidates(items, needle)



def _huya_profile_lines(stream: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``stream`` 摊平成线路：先 FLV 后 HLS，按 multiLine 顺序。

    只认「``multiLine`` 点名了某个 ``cdnType``，且 ``baseSteamInfoList`` 里
    真有该 CDN 的地址、流名与 anticode」这一种组合——缺一项就跳过，
    不拿别的 CDN 的 anticode 顶替（签名与地址必须属于同一条流）。
    """
    bases: Dict[str, Dict[str, Any]] = {}
    for item in stream.get("baseSteamInfoList") or []:
        if not isinstance(item, dict):
            continue
        cdn = str(item.get("sCdnType") or "")
        if cdn and cdn not in bases:
            bases[cdn] = item
    if not bases:
        return []
    lines: List[Dict[str, Any]] = []
    seen: set = set()
    for fmt, group, url_key, code_key, suffix_key in (
        ("flv", "flv", "sFlvUrl", "sFlvAntiCode", "sFlvUrlSuffix"),
        ("hls", "hls", "sHlsUrl", "sHlsAntiCode", "sHlsUrlSuffix"),
    ):
        node = stream.get(group)
        entries = node.get("multiLine") if isinstance(node, dict) else None
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            cdn = str(entry.get("cdnType") or "")
            if not cdn or not str(entry.get("url") or ""):
                continue
            base = bases.get(cdn)
            if base is None:
                continue
            raw_base = str(base.get(url_key) or "").strip()
            name = str(base.get("sStreamName") or "").strip()
            anti = str(base.get(code_key) or "").strip()
            if not raw_base or not name or not anti:
                continue
            key = f"{fmt}:{cdn}"
            if key in seen:
                continue
            seen.add(key)
            lines.append({
                "cdn": cdn,
                "format": fmt,
                "base": huya_secure_base(raw_base),
                "stream_name": name,
                "anti_code": anti,
                "suffix": str(base.get(suffix_key) or ("m3u8" if fmt == "hls" else "flv")),
                "presenter_uid": int(base.get("lPresenterUid") or 0),
            })
    return lines


def parse_huya_profile(payload: Dict[str, Any]) -> Dict[str, Any]:
    """``profileRoom`` 的解析：状态、标题、主播与线路一次读完。

    ``liveStatus`` 只认 ON / REPLAY / OFF / OFFLINE / CLOSED 五个取值，
    其它（含字段缺失、结构改版）一律 ``status=""``，由上层判 unknown——
    **绝不把「读不懂」写成关播**，那会停掉正在录的会话。
    """
    root = payload or {}
    try:
        code = int(root.get("status"))
    except (TypeError, ValueError):
        return {"status": "", "reason": "profileRoom 没有 status", "lines": []}
    if code == 422:
        return {"status": "", "reason": "profileRoom 422：没有这个房间", "lines": []}
    if code != 200:
        return {"status": "", "reason": f"profileRoom status={code}", "lines": []}
    data = root.get("data")
    if not isinstance(data, dict):
        return {"status": "", "reason": "profileRoom 没有 data（结构改版）", "lines": []}
    raw_state = str(data.get("liveStatus") or "").upper()
    state = _HUYA_LIVE_STATUS.get(raw_state, "")
    if not state:
        return {
            "status": "",
            "reason": f"profileRoom liveStatus={raw_state or '缺失'}，证据不足",
            "lines": [],
        }
    live = data.get("liveData") if isinstance(data.get("liveData"), dict) else {}
    info = data.get("profileInfo") if isinstance(data.get("profileInfo"), dict) else {}
    stream = data.get("stream") if isinstance(data.get("stream"), dict) else None
    lines = _huya_profile_lines(stream) if (state == "live" and stream) else []
    started = 0.0
    try:
        seconds = float(live.get("startTime") or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    if state == "live" and 946684800 <= seconds < 10000000000000:
        started = seconds / 1000.0 if seconds > 1000000000000 else seconds
    title = str(live.get("introduction") or live.get("roomName") or "").strip()
    reason = ""
    if state == "replay":
        reason = "本场已结束，只剩回放（不是可录的直播流）"
    elif state == "live" and not lines:
        reason = "在播但 profileRoom 没有下发 multiLine 线路"
    return {
        "status": state,
        "reason": reason,
        "title": title,
        "anchor_name": str(info.get("nick") or "").strip(),
        "anchor_id": str(info.get("uid") or live.get("uid") or ""),
        "live_started_at": started,
        "lines": lines,
    }


def huya_anonymous_uid(payload: Dict[str, Any]) -> int:
    """``anonymousLogin`` 的 ``data.uid``；取不到返回 0（由上层用临时 uid）。"""
    data = (payload or {}).get("data")
    if not isinstance(data, dict):
        return 0
    try:
        uid = int(data.get("uid"))
    except (TypeError, ValueError):
        return 0
    return uid if uid > 0 else 0


def huya_fallback_viewer_uid(rng: random.Random) -> int:
    """匿名登录失败时的临时观众 uid（参照项目同口径，恒小于 1.5e12）。"""
    return HUYA_FALLBACK_VIEWER_BASE + rng.randrange(1000000) * 100000 + rng.randrange(100000)


def huya_media_query(anti_code: str, bit_rate: int = 0) -> str:
    """签名后的 anticode → 媒体 query：补 ``codec=264``，按 ``bit_rate`` 设 ``ratio``。

    源画质（0）要**去掉** ``ratio``：接口下发的 HLS 地址里带 ``ratio=2000``，
    原样透传等于请求 2000 码率档，源画质就拿不到了。
    """
    text = str(anti_code or "")
    query = text if re.search(r"(^|&)codec=", text) else f"{text}&codec={HUYA_MEDIA_CODEC}"
    rate = int(bit_rate or 0)
    output: List[str] = []
    replaced = False
    for segment in query.split("&"):
        if not segment:
            continue
        key = segment.split("=", 1)[0]
        if key != "ratio":
            output.append(segment)
            continue
        if not replaced and rate > 0:
            output.append(f"ratio={rate}")
        replaced = True
    if not replaced and rate > 0:
        output.append(f"ratio={rate}")
    return "&".join(output)


def huya_line_url(line: Dict[str, Any], query: str) -> str:
    """``{base}/{stream}.{flv|m3u8}?{query}``；扩展名跟着线路自己的后缀字段。"""
    base = str(line.get("base") or "").rstrip("/")
    name = str(line.get("stream_name") or "").lstrip("/")
    suffix = str(line.get("suffix") or ("m3u8" if line.get("format") == "hls" else "flv")).lstrip(".")
    return f"{base}/{name}.{suffix}?{query}"


# ---------------------------------------------------------------------------
# 虎牙 native FLV 凭据：WUP liveui.getCdnTokenInfoEx（docs/10 §34）
# ---------------------------------------------------------------------------
# W13 翻案后运行时走的是 profileRoom 的**已签凭据**（ctype=tars_mp），重签会
# 立刻掉线。参照项目 PC 客户端走的是另一条凭据族：WUP 下发的是**模板**，
# 必须用主播 uid 重签（pc_exe 身份）。两者不能混用：
# - 原串：不重签，只做媒体参数修正；
# - native token：必须重签，且 sFlvToken 带 wsTime + iExpireTime 窗口。
# W15 真机（room 10188）两条路都读到 FLV 首字节 464c56010500000009。
HUYA_WUP_API = "https://wup.huya.com/"
HUYA_NATIVE_TARS_UA = wup.NATIVE_TARS_UA
HUYA_TOKEN_APP_ID = wup.TOKEN_APP_ID
HUYA_TOKEN_REFRESH_MARGIN_SEC = wup.TOKEN_REFRESH_MARGIN_SEC


def huya_wup_headers() -> Dict[str, str]:
    """WUP 请求头：HYSDK UA + 房间站 referer + ``application/x-wup``。"""
    return {
        "user-agent": HUYA_MEDIA_UA,
        "origin": HUYA_ORIGIN,
        "referer": HUYA_ORIGIN + "/",
        "content-type": "application/x-wup",
    }


def huya_cdn_token_request(stream_name: str) -> bytes:
    return wup.cdn_token_request(
        stream_name,
        huya_ua=HUYA_NATIVE_TARS_UA,
        app_id=HUYA_TOKEN_APP_ID,
    )


def parse_huya_cdn_token(content: bytes, status: int = 200) -> wup.CdnTokenResult:
    return wup.parse_cdn_token_response(content, status=status)


def huya_token_invalid_at(token: str, expire_time: int, received_at: float) -> float:
    """凭据失效时刻（epoch 秒）；单一来源在 ``wup.token_invalid_at``。"""
    return wup.token_invalid_at(token, expire_time, received_at)


# ---------------------------------------------------------------------------
# 抖音：匿名 ttwid → 分区推荐 → enter → stream_url 线路
# ---------------------------------------------------------------------------

DOUYIN_HOME_PAGE = "https://live.douyin.com/?from_nav=1"
DOUYIN_ENTER_API = "https://live.douyin.com/webcast/room/web/enter/"
DOUYIN_PARTITION_API = "https://live.douyin.com/webcast/web/partition/detail/room/v2/"
DOUYIN_ORIGIN = "https://live.douyin.com"
DOUYIN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)
DOUYIN_PARTITION_PARAMS = {
    "app_name": "douyin_web", "live_id": "1", "device_platform": "web",
    "language": "zh-CN", "enter_from": "link_share", "cookie_enabled": "true",
    "screen_width": "1980", "screen_height": "1080", "browser_online": "true",
    "count": "15", "offset": "0", "req_from": "2",
    "partition": "1", "partition_type": "1",
}
_COOKIE_RE = re.compile(r"^\s*(ttwid|UIFID_TEMP)=([^;]+)", re.I)


def anonymous_cookie(headers: Dict[str, str]) -> str:
    pairs: Dict[str, str] = {}
    for line in (headers or {}).get("set-cookie", "").split("\n"):
        match = _COOKIE_RE.match(line)
        if match:
            pairs[match.group(1)] = match.group(2)
    if not pairs.get("ttwid"):
        return ""
    return "; ".join(f"{key}={value}" for key, value in pairs.items())


def first_web_rid(payload: Dict[str, Any]) -> str:
    found: List[str] = []

    def walk(value: Any) -> None:
        if found:
            return
        if isinstance(value, dict):
            rid = value.get("web_rid")
            if isinstance(rid, (str, int)) and str(rid).isdigit():
                found.append(str(rid))
                return
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk((payload or {}).get("data"))
    return found[0] if found else ""


# 抖音 stream_url 里「是容器不是档位」的 key：这些层级只负责套娃，
# 真正标档位的是它们中间那层（FULL_HD1 / origin / hd / sd…）。
_DOUYIN_STREAM_CONTAINERS = frozenset(
    {
        "flv",
        "hls",
        "url",
        "main",
        "data",
        "stream_data",
        "pull_data",
        "flv_pull_url",
        "hls_pull_url_map",
        "live_core_sdk_data",
    }
)


def douyin_play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = (payload or {}).get("data")
    if not isinstance(data, dict):
        return []
    rooms = data.get("data") or []
    if not isinstance(rooms, list) or not rooms:
        return []
    stream_url = (rooms[0] or {}).get("stream_url") or {}
    if not isinstance(stream_url, dict):
        return []
    lines: List[Dict[str, Any]] = []
    seen_urls: set = set()

    def add(url: Any, quality_id: str = "") -> None:
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return
        if not urlparse(url).hostname or url in seen_urls:
            return
        seen_urls.add(url)
        lines.append({
            "url": url,
            "protocol": "hls" if ".m3u8" in url else "flv",
            "headers": {"Referer": DOUYIN_ORIGIN + "/", "Origin": DOUYIN_ORIGIN},
            # ``flv_pull_url`` / ``hls_pull_url_map`` 的 key 就是档位码
            # （FULL_HD1 / HD1 / SD1…）。拍平丢掉它，用户就没法选清晰度；
            # 重连换线时还会在「原画」和「标清」之间乱跳，concat 出来会花。
            "quality_id": str(quality_id or ""),
        })

    def collect(value: Any, quality_id: str = "") -> None:
        if isinstance(value, str):
            add(value, quality_id)
        elif isinstance(value, dict):
            for key, item in value.items():
                name = str(key)
                if name.lower() in _DOUYIN_STREAM_CONTAINERS:
                    collect(item, quality_id)
                elif isinstance(item, str):
                    # {FULL_HD1: "https://…"}：这一层的 key 就是档位
                    add(item, name)
                else:
                    # {origin: {main: {flv: …}}}：容器里的 key 才是档位
                    collect(item, name)
        elif isinstance(value, list):
            for item in value:
                collect(item, quality_id)

    collect(stream_url.get("flv_pull_url"))
    collect(stream_url.get("hls_pull_url_map"))
    sdk = (stream_url.get("live_core_sdk_data") or {}).get("pull_data") or {}
    raw = (sdk.get("stream_data") or {}) if isinstance(sdk, dict) else {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = {}
    if isinstance(raw, dict):
        collect(raw.get("data") or raw)
    return lines


# --------------------------------------------------------------------- AcFun
# 链路（参照项目 acfun_api.dart / acfun_site.dart）：
#   1) ``visitor/login``（POST 表单 sid=acfun.api.visitor，带 ``_did`` Cookie）
#      → userId + ``acfun.api.visitor_st``；不登录时 ``startPlay`` 只回 result 11。
#   2) ``startPlay``（POST 表单 authorId/pullStreamType，query 带会话三件套）
#      → ``data.videoPlayRes.liveAdaptiveManifest[].adaptationSet.representation[]``。
#   3) 每条 representation 的 ``url`` 就是播放地址（FLV / HLS 按路径判）。
ACFUN_ORIGIN = "https://live.acfun.cn"
ACFUN_VISITOR_API = "https://id.app.acfun.cn/rest/app/visitor/login"
ACFUN_START_PLAY_API = "https://api.kuaishouzt.com/rest/zt/live/web/startPlay"
ACFUN_CHANNEL_API = ACFUN_ORIGIN + "/api/channel/list"
ACFUN_ROOM_INFO_API = ACFUN_ORIGIN + "/api/live/info"
_ACFUN_DID_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"


def acfun_device_id(rng: Optional[random.Random] = None) -> str:
    """``web_`` + 16 位小写字母数字：visitor 会话与后续请求都要带同一个。"""
    generator = rng or random.Random()
    return "web_" + "".join(generator.choice(_ACFUN_DID_ALPHABET) for _ in range(16))


def parse_acfun_visitor(payload: Dict[str, Any]) -> Dict[str, str]:
    """匿名会话：``result`` 必须为 0，且 userId / token 都非空。"""
    root = payload or {}
    result = root.get("result")
    if str(result) != "0":
        raise ValueError(f"acfun visitor/login: result {result}")
    user_id = str(root.get("userId") or "")
    token = str(root.get("acfun.api.visitor_st") or "")
    if not user_id or not token:
        raise ValueError("acfun visitor/login: 缺少 userId 或 visitor_st")
    return {"user_id": user_id, "token": token}


def parse_acfun_room(payload: Dict[str, Any]) -> Dict[str, Any]:
    """房间信息：有 ``liveId`` 即在播，否则离线；拿不到作者名判证据不足。"""
    root = payload or {}
    if str(root.get("result")) != "0":
        return {"status": "", "reason": f"live/info result {root.get('result')}"}
    user = root.get("user") or {}
    name = str(user.get("name") or "")
    if str(user.get("id") or "") in ("", "0") or not name:
        return {"status": "", "reason": "live/info 未返回作者，证据不足"}
    live = bool(str(root.get("liveId") or ""))
    started = root.get("createTime")
    return {
        "status": "live" if live else "offline",
        "title": str(root.get("title") or ""),
        "anchor_id": str(root.get("authorId") or ""),
        "anchor_name": name,
        "live_started_at": (float(started) / 1000.0) if isinstance(started, (int, float)) and started else 0.0,
    }


def acfun_room_from_channel(payload: Dict[str, Any]) -> str:
    """频道列表里的第一个在播作者 id；取不到返回空串（由 CLI 用 --room 补）。"""
    rooms = ((payload or {}).get("channelListData") or {}).get("liveList") or []
    if not isinstance(rooms, list):
        return ""
    for item in rooms:
        if isinstance(item, dict) and str(item.get("authorId") or "").isdigit():
            return str(item["authorId"])
    return ""


def acfun_play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``startPlay`` 的 ``videoPlayRes`` 摊平成线路；``hidden`` 与非法 URL 丢掉。

    ``videoPlayRes`` 既可能是对象也可能是一段 JSON 字符串（平台两种都给过）。
    """
    root = payload or {}
    result = root.get("result")
    if str(result) != "1":
        return []
    data = root.get("data") if isinstance(root.get("data"), dict) else {}
    play_res = data.get("videoPlayRes")
    if isinstance(play_res, str):
        try:
            play_res = json.loads(play_res)
        except (ValueError, TypeError):
            play_res = None
    manifests = (play_res or {}).get("liveAdaptiveManifest") if isinstance(play_res, dict) else None
    if not isinstance(manifests, list):
        return []
    headers = {"Referer": ACFUN_ORIGIN + "/", "Origin": ACFUN_ORIGIN}
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for manifest in manifests:
        adaptation = (manifest or {}).get("adaptationSet") or {}
        for rep in adaptation.get("representation") or []:
            if not isinstance(rep, dict) or rep.get("hidden") is True:
                continue
            url = str(rep.get("url") or "")
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                continue
            if url in seen:
                continue
            seen.add(url)
            lines.append({
                "url": url,
                "protocol": "hls" if parsed.path.lower().endswith(".m3u8") else "flv",
                "headers": headers,
                "quality_id": str(rep.get("qualityType") or ""),
            })
    return lines


# ----------------------------------------------------------------- 网易 CC
# 链路（参照项目 cc_api.dart / cc_site.dart）：
#   1) ``activitylives/anchor/lives?anchor_ccid=`` 拿 channel_id 与主播名；
#   2) ``cc.163.com/live/channel/?channelids=`` 拿房间状态（``status=1`` 在播）、
#      标题与开播时间；
#   3) ``vapi.cc.163.com/video_play_url/{ccid}`` 拿 ``videourl`` / ``bakvideourl``
#      两条 FLV 线路（``bakvideourl`` 常与主线路同 CDN，去重后可能只剩一条）。
CC_ORIGIN = "https://cc.163.com"
CC_ANCHOR_LIVES_API = "https://api.cc.163.com/v1/activitylives/anchor/lives"
CC_CHANNEL_API = CC_ORIGIN + "/live/channel/"
CC_PLAY_API = "https://vapi.cc.163.com/video_play_url"
CC_CATEGORY_LIVE_API = CC_ORIGIN + "/api/category/live/"


def parse_cc_anchor(payload: Dict[str, Any], ccid: str) -> Dict[str, str]:
    """``activitylives/anchor/lives``：取该 ccid 的 channel_id / nickname。"""
    root = payload or {}
    if str(root.get("code")) not in ("0", "OK"):
        return {}
    entry = ((root.get("data") or {}) or {}).get(str(ccid)) or {}
    if not isinstance(entry, dict):
        return {}
    channel = str(entry.get("channel_id") or "")
    if not channel:
        return {}
    return {
        "channel_id": channel,
        "nickname": str(entry.get("nickname") or ""),
        "anchor_id": str(entry.get("ccid") or ccid),
    }


def parse_cc_channel(payload: Dict[str, Any], ccid: str) -> Dict[str, Any]:
    """``live/channel``：``status=1`` 在播、``status=0`` 关播，其它当证据不足。"""
    items = (payload or {}).get("data")
    if not isinstance(items, list) or not items:
        return {"status": "", "reason": "live/channel 没有该房间"}
    room = items[0] if isinstance(items[0], dict) else {}
    status = room.get("status")
    title = str(room.get("title") or "")
    nickname = str(room.get("nickname") or "")
    started = str(room.get("startat") or "")
    started_at = 0.0
    if started:
        try:
            from datetime import datetime

            started_at = datetime.strptime(started, "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            started_at = 0.0
    if str(status) == "1":
        state = "live"
    elif str(status) == "0":
        state = "offline"
    else:
        state = ""
    return {
        "status": state,
        "reason": "" if state else f"live/channel status={status}，证据不足",
        "title": title,
        "anchor_name": nickname,
        "anchor_id": str(room.get("ccid") or ccid),
        "live_started_at": started_at,
    }


def cc_play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``video_play_url`` 的 ``videourl`` + ``bakvideourl``，去重保序。"""
    root = payload or {}
    headers = {"Referer": CC_ORIGIN + "/", "Origin": CC_ORIGIN}
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for value in (root.get("videourl"), root.get("bakvideourl")):
        url = str(value or "")
        if not url or url in seen:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        seen.add(url)
        lines.append({
            "url": url,
            "protocol": "hls" if parsed.path.lower().endswith(".m3u8") else "flv",
            "headers": headers,
            "quality_id": str(root.get("vbrname_sel") or ""),
        })
    return lines


def cc_room_from_catalog(payload: Dict[str, Any]) -> str:
    """``/api/category/live/`` 的第一个在播 ccid；取不到返回空串。"""
    lives = (payload or {}).get("lives")
    if not isinstance(lives, list):
        return ""
    for item in lives:
        if isinstance(item, dict) and str(item.get("ccid") or "").isdigit():
            return str(item["ccid"])
    return ""


# ----------------------------------------------------------- 酷狗直播 fanxing
# 链路（参照项目 kugoulive_api.dart / kugoulive_site.dart）：
#   1) ``/mfanxing-home/h5/cdn/room/index/list`` 推荐列表拿房间号；
#   2) ``getEnterRoomInfo`` 拿 ``liveType`` / ``liveSessionId`` 判状态、拿主播信息；
#   3) ``/video/pc/live/pull/mutiline/streamaddr`` 拿多线路，
#      ``lines[].streamProfiles[].httpsFlv[]`` / ``httpsHls[]`` 是带签名的地址。
# 全部是普通 GET，无签名计算；``std_rid`` 是房间号，``_`` 是毫秒时间戳。
KUGOU_ORIGIN = "https://fanxing.kugou.com"
KUGOU_API_HOST = "fx1.service.kugou.com"
KUGOU_ROOM_HOST = "service2.fanxing.kugou.com"
KUGOU_LIST_PATH = "/mfanxing-home/h5/cdn/room/index/list"
KUGOU_ROOM_INFO_PATH = "/roomcen/room/web/cdn/getEnterRoomInfo"
KUGOU_STREAM_PATH = "/video/pc/live/pull/mutiline/streamaddr"
KUGOU_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


def kugou_list_params(page: int = 1) -> Dict[str, str]:
    """推荐列表的固定参数（顺序与参照项目一致，服务端不校验顺序）。"""
    return {
        "pid": "0",
        "kugouId": "0",
        "doubleLiveFirst": "1",
        "sysVersion": "0",
        "platform": "7",
        "device": "PureLive-Web",
        "channel": "0",
        "version": "99999",
        "longitude": "0",
        "latitude": "0",
        "appid": "1010",
        "liveTypeFilter": "0",
        "isNew": "0",
        "entranceType": "0",
        "uiMode": "0",
        "page": str(page),
    }


def kugou_stream_params(room_id: str, millis: int) -> Dict[str, str]:
    """``streamaddr`` 的参数；``_`` 用毫秒时间戳（参照项目同）。"""
    return {
        "std_rid": str(room_id),
        "std_plat": "7",
        "std_kid": "0",
        "streamType": "1-2-4-5-8",
        "ua": "fx-flash",
        "targetLiveTypes": "1-5-6",
        "version": "1000",
        "supportEncryptMode": "1",
        "appid": "1010",
        "_": str(int(millis)),
    }


def parse_kugou_rooms(payload: Dict[str, Any], limit: int = 10) -> List[Dict[str, str]]:
    """推荐列表里的房间；只取有数字 ``roomId`` 的条目。"""
    data = (payload or {}).get("data")
    rows = (data or {}).get("list") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    rooms: List[Dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("roomId") or "")
        if not rid.isdigit():
            continue
        rooms.append({
            "room_id": rid,
            "title": str(row.get("label") or ""),
            "anchor_name": str(row.get("nickName") or row.get("nickname") or ""),
        })
        if len(rooms) >= limit:
            break
    return rooms


def parse_kugou_room(payload: Dict[str, Any], room_id: str) -> Dict[str, Any]:
    """``getEnterRoomInfo``：``liveType=-1`` 关播、有 ``liveSessionId`` 在播。

    参照项目的判定口径：``liveType`` -1 明确关播；有 ``liveSessionId`` 明确在播；
    其余（字段缺失 / 未知取值 / 房间不存在）一律不下结论，由上层判 ``unknown``。
    """
    root = payload or {}
    if str(root.get("code")) not in ("0", "OK"):
        return {"status": "", "reason": f"getEnterRoomInfo code={root.get('code')}"}
    data = root.get("data")
    if not isinstance(data, dict) or not data:
        return {"status": "", "reason": "getEnterRoomInfo 没有该房间"}
    info = data.get("normalRoomInfo")
    info = info if isinstance(info, dict) else {}
    live_type = data.get("liveType", info.get("liveType"))
    session = str(data.get("liveSessionId") or info.get("liveSessionId") or "")
    if str(live_type) == "-1":
        state = "offline"
    elif session:
        state = "live"
    else:
        state = ""
    # 酷狗没有独立的房间标题字段：``publicMesg``（房间公告）是这个平台唯一
    # 由主播填写、且跟着房间走的文案，参照项目也拿它当标题。取不到就留空，
    # 由上层回落成「酷狗直播 · 房间号」，**不编造标题**。
    return {
        "status": state,
        "reason": "" if state else f"liveType={live_type} 且无 liveSessionId，证据不足",
        "title": str(info.get("publicMesg") or ""),
        "anchor_name": str(info.get("nickName") or ""),
        "anchor_id": str(
            info.get("userId") or info.get("kugouId") or data.get("kugouId") or room_id
        ),
        "live_started_at": 0.0,
    }


def kugou_play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``streamaddr`` 的多线路摊平：先 FLV，再 HLS，按线路顺序、URL 去重。

    ``status != 1`` 表示这一刻没有可播放的流，返回空列表由上层
    ``StreamUnavailable`` 抛出——不返回「成功的空结果」。
    """
    root = payload or {}
    data = root.get("data")
    if not isinstance(data, dict) or str(data.get("status")) != "1":
        return []
    lines = data.get("lines")
    if not isinstance(lines, list):
        return []
    headers = {"Referer": KUGOU_ORIGIN + "/", "Origin": KUGOU_ORIGIN}
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for flv_only in (True, False):
        for line in lines:
            if not isinstance(line, dict):
                continue
            for profile in line.get("streamProfiles") or []:
                if not isinstance(profile, dict):
                    continue
                key = "httpsFlv" if flv_only else "httpsHls"
                for url in profile.get(key) or []:
                    url = str(url or "").strip()
                    if not url or url in seen:
                        continue
                    parsed = urlparse(url)
                    if parsed.scheme not in ("http", "https") or not parsed.hostname:
                        continue
                    seen.add(url)
                    out.append({
                        "url": url,
                        "protocol": "flv" if flv_only else "hls",
                        "headers": headers,
                        "quality_id": str(profile.get("rate") or ""),
                    })
    return out


def kugou_room_from_list(payload: Dict[str, Any]) -> str:
    """推荐列表的第一个房间号；取不到返回空串。"""
    rooms = parse_kugou_rooms(payload, limit=1)
    return rooms[0]["room_id"] if rooms else ""


# ------------------------------------------------------------- 百度直播 pclive
# 链路（参照项目 baidulive_api.dart / baidulive_site.dart）：
#   1) PC feed：POST ``tiebac.baidu.com/livefeed/feed``，表单带
#      ``sign = md5(按字段名排序的 k=v&... & web 常量)``；
#   2) 房间：GET ``mbd.baidu.com/searchbox`` 的命令 371，``data`` 是 JSON；
#   3) 线路：``video.live_flv_url`` / ``live_hls_url``（``*_origin`` 是源站，
#      ``flv-live.bdstatic.com`` 的证书对不上主机名，实际能拉的是 ``hls-live``）。
BAIDU_ORIGIN = "https://live.baidu.com"
BAIDU_FEED_URL = "https://tiebac.baidu.com/livefeed/feed"
BAIDU_ROOM_HOST = "mbd.baidu.com"
BAIDU_ROOM_PATH = "/searchbox"
BAIDU_FEED_SECRET = "CtmXzYPtdE58nCCcvqM0ectyqW3N5rfY"
BAIDU_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
_BAIDU_DID_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"


def baidu_device_id(rng: Optional[random.Random] = None) -> str:
    """feed 与房间命令共用的 ``device_id``：16 位小写字母数字。"""
    generator = rng or random.Random()
    return "".join(generator.choice(_BAIDU_DID_ALPHABET) for _ in range(16))


def baidu_feed_sign(fields: Dict[str, str]) -> str:
    """feed 签名：除 ``sign`` 外按字段名排序拼 ``k=v&...``，末尾接 ``&常量``。"""
    canonical = "&".join(f"{key}={fields[key]}" for key in sorted(fields) if key != "sign")
    return hashlib.md5(f"{canonical}&{BAIDU_FEED_SECRET}".encode("utf-8")).hexdigest()


def baidu_feed_form(
    device_id: str,
    millis: int,
    *,
    first: bool = True,
    tab: str = "rec",
    channel_id: str = "570",
    session_id: str = "",
    refresh_index: int = 0,
) -> Dict[str, str]:
    """PC feed 的表单字段（顺序与参照项目一致，签名自己算）。"""
    form = {
        "appname": "pclive",
        "sid": "",
        "ua": "320_480_pc_1.0_0",
        "uid": device_id,
        "timestamp": str(int(millis) // 1000),
        "source": "pclive",
        "resource": "banner,tab,feed" if first else "feed",
        "scene": "pc_channel",
        "session_id": "" if first else session_id,
        "refresh_type": "0" if first else "1",
        "refresh_index": str(refresh_index),
        "tab": tab,
        "channel_id": str(channel_id),
    }
    form["sign"] = baidu_feed_sign(form)
    return form


def parse_baidu_feed(payload: Dict[str, Any], limit: int = 10) -> List[Dict[str, str]]:
    """feed 的 ``items``：``live_status=1`` 才是在播，其它状态不在此下结论。"""
    data = (payload or {}).get("data")
    feed = (data or {}).get("feed") if isinstance(data, dict) else None
    items = (feed or {}).get("items") if isinstance(feed, dict) else None
    if not isinstance(items, list):
        return []
    rooms: List[Dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("room_id") or "")
        if not rid.isdigit():
            continue
        rooms.append({
            "room_id": rid,
            "title": str(item.get("title") or ""),
            "anchor_name": str(item.get("uname") or item.get("author") or ""),
            "live_status": str(item.get("live_status") or ""),
        })
        if len(rooms) >= limit:
            break
    return rooms


def baidu_room_query(room_id: str, device_id: str, millis: int) -> Dict[str, str]:
    """房间命令 371 的 query；``data`` 是 JSON 字符串。"""
    share_task = json.dumps({"room_id": room_id}, separators=(",", ":"))
    data = json.dumps(
        {
            "data": {"room_id": room_id, "device_id": device_id, "source_type": 0},
            "replay_slice": 0,
            "nid": "",
            "schemeParams": {
                "src_pre": "pc",
                "src_suf": "other",
                "bd_vid": "",
                "share_uid": "",
                "share_cuk": "",
                "share_ecid": "",
                "zb_tag": "",
                "shareTaskInfo": share_task,
                "share_from": "",
                "ext_params": "",
                "nid": "",
            },
        },
        separators=(",", ":"),
    )
    return {
        "cmd": "371",
        "action": "star",
        "service": "bdbox",
        "osname": "pc",
        "data": data,
        "ua": "360_740_ANDROID_0",
        "bd_vid": "",
        "uid": device_id,
        "_": str(int(millis)),
    }


def parse_baidu_room(payload: Dict[str, Any], room_id: str) -> Dict[str, Any]:
    """命令 371：``status`` 0 在播 / 2、20 关播 / 3 已结束 / -1、1 预告。

    其它取值（含结构改版）一律不下结论。``is_forbidden_url`` / ``ban_status``
    大于 0 时即便在播也拿不到流，按证据不足处理并写明原因。
    """
    data = (payload or {}).get("data")
    command = (data or {}).get("371") if isinstance(data, dict) else None
    if not isinstance(command, dict):
        return {"status": "", "reason": "searchbox 没有命令 371 的结果"}
    video = command.get("video") if isinstance(command.get("video"), dict) else {}
    host = command.get("host") if isinstance(command.get("host"), dict) else {}
    raw_status = command.get("status")
    if str(command.get("is_forbidden_url") or "0") not in ("0", "") or str(
        command.get("ban_status") or "0"
    ) not in ("0", ""):
        return {
            "status": "",
            "reason": "房间被禁播或封禁（is_forbidden_url / ban_status），证据不足",
        }
    state = {"0": "live", "2": "offline", "20": "offline", "3": "ended", "-1": "preview", "1": "preview"}.get(
        str(raw_status), ""
    )
    started = command.get("create_time") or 0
    started_at = 0.0
    try:
        value = float(started)
    except (TypeError, ValueError):
        value = 0.0
    if value > 1e12:  # 毫秒时间戳
        value /= 1000.0
    if value > 0:
        started_at = value
    return {
        "status": state,
        "reason": "" if state else f"status={raw_status}，证据不足",
        "title": str(video.get("title") or ""),
        "anchor_name": str(host.get("nick_name") or host.get("name") or ""),
        "anchor_id": str(host.get("uk") or ""),
        "live_started_at": started_at,
    }


def baidu_play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """命令 371 的 ``video`` 里摊平线路：先 FLV 后 HLS，同 URL 去重。

    优先用 ``live_flv_url`` / ``live_hls_url``（实际能拉的一层），``*_origin``
    是源站（``flv-live.bdstatic.com`` 的证书对不上主机名，拉流会 TLS 失败，
    交给多线路游标跳过）。
    """
    data = (payload or {}).get("data")
    command = (data or {}).get("371") if isinstance(data, dict) else None
    video = (command or {}).get("video") if isinstance(command, dict) else None
    if not isinstance(video, dict):
        return []
    headers = {"Referer": BAIDU_ORIGIN + "/", "Origin": BAIDU_ORIGIN}
    keys = (
        "live_flv_url",
        "live_flv_url_origin",
        "live_hls_url",
        "live_hls_url_origin",
    )
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for key in keys:
        url = str(video.get(key) or "").strip()
        if not url or url in seen:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        seen.add(url)
        lines.append({
            "url": url,
            "protocol": "hls" if parsed.path.lower().endswith(".m3u8") else "flv",
            "headers": headers,
            "quality_id": "",
        })
    return lines


# ------------------------------------------------------------- 六间房 sixroom
# 链路（参照项目 sixroom_api.dart / sixroom_site.dart）：
#   1) 移动端列表 ``coop-mobile-getlivelistnew.php`` 拿 ``rid`` / ``uid``；
#   2) ``coop-mobile-inroom.php`` 表单 POST（``ruid`` 是主播 uid）拿
#      ``liveinfo.id`` / ``liveinfo.flvtitle`` 与各条线路；
#   3) 线路地址是 ``https://wlive.6rooms.com/httpflv/<flvTitle>.flv``，
#      ``flvTitle`` 形如 ``v<uid>-<liveId>``（可选 ``-many``）。
# 状态判定按参照项目：``liveInfo.id`` 与 ``flvtitle`` 都非空才算在播，否则关播；
# 两者都拿不到（结构改版）判证据不足。
SIXROOM_ORIGIN = "https://v.6.cn"
SIXROOM_LIST_PATH = "/coop/mobile/index.php"
SIXROOM_INROOM_PATH = "/coop/mobile/index.php?padapi=coop-mobile-inroom.php"
SIXROOM_MEDIA_BASE = "https://wlive.6rooms.com/httpflv"
SIXROOM_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)


def sixroom_list_params(page: int = 1, size: int = 10, kind: str = "u0") -> Dict[str, str]:
    """移动端列表参数（``type`` u0 是通用直播列表）。"""
    return {
        "padapi": "coop-mobile-getlivelistnew.php",
        "av": "3.1",
        "encpass": "",
        "logiuid": "",
        "isnew": "1",
        "size": str(size),
        "p": str(page),
        "type": kind,
    }


def sixroom_inroom_form(user_id: str) -> Dict[str, str]:
    """inroom 表单：``ruid`` 是主播 uid（不是房间号）。"""
    return {
        "av": "3.1",
        "encpass": "",
        "logiuid": "",
        "project": "v6iphone",
        "rate": "1",
        "rid": "",
        "ruid": str(user_id),
    }


def _sixroom_cards(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    content = (payload or {}).get("content")
    if not isinstance(content, dict):
        return []
    rows: List[Dict[str, Any]] = []
    for value in content.values():
        if isinstance(value, list):
            rows.extend(item for item in value if isinstance(item, dict))
    return rows


def parse_sixroom_cards(payload: Dict[str, Any], limit: int = 10) -> List[Dict[str, str]]:
    """列表卡片：``rid`` 是房间号、``uid`` 是主播 id，两个都要有才收。"""
    rooms: List[Dict[str, str]] = []
    for card in _sixroom_cards(payload):
        rid = str(card.get("rid") or "")
        uid = str(card.get("uid") or "")
        if not rid.isdigit() or not uid.isdigit():
            continue
        rooms.append({
            "room_id": rid,
            "user_id": uid,
            "title": str(card.get("livetitle") or card.get("userMood") or ""),
            "anchor_name": str(card.get("username") or ""),
        })
        if len(rooms) >= limit:
            break
    return rooms


def parse_sixroom_room(payload: Dict[str, Any], room_id: str) -> Dict[str, Any]:
    """inroom：``flag != 001`` 视为拿不到；``liveinfo.id`` + ``flvtitle`` 都在才在播。"""
    root = payload or {}
    if str(root.get("flag")) != "001":
        return {"status": "", "reason": f"inroom flag={root.get('flag')}"}
    content = root.get("content")
    if not isinstance(content, dict):
        return {"status": "", "reason": "inroom 没有 content"}
    room_info = content.get("roominfo") if isinstance(content.get("roominfo"), dict) else {}
    live_info = content.get("liveinfo") if isinstance(content.get("liveinfo"), dict) else {}
    if not room_info or not live_info:
        return {"status": "", "reason": "inroom 没有 roominfo / liveinfo"}
    actual_room = str(room_info.get("rid") or "")
    if actual_room and actual_room != str(room_id):
        return {"status": "", "reason": f"inroom 回的房间是 {actual_room}，与请求不符"}
    live_id = str(live_info.get("id") or "")
    flv_title = str(live_info.get("flvtitle") or "")
    restricted = bool(content.get("isPriveRoom")) or bool(content.get("blackScreenInfo"))
    if live_id and (flv_title or restricted):
        state = "live"
    elif live_id or flv_title:
        state = "offline"
    else:
        # liveinfo 里两个关键字段都没有：结构改版，证据不足。
        # 参照项目这里会直接抛 ApiChanged，我们不让房间静默变 offline。
        state = ""
    started = live_info.get("starttime") or 0
    started_at = 0.0
    try:
        value = float(started)
    except (TypeError, ValueError):
        value = 0.0
    if value > 1e12:
        value /= 1000.0
    if value > 0:
        started_at = value
    return {
        "status": state,
        "reason": "" if state else "inroom 缺少 liveinfo 关键字段，证据不足",
        # liveinfo.title 可能为空（主播没填），回落到 roominfo.userMood
        # （参照项目的口径）；两者都没有就留空，由上层回落成「六间房 · 房间号」。
        "title": str(live_info.get("title") or room_info.get("userMood") or ""),
        "anchor_name": str(room_info.get("alias") or ""),
        "anchor_id": str(room_info.get("id") or ""),
        "live_started_at": started_at,
        "flv_title": flv_title,
        "restricted": restricted,
    }


def sixroom_play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """inroom 的线路：``liveinfo.content[<lane>].flvtitle`` → media 地址。

    只认 ``v<uid>-<liveId>``（可选 ``-many``）形态的 ``flvTitle``，与参照项目
    同口径；同 URL 去重，保持线路顺序。
    """
    root = payload or {}
    content = root.get("content")
    live_info = (content or {}).get("liveinfo") if isinstance(content, dict) else None
    if not isinstance(live_info, dict):
        return []
    live_id = str(live_info.get("id") or "")
    if not live_id.isdigit():
        return []
    # ``liveinfo`` 本身没有 uid，uid 在每条线路里：只校验「v<uid>-<本场 liveId>」
    # 的形态，liveId 必须与本次直播一致，uid 部分只要求是数字。
    pattern = re.compile(rf"^v\d+-{re.escape(live_id)}(?:-many)?$")
    lanes = live_info.get("content")
    titles: List[str] = []
    if isinstance(lanes, dict):
        for lane in lanes.values():
            if not isinstance(lane, dict):
                continue
            for key in ("flvtitle", "flvTitleForPC", "flvTitleForMobile"):
                value = str(lane.get(key) or "")
                if value and value not in titles:
                    titles.append(value)
            info = lane.get("streamInfo")
            if isinstance(info, dict):
                for value in info:
                    if isinstance(value, str) and value not in titles:
                        titles.append(value)
    headers = {"Referer": SIXROOM_ORIGIN + "/"}
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for title in titles:
        if not pattern.match(title):
            continue
        url = f"{SIXROOM_MEDIA_BASE}/{title}.flv"
        if url in seen:
            continue
        seen.add(url)
        lines.append({
            "url": url,
            "protocol": "flv",
            "headers": headers,
            "quality_id": "",
        })
    return lines


# --------------------------------------------------------- 猫耳 FM missevan
# 链路（参照项目 missevan_api.dart / missevan_site.dart）：
#   一个请求 ``GET https://fm.missevan.com/api/v2/live/<room_id>`` 拿全：
#   ``info.room.status.open`` 是状态（1 在播 / 0 关播）、``info.room`` 是标题与
#   主播、``info.room.channel.flv_pull_url`` / ``hls_pull_url`` 是线路。
#   语音平台：只有一档「原画」，FLV 与 HLS 是同一路流的两种封装，先 FLV
#   （建立起来的 FLV 连接比 HLS 播放列表活得久）。
MISSEVAN_ORIGIN = "https://fm.missevan.com"
MISSEVAN_LIVE_PATH = "/api/v2/live/"
MISSEVAN_UA = "Mozilla/5.0"
MISSEVAN_HEADERS = {
    "Referer": MISSEVAN_ORIGIN + "/",
    "Origin": MISSEVAN_ORIGIN,
    "User-Agent": MISSEVAN_UA,
}
MISSEVAN_MEDIA_HOST_SUFFIX = ".bilivideo.com"
MISSEVAN_NOT_FOUND_CODE = 500030004


def missevan_id(value: Any) -> str:
    """房间号 / 主播 id：1–18 位、不带前导零的数字。"""
    text = str(value or "").strip()
    return text if re.fullmatch(r"[1-9][0-9]{0,17}", text) else ""


def missevan_media_url(value: Any, protocol: str) -> str:
    """一条拉流地址：必须是对应封装的 ``*.bilivideo.com`` 地址，否则丢弃。"""
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    if not parsed.hostname.endswith(MISSEVAN_MEDIA_HOST_SUFFIX):
        return ""
    suffix = ".m3u8" if protocol == "hls" else ".flv"
    return text if parsed.path.endswith(suffix) else ""


def parse_missevan_room(payload: Dict[str, Any], room_id: str) -> Dict[str, Any]:
    """``live/<id>``：状态只认 ``status.open`` 的 1 / 0，其余算证据不足。

    未知错误码不猜「关播」：只有 ``500030004`` 明确是「没有这个房间」，
    其余非 0 的 code 一律按结构改版处理。
    """
    root = payload or {}
    try:
        code = int(root.get("code"))
    except (TypeError, ValueError):
        return {"status": "", "reason": "live 接口没有 code"}
    if code == MISSEVAN_NOT_FOUND_CODE:
        return {"status": "", "reason": "live 接口没有这个房间"}
    if code != 0:
        return {"status": "", "reason": f"live 接口 code={code}"}
    info = root.get("info")
    room = info.get("room") if isinstance(info, dict) else None
    if not isinstance(room, dict):
        return {"status": "", "reason": "live 接口没有 info.room"}
    actual = missevan_id(room.get("room_id"))
    if actual and actual != str(room_id):
        return {"status": "", "reason": f"live 接口回的房间是 {actual}，与请求不符"}
    state = room.get("status") if isinstance(room.get("status"), dict) else {}
    try:
        opened = int(state.get("open"))
    except (TypeError, ValueError):
        opened = -1
    if opened == 1:
        status = "live"
    elif opened == 0:
        status = "offline"
    else:
        return {"status": "", "reason": f"live 接口 status.open={state.get('open')}"}
    started = 0.0
    try:
        millis = float(state.get("open_time") or 0)
    except (TypeError, ValueError):
        millis = 0.0
    if 946684800000 <= millis < 10000000000000:
        started = millis / 1000.0
    return {
        "status": status,
        "reason": "",
        "title": str(room.get("name") or ""),
        "anchor_name": str(room.get("creator_username") or ""),
        "anchor_id": missevan_id(room.get("creator_id")),
        "live_started_at": started,
    }


def missevan_play_lines(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """先 FLV 后 HLS；缺一路只少一条线路，不整体失败。"""
    info = (payload or {}).get("info")
    room = info.get("room") if isinstance(info, dict) else None
    channel = room.get("channel") if isinstance(room, dict) else None
    if not isinstance(channel, dict):
        return []
    headers = dict(MISSEVAN_HEADERS)
    lines: List[Dict[str, Any]] = []
    seen: set = set()
    for protocol, key in (("flv", "flv_pull_url"), ("hls", "hls_pull_url")):
        url = missevan_media_url(channel.get(key), protocol)
        if not url or url in seen:
            continue
        seen.add(url)
        lines.append({"url": url, "protocol": protocol, "headers": headers, "quality_id": ""})
    return lines


# ------------------------------------------------------------- 微博直播 weibo
# 链路（参照项目 weibo_api.dart / weibo_site.dart）：
#   ``GET https://weibo.com/l/!/2/wblive/room/show_pc_live.json?live_id=<id>``
#   一次拿全状态与媒体地址。一场直播一个 id（``1022:232132…``），主播 uid
#   不是房间号；主播下一场是新房间，所以不做「跟到下一场」。
#   ``status`` 1 在播 / 3 已结束有回放 / 5 已结束；``play_switch`` 0 表示播放
#   被关掉；``watch_limit`` 非 0 表示有观看限制（好友、本人、付费、仅 App）。
#   后两种情况即便在播也拿不到媒体地址，如实说明原因。
WEIBO_ORIGIN = "https://weibo.com"
WEIBO_DETAIL_PATH = "/l/!/2/wblive/room/show_pc_live.json"
WEIBO_UA = "Mozilla/5.0"
WEIBO_HEADERS = {"Referer": WEIBO_ORIGIN + "/l/wblive/", "User-Agent": WEIBO_UA}
# 微博的媒体 CDN 不带任何请求头也放行（参照项目实测：无 UA / Mozilla / libmpv 均可）
WEIBO_MEDIA_HEADERS: Dict[str, str] = {}
WEIBO_OK_CODE = 100000
WEIBO_MISSING_CODE = 27401
_WEIBO_LIVE_ID = re.compile(r"^[0-9]{3,8}:[0-9A-Za-z]{16,48}$")


def weibo_live_id(value: Any) -> str:
    """一场直播的 id：``<3–8 位数字>:<16–48 位字母数字>``。"""
    text = str(value or "").strip()
    return text if _WEIBO_LIVE_ID.match(text) else ""


def weibo_media_url(value: Any) -> str:
    """普通 http(s) 地址才收：带反斜杠 / 空白 / 用户信息 / 片段的丢掉。"""
    if not isinstance(value, str) or not value:
        return ""
    if value != value.strip() or re.search(r"[\\\s]", value):
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    if "@" in (parsed.netloc or "") or parsed.fragment:
        return ""
    return value


def parse_weibo_room(payload: Dict[str, Any], live_id: str) -> Dict[str, Any]:
    """``show_pc_live``：状态、观看限制与媒体地址一次读完。"""
    root = payload or {}
    try:
        code = int(root.get("code"))
        error = int(root.get("error_code"))
    except (TypeError, ValueError):
        return {"status": "", "reason": "show_pc_live 没有 code / error_code"}
    if error == WEIBO_MISSING_CODE:
        return {"status": "", "reason": "show_pc_live 没有这场直播"}
    if code != WEIBO_OK_CODE or error != 0:
        return {"status": "", "reason": f"show_pc_live code={code} error_code={error}"}
    item = root.get("data")
    if not isinstance(item, dict):
        return {"status": "", "reason": "show_pc_live 没有 data"}
    actual = str(item.get("liveId") or "")
    if actual != str(live_id):
        return {"status": "", "reason": f"show_pc_live 回的是 {actual}，与请求不符"}
    try:
        state = int(item.get("status"))
        limit = int(item.get("watch_limit"))
        switch = int(item.get("play_switch"))
    except (TypeError, ValueError):
        return {"status": "", "reason": "show_pc_live 缺 status / watch_limit / play_switch"}
    user = item.get("user") if isinstance(item.get("user"), dict) else {}
    started = 0.0
    try:
        millis = float(item.get("startTime") or 0)
    except (TypeError, ValueError):
        millis = 0.0
    if 1000000000000 <= millis < 10000000000000:
        started = millis / 1000.0
    if switch == 0:
        access = "disabled"
    elif limit != 0:
        access = "restricted"
    else:
        access = "public"
    if state == 1:
        status = "live"
    elif state in (3, 5):
        # 3 是「已结束、留了回放」，5 是「已结束」：都不是在播，录制不该起。
        status = "offline"
    else:
        return {"status": "", "reason": f"show_pc_live status={state}"}
    reason = ""
    if access == "disabled":
        reason = "播放开关关闭（play_switch=0），拿不到媒体地址"
    elif access == "restricted":
        reason = f"观看受限（watch_limit={limit}），拿不到媒体地址"
    elif state == 3:
        reason = "本场已结束，只剩回放"
    urls: List[Dict[str, str]] = []
    if status == "live" and access == "public":
        seen: set = set()
        for key in ("live_origin_flv_url", "live_origin_hls_url"):
            url = weibo_media_url(item.get(key))
            if not url or url in seen:
                continue
            seen.add(url)
            protocol = "hls" if urlparse(url).path.lower().endswith(".m3u8") else "flv"
            urls.append({"url": url, "protocol": protocol})
        if not urls:
            reason = "在播但没有媒体地址"
    return {
        "status": status,
        "reason": reason,
        "title": html_module.unescape(str(item.get("title") or "")),
        "anchor_name": html_module.unescape(str(user.get("screenName") or "")),
        "anchor_id": str(user.get("uid") or ""),
        "live_started_at": started,
        "urls": urls,
    }


def weibo_play_lines(room: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把 ``parse_weibo_room`` 的地址包成线路；媒体 CDN 不需要请求头。"""
    return [
        {
            "url": item["url"],
            "protocol": item["protocol"],
            "headers": dict(WEIBO_MEDIA_HEADERS),
            "quality_id": "",
        }
        for item in (room or {}).get("urls") or []
        if isinstance(item, dict) and item.get("url")
    ]


# ---------------------------------------------------------------- 映客 inke
# 链路（参照项目 inke_api.dart / inke_site.dart）：
#   1) 网站 ``web/live_share_pc?uid=<uid>``：``error_code`` 1099999920 明确
#      「当前用户无直播」，其余非 0 是结构改版；
#   2) App ``api/live/now_publish?id=<uid>``：当前这场直播 + 带签名的线路
#      （``stream_addr`` 是网宿 H.264 转码，``stream_multi_addr`` 是即构原画）。
#   房间号是主播 uid；每场直播的 liveid 会变，不是房间身份。
INKE_ORIGIN = "https://www.inke.cn"
INKE_WEB_API = "https://webapi.busi.inke.cn/web"
INKE_APP_API = "https://service.inke.cn/api/live"
INKE_UA = "Mozilla/5.0"
INKE_HEADERS = {"Referer": INKE_ORIGIN + "/", "Origin": INKE_ORIGIN, "User-Agent": INKE_UA}
INKE_NO_LIVE_CODE = 1099999920
INKE_PLACEHOLDER_TITLE = "正在直播中"
INKE_WANGSU_HOST = "live-pull-ws.ikstatic.cn"
INKE_ZEGO_HOST = "live-pull-zego.ikstatic.cn"


def inke_uid(value: Any) -> str:
    """uid / liveid：1–18 位、不带前导零的数字。"""
    text = str(value or "").strip()
    return text if re.fullmatch(r"[1-9][0-9]{0,17}", text) else ""


def _inke_title(value: Any) -> str:
    text = str(value or "").strip()
    return "" if text == INKE_PLACEHOLDER_TITLE else text


def parse_inke_room(payload: Dict[str, Any], uid: str) -> Dict[str, Any]:
    """``live_share_pc``：只认 1099999920 为「关播」，其余异常算证据不足。"""
    root = payload or {}
    try:
        code = int(root.get("error_code"))
    except (TypeError, ValueError):
        return {"status": "", "reason": "live_share_pc 没有 error_code"}
    if code == INKE_NO_LIVE_CODE:
        return {"status": "offline", "reason": "", "title": "", "anchor_name": "", "anchor_id": uid, "live_started_at": 0.0}
    if code != 0:
        return {"status": "", "reason": f"live_share_pc error_code={code}"}
    info = root.get("data")
    if not isinstance(info, dict):
        return {"status": "", "reason": "live_share_pc 没有 data"}
    if inke_uid(info.get("live_uid")) != str(uid):
        return {"status": "", "reason": "live_share_pc 不是这个主播的房间"}
    if str(info.get("status")) not in ("1", "True", "true"):
        return {"status": "", "reason": f"live_share_pc status={info.get('status')}"}
    owner = info.get("media_info") if isinstance(info.get("media_info"), dict) else {}
    if inke_uid(owner.get("inke_id")) != str(uid):
        return {"status": "", "reason": "live_share_pc 的 media_info 不是这个主播"}
    nick = str(owner.get("nick") or "").strip()
    if not nick:
        return {"status": "", "reason": "live_share_pc 没有主播昵称"}
    title = _inke_title(info.get("live_name"))
    return {
        "status": "live",
        "reason": "",
        "title": title or nick,
        "anchor_name": nick,
        "anchor_id": uid,
        "live_started_at": 0.0,
        "live_id": inke_uid(info.get("liveid")),
    }


def _inke_pull_url(value: Any, host: str, path: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or parsed.hostname != host:
        return ""
    if parsed.path != path or parsed.fragment or "@" in (parsed.netloc or ""):
        return ""
    return text


def inke_play_lines(payload: Dict[str, Any], uid: str) -> List[Dict[str, Any]]:
    """``now_publish``：先原画（即构）后网宿 H.264；地址必须属于本场直播。"""
    root = payload or {}
    try:
        code = int(root.get("dm_error"))
    except (TypeError, ValueError):
        return []
    if code != 0:
        return []
    live = root.get("live")
    if not isinstance(live, dict):
        return []
    if inke_uid(live.get("creator")) != str(uid):
        return []
    if str(live.get("status")) != "1":
        return []
    live_id = inke_uid(live.get("id"))
    if not live_id:
        return []
    headers = dict(INKE_HEADERS)
    candidates = (
        ("flv", _inke_pull_url(live.get("stream_multi_addr"), INKE_ZEGO_HOST, f"/inkemain/{live_id}_0_en.flv")),
        ("flv", _inke_pull_url(live.get("stream_addr"), INKE_WANGSU_HOST, f"/live/{live_id}_t.flv")),
    )
    lines: List[Dict[str, Any]] = []
    seen: set = set()
    for protocol, url in candidates:
        if not url or url in seen:
            continue
        seen.add(url)
        lines.append({"url": url, "protocol": protocol, "headers": headers, "quality_id": ""})
    return lines


# ------------------------------------------------------------ 克拉克拉 kilakila
# 链路（参照项目 kilakila_api.dart / kilakila_site.dart）：
#   1) ``GET https://live.hongrenshuo.com.cn/Tg/personalH5?uid=<uid>``：
#      ``data.userResp`` 是主播、``data.liveCard`` 是当前这场直播；``liveCard``
#      只有 ``roomSourceType`` / ``recommendSource`` 两个路由字段时表示没在播；
#   2) ``GET https://live.kilakila.cn/LiveRoom/getRoomInfo?roomId=<本场 id>``：
#      ``b.flvPlayUrl`` / ``b.hlsPlayUrl`` 是带 ``auth_key`` 的线路。
#   房间号是主播 uid；每场直播的 ``roomIdStr`` 会变。状态 4 在播、10 已结束。
KILAKILA_ORIGIN = "https://live.kilakila.cn"
KILAKILA_OWNER_HOST = "live.hongrenshuo.com.cn"
KILAKILA_MEDIA_HOST = "pull.live.hongrenshuo.com.cn"
KILAKILA_PROFILE_PATH = "/Tg/personalH5"
KILAKILA_ROOM_INFO_PATH = "/LiveRoom/getRoomInfo"
KILAKILA_UA = "Mozilla/5.0"
KILAKILA_HEADERS = {"Referer": KILAKILA_ORIGIN + "/", "User-Agent": KILAKILA_UA}
KILAKILA_NO_ANCHOR_CODE = 1013
KILAKILA_NO_ROOM_CODE = 5201
KILAKILA_REPLAY_CODE = 5966
KILAKILA_LIVE_STATUS = 4
KILAKILA_ENDED_STATUS = 10
_KILAKILA_ROUTING_KEYS = frozenset({"roomSourceType", "recommendSource"})


def kilakila_uid(value: Any) -> str:
    """uid / 本场直播 id：1–32 位、不带前导零的数字。"""
    text = str(value or "").strip()
    return text if re.fullmatch(r"[1-9][0-9]{0,31}", text) else ""


def _kilakila_code(payload: Dict[str, Any]) -> int:
    try:
        return int((payload or {}).get("code"))
    except (TypeError, ValueError):
        return -1


def parse_kilakila_profile(payload: Dict[str, Any], uid: str) -> Dict[str, Any]:
    """``personalH5``：主播与当前这场直播；``liveCard`` 只有路由字段即没在播。"""
    root = payload or {}
    code = _kilakila_code(root)
    if code == KILAKILA_NO_ANCHOR_CODE:
        return {"status": "", "reason": "personalH5 没有这个主播"}
    if code != 200:
        return {"status": "", "reason": f"personalH5 code={code}"}
    data = root.get("data")
    user = data.get("userResp") if isinstance(data, dict) else None
    if not isinstance(user, dict):
        return {"status": "", "reason": "personalH5 没有 userResp"}
    nick = str(user.get("nickname") or "").strip()
    if not nick:
        return {"status": "", "reason": "personalH5 没有主播昵称"}
    if user.get("id") is not None and kilakila_uid(user.get("id")) != str(uid):
        return {"status": "", "reason": "personalH5 不是这个主播"}
    card = data.get("liveCard") if isinstance(data, dict) else None
    card = card if isinstance(card, dict) else {}
    if not card or set(card) <= _KILAKILA_ROUTING_KEYS:
        return {
            "status": "offline",
            "reason": "",
            "title": "",
            "anchor_name": nick,
            "anchor_id": uid,
            "live_started_at": 0.0,
            "broadcast_id": "",
        }
    if kilakila_uid(card.get("uid")) != str(uid):
        return {"status": "", "reason": "liveCard 不是这个主播的"}
    broadcast_id = kilakila_uid(card.get("roomIdStr"))
    if not broadcast_id:
        return {"status": "", "reason": "liveCard 没有 roomIdStr"}
    try:
        state = int(card.get("status"))
    except (TypeError, ValueError):
        return {"status": "", "reason": f"liveCard status={card.get('status')}"}
    if state == KILAKILA_LIVE_STATUS:
        status = "live"
    elif state == KILAKILA_ENDED_STATUS:
        status = "offline"
    else:
        return {"status": "", "reason": f"liveCard status={state}"}
    started = 0.0
    try:
        millis = float(card.get("actualTime") or 0)
    except (TypeError, ValueError):
        millis = 0.0
    if 1000000000000 <= millis < 10000000000000:
        started = millis / 1000.0
    try:
        price = float(card.get("goldPrice") or 0)
    except (TypeError, ValueError):
        price = 0.0
    reason = "付费直播，拿不到线路" if price > 0 else ""
    return {
        "status": status,
        "reason": reason,
        "title": str(card.get("title") or ""),
        "anchor_name": nick,
        "anchor_id": uid,
        "live_started_at": started,
        "broadcast_id": broadcast_id,
        "paid": price > 0,
    }


def kilakila_media_url(value: Any, broadcast_id: str, protocol: str) -> str:
    """一条线路：``https://pull.live.hongrenshuo.com.cn/hrs/<本场 id>.<flv|m3u8>``
    且必须带一个非空 ``auth_key``；推流地址与 rtmp 地址一律不收。"""
    text = str(value or "").strip()
    if not text or len(text) > 8192:
        return ""
    parsed = urlparse(text)
    suffix = ".m3u8" if protocol == "hls" else ".flv"
    if parsed.scheme != "https" or parsed.hostname != KILAKILA_MEDIA_HOST:
        return ""
    if parsed.fragment or "@" in (parsed.netloc or ""):
        return ""
    if parsed.path != f"/hrs/{broadcast_id}{suffix}":
        return ""
    match = re.search(r"(?:^|&)auth_key=([^&]+)", parsed.query)
    if not match or not match.group(1):
        return ""
    return text


def parse_kilakila_room_info(payload: Dict[str, Any], broadcast_id: str) -> Dict[str, Any]:
    """``getRoomInfo``：5201 没有这场、5966 历史回放；线路先 FLV 后 HLS。"""
    root = payload or {}
    header = root.get("h") if isinstance(root.get("h"), dict) else {}
    try:
        code = int(header.get("code"))
    except (TypeError, ValueError):
        return {"lines": [], "reason": "getRoomInfo 没有 h.code"}
    if code == KILAKILA_NO_ROOM_CODE:
        return {"lines": [], "reason": "getRoomInfo 没有这场直播"}
    if code == KILAKILA_REPLAY_CODE:
        return {"lines": [], "reason": "getRoomInfo 说这是历史回放"}
    if code != 200:
        return {"lines": [], "reason": f"getRoomInfo code={code}"}
    room = root.get("b") if isinstance(root.get("b"), dict) else None
    if not isinstance(room, dict):
        return {"lines": [], "reason": "getRoomInfo 没有 b"}
    if kilakila_uid(room.get("roomIdStr")) != str(broadcast_id):
        return {"lines": [], "reason": "getRoomInfo 回的是别的场次"}
    headers = dict(KILAKILA_HEADERS)
    lines: List[Dict[str, Any]] = []
    seen: set = set()
    for protocol, key in (("flv", "flvPlayUrl"), ("hls", "hlsPlayUrl")):
        url = kilakila_media_url(room.get(key), broadcast_id, protocol)
        if not url or url in seen:
            continue
        seen.add(url)
        lines.append({"url": url, "protocol": protocol, "headers": headers, "quality_id": ""})
    return {"lines": lines, "reason": "" if lines else "getRoomInfo 没有可用线路"}


# ---------------------------------------------------------------- YY 直播 yy
# 链路（参照项目 yy_api.dart / yy_site.dart）：
#   1) ``GET https://www.yy.com/api/liveInfoDetail/<sid>/<sid>/0``：在播给
#      ``data``，关播 / 未知频道 / 短号一律给 ``data: null``；
#   2) ``data`` 为 null 时读房间页 ``https://www.yy.com/<id>``，从 ``pageInfo``
#      拿规范频道号（短号会变）、主播名与房间名；404 页说明频道不存在；
#   3) 线路走 ``POST https://stream-manager.yy.com/v3/channel/streams``：JSON
#      正文按 ``text/plain`` 发送（Web SDK 就是这么发的），``avp_info_res``
#      里 ``stream_line_addr`` 每条是一个 CDN，``channel_stream_info.streams``
#      里每档 ``json.gear_info`` 给档位。
YY_ORIGIN = "https://www.yy.com"
YY_STREAM_MANAGER = "https://stream-manager.yy.com/v3/channel/streams"
YY_MOBILE_HLS = "https://interface.yy.com/hls/new/get"
YY_API_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
YY_MEDIA_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
YY_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1"
)
YY_SDK_VERSION = "5.23.0-beta.2"
YY_API_HEADERS = {
    "Accept": "*/*",
    "Origin": YY_ORIGIN,
    "Referer": YY_ORIGIN + "/",
    "User-Agent": YY_API_UA,
}
YY_MEDIA_HEADERS = {"Origin": YY_ORIGIN, "Referer": YY_ORIGIN + "/", "User-Agent": YY_MEDIA_UA}
YY_PLACEHOLDER_NAME = "YY用户"
YY_LIVE_SUFFIX = "正在直播"


def yy_channel(value: Any) -> str:
    """YY 频道号：1–16 位、不带前导零的数字。"""
    text = str(value if value is not None else "").strip()
    return text if re.fullmatch(r"[1-9][0-9]{0,15}", text) else ""


def yy_title(value: Any) -> str:
    """房间没起名时 YY 用「<昵称> 正在直播」兜底，去掉后缀还原成昵称。"""
    text = str(value or "").strip()
    if text.endswith(YY_LIVE_SUFFIX):
        return text[: -len(YY_LIVE_SUFFIX)].strip()
    return text


def _yy_name(value: Any) -> str:
    text = str(value or "").strip()
    return "" if text == YY_PLACEHOLDER_NAME else text


def yy_stream_headers(sid: str, ssid: str) -> Dict[str, str]:
    """stream-manager 的请求头：正文声明 ``text/plain``，Referer 到频道页。"""
    return {
        **YY_API_HEADERS,
        "Content-Type": "text/plain;charset=UTF-8",
        "Referer": f"{YY_ORIGIN}/{sid}/{ssid}",
    }


def yy_stream_body(sid: str, ssid: str, gear: int, sequence: int, line: int = -1) -> Dict[str, Any]:
    """stream-manager 的 JSON 正文（Web SDK 的字段，原样照抄形态）。"""
    return {
        "head": {
            "seq": sequence,
            "appidstr": "0",
            "bidstr": "121",
            "cidstr": str(sid),
            "sidstr": str(ssid),
            "uid64": 0,
            "client_type": 108,
            "client_ver": YY_SDK_VERSION,
            "stream_sys_ver": 1,
            "app": "yylive_web",
            "playersdk_ver": YY_SDK_VERSION,
            "thundersdk_ver": "0",
            "streamsdk_ver": YY_SDK_VERSION,
        },
        "client_attribute": {
            "client": "web",
            "model": "web0",
            "cpu": "",
            "graphics_card": "",
            "os": "chrome",
            "osversion": "128.0.0.0",
            "vsdk_version": "",
            "app_identify": "",
            "app_version": "",
            "business": "",
            "width": "1366",
            "height": "768",
            "scale": "",
            "client_type": 8,
            "h265": 0,
        },
        "avp_parameter": {
            "version": 1,
            "client_type": 8,
            "service_type": 0,
            "imsi": 0,
            "send_time": int(sequence) // 1000,
            "line_seq": line,
            "gear": gear,
            "ssl": 1,
            "stream_format": 0,
        },
    }


def yy_stream_lines(payload: Dict[str, Any]) -> Dict[str, Any]:
    """stream-manager 的线路与服务端实际给的档位。

    ``stream_stream_info.streams[].json`` 是字符串里的 JSON，解析失败的当没有；
    ``applied`` 只取第一条线路所属 stream 的 gear，不拿请求值冒充实给档位。
    """
    root = payload or {}
    gears: Dict[str, str] = {}
    streams = (root.get("channel_stream_info") or {}).get("streams") if isinstance(root.get("channel_stream_info"), dict) else None
    if isinstance(streams, list):
        for stream in streams:
            if not isinstance(stream, dict):
                continue
            key = str(stream.get("stream_key") or "")
            if not key:
                continue
            try:
                meta = json.loads(stream.get("json") or "")
            except (TypeError, ValueError):
                continue
            info = meta.get("gear_info") if isinstance(meta, dict) else None
            gear = str((info or {}).get("gear") or "")
            if gear:
                gears[key] = gear
    avp = root.get("avp_info_res") if isinstance(root.get("avp_info_res"), dict) else {}
    addresses = avp.get("stream_line_addr") if isinstance(avp.get("stream_line_addr"), dict) else {}
    headers = dict(YY_MEDIA_HEADERS)
    lines: List[Dict[str, Any]] = []
    seen: set = set()
    applied = ""
    for key, value in addresses.items():
        address = value if isinstance(value, dict) else {}
        cdn = address.get("cdn_info") if isinstance(address.get("cdn_info"), dict) else {}
        url = str(cdn.get("url") or "").strip()
        if url.startswith("//"):
            url = "https:" + url
        if not url or url in seen:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        seen.add(url)
        if not applied:
            applied = gears.get(str(key), "")
        protocol = "hls" if parsed.path.lower().endswith(".m3u8") else "flv"
        lines.append({
            "url": url,
            "protocol": protocol,
            "headers": headers,
            "quality_id": gears.get(str(key), ""),
        })
    return {"lines": lines, "applied": applied}


def parse_yy_live_detail(payload: Dict[str, Any], room_id: str) -> Optional[Dict[str, Any]]:
    """``liveInfoDetail``：``data`` 为 null 表示「不是在播」（也可能是不存在的号）。"""
    root = payload or {}
    try:
        code = int(root.get("resultCode"))
    except (TypeError, ValueError):
        return {"status": "", "reason": "liveInfoDetail 没有 resultCode"}
    if code != 0:
        return {"status": "", "reason": f"liveInfoDetail resultCode={code}"}
    data = root.get("data")
    if data is None:
        return None
    if not isinstance(data, dict):
        return {"status": "", "reason": "liveInfoDetail 的 data 不是对象"}
    sid = yy_channel(data.get("sid")) or yy_channel(room_id)
    ssid = yy_channel(data.get("ssid")) or sid
    if not sid:
        return {"status": "", "reason": "liveInfoDetail 没有 sid"}
    started = 0.0
    try:
        seconds = float(data.get("startTime") or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    if 0 < seconds < 100000000000:
        started = seconds
    return {
        "status": "live",
        "reason": "",
        "sid": sid,
        "ssid": ssid,
        "title": yy_title(data.get("desc")),
        "anchor_name": _yy_name(data.get("name")),
        "anchor_id": str(data.get("uid") or ""),
        "live_started_at": started,
    }


def parse_yy_room_page(html: str, room_id: str) -> Dict[str, Any]:
    """房间页的 ``pageInfo``：短号会在这里给出规范频道号。

    404 页（状态 200 但加载 ``yycom_404``）视为频道不存在；没有 ``pageInfo``
    是结构改版，两者都不猜「关播」。
    """
    page = str(html or "")
    if "yycom_404" in page:
        return {"status": "", "reason": "房间页是 404 页，频道不存在"}
    match = re.search(r"pageInfo\s*=\s*\{[\s\S]*?\};", page)
    if not match:
        return {"status": "", "reason": "房间页没有 pageInfo"}
    source = match.group(0)

    def field(name: str) -> str:
        # 键可能带引号（JSON 对象字面量）也可能不带（JS 字面量），两种都认
        found = re.search(r'\b' + name + r'"?\s*:\s*(?:decodeURIComponent\()?"([^"]*)"', source)
        if not found:
            return ""
        raw = found.group(1)
        if "decodeURIComponent" in found.group(0):
            try:
                return unquote(raw, errors="replace")
            except Exception:  # noqa: BLE001 - 坏转义按原文保留
                return raw
        return raw

    sid = yy_channel(field("sid"))
    if not sid:
        return {"status": "", "reason": "房间页没有 sid"}
    return {
        "status": "offline",
        "reason": "",
        "sid": sid,
        "ssid": yy_channel(field("ssid")) or sid,
        "title": field("roomName"),
        "anchor_name": _yy_name(field("nick")),
        "anchor_id": str(field("uid") or ""),
        "live_started_at": 0.0,
    }


def parse_yy_mobile_hls(text: str) -> Dict[str, Any]:
    """``hls/new/get`` 的 JSONP 形态 ``({…})``：``code`` 0 才有 ``hls``。"""
    body = str(text or "")
    start = body.find("{")
    end = body.rfind("}")
    if start < 0 or end <= start:
        return {"url": "", "reason": "mobile HLS 没有 JSON 对象"}
    try:
        data = json.loads(body[start : end + 1])
    except (TypeError, ValueError):
        return {"url": "", "reason": "mobile HLS 不是 JSON"}
    if not isinstance(data, dict):
        return {"url": "", "reason": "mobile HLS 不是对象"}
    try:
        code = int(data.get("code"))
    except (TypeError, ValueError):
        return {"url": "", "reason": "mobile HLS 没有 code"}
    if code != 0:
        return {"url": "", "reason": f"mobile HLS code={code}"}
    url = str(data.get("hls") or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"url": "", "reason": "mobile HLS 没有可用地址"}
    return {"url": url, "reason": "", "width": data.get("width") or 0, "height": data.get("height") or 0}


# --------------------------------------------------------- 小红书 xiaohongshu
# 链路（参照项目 xiaohongshu_api.dart / xiaohongshu_site.dart）：
#   没有公开目录（参照项目的热门页也是空态，只能靠房间号或分享链接），一个房间
#   就是**一页 HTML**：``GET https://www.xiaohongshu.com/livestream/<room_id>``，
#   状态与线路都在页面里的 hydration 脚本 —— ``window.__INITIAL_STATE__=``
#   之后那段 JSON 的 ``liveStream``。
#   ``pageStatus``：success 是页；error 是「未找到直播间」。``roomInfo.status``
#   2 在播 / 3 已结束，且必须与 ``liveStatus``（success / end）自洽，对不上按
#   结构改版处理，**不猜在播也不猜关播**。``monetizeType`` 非 0 是付费；
#   ``joinLimitTypes`` 1/2 是群聊 / 家族限定、4 是地区限定；这两个字段缺一个就
#   说明不了「公开」，于是不给线路。
#   ``roomInfo.pullConfig`` 是一段 **JSON 字符串**（也容忍直接给对象），
#   h264 / h265 两组，每行 ``master_url`` + ``quality_type`` + ``quality_type_name``。
#   房间号是「一场直播」的号：主播下一场是新号，这里不「跟到下一场」。
XHS_ORIGIN = "https://www.xiaohongshu.com"
XHS_ROOM_PATH = "/livestream/"
XHS_UA = (
    "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 "
    "Chrome/87.0.4280.141 Mobile Safari/537.36"
)
XHS_HEADERS = {"Referer": XHS_ORIGIN + "/", "User-Agent": XHS_UA}
# 播放器与录制用同一套头（页面作 Referer，参照项目的 PlaybackHeaderResolver）
XHS_MEDIA_HEADERS = {"Referer": XHS_ORIGIN + "/", "User-Agent": XHS_UA}
XHS_MEDIA_HOST_SUFFIX = ".xhscdn.com"
XHS_PAGE_LIMIT = 2 * 1024 * 1024
XHS_MAX_ROWS = 32
XHS_STATE_MARKER = "window.__INITIAL_STATE__="
_XHS_ROOM_ID = re.compile(r"^[1-9][0-9]{0,19}$")


def xhs_room_id(value: Any) -> str:
    """房间号：1–20 位、不带前导零的数字（大整数，必须按字符串处理）。"""
    text = str(value or "").strip()
    return text if _XHS_ROOM_ID.match(text) else ""


def _xhs_strip_undefined(source: str) -> str:
    """把字符串外的裸 ``undefined`` 写成 ``null``（只认这一个记号，别的一概不动）。

    全局替换会破坏标题和地址里的同名词；这里按引号状态扫描。
    """
    out: List[str] = []
    quoted = escaped = False
    index = 0
    while index < len(source):
        char = source[index]
        if quoted:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
            out.append(char)
        elif source.startswith("undefined", index):
            out.append("null")
            index += len("undefined") - 1
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _xhs_object_text(source: str, start: int) -> str:
    """从 ``start`` 起截出第一个完整的 JSON 对象文本（按花括号配平）。"""
    depth = 0
    quoted = escaped = False
    for offset in range(start, len(source)):
        char = source[offset]
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start : offset + 1]
    return ""


def xhs_live_stream(html: str) -> Dict[str, Any]:
    """页面里的 ``liveStream``；拿不到就返回 ``{}``，由调用方给出原因。"""
    text = str(html or "")
    if not text:
        return {}
    if len(text) > XHS_PAGE_LIMIT:
        return {}
    index = text.find(XHS_STATE_MARKER)
    if index < 0:
        return {}
    rest = text[index + len(XHS_STATE_MARKER) :]
    brace = rest.find("{")
    if brace < 0:
        return {}
    payload = _xhs_object_text(rest, brace)
    if not payload:
        return {}
    try:
        state = json.loads(_xhs_strip_undefined(payload))
    except (TypeError, ValueError):
        return {}
    if not isinstance(state, dict):
        return {}
    stream = state.get("liveStream")
    return stream if isinstance(stream, dict) else {}


def _xhs_count(value: Any) -> Optional[int]:
    """0 或正整数的计数；``"2"`` 这种字符串形态也认（存档页面里出现过）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
        return int(value.strip())
    return None


def _xhs_restriction(monetization: Any, limits: Any) -> str:
    """``public`` / ``paid`` / ``private`` / ``region`` / ``restricted``；说不清返回 ``""``。"""
    paid = _xhs_count(monetization)
    raw = limits
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return ""
    if not isinstance(raw, list) or len(raw) > 16:
        return ""
    kinds = [_xhs_count(item) for item in raw]
    if any(kind is None for kind in kinds):
        return ""
    if paid is None:
        return ""
    if paid != 0:
        return "paid"
    if 1 in kinds or 2 in kinds:
        return "private"
    if 4 in kinds:
        return "region"
    return "restricted" if any(kind != 0 for kind in kinds) else "public"


def parse_xhs_room(html: str, room_id: str) -> Dict[str, Any]:
    """分享页 → 状态 / 标题 / 主播 / 观看条件 / ``pullConfig``。"""
    state = xhs_live_stream(html)
    if not state:
        return {"status": "", "reason": "分享页里没有 liveStream（页面改版或没有 hydration）"}
    page = state.get("pageStatus")
    if page == "error":
        message = str(state.get("errorMessage") or "").strip()
        return {"status": "", "reason": message or "分享页 pageStatus=error"}
    if page != "success":
        return {"status": "", "reason": f"分享页 pageStatus={page}"}
    data = state.get("roomData") if isinstance(state.get("roomData"), dict) else {}
    info = data.get("roomInfo") if isinstance(data.get("roomInfo"), dict) else {}
    host = data.get("hostInfo") if isinstance(data.get("hostInfo"), dict) else {}
    if not info:
        return {"status": "", "reason": "分享页没有 roomData.roomInfo"}
    actual = str(info.get("roomId") or "").strip()
    if actual and actual != str(room_id):  # 分享页给的是另一场：不算数
        return {"status": "", "reason": f"分享页回的房间是 {actual}，与请求不符"}
    code = _xhs_count(info.get("status"))
    if code is None:
        return {"status": "", "reason": f"分享页 roomInfo.status={info.get('status')}"}
    live_status = str(state.get("liveStatus") or "")
    if code == 2 and live_status != "success":
        return {"status": "", "reason": f"分享页 status=2 但 liveStatus={live_status}"}
    if code == 3 and live_status != "end":
        return {"status": "", "reason": f"分享页 status=3 但 liveStatus={live_status}"}
    if code == 2:
        status = "live"
        if not actual:
            return {"status": "", "reason": "分享页说在播却没有 roomId"}
    elif code == 3:
        status = "offline"
    else:
        return {"status": "", "reason": f"分享页 roomInfo.status={code}"}
    access = _xhs_restriction(info.get("monetizeType"), info.get("joinLimitTypes"))
    reason = ""
    pull_config: Any = None
    if status == "live":
        if access == "paid":
            reason = "付费直播（monetizeType），拿不到公开线路"
        elif access == "private":
            reason = "仅限主播群聊 / 家族（joinLimitTypes），拿不到公开线路"
        elif access == "region":
            reason = "限定地区（joinLimitTypes 地区限制），拿不到公开线路"
        elif access == "restricted":
            reason = "有观看条件（joinLimitTypes），拿不到公开线路"
        elif access == "":
            reason = "分享页没说观看条件（monetizeType / joinLimitTypes 缺一个），不当作公开"
        else:
            pull_config = info.get("pullConfig")
    return {
        "status": status,
        "reason": reason,
        "title": str(info.get("roomTitle") or "").strip(),
        "anchor_name": str(host.get("nickName") or "").strip(),
        "anchor_id": str(host.get("userId") or "").strip(),
        "live_started_at": 0.0,
        "access": access,
        "pull_config": pull_config,
    }


def _xhs_media_url(value: Any, room_id: str) -> str:
    """一行 ``master_url``：必须是 ``*.xhscdn.com`` 上本场的那条 ``/live/<room>.flv|.m3u8``。"""
    text = str(value or "").strip()
    if not text or len(text) > 4096 or text != text.strip() or re.search(r"[\\\s]", text):
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    if not parsed.hostname.endswith(XHS_MEDIA_HOST_SUFFIX):
        return ""
    if "@" in (parsed.netloc or "") or parsed.fragment or parsed.port not in (None, 80, 443):
        return ""
    if parsed.path not in (f"/live/{room_id}.flv", f"/live/{room_id}.m3u8"):
        return ""
    return text


def xhs_play_lines(room: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``pullConfig`` → 线路：h264 在前、每个编码内 FLV 先于 HLS。

    坏行只丢自己那一条，不整体失败；一行可用都没有才由上层抛
    ``StreamUnavailable``（``reason`` 由 ``parse_xhs_room`` 给）。
    """
    config = (room or {}).get("pull_config")
    if isinstance(config, str):
        if not config or len(config) > 65536:
            return []
        try:
            config = json.loads(config)
        except (TypeError, ValueError):
            return []
    if not isinstance(config, dict):
        return []
    room_id = str((room or {}).get("room_id") or "")
    rows: List[Dict[str, Any]] = []
    for codec in ("h264", "h265"):
        group = config.get(codec)
        if group is None:
            continue
        if not isinstance(group, list) or len(group) > XHS_MAX_ROWS:
            continue
        for item in group:
            if not isinstance(item, dict):
                continue
            url = _xhs_media_url(item.get("master_url"), room_id)
            quality = str(item.get("quality_type") or "").strip()
            label = str(item.get("quality_type_name") or "").strip()
            if not url or not quality or len(quality) > 64 or not label or len(label) > 128:
                continue
            rows.append(
                {
                    "url": url,
                    "protocol": "hls" if urlparse(url).path.endswith(".m3u8") else "flv",
                    "codec": codec,
                    "quality_id": quality,
                    "quality_label": label,
                }
            )
    order = {("h264", "flv"): 0, ("h264", "hls"): 1, ("h265", "flv"): 2, ("h265", "hls"): 3}
    rows.sort(key=lambda item: order[(item["codec"], item["protocol"])])
    lines: List[Dict[str, Any]] = []
    seen: set = set()
    for item in rows:
        key = (item["quality_id"], item["url"])
        if key in seen:
            continue
        seen.add(key)
        lines.append(
            {
                "url": item["url"],
                "protocol": item["protocol"],
                "headers": dict(XHS_MEDIA_HEADERS),
                "quality_id": item["quality_id"],
                "quality_label": item["quality_label"],
            }
        )
    return lines


def xhs_qualities(lines: Iterable[Dict[str, Any]]) -> List[Dict[str, str]]:
    """按 ``quality_type`` 一档一线组：H.264 与 H.265 是同一档的两条线路。"""
    result: List[Dict[str, str]] = []
    seen: set = set()
    for line in lines or []:
        quality = str(line.get("quality_id") or "")
        if not quality or quality in seen:
            continue
        seen.add(quality)
        result.append({"id": quality, "label": str(line.get("quality_label") or quality)})
    return result


# ------------------------------------------------------- 哔哩哔哩 昵称搜索
# 直播间搜索走站内综合搜索的 ``search_type=live`` 分支（2026-12-06 实测）：
# 结果在 ``data.result.live_room``，一页固定 40 条、不接受 page_size 参数。
# 三个必须处理的坑：
# 1. ``title``/``uname``/``cate_name`` 里带 ``<em class="keyword">`` 高亮标签，
#    原样塞进前端会显示成标签文本；
# 2. ``cover``/``uface`` 是**协议相对地址**（``//i0.hdslb.com/...``），
#    https 页面里会被当混合内容拦掉，必须补 scheme；
# 3. ``code`` 非 0（例如 -352 风控）时 ``data`` 直接是空对象，不能当成
#    「没搜到」——那会让前端以为主播不存在。
BILIBILI_SEARCH_API = "https://api.bilibili.com/x/web-interface/search/type"

_BILIBILI_SEARCH_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


def bilibili_search_params(keyword: str, page: int = 1) -> Dict[str, Any]:
    return {"search_type": "live", "keyword": keyword, "page": int(page)}


def bilibili_search_headers() -> Dict[str, str]:
    return {
        "accept": "application/json, text/plain, */*",
        "referer": "https://live.bilibili.com/",
        "user-agent": _BILIBILI_SEARCH_UA,
    }


def _strip_highlight(value: Any) -> str:
    """去掉搜索高亮标签 ``<em class="keyword">``，并反转义 ``&amp;`` 之类。"""
    text = str(value or "")
    if not text:
        return ""
    return html_module.unescape(re.sub(r"<[^>]*>", "", text)).strip()


def _absolute_url(value: Any) -> str:
    """``//i0.hdslb.com/a.jpg`` → ``https://i0.hdslb.com/a.jpg``；其余原样。"""
    text = str(value or "").strip()
    if text.startswith("//"):
        return "https:" + text
    return text


def parse_bilibili_search(payload: Any, keyword: str = "") -> List[Dict[str, Any]]:
    """把综合搜索的 ``live_room`` 块摊成直播间候选，按「贴题 → 在播」排。

    没有关注数以外的运营字段就留空：这一支给的是 ``attentions``（粉丝数），
    **不给作品数**，所以 ``aweme_count`` 恒为 0，不拿开播热度冒充。
    """
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    result = data.get("result")
    if not isinstance(result, dict):
        # 完全没命中时 ``result`` 会是 ``[]``，这是「空结果」不是「结构变了」
        return []
    rows = result.get("live_room")
    if not isinstance(rows, list):
        return []

    needle = str(keyword or "").strip().casefold()
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        room_id = str(row.get("roomid") or "").strip()
        if not room_id or room_id in seen:
            continue
        seen.add(room_id)
        nickname = _strip_highlight(row.get("uname"))
        uid = str(row.get("uid") or "").strip()
        items.append(
            {
                # 前端把 sec_uid 当列表 key，必须唯一；没有 uid 就退到房间号
                "sec_uid": uid or room_id,
                "nickname": nickname,
                "unique_id": uid,
                "short_id": str(row.get("short_id") or "").strip(),
                "follower_count": int(row.get("attentions") or 0),
                "aweme_count": 0,
                "avatar": _absolute_url(row.get("uface")),
                "is_live": str(row.get("live_status")) == "1",
                "web_rid": room_id,
                "live_room_id": room_id,
                "live_title": _strip_highlight(row.get("title")),
            }
        )

    return _rank_candidates(items, needle)


# ----------------------------------------------------------- 斗鱼 昵称搜索
# ``/japi/search/api/searchShow`` 是斗鱼站内搜索的直播间分支（2026-12-06 实测）：
# ``data.relateShow[]`` 里 ``rid`` 就是房间号，``isLive`` 是 1/0。
# ``hot`` 是**热度字符串**（``"475.3万"``），不是粉丝数，不能塞进
# ``follower_count``；``searchRoomDetail``/``searchContent`` 两支已 404，
# 别回头去用。
DOUYU_SEARCH_SHOW_API = "https://www.douyu.com/japi/search/api/searchShow"
DOUYU_SEARCH_PAGE_SIZE = 20

_DOUYU_SEARCH_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


def douyu_search_params(
    keyword: str, page: int = 1, page_size: int = DOUYU_SEARCH_PAGE_SIZE
) -> Dict[str, Any]:
    return {"kw": keyword, "page": int(page), "pageSize": int(page_size)}


def douyu_search_headers() -> Dict[str, str]:
    # 不带设备号也照常返回（A/B 实测一致），所以不为了搜索去生成 dy_did
    return {
        "accept": "application/json, text/plain, */*",
        "referer": DOUYU_ORIGIN + "/",
        "user-agent": _DOUYU_SEARCH_UA,
    }


def parse_douyu_search(payload: Any, keyword: str = "") -> List[Dict[str, Any]]:
    """把 ``searchShow`` 的响应摊成直播间候选，按「贴题 → 在播」排。"""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    rows = data.get("relateShow")
    if not isinstance(rows, list):
        return []

    needle = str(keyword or "").strip().casefold()
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        room_id = str(row.get("rid") or "").strip()
        if not room_id or room_id in seen:
            continue
        seen.add(room_id)
        nickname = str(row.get("nickName") or "").strip()
        items.append(
            {
                "sec_uid": room_id,
                "nickname": nickname,
                "unique_id": "",
                "short_id": "",
                "follower_count": 0,
                "aweme_count": 0,
                "avatar": str(row.get("avatar") or "").strip(),
                "is_live": str(row.get("isLive")) == "1",
                "web_rid": room_id,
                "live_room_id": room_id,
                "live_title": str(row.get("roomName") or "").strip(),
            }
        )

    return _rank_candidates(items, needle)
