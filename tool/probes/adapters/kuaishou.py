# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""快手 A 批探针（真实匿名取流）。

实测链路（2026-11-10）：首页 HTML 内嵌 ``homeLiveStream[].playUrls[]``
的 ``adaptationSet.representation[].url``，URL 被写成 ``\\u002F`` 转义；
还原后直接 GET 即返回 ``FLV\\x01\\x05...``（HTTP-FLV），无需登录态。

2026-11-11 补房间发现：长跑工具两次把快手判成 ``no_live_room``，而同期的
首字节探针是 PASS——因为基类的 ``discover_room`` 默认返回空串，这一家压根
没有发现逻辑（P0 阶段一直是人工 ``--room`` 喂进去的）。首页现在也不再内嵌
房间列表（SSR 只剩空壳），改走页面自己在用的分区列表接口
``live_api/gameboard/list?gameId=<n>&page=1``，按 ``author.id`` 取一组候选
（``/u/<author.id>`` 才是房间页的规范 id）。2026-11-12 补多房间轮换：分区列表
一次返回多条带流主播，长跑工具按顺序逐个真取线路，首条下播也不必把整场
判成 ``no_live_room``；探针 CLI 仍只取第一条。

注意 ``living`` 字段不能当判据：真机上它对在播房间也回 ``false``，
按它筛会一条都拿不到；``playUrls`` 非空才是「这一刻真有流」的证据。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from .base import DEFAULT_HEADERS, BaseProbeAdapter, PlayCandidate

HOME = "https://live.kuaishou.com/"
BOARD_API = HOME + "live_api/gameboard/list"
# 分区 1 是「王者荣耀」，在播房间最多、最稳定；换分区不影响「找一条能拉的流」。
BOARD_GAME_ID = "1"
# 候选池大小：首条主播下播 / 风控时，工具按顺序试下一条，不必整场判 no_live_room。
# 上限别开太大——每个候选都要真发一次房间页请求，宁可少几个也不刷接口。
BOARD_ROOM_LIMIT = 5
BOARD_HEADERS = {**DEFAULT_HEADERS, "Referer": HOME}
URL_RE = re.compile(r"https?://[^\\\"'\s<>]+")
MEDIA_HINTS = ("pull.yximgs.com", ".m3u8", ".flv")


def unescape_page(html: str) -> str:
    """还原 SSR 数据里的 URL 转义。"""
    return (html or "").replace("\\u002F", "/").replace("\\/", "/")


def parse_home_page(html: str, limit: int = 3) -> List[PlayCandidate]:
    """纯函数：只保留看起来是媒体线路的 URL，可离线断言。"""
    text = unescape_page(html)
    urls = [candidate.rstrip("\\,") for candidate in URL_RE.findall(text)]
    seen = set()
    lines: List[PlayCandidate] = []
    for url in urls:
        if not any(hint in url for hint in MEDIA_HINTS) or url in seen:
            continue
        seen.add(url)
        protocol = "hls" if ".m3u8" in url else "flv"
        lines.append(PlayCandidate(url=url, headers={"Referer": HOME}, protocol=protocol))
        if len(lines) >= limit:
            break
    return lines


def parse_board_rooms(payload: Dict[str, Any], limit: int = BOARD_ROOM_LIMIT) -> List[str]:
    """分区列表 → 带 ``playUrls`` 的主播 id 候选池（去重、保序、有上限）。

    只认 ``author.id``（房间页 ``/u/<id>`` 的规范 id）。``id`` 字段是这一场
    直播的 id，拿它去请求房间页是 404，两者不能混用。``living`` 字段对在播
    房间也回 ``false``，不能当判据；``playUrls`` 非空才是「这一刻真有流」。
    """
    data = (payload or {}).get("data")
    items = (data or {}).get("list") if isinstance(data, dict) else None
    if not isinstance(items, list) or limit <= 0:
        return []
    rooms: List[str] = []
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not item.get("playUrls"):
            continue
        author = item.get("author")
        rid = str((author or {}).get("id") or "") if isinstance(author, dict) else ""
        if not rid or rid in seen or not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", rid):
            continue
        seen.add(rid)
        rooms.append(rid)
        if len(rooms) >= limit:
            break
    return rooms


def parse_board_room(payload: Dict[str, Any]) -> str:
    """分区列表 → 第一个带 playUrls 的主播 id；看不到流证据就返回空串。

    保留单条入口给首字节探针（``live_probe.py`` 只要一个房间验证链路），
    长跑工具走 ``discover_rooms()`` 的候选池。
    """
    rooms = parse_board_rooms(payload, limit=1)
    return rooms[0] if rooms else ""


class KuaishouProbeAdapter(BaseProbeAdapter):
    id = "kuaishou"
    name = "快手"

    def candidates(self, room_id: str) -> List[PlayCandidate]:
        response = self.transport.get(HOME, DEFAULT_HEADERS)
        return parse_home_page(response.text)

    def discover_rooms(self) -> List[str]:
        """一次列表请求给出多条候选；长跑工具逐个真取线路后才认领。

        接口回非 JSON（风控页 / 维护页）时返回空列表，不许抛出去炸整批。
        """
        response = self.transport.get(f"{BOARD_API}?gameId={BOARD_GAME_ID}&page=1", BOARD_HEADERS)
        try:
            payload = response.json()
        except (TypeError, ValueError):
            return []
        return parse_board_rooms(payload if isinstance(payload, dict) else {})

    def discover_room(self) -> str:
        rooms = self.discover_rooms()
        return rooms[0] if rooms else ""
