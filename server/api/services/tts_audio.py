# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""参考音频质检与成品响度规范。

质检只看引擎真正会读的那份 ``ref.wav``（16k 单声道 PCM），给出分数与问题码；
问题码由前端翻译，这里不拼中文句子。
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WINDOW_SECONDS = 0.025
SILENCE_DBFS = -45.0
CLIP_LEVEL = 32700

LOUDNORM_FILTER = "loudnorm=I=-16:TP=-1.5:LRA=11"


def _read_samples(path: Path) -> Tuple[List[int], int, int, int]:
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.readframes(handle.getnframes())
    except (OSError, wave.Error) as exc:
        raise ValueError(f"音频文件无法解析: {exc}") from exc
    if width == 1:
        samples: List[int] = [value - 128 for value in frames]
        scale = 128.0
    elif width == 2:
        samples = list(struct.unpack(f"<{len(frames) // 2}h", frames))
        scale = 32768.0
    else:
        raise ValueError("参考音频需要 8 位或 16 位 PCM")
    if channels > 1:
        samples = samples[::channels]
    if not samples:
        raise ValueError("参考音频是空的")
    return samples, rate, channels, int(scale)


def _dbfs(value: float, scale: int) -> float:
    if value <= 0:
        return -99.0
    return round(20 * math.log10(value / scale), 1)


def _score(
    duration: float,
    peak_dbfs: float,
    clip_ratio: float,
    silence_ratio: float,
    snr_db: Optional[float],
) -> Tuple[int, str, List[str]]:
    score = 100
    issues: List[str] = []

    if duration < 3.5:
        score -= 12
        issues.append("too_short")
    if peak_dbfs <= -30:
        score -= 25
        issues.append("too_quiet")
    elif peak_dbfs <= -24:
        score -= 15
        issues.append("too_quiet")
    elif peak_dbfs <= -18:
        score -= 8
        issues.append("low_volume")

    if clip_ratio >= 0.002:
        score -= 30
        issues.append("clipping")
    elif peak_dbfs >= -0.5:
        score -= 12
        issues.append("near_clipping")

    if silence_ratio >= 0.5:
        score -= 20
        issues.append("too_much_silence")
    elif silence_ratio >= 0.35:
        score -= 10
        issues.append("long_pauses")

    if snr_db is not None:
        if snr_db < 8:
            score -= 30
            issues.append("noisy")
        elif snr_db < 12:
            score -= 20
            issues.append("noisy")
        elif snr_db < 16:
            score -= 10
            issues.append("noisy")

    score = max(0, min(100, score))
    level = "good" if score >= 85 else "fair" if score >= 65 else "poor"
    return score, level, issues


def analyze_samples(
    samples: List[int], rate: int, channels: int = 1, scale: int = 32768
) -> Dict[str, Any]:
    """对内存中的 PCM 样本段打分，供参考音频质检与智能切片复用。"""
    if not samples:
        raise ValueError("参考音频是空的")
    duration = len(samples) / max(1, rate)
    peak = max(abs(value) for value in samples)
    clipped = sum(1 for value in samples if abs(value) >= CLIP_LEVEL)
    clip_ratio = clipped / len(samples)

    window = max(1, int(rate * WINDOW_SECONDS))
    energies: List[float] = []
    for start in range(0, len(samples), window):
        chunk = samples[start : start + window]
        if not chunk:
            continue
        energies.append(math.sqrt(sum(value * value for value in chunk) / len(chunk)))

    silent = sum(1 for energy in energies if energy <= scale * 10 ** (SILENCE_DBFS / 20))
    silence_ratio = silent / len(energies) if energies else 1.0
    snr_db: Optional[float] = None
    if energies:
        pauses = [energy for energy in energies if energy <= scale * 10 ** (SILENCE_DBFS / 20)]
        ordered = sorted(energies)
        loud = ordered[-max(1, len(ordered) // 2) :]
        speech_level = sum(loud) / len(loud)
        if len(pauses) >= 2 and speech_level > 0:
            noise_level = sum(pauses) / len(pauses)
            snr_db = round(
                min(60.0, 20 * math.log10(speech_level / max(noise_level, 1.0))), 1
            )
        elif len(ordered) >= 8 and speech_level > 0:
            # 无明显静音停顿时，用最低 15% 非零能量窗估算动态底噪；仅在存在调制动态范围时计算 SNR
            non_zero = [e for e in ordered if e > 0]
            if len(non_zero) >= 6:
                low_slice = non_zero[: max(1, len(non_zero) // 7)]
                high_slice = non_zero[-max(1, (len(non_zero) * 2) // 5) :]
                low_level = sum(low_slice) / len(low_slice)
                high_level = sum(high_slice) / len(high_slice)
                if high_level > low_level * 1.15:
                    snr_db = round(
                        min(60.0, 20 * math.log10(high_level / max(low_level, 1.0))), 1
                    )
    peak_dbfs = _dbfs(peak, scale)

    score, level, issues = _score(duration, peak_dbfs, clip_ratio, silence_ratio, snr_db)
    return {
        "score": score,
        "level": level,
        "duration": round(duration, 2),
        "sample_rate": rate,
        "channels": channels,
        "peak_dbfs": peak_dbfs,
        "clip_ratio": round(clip_ratio, 5),
        "silence_ratio": round(silence_ratio, 3),
        "snr_db": snr_db,
        "issues": issues,
    }


def analyze(path: Path) -> Dict[str, Any]:
    """给参考音频打分：时长、峰值、削波、静音比例、信噪比各扣一次分。"""
    samples, rate, channels, scale = _read_samples(path)
    return analyze_samples(samples, rate, channels, scale)
