"""轻量视觉动作信号：帧差运动 + 镜头切换密度。

只做 P1.0：2fps 采样、320 宽灰度帧，算相邻帧平均绝对差与灰度直方图距离。
不跑全片光流，先以很低成本把「画面在动、且在切镜」补进动作段候选。

对外两个入口：
- ``scan(path, duration)``：读视频，返回逐秒 motion 与切镜时间点；
- ``window_features(motion, cuts, start, end)``：给任意区间算 0–1 视觉分。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

SAMPLE_FPS = 2.0
FRAME_WIDTH = 320
# 直方图距离超过这个值、且帧差也足够大，才记一次切镜；只靠亮度变化不会误切
CUT_HIST_THRESHOLD = 0.38
CUT_MIN_DIFF = 0.030
# 全片运动幅度的归一化下限，避免极静片子把噪点放大成满屏动作
MOTION_P95_FLOOR = 0.006


def _percentile(values: Sequence[float], ratio: float) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return float(ordered[index])


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def bucket_motion(
    samples: Sequence[Tuple[float, float]], duration: float = 0.0
) -> List[Tuple[float, float]]:
    """把 2fps 的帧差按秒聚合，返回 ``[(second, mean_diff)]``。

    纯函数，方便单测；真实视频由 ``scan`` 产出 samples。
    """
    buckets: Dict[int, List[float]] = {}
    for second, value in samples:
        if duration and second > duration:
            break
        key = int(max(0.0, float(second)))
        buckets.setdefault(key, []).append(float(value))
    return [
        (float(second), sum(values) / len(values))
        for second, values in sorted(buckets.items())
    ]


def normalize_motion(
    motion: Sequence[Tuple[float, float]],
) -> List[Tuple[float, float]]:
    """按全片 P95 归一化到 0–1；极静片子不把噪点放大。"""
    if not motion:
        return []
    p95 = _percentile([value for _second, value in motion], 0.95)
    if p95 < MOTION_P95_FLOOR:
        return [(second, 0.0) for second, _value in motion]
    return [(second, _clamp(value / p95)) for second, value in motion]


def window_features(
    motion: Sequence[Tuple[float, float]],
    cuts: Sequence[float],
    start: float,
    end: float,
) -> Dict[str, float]:
    """给区间算视觉分：70% 运动强度 + 30% 切镜密度。

    切镜密度按「每 10 秒几次」折算，4 次/10 秒封顶，避免对话正反打把分数刷满。
    """
    left, right = float(start), float(end)
    if right <= left:
        return {"motion": 0.0, "cut_rate": 0.0, "score": 0.0}
    inside = [
        value for second, value in motion if left <= second <= right
    ]
    if not inside:
        return {"motion": 0.0, "cut_rate": 0.0, "score": 0.0}
    # 只用 P90 会把“最后 5 秒冲一下”的窗口也打成满格；一半看持续运动均值，
    # 一半看峰值，窗口必须真的持续在动。
    motion_p90 = _clamp(_percentile(inside, 0.90))
    motion_mean = _clamp(sum(inside) / len(inside))
    motion_score = 0.50 * motion_p90 + 0.50 * motion_mean
    cut_count = sum(1 for second in cuts if left <= float(second) <= right)
    cut_rate = cut_count / max(1.0, (right - left) / 10.0)
    cut_score = _clamp(cut_rate / 4.0)
    return {
        "motion": round(motion_score, 3),
        "cut_rate": round(cut_rate, 2),
        "score": round(0.70 * motion_score + 0.30 * cut_score, 3),
    }


def best_window_start(
    motion: Sequence[Tuple[float, float]],
    cuts: Sequence[float],
    start: float,
    end: float,
    length: float,
    step: float = 1.0,
) -> Optional[float]:
    """在区间内找视觉分最高的定长窗口起点；没有视觉数据返回 None。"""
    left, right = float(start), float(end)
    size = float(length)
    if not motion or right - left <= size:
        return left if right > left else None
    latest = right - size
    if latest < left:
        return left
    candidates: List[float] = []
    cursor = left
    while cursor <= latest + 1e-6:
        candidates.append(cursor)
        cursor += max(0.5, float(step))
    for cut in cuts:
        value = float(cut)
        if left <= value <= latest:
            candidates.append(value)
    best_start, best_score = left, -1.0
    for candidate in candidates:
        score = window_features(motion, cuts, candidate, candidate + size)["score"]
        if score > best_score:
            best_start, best_score = candidate, score
    return best_start


def scan(
    path: Path | str,
    duration: float = 0.0,
    sample_fps: float = SAMPLE_FPS,
    width: int = FRAME_WIDTH,
) -> Dict[str, Any]:
    """扫描视频，返回 ``{"motion": [(second, 0..1)], "cuts": [second]}``。

    解码按原生帧率顺序读，只处理每 ``native_fps / sample_fps`` 帧；224 秒素材
    通常几秒内跑完，不额外抽帧落盘。
    """
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return {"motion": [], "cuts": [], "sample_fps": float(sample_fps)}
    try:
        native_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if native_fps <= 0:
            native_fps = 25.0
        step = max(1, int(round(native_fps / max(0.5, float(sample_fps)))))
        samples: List[Tuple[float, float]] = []
        cuts: List[float] = []
        previous: Optional[np.ndarray] = None
        previous_hist: Optional[np.ndarray] = None
        index = 0
        while True:
            # 跳过的帧只 grab 不 retrieve，避免 2fps 采样却解码全片
            if not cap.grab():
                break
            if index % step:
                index += 1
                continue
            ok, frame = cap.retrieve()
            if not ok:
                break
            second = index / native_fps
            if duration and second > float(duration) + 0.5:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            target_h = max(1, int(round(width * gray.shape[0] / max(1, gray.shape[1]))))
            gray = cv2.resize(gray, (width, target_h), interpolation=cv2.INTER_AREA)
            hist = cv2.calcHist([gray], [0], None, [32], [0, 256])
            cv2.normalize(hist, hist)
            if previous is not None:
                diff = float(np.mean(cv2.absdiff(gray, previous))) / 255.0
                samples.append((second, diff))
                distance = float(
                    cv2.compareHist(previous_hist, hist, cv2.HISTCMP_BHATTACHARYYA)
                )
                if distance >= CUT_HIST_THRESHOLD and diff >= CUT_MIN_DIFF:
                    cuts.append(round(second, 2))
            previous = gray
            previous_hist = hist
            index += 1
    finally:
        cap.release()

    motion = normalize_motion(bucket_motion(samples, duration))
    return {
        "motion": motion,
        "cuts": cuts,
        "sample_fps": round(float(sample_fps), 2),
        "native_fps": round(native_fps, 2),
    }
