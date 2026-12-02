# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""子进程控制台输出解码：UTF-8 优先、系统 ANSI 代码页回退、最后 replace 兜底。

Windows 上 python / node / ffmpeg / PowerShell 的中文输出多半是 GBK(cp936)，
``0xD5`` 这类首字节按 UTF-8 解释就是非法的。历史上两处踩坑都源于此：

1. ``/api/env/check`` 用 ``.decode("utf-8", errors="ignore")`` 读 ``main.py --help``，
   中文帮助文本被整段丢掉，前端环境检测的输出只好显示成乱码块；
2. ``subprocess.run(..., text=True, encoding="utf-8")`` 是在**读取线程**里解码的，
   一个 GBK 字节就能把线程打死（日志里那句
   ``Exception in thread Thread-3 (_readerthread) ... UnicodeDecodeError``），
   进程输出连同报错一起丢失，前端表现为「日志流突然不动了」。

所以子进程输出统一按**字节**读取（不要 ``text=True``），再用 :func:`decode_console`
转文本；:func:`console_text_kwargs` 给必须用文本模式的场景兜底。
"""

from __future__ import annotations

import locale
import os
from typing import List, Optional, Tuple, Union


def _candidate_encodings() -> Tuple[str, ...]:
    """按可能性从高到低给出解码候选，去重保序。"""
    encodings: List[str] = ["utf-8"]

    try:
        preferred = locale.getpreferredencoding(False) or ""
    except Exception:
        preferred = ""
    if preferred:
        encodings.append(preferred)

    if os.name == "nt":
        # mbcs = 当前 ANSI 代码页，简体中文 Windows 上就是 cp936
        encodings.append("mbcs")
    # gb18030 是 GBK 的超集，能给国标系输出兜住生僻字
    encodings.append("gb18030")

    return tuple(dict.fromkeys(encodings))


def decode_console(
    data: Union[bytes, bytearray, str, None],
    encoding: Optional[str] = None,
) -> str:
    """把子进程输出的字节串转成文本，永不抛 ``UnicodeDecodeError``。

    ``encoding`` 显式给出时优先用它；解不动再按 UTF-8 → 系统首选编码 → mbcs →
    gb18030 依次尝试；全都不行才用 ``utf-8`` + ``errors="replace"`` 兜底，
    保证调用方总能拿到字符串（哪怕是 ``�``）。
    """
    if data is None:
        return ""
    if isinstance(data, str):
        return data

    raw = bytes(data)
    if not raw:
        return ""

    candidates: List[str] = [encoding] if encoding else []
    candidates.extend(_candidate_encodings())

    for codec in dict.fromkeys(candidates):
        try:
            return raw.decode(codec)
        except (UnicodeDecodeError, LookupError):
            continue

    return raw.decode("utf-8", errors="replace")


def console_text_kwargs() -> dict:
    """给不得不使用文本模式的 ``subprocess`` 调用准备的 kwargs。

    只有需要**逐行流式**读取、不方便自己解码时才用。注意这里的 ``errors="replace"``
    只保证不炸线程，GBK 字节会被打成 ``�``，能按字节读就按字节读。
    """
    return {"text": True, "encoding": "utf-8", "errors": "replace"}
