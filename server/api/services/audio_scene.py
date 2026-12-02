# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""用 YAMNet 做两件音频侧的事。

1. 判断音频里有没有演唱，给文字提取的宽松补识别做闸门。实测带人声的歌曲
   YAMNet 的演唱类峰值 0.94，纯器乐（吉他 / 弦乐）只有 0.04~0.05，间隔足够
   大。文字提取只在确认「真的有人在唱」时才整段放宽空档补识别；纯器乐照旧
   用严格阈值，避免 Whisper 把伴奏解成循环歌词。
2. 给高光打分提供「声音强度」：逐帧输出喊叫、笑声、掌声、动作音效这类事件
   的强度，高光分析再按段折算。只认事件、不认 Music/Singing——短剧几乎全程
   铺 BGM，收了等于给所有段加分。另配一份逐帧 RMS 电平，用来找无对白的高能
   区间（事件稀疏、画不出连续动作段），再由事件强度确认「确实有声音事件」。

权重是 16MB 的 ONNX（Apache-2.0），首次判定时按需下载到模型目录的
``yamnet/``。模型缺失、下载失败或推理出错都返回 ``None``，调用方回退到
原有逻辑，不让判定失败拖垮文字提取或高光分析。``onnxruntime`` 已随 Silero
VAD 一起安装，不新增依赖。
"""

from __future__ import annotations

import csv
import os
import threading
import time
import wave
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

import numpy as np

import paths
from tools import utils

YAMNET_DIR_NAME = "yamnet"
YAMNET_REPO = "audiomagic/yamnet-onnx"
YAMNET_FILES = ("yamnet.onnx", "yamnet_class_map.csv")
# 只认真正的演唱类：``Singing bowl``（颂钵）和 ``Bird vocalization`` 之类不算
SINGING_LABELS = frozenset(
    {
        "Singing",
        "Choir",
        "Yodeling",
        "Chant",
        "Mantra",
        "Child singing",
        "Synthetic singing",
        "Rapping",
        "Humming",
        "Vocal music",
    }
)
# 实测分界：歌曲 0.94，纯器乐 <0.05；取中间的 0.3，两侧都有数倍余量
SINGING_THRESHOLD = 0.3
# 高光「声音强度」只看爆发事件：喊叫、哭喊、笑、掌声人群、动作音效。
# 刻意不收 Music / Singing / Drum——短剧全程铺 BGM，收了每段都一样高。
EVENT_LABELS = frozenset(
    {
        "Shout",
        "Children shouting",
        "Screaming",
        "Laughter",
        "Baby laughter",
        "Belly laugh",
        "Cheering",
        "Applause",
        "Crowd",
        "Crying, sobbing",
        "Whimper",
        "Gasp",
        "Groan",
        "Roar",
        "Explosion",
        "Gunshot, gunfire",
        "Slam",
        "Thump, thud",
        "Smash, crash",
    }
)
# YAMNet 的帧移 0.96s 窗、0.48s 一跳
FRAME_SECONDS = 0.48
# 逐块推理限制内存峰值：1 小时音频约 17s CPU，相对整段识别可以忽略
CHUNK_SECONDS = 60.0
DOWNLOAD_RETRY_SECONDS = 600.0

_LOCK = threading.Lock()
_SESSION_LOCK = threading.Lock()
_session: Optional[Any] = None
_session_key = ""
_labels: Optional[List[str]] = None
_download_blocked_until = 0.0


def model_dir() -> Path:
    """跟着设置页的模型目录走；切换目录后下次判定即生效。"""
    return paths.MODELS_DIR / YAMNET_DIR_NAME


def _model_ready(folder: Path) -> bool:
    return all((folder / name).is_file() for name in YAMNET_FILES)


def ensure_model() -> Optional[Path]:
    """返回可用的模型目录；缺失时按需下载，失败返回 ``None``。"""
    global _download_blocked_until

    folder = model_dir()
    if _model_ready(folder):
        return folder
    now = time.monotonic()
    if now < _download_blocked_until:
        return None
    with _LOCK:
        if _model_ready(folder):
            return folder
        try:
            # 和其它模型一致：国内默认走镜像，用户设了 HF_ENDPOINT 就尊重
            os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
            from huggingface_hub import hf_hub_download
        except ImportError as exc:
            _download_blocked_until = time.monotonic() + DOWNLOAD_RETRY_SECONDS
            utils.logger.warning(f"[AudioScene] 缺少模型下载组件: {exc}")
            return None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for name in YAMNET_FILES:
                if (folder / name).is_file():
                    continue
                hf_hub_download(
                    repo_id=YAMNET_REPO, filename=name, local_dir=str(folder)
                )
            utils.logger.info(f"[AudioScene] 演唱检测模型已就绪: {folder}")
        except Exception as exc:  # noqa: BLE001 - 下载失败只降级，不中断提取
            _download_blocked_until = time.monotonic() + DOWNLOAD_RETRY_SECONDS
            utils.logger.warning(f"[AudioScene] 演唱检测模型下载失败: {exc}")
            return None
        return folder


def _read_class_map(folder: Path) -> List[str]:
    with open(folder / "yamnet_class_map.csv", encoding="utf-8", newline="") as handle:
        return [row.get("display_name") or "" for row in csv.DictReader(handle)]


def _indices_of(labels: Sequence[str], names: frozenset) -> Optional[List[int]]:
    indices = [index for index, name in enumerate(labels) if name in names]
    return indices or None


def _runtime(folder: Path) -> Tuple[Optional[Any], Optional[List[str]]]:
    """懒加载 ONNX 会话与类别表；模型目录变了会重建。"""
    global _session, _session_key, _labels

    key = str(folder / "yamnet.onnx")
    with _SESSION_LOCK:
        if _session is not None and _session_key == key:
            return _session, _labels
        try:
            import onnxruntime as ort
        except ImportError as exc:
            utils.logger.warning(f"[AudioScene] 缺少推理组件 onnxruntime: {exc}")
            return None, None
        try:
            options = ort.SessionOptions()
            options.log_severity_level = 3
            labels = _read_class_map(folder)
            if not labels:
                utils.logger.warning("[AudioScene] 类别表为空，跳过判定")
                return None, None
            _session = ort.InferenceSession(
                key, sess_options=options, providers=["CPUExecutionProvider"]
            )
            _labels = labels
            _session_key = key
            return _session, _labels
        except Exception as exc:  # noqa: BLE001 - 推理组件坏掉也走降级
            utils.logger.warning(f"[AudioScene] 音频事件模型加载失败: {exc}")
            return None, None


def _wave_chunks(wav_path: Path):
    """按块读出 16k 单声道 PCM16 波形。

    只接受识别链路产出的格式；其它格式直接报 ``wave.Error``，由调用方降级，
    不在这里做重采样。
    """
    rate = 16000
    chunk_frames = int(CHUNK_SECONDS * rate)
    with wave.open(str(wav_path), "rb") as handle:
        if (
            handle.getnchannels() != 1
            or handle.getframerate() != rate
            or handle.getsampwidth() != 2
        ):
            raise wave.Error("只支持 16k 单声道 PCM16")
        total = handle.getnframes()
        cursor = 0
        while cursor < total:
            handle.setpos(cursor)
            raw = handle.readframes(min(chunk_frames, total - cursor))
            cursor += len(raw) // 2
            if not raw:
                break
            yield np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _score_file(session: Any, wav_path: Path, indices: List[int]) -> float:
    """逐块跑 YAMNet，返回整段音频里指定类别的最高分。"""
    input_name = session.get_inputs()[0].name
    best = 0.0
    for waveform in _wave_chunks(wav_path):
        scores = session.run(None, {input_name: waveform})[0]
        if len(scores):
            best = max(best, float(np.asarray(scores)[:, indices].max()))
    return best


def event_strength(wav_path: Path) -> Optional[List[Tuple[float, float]]]:
    """逐帧「声音事件强度」，返回 ``[(秒, 0–1 强度), ...]``。

    每帧取事件类里的最高分，不跨类相加——一声喊通常同时命中 ``Screaming``
    与 ``Shout``，相加会把一声喊翻倍。模型不可用或音频格式不对返回 ``None``，
    高光分析按「没有声音维度」继续。
    """
    path = Path(wav_path)
    if not path.is_file():
        return None
    folder = ensure_model()
    if folder is None:
        return None
    session, labels = _runtime(folder)
    if session is None or not labels:
        return None
    indices = _indices_of(labels, EVENT_LABELS)
    if not indices:
        utils.logger.warning("[AudioScene] 类别表里没有声音事件类，跳过声音打分")
        return None
    input_name = session.get_inputs()[0].name
    rows: List[Tuple[float, float]] = []
    try:
        for waveform in _wave_chunks(path):
            scores = session.run(None, {input_name: waveform})[0]
            if not len(scores):
                continue
            best = np.asarray(scores)[:, indices].max(axis=1)
            for value in best:
                rows.append((round(len(rows) * FRAME_SECONDS, 2), float(value)))
    except (OSError, wave.Error, ValueError) as exc:
        utils.logger.warning(f"[AudioScene] 音频读取失败，跳过声音打分: {exc}")
        return None
    utils.logger.info(f"[AudioScene] 声音事件帧 {len(rows)} 个: {path.name}")
    return rows


def frame_loudness(wav_path: Path) -> Optional[List[Tuple[float, float]]]:
    """逐帧 RMS 电平（0–1），帧移与 ``event_strength`` 一致。

    事件强度是稀疏的：一场打斗可能只有十几帧命中喊叫/撞击，靠它画不出
    「哪一段一直在打」的连续区间。电平是连续的，高光分析用它找无对白的高能
    范围，再用事件强度做二次确认——纯 BGM 的高电平不算动作。
    """
    path = Path(wav_path)
    if not path.is_file():
        return None
    rows: List[Tuple[float, float]] = []
    try:
        with wave.open(str(path), "rb") as handle:
            if (
                handle.getnchannels() != 1
                or handle.getframerate() != 16000
                or handle.getsampwidth() != 2
            ):
                raise wave.Error("只支持 16k 单声道 PCM16")
            step = int(round(handle.getframerate() * FRAME_SECONDS))
            total = handle.getnframes()
            cursor = 0
            while cursor < total:
                handle.setpos(cursor)
                raw = handle.readframes(min(step, total - cursor))
                cursor += len(raw) // 2
                if not raw:
                    break
                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                level = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
                rows.append((round(len(rows) * FRAME_SECONDS, 2), level))
    except (OSError, wave.Error, ValueError) as exc:
        utils.logger.warning(f"[AudioScene] 音频读取失败，跳过高能区间检测: {exc}")
        return None
    return rows


def has_singing(wav_path: Path) -> Optional[bool]:
    """判定整段音频有没有演唱。

    ``True`` 有人声演唱，``False`` 纯器乐/无演唱，``None`` 判定不可用
    （模型没下、下载失败、格式不对等），调用方按原宽松逻辑处理。
    """
    path = Path(wav_path)
    if not path.is_file():
        return None
    folder = ensure_model()
    if folder is None:
        return None
    session, labels = _runtime(folder)
    indices = _indices_of(labels, SINGING_LABELS) if labels else None
    if session is None or indices is None:
        return None
    try:
        score = _score_file(session, path, indices)
    except (OSError, wave.Error, ValueError) as exc:
        utils.logger.warning(f"[AudioScene] 音频读取失败，跳过演唱判定: {exc}")
        return None
    decision = score >= SINGING_THRESHOLD
    utils.logger.info(
        f"[AudioScene] 演唱判定 sing={score:.3f} 阈值={SINGING_THRESHOLD:.2f} -> {decision}"
    )
    return decision
