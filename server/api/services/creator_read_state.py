# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""已读水位：每个收藏创作者「上次查看」的时刻。

收藏页要在作者头像上挂未读角标，判定口径是「比我上次查看时更新的作品」，
所以只需要一条随时间前进的水位线，不必保存作品 id 列表。

首次遇到某个创作者时没有水位，按「从未查看」处理，即历史作品都算未读；
水位只在用户真的点开某个创作者时才落盘，否则「采集到但一次都没点开」的
作品会被悄悄标成已读，未读提示就永远亮不起来。
"""

import json
import os
from datetime import datetime, timezone
from typing import Iterable, Optional

from paths import RUNTIME_DIR

STATE_PATH = RUNTIME_DIR / "creator_read_state.json"


def _key(platform: str, creator_id: str) -> str:
    return f"{str(platform or '').strip()}:{str(creator_id or '').strip()}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _now_seconds() -> float:
    return datetime.now(timezone.utc).timestamp()


def _read_all() -> dict:
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_all(data: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = STATE_PATH.with_name(STATE_PATH.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=0)
    os.replace(temp_path, STATE_PATH)


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def load() -> dict:
    return _read_all()


def get_seen(platform: str, creator_id: str) -> Optional[float]:
    """上次查看的时刻；没有记录返回 None（还没建立基线）。"""
    item = _read_all().get(_key(platform, creator_id))
    if not isinstance(item, dict):
        return None
    seen = _number(item.get("seen_at"))
    return seen if seen > 0 else None


def mark_read(platform: str, creator_id: str, seen_at: Optional[float] = None) -> float:
    """推进水位；只前进不后退，避免旧请求把已读又改回未读。"""
    key = _key(platform, creator_id)
    data = _read_all()
    current = data.get(key) if isinstance(data.get(key), dict) else {}
    previous = _number(current.get("seen_at"))
    target = max(_number(seen_at), _now_seconds()) if seen_at else _now_seconds()
    seen = max(previous, target)
    data[key] = {"seen_at": seen, "updated_at": _now_iso()}
    _write_all(data)
    return seen


def ensure_baseline(entries: Iterable[tuple[str, str, float]]) -> dict[str, float]:
    """返回本轮的水位表；没有记录的创作者水位为 0，即历史作品都算未读。

    这里刻意不落盘：水位只在用户真的点开某个创作者时才建立，否则「采集到
    但一次都没点开」的作品会被悄悄标成已读，角标就永远亮不起来。
    """
    data = _read_all()
    result: dict[str, float] = {}
    for platform, creator_id, _latest in entries:
        key = _key(platform, creator_id)
        item = data.get(key) if isinstance(data.get(key), dict) else {}
        result[key] = _number(item.get("seen_at"))
    return result
