# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布通道的统一契约（docs/14 §3.4 / §8）。

``UploadProvider.run()`` 是模板方法：前置检查 → 上传 → **强制读回** → 审计。
子类只能实现三个步骤，绕不过读回与「请求成功 != 发布成功」的判定 —— 这条
不变量如果放到各通道自己写，Studio 那条没有结构化读回的路径一定会被漏掉。

平台无关的字段名沿用 docs/14 §6 的任务模型：``requested_visibility`` /
``actual_visibility`` / ``platform_item_id`` / ``platform_url``；
``actual_visibility == "unknown"`` 是**合法但失败**的结果，不算发布成功。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..base import PublishError

UNKNOWN_VISIBILITY = "unknown"

# 平台 / 页面文案 → 内部可见性码。读回时只认白名单，认不了一律 unknown，
# 绝不因为「看不懂」就当成请求时的那个值。
VISIBILITY_ALIASES: Dict[str, str] = {
    "private": "private",
    "unlisted": "unlisted",
    "public": "public",
    "draft": "draft",
    "私密": "private",
    "不公开": "unlisted",
    "公开": "public",
    "草稿": "draft",
    "仅自己可见": "private",
    "private (locked)": "private",
}


def normalize_visibility(raw: Any) -> str:
    """把读回值归一化；空值 / 未知文案 / 非字符串一律返回 unknown。"""
    if not isinstance(raw, str):
        return UNKNOWN_VISIBILITY
    text = raw.strip()
    return VISIBILITY_ALIASES.get(text, VISIBILITY_ALIASES.get(text.lower(), UNKNOWN_VISIBILITY))


@dataclass
class UploadRequest:
    """一次「单平台单通道」的上传请求。一次多平台由 M3 拆成 N 个请求。"""

    platform: str
    channel: str
    work_id: str
    file_path: str
    title: str
    description: str = ""
    tags: tuple[str, ...] = ()
    requested_visibility: str = "private"
    platform_fields: Dict[str, Any] = field(default_factory=dict)
    # 语言码 → 字幕文件绝对路径，仅 api_v3 通道消费
    subtitle_paths: Dict[str, str] = field(default_factory=dict)
    duration: float = 0.0
    options: Dict[str, Any] = field(default_factory=dict)
    # Studio 通道取哪个采集账号的 Cookie；空串 = 跟随默认账号（只读）
    account_id: str = ""
    # api_v3 断点续传：上次上传拿到的 session URI
    upload_session_uri: str = ""
    # 这次上传过程中产生的警示。放在请求上而不是只放结果里：上传中途抛错时
    # 结果对象还不存在，失败记录会把这些警示一起丢掉（用户只看到「失败」）。
    warnings: List[str] = field(default_factory=list)
    progress: Optional[Callable[[float, str], None]] = None

    def emit(self, ratio: float, message: str = "") -> None:
        if self.progress is not None:
            self.progress(max(0.0, min(1.0, float(ratio))), message)

    @property
    def path(self) -> Path:
        return Path(self.file_path)


@dataclass
class UploadResult:
    """上传结果。字段与 docs/14 §6 的 publish_tasks.json 对齐。"""

    platform: str = ""
    channel: str = ""
    platform_item_id: str = ""
    platform_url: str = ""
    requested_visibility: str = ""
    actual_visibility: str = UNKNOWN_VISIBILITY
    warnings: List[str] = field(default_factory=list)
    quota: Dict[str, Any] = field(default_factory=dict)
    upload_session_uri: str = ""
    # 通道专属的读回原值（aid / bvid / longUploadsStatus / DOM 文本），只用于排障
    platform_fields: Dict[str, Any] = field(default_factory=dict)

    @property
    def verified(self) -> bool:
        """只有拿到作品 ID 且读回可见性，才算真正发布成功。"""
        return bool(self.platform_item_id) and self.actual_visibility != UNKNOWN_VISIBILITY

    def as_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "channel": self.channel,
            "platform_item_id": self.platform_item_id,
            "platform_url": self.platform_url,
            "requested_visibility": self.requested_visibility,
            "actual_visibility": self.actual_visibility,
            "warnings": list(self.warnings),
            "quota": dict(self.quota),
            "upload_session_uri": self.upload_session_uri,
            "platform_fields": dict(self.platform_fields),
            "verified": self.verified,
        }


class UploadProvider(ABC):
    """通道实现基类。子类实现 ``precheck`` / ``upload`` / ``readback`` 三步。"""

    code: str = ""
    platform: str = ""

    @abstractmethod
    def precheck(self, request: UploadRequest) -> None:
        """上传前检查；不通过抛 PublishError，绝不带着坏状态发给平台。"""

    @abstractmethod
    def upload(self, request: UploadRequest) -> UploadResult:
        """执行上传，返回至少带 ``platform_item_id`` 的结果。"""

    @abstractmethod
    def readback(self, request: UploadRequest, result: UploadResult) -> str:
        """从平台读回可见性；读不到必须返回 ``unknown``，不许回显请求值。"""

    def run(self, request: UploadRequest) -> UploadResult:
        """模板方法：所有通道都必须经过读回 + 审计，子类无法绕过。"""
        self.precheck(request)
        try:
            result = self.upload(request)
        except PublishError as exc:
            # 上传中途就失败了：把已经攒下的警示挂到异常上，由队列写进失败记录，
            # 否则「保存后 90 秒对话框没关」这类关键线索会随着异常一起消失。
            setattr(exc, "warnings", list(request.warnings))
            raise
        result.platform = self.platform
        result.channel = self.code
        result.requested_visibility = request.requested_visibility
        # 请求级警示与结果级警示合并去重：通道可以全程往 request.warnings 里写，
        # 不必在拿到 result 之前先攒一个临时 list。
        result.warnings = list(
            dict.fromkeys(list(request.warnings) + list(result.warnings))
        )
        result.actual_visibility = normalize_visibility(self.readback(request, result))
        self._audit(request, result)
        return result

    @staticmethod
    def _audit(request: UploadRequest, result: UploadResult) -> None:
        if not result.platform_item_id:
            raise PublishError(
                "上传后没有拿到平台作品 ID",
                "平台可能已生成作品，请先到平台确认，避免重试产生重复内容。",
            )
        if result.actual_visibility == UNKNOWN_VISIBILITY:
            result.warnings.append(
                "平台可见性未能读回：本次不算发布成功，请到平台手动确认状态。"
            )
        elif (
            request.requested_visibility
            and result.actual_visibility != request.requested_visibility
        ):
            result.warnings.append(
                f"请求为「{request.requested_visibility}」，平台读回"
                f"「{result.actual_visibility}」，以平台结果为准。"
            )


def ensure_local_file(request: UploadRequest) -> int:
    """所有通道共用的文件检查；返回字节数。"""
    path = request.path
    if not path.is_file():
        raise PublishError("待发布视频文件不存在", str(path), status_code=404)
    size = path.stat().st_size
    if size <= 0:
        raise PublishError("待发布视频文件为空", str(path))
    return size


__all__ = [
    "UNKNOWN_VISIBILITY",
    "VISIBILITY_ALIASES",
    "UploadProvider",
    "UploadRequest",
    "UploadResult",
    "ensure_local_file",
    "normalize_visibility",
]
