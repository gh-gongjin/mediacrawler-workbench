# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘适配器的公共数据结构与错误类型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


class PanError(Exception):
    """可以直接展示给用户的网盘错误。

    ``code`` 给前端做分支：``need_code`` 提示去填提取码，``share_invalid``
    说明分享已失效，``login_required`` 提示先去登录。
    """

    def __init__(self, message: str, code: str = "pan_error", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


@dataclass
class PanLink:
    """从分享文案里认出来的分享。"""

    provider: str
    pwd_id: str
    passcode: str = ""
    page_url: str = ""


@dataclass
class PanFile:
    """分享里的一个条目；目录带 children。"""

    fid: str
    name: str
    is_dir: bool
    size: int = 0
    token: str = ""
    updated_at: int = 0
    children: List["PanFile"] = field(default_factory=list)
    children_loaded: bool = True

    @property
    def total_size(self) -> int:
        if not self.is_dir:
            return max(0, int(self.size or 0))
        return sum(item.total_size for item in self.children)


@dataclass
class PanShare:
    """一次分享解析的结果。"""

    provider: str
    provider_name: str
    pwd_id: str
    title: str
    stoken: str
    files: List[PanFile]
    truncated: bool = False
    notice: str = ""
    passcode: str = ""

    @property
    def file_count(self) -> int:
        return sum(_count_files(item) for item in self.files)

    @property
    def total_size(self) -> int:
        return sum(item.total_size for item in self.files)


def _count_files(node: PanFile) -> int:
    if not node.is_dir:
        return 1
    return sum(_count_files(item) for item in node.children)


def flat_files(files: List[PanFile], fids: List[str]) -> List[PanFile]:
    """按 fid 挑出文件（含目录时展开成目录里的全部文件）。"""
    wanted = {str(fid) for fid in fids if fid}
    picked: List[PanFile] = []
    seen = set()

    def collect(node: PanFile) -> None:
        if node.is_dir:
            for child in node.children:
                collect(child)
        elif node.fid not in seen:
            seen.add(node.fid)
            picked.append(node)

    def walk(nodes: List[PanFile]) -> None:
        for node in nodes:
            if node.is_dir and node.fid in wanted:
                collect(node)
            elif node.is_dir:
                walk(node.children)
            elif node.fid in wanted and node.fid not in seen:
                seen.add(node.fid)
                picked.append(node)

    walk(files)
    return picked


def find_node(files: List[PanFile], fid: str) -> Optional[PanFile]:
    for node in files:
        if node.fid == fid:
            return node
        if node.is_dir:
            found = find_node(node.children, fid)
            if found is not None:
                return found
    return None


def find_file(files: List[PanFile], fid: str) -> Optional[PanFile]:
    for node in files:
        if node.fid == fid and not node.is_dir:
            return node
        if node.is_dir:
            found = find_file(node.children, fid)
            if found is not None:
                return found
    return None


def file_dir_parts(files: List[PanFile], fid: str) -> List[str]:
    """文件在分享里的目录层级（不含文件名），用来在本地还原目录结构。"""
    target = str(fid)

    def walk(nodes: List[PanFile], trail: List[str]) -> Optional[List[str]]:
        for node in nodes:
            if node.fid == target and not node.is_dir:
                return trail
            if node.is_dir:
                found = walk(node.children, trail + [node.name])
                if found is not None:
                    return found
        return None

    return walk(files, []) or []
