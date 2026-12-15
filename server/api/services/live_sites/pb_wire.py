# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""极简 protobuf wire 解码（零依赖，只读不写）。

抖音的 push 帧和哔哩哔哩的 ``INTERACT_WORD_V2`` 都只给裸 protobuf 字节，
而两个平台用到的字段号完全无关 —— 所以这里只放**通用**的那一层：
把字节切成 ``{字段号: [(wire_type, 值), ...]}``，具体字段号由各平台的
``*_danmaku`` 模块自己取。不引第三方 protobuf 库：只需要读，不需要
schema，也不生成代码。

不变量：
- 任何畸形输入都**不抛异常**，能读多少算多少（弹幕丢了不能拖垮录制）；
- 未知 wire_type（group 之类）直接停止解析，返回已读到的部分。
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

WIRE_VARINT = 0
WIRE_64BIT = 1
WIRE_LENGTH = 2
WIRE_32BIT = 5


def read_varint(buf: bytes, pos: int) -> Tuple[int, int]:
    """从 ``pos`` 读一个 varint，返回 ``(值, 新位置)``。"""
    result = 0
    shift = 0
    while pos < len(buf):
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift > 70:
            break
    raise ValueError("protobuf varint 被截断")


def parse_fields(buf: bytes) -> Dict[int, List[Tuple[int, Any]]]:
    """切成 ``{字段号: [(wire_type, 值), ...]}``；同号字段按出现顺序排列。"""
    fields: Dict[int, List[Tuple[int, Any]]] = {}
    pos = 0
    size = len(buf)
    while pos < size:
        try:
            tag, pos = read_varint(buf, pos)
        except ValueError:
            break
        field_no = tag >> 3
        wire_type = tag & 0x07
        if field_no <= 0:
            break
        if wire_type == WIRE_VARINT:
            try:
                value, pos = read_varint(buf, pos)
            except ValueError:
                break
        elif wire_type == WIRE_64BIT:
            if pos + 8 > size:
                break
            value = buf[pos : pos + 8]
            pos += 8
        elif wire_type == WIRE_LENGTH:
            try:
                length, pos = read_varint(buf, pos)
            except ValueError:
                break
            if length < 0 or pos + length > size:
                break
            value = buf[pos : pos + length]
            pos += length
        elif wire_type == WIRE_32BIT:
            if pos + 4 > size:
                break
            value = buf[pos : pos + 4]
            pos += 4
        else:
            break
        fields.setdefault(field_no, []).append((wire_type, value))
    return fields


def first_bytes(fields: Dict[int, List[Tuple[int, Any]]], number: int) -> bytes:
    """取该字段号第一个 length-delimited 值；没有则空字节。"""
    for wire_type, value in fields.get(number, ()):
        if wire_type == WIRE_LENGTH and isinstance(value, (bytes, bytearray)):
            return bytes(value)
    return b""


def first_str(fields: Dict[int, List[Tuple[int, Any]]], number: int) -> str:
    raw = first_bytes(fields, number)
    return raw.decode("utf-8", errors="replace") if raw else ""


def first_int(fields: Dict[int, List[Tuple[int, Any]]], number: int) -> int:
    """取该字段号第一个 varint 值；没有则 0。"""
    for wire_type, value in fields.get(number, ()):
        if wire_type == WIRE_VARINT and isinstance(value, int):
            return value
    return 0
