# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""斗鱼 A 批探针：按参照项目的签名播放链路匿名取流（docs/10 §26）。

链路（``wzgrx/PureLive`` ``douyu_site.dart`` / ``douyu_api.dart`` 的接口口径，
本项目独立 Python 实现）：

1. 每个请求一个设备号 ``did``（登录 Cookie 的 ``dy_did``，否则随机 32 位 hex）；
2. ``GET /wgapi/livenc/liveweb/websec/getEncryption?did=`` 拿签名描述符
   ``key / rand_str / enc_data / enc_time / expire_at / is_special``；
3. ``secret`` 迭代 ``enc_time`` 轮 ``md5(secret+key)``，再
   ``auth = md5(secret+key+rid+tt)``（special 描述符不带 rid/tt）；
4. ``POST /lapi/live/getH5PlayV1/<rid>`` 带 11 个表单字段，Cookie 里
   ``dy_did`` / ``acf_did`` 都是同一个 did；
5. ``rtmp_url + "/" + rtmp_live`` 才是完整播放地址。

2026-11-11 真机：无登录态即可 ``error=0`` 拿到播放地址（旧记录的
``error -9`` / 403「鉴权失败」是没带签名表单，不是缺登录）。
"""

from __future__ import annotations

import hashlib
import random
import time
from typing import Any, Dict, List
from urllib.parse import urlencode

from .base import DEFAULT_HEADERS, BaseProbeAdapter, PlayCandidate

DIRECTORY_API = "https://www.douyu.com/gapi/rkc/directory/mixList/2_1/1"
ENCRYPTION_API = "https://www.douyu.com/wgapi/livenc/liveweb/websec/getEncryption"
PLAY_API = "https://www.douyu.com/lapi/live/getH5PlayV1/{room_id}"
ORIGIN = "https://www.douyu.com"

# 描述符字段缺一即视为接口改版；enc_time 上界是防御性 CPU 上限。
DESCRIPTOR_FIELDS = ("key", "rand_str", "enc_data", "enc_time", "expire_at")
MAX_HASH_ROUNDS = 4096


def generate_device_id(rng: random.Random | None = None) -> str:
    generator = rng or random.Random()
    return "".join(format(generator.randrange(16), "x") for _ in range(32))


def parse_descriptor(payload: Dict[str, Any]) -> Dict[str, Any]:
    """纯函数：校验并归一化签名描述符；结构变了直接抛错，不许静默降级。"""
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
    """纯函数：``auth = md5(secret + key + rid + tt)``，secret 迭代 enc_time 轮。"""
    digest = lambda text: hashlib.md5(text.encode("utf-8")).hexdigest()  # noqa: E731
    secret = descriptor["rand_str"]
    for _ in range(descriptor["enc_time"]):
        secret = digest(secret + descriptor["key"])
    salt = "" if descriptor["is_special"] else f"{room_id}{tt}"
    return digest(secret + descriptor["key"] + salt)


def signed_form(
    descriptor: Dict[str, Any],
    *,
    room_id: str,
    tt: int,
    did: str,
    rate: int = -1,
    cdn: str = "",
) -> Dict[str, str]:
    """纯函数：``getH5PlayV1`` 的 12 个表单字段，顺序与服务端口径一致。"""
    return {
        "enc_data": descriptor["enc_data"],
        "tt": str(tt),
        "did": did,
        "auth": build_auth(descriptor, room_id, tt),
        "cdn": cdn,
        "rate": str(rate),
        "hevc": "0",
        "fa": "0",
        "ive": "0",
        "ver": "Douyu_new",
        "iar": "0",
    }


def cdn_choices(payload: Dict[str, Any]) -> List[str]:
    """纯函数：播放信息里的多 CDN 代号（``cdnsWithName[].cdn``），保序去重。

    默认线路常被本机网络拦，逐条重签请求是参照项目的线路游标做法。
    """
    data = (payload or {}).get("data") or {}
    choices: List[str] = []
    for item in (data.get("cdnsWithName") or []) if isinstance(data, dict) else []:
        value = str((item or {}).get("cdn") or "") if isinstance(item, dict) else ""
        if value and value not in choices:
            choices.append(value)
    return choices


def parse_play_data(payload: Dict[str, Any]) -> List[PlayCandidate]:
    """纯函数：把 ``rtmp_url`` + ``rtmp_live`` 摊成线路；不导出任何凭据。"""
    if (payload or {}).get("error") not in (0, "0", None):
        return []
    data = payload.get("data") or {}
    if not isinstance(data, dict):
        return []
    base = str(data.get("rtmp_url") or "").rstrip("/")
    live = str(data.get("rtmp_live") or "")
    if not base or not live or "://" not in base:
        return []
    url = f"{base}/{live.lstrip('/')}"
    return [
        PlayCandidate(
            url=url,
            headers={"Referer": ORIGIN + "/", "Origin": ORIGIN},
            protocol="flv",
        )
    ]


class DouyuProbeAdapter(BaseProbeAdapter):
    id = "douyu"
    name = "斗鱼"

    def __init__(self, transport, now=None, sleep=None, rng: random.Random | None = None) -> None:
        super().__init__(transport, now=now or time.monotonic, sleep=sleep or time.sleep)
        self.rng = rng or random.Random()

    def discover_room(self) -> str:
        response = self.transport.get(DIRECTORY_API, DEFAULT_HEADERS)
        rooms = (response.json().get("data") or {}).get("rl") or []
        # 目录接口本身只返回在播房间；字段里没有 show_status。
        return str(rooms[0]["rid"]) if rooms and rooms[0].get("rid") else ""

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        did = generate_device_id(self.rng)
        cookie = f"dy_did={did}; acf_did={did}"
        headers = {**DEFAULT_HEADERS, "Cookie": cookie, "Referer": ORIGIN + "/"}
        descriptor_response = self.transport.get(
            f"{ENCRYPTION_API}?{urlencode({'did': did})}", headers
        )
        descriptor = parse_descriptor(descriptor_response.json())
        play_headers = {
            **headers,
            "Referer": f"{ORIGIN}/{room_id}",
            "Origin": ORIGIN,
        }

        def request(cdn: str) -> Dict[str, Any]:
            return self.transport.post(
                PLAY_API.format(room_id=room_id),
                play_headers,
                data=signed_form(
                    descriptor, room_id=room_id, tt=int(time.time()), did=did, cdn=cdn
                ),
            ).json()

        first = request("")
        lines = parse_play_data(first)
        seen = {line.url for line in lines}
        # 每条 CDN 代号重新签一次播放表单，拿到该线路的独立签名地址。
        for cdn in cdn_choices(first):
            for line in parse_play_data(request(cdn)):
                if line.url not in seen:
                    seen.add(line.url)
                    lines.append(line)
        return lines
