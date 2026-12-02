# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""CosyVoice3 权重：只下推理真正读取的 7 项，约 5.1GB。

整仓 9.3GB 里有 RL 权重与批量/TensorRT 备用的 ONNX，推理用不到，白名单过滤。
目录 ``MODELS_DIR/cosyvoice3-0.5b``，与 ``whisper/``、``sense-voice/`` 平级，
设置页切目录后重新指向，不搬运。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import paths
from tools import utils

from . import tts_common

# 镜像与 Xet 分块存储不兼容：hf_xet 的 CAS 客户端没有超时，llm.pt 会卡在 0 字节
# 且进程没有任何外部连接，看起来和「卡死」一模一样。改成普通 HTTP 下载——
# 有读超时、断点续传靠 .incomplete，最坏也只是这一轮失败重试。
# 这些开关 huggingface_hub 在 import 时读取，必须在模块导入阶段设好，别等下载时才设。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "30")

MODEL_DIR_NAME = "cosyvoice3-0.5b"
MODEL_REPO = os.environ.get("MW_TTS_MODEL_REPO", "FunAudioLLM/Fun-CosyVoice3-0.5B-2512")

# (相对路径, 预期字节)；体积按官方仓库文件大小取整
REQUIRED_FILES: Tuple[Tuple[str, int], ...] = (
    ("cosyvoice3.yaml", 3 * 1024),
    ("campplus.onnx", 27 * 1024**2),
    ("speech_tokenizer_v3.onnx", 924 * 1024**2),
    ("llm.pt", int(1.93 * 1024**3)),
    ("flow.pt", int(1.27 * 1024**3)),
    ("hift.pt", 79 * 1024**2),
    ("CosyVoice-BlankEN/model.safetensors", 946 * 1024**2),
    ("CosyVoice-BlankEN/config.json", 1024),
)
# 文本前端要用的 Qwen2 词表；缺了也能起，但中文可能退化，所以下不下来都不阻塞
OPTIONAL_FILES: Tuple[str, ...] = (
    "config.json",
    "CosyVoice-BlankEN/tokenizer_config.json",
    "CosyVoice-BlankEN/tokenizer.json",
    "CosyVoice-BlankEN/vocab.json",
    "CosyVoice-BlankEN/merges.txt",
    "CosyVoice-BlankEN/generation_config.json",
)

EXPECTED_BYTES = sum(size for _name, size in REQUIRED_FILES)
DOWNLOAD_TIMEOUT = 60 * 60 * 6
DOWNLOAD_ATTEMPTS = 4


class TtsModelError(Exception):
    def __init__(self, message: str, detail: str = "", status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


def model_dir() -> Path:
    return Path(paths.MODELS_DIR) / MODEL_DIR_NAME


def missing_files(folder: Path | None = None) -> List[str]:
    base = folder or model_dir()
    return [name for name, _size in REQUIRED_FILES if not (base / name).is_file()]


def is_ready(folder: Path | None = None) -> bool:
    return not missing_files(folder)


def status(folder: Path | None = None) -> Dict[str, Any]:
    base = folder or model_dir()
    missing = missing_files(base)
    return {
        "ready": not missing,
        "bytes": tts_common.dir_bytes(base) if base.exists() else 0,
        "expected_bytes": EXPECTED_BYTES,
        "missing": missing,
        "download": tts_common.idle_download(
            bytes=tts_common.dir_bytes(base) if base.exists() else 0,
            expected=EXPECTED_BYTES,
        ),
    }


def download(
    folder: Path | None = None,
    log: Any = None,
    on_file: "Callable[[str], None] | None" = None,
) -> None:
    """逐文件下载，已存在即跳过。

    huggingface_hub 2.x 不再跨进程续传 `.incomplete`（每次用新的进程唯一临时文件，
    失败即删），所以重试是从 0 重下；大文件镜像首字节可能等几分钟，靠
    ``on_file`` 告诉用户当前在下哪个文件，别让界面只有一个不动的百分比。
    """
    base = folder or model_dir()
    base.mkdir(parents=True, exist_ok=True)
    log = log or (lambda message: utils.logger.info(f"[TtsModels] {message}"))
    from huggingface_hub import hf_hub_download

    def fetch(name: str) -> None:
        last = ""
        for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
            try:
                hf_hub_download(repo_id=MODEL_REPO, filename=name, local_dir=str(base))
                return
            except Exception as exc:  # noqa: BLE001 - 重试后统一报错
                last = f"{type(exc).__name__}: {exc}"
                log(f"{name} 第 {attempt} 次下载失败：{last}")
                if attempt < DOWNLOAD_ATTEMPTS:
                    time.sleep(3 * attempt)
        raise TtsModelError("语音模型下载失败", f"{name}：{last}", status_code=502)

    for name, _size in REQUIRED_FILES:
        target = base / name
        if target.is_file():
            continue
        if on_file is not None:
            on_file(name)
        log(f"下载 {name}")
        fetch(name)
    for name in OPTIONAL_FILES:
        target = base / name
        if target.is_file():
            continue
        if on_file is not None:
            on_file(name)
        try:
            hf_hub_download(repo_id=MODEL_REPO, filename=name, local_dir=str(base))
        except Exception as exc:  # noqa: BLE001 - 词表缺失不阻塞合成
            log(f"可选文件 {name} 下载失败：{exc}")
    remaining = missing_files(base)
    if remaining:
        raise TtsModelError(
            "语音模型文件不完整",
            "缺少：" + "、".join(remaining),
            status_code=502,
        )
