# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作 OCR：用 PP-OCR 找出图上的每一行文字，并把原文识别出来。

替换的是原型里的边缘投影启发式：那套只能给出「哪里有一行字」的几何框，
改字时得让用户自己重敲；PP-OCR 连原文一起给出，导入即可编辑。

权重两个（检测 + 识别，合计约 31MB，Apache-2.0），**不随安装包分发**，由用户
在图片制作页显式下载到 ``paths.MODELS_DIR/ocr``（AGENTS.md 规则 3）。库自带的
下载逻辑会在模型缺位时隐式联网，所以这里把 ``Det.model_path`` / ``Rec.model_path``
钉死成本地文件：缺文件直接抛「模型未下载」，绝不在识别请求里偷偷下载。

方向分类（cls）不启用：邀请函、海报这类正放的图不需要 180° 判定，少一个权重。
推理走 onnxruntime，不引入 torch。
"""

from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import paths
from tools import utils

from . import model_download

OCR_DIR_NAME = "ocr"

DET_FILE = "PP-OCRv6_det_small.onnx"
REC_FILE = "PP-OCRv6_rec_small.onnx"

# 本地文件名 → (下载地址, SHA256)。地址停在 v3.10.0：模型目录会随库版本变，
# 钉住版本才能保证校验和与实测一致。
OCR_MODELS: Tuple[Tuple[str, str, str], ...] = (
    (
        DET_FILE,
        "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6/det/PP-OCRv6_det_small.onnx",
        "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    ),
    (
        REC_FILE,
        "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6/rec/PP-OCRv6_rec_small.onnx",
        "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    ),
)

# 字号取字框短边的这个比例，与原型一致；竖排短边是列宽，横排短边是行高，
# 同一公式两种朝向都成立
SIZE_RATIO = 0.78
MIN_FONT_SIZE = 12
MAX_FONT_SIZE = 600
# 框高宽比超过它算竖排：竖排单列的字框狭长，横排单行恰好相反
VERTICAL_ASPECT = 1.2


class ImageMakerError(Exception):
    def __init__(self, status_code: int, message: str, detail: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.detail = detail


def model_dir() -> Path:
    """跟着设置页的模型目录走；切换目录后下次识别即生效。"""
    return Path(paths.MODELS_DIR) / OCR_DIR_NAME


def files_ready(folder: Optional[Path] = None) -> bool:
    target = folder or model_dir()
    return all((target / name).is_file() for name, _, _ in OCR_MODELS)


def runtime_ready() -> bool:
    """推理组件在不在；只查导入，不加载权重，状态接口可以随时调。"""
    try:
        import rapidocr  # noqa: F401
    except Exception:  # noqa: BLE001 - 缺包与 DLL 加载失败都算不可用
        return False
    return True


def status(folder: Optional[Path] = None) -> Dict[str, Any]:
    target = folder or model_dir()
    models = []
    for name, _, _ in OCR_MODELS:
        size = _partial_bytes(target / name)
        models.append(
            {
                "name": name,
                "downloaded": (target / name).is_file(),
                "bytes": size,
            }
        )
    return {
        "ready": all(item["downloaded"] for item in models),
        "runtime": runtime_ready(),
        "dir": str(target),
        "models": models,
        "downloaded_bytes": sum(item["bytes"] for item in models),
        "download": _download_payload(target),
    }


def _partial_bytes(path: Path) -> int:
    return model_download.partial_bytes(path)


_download_state: Dict[str, Any] = {
    "status": "idle",
    "error": "",
    "file": "",
    "file_index": 0,
    "file_total": len(OCR_MODELS),
    "done": 0,
    "total": 0,
    "percent": 0,
    "speed_bps": 0,
    "eta_seconds": 0,
    "resumable": False,
}


def _download_payload(target: Path) -> Dict[str, Any]:
    """状态接口里的下载块：进度照旧，另标出有没有可续传的半成品。"""
    state = dict(_download_state)
    if state.get("status") != "downloading":
        state["resumable"] = any(
            model_download.has_partial(target / name) for name, _, _ in OCR_MODELS
        )
        state["speed_bps"] = 0
        state["eta_seconds"] = 0
    return state


def start_download(folder: Optional[Path] = None) -> Dict[str, Any]:
    """后台线程下权重，接口立刻返回；前端轮询 status 看进度。"""
    if _download_state.get("status") == "downloading":
        raise ImageMakerError(409, "模型正在下载，请稍候", "")
    target = folder or model_dir()
    if files_ready(target):
        _download_state.update(status="completed", error="", percent=100, done=0, total=0)
        return status(target)
    # 上一轮的进度要清掉，但盘上的 .part 留着，下一轮从断点续
    resumed = any(model_download.has_partial(target / name) for name, _, _ in OCR_MODELS)
    _download_state.update(
        status="downloading",
        error="",
        file="",
        file_index=0,
        file_total=len(OCR_MODELS),
        done=0,
        total=0,
        percent=0,
        speed_bps=0,
        eta_seconds=0,
        resumable=resumed,
    )
    threading.Thread(target=_download_worker, args=(target,), daemon=True).start()
    return status(target)


def _download_worker(target: Path) -> None:
    tracker = model_download.ProgressTracker(_download_state, len(OCR_MODELS))
    try:
        download(target, tracker)
        _download_state.update(
            status="completed",
            error="",
            percent=100,
            speed_bps=0,
            eta_seconds=0,
            resumable=False,
        )
    except Exception as exc:  # noqa: BLE001 - 失败原因要带回前端
        message = getattr(exc, "message", "") or str(exc) or "模型下载失败"
        # 失败时盘上的 .part 保留，前端显示「继续下载」即可续传
        _download_state.update(
            status="failed",
            error=message,
            speed_bps=0,
            eta_seconds=0,
            resumable=True,
        )
        utils.logger.warning(f"[ImageMaker] OCR 模型下载失败 {target}: {exc}")


_DOWNLOAD_LOCK = threading.Lock()


def download(
    folder: Optional[Path] = None,
    progress: Optional[Callable[[str, int, int], None]] = None,
) -> Path:
    """显式下载权重；已存在且校验通过的文件跳过。"""
    target = folder or model_dir()
    with _DOWNLOAD_LOCK:
        try:
            model_download.download_files(target, OCR_MODELS, progress)
        except model_download.ModelDownloadError as exc:
            raise ImageMakerError(502, exc.message, exc.detail) from exc
    utils.logger.info(f"[ImageMaker] OCR 模型已就绪: {target}")
    return target


_ENGINE_LOCK = threading.Lock()
_engine: Optional[Any] = None
_engine_dir = ""


def _build_engine(folder: Path) -> Any:
    from rapidocr import RapidOCR

    # model_path 显式给出：缺文件时 RapidOCR 会抛 FileNotFoundError，不会联网
    return RapidOCR(
        params={
            "Global.model_root_dir": str(folder),
            "Global.use_cls": False,
            "Global.log_level": "warning",
            "Det.model_path": str(folder / DET_FILE),
            "Rec.model_path": str(folder / REC_FILE),
        }
    )


def _ensure_engine(folder: Path) -> Any:
    global _engine, _engine_dir
    key = str(folder)
    with _ENGINE_LOCK:
        if _engine is not None and _engine_dir == key:
            return _engine
        _engine = _build_engine(folder)
        _engine_dir = key
        return _engine


def release() -> None:
    global _engine, _engine_dir
    with _ENGINE_LOCK:
        _engine = None
        _engine_dir = ""


def _decode(data: bytes) -> Any:
    import cv2
    import numpy as np

    if not data:
        raise ImageMakerError(400, "文件为空", "")
    buf = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if img is None:
        raise ImageMakerError(400, "图片无法解码", "支持 JPG / PNG / WebP / BMP")
    return img


def _font_size(box_w: float, box_h: float) -> int:
    raw = min(box_w, box_h)
    return max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, int(round(raw * SIZE_RATIO))))


def _hex(rgb: Any) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(int(round(max(0, min(255, v)))) for v in rgb))


def _median_color(pixels: Any) -> Optional[str]:
    import numpy as np

    if pixels is None or len(pixels) == 0:
        return None
    # OpenCV 像素是 BGR，_hex 按 R、G、B 输出，这里必须先倒过来，
    # 否则金色字会被采成浅蓝
    return _hex(np.median(pixels, axis=0)[::-1])


def _sample_colors(img: Any, points: List[List[int]]) -> Tuple[Optional[str], Optional[str]]:
    """按文字框采原文字的主色与渐变两端色。

    背景取框外一圈的中位色，框内离背景最远的那部分像素视为文字；上半与下半
    各取一次中位色，差距足够大就当成渐变（金色艺术字常见），页面据此用两色
    渐变填充。取不出（框内几乎与背景同色）就返回 None，由调用方回落默认色。
    """
    import cv2
    import numpy as np

    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    x0, x1 = int(min(xs)), int(max(xs))
    y0, y1 = int(min(ys)), int(max(ys))
    height, width = img.shape[:2]
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None, None
    pad = max(2, int(round(min(x1 - x0, y1 - y0) * 0.18)))
    left, right = max(0, x0 - pad), min(width, x1 + pad)
    top, bottom = max(0, y0 - pad), min(height, y1 + pad)
    crop = img[top:bottom, left:right]
    if crop.size == 0:
        return None, None

    mask = np.zeros(crop.shape[:2], dtype=np.uint8)
    polygon = np.array(
        [[int(round(p[0])) - left, int(round(p[1])) - top] for p in points], dtype=np.int32
    )
    cv2.fillPoly(mask, [polygon], 255)
    inner = mask > 0
    if inner.sum() < 16:
        return None, None

    background = crop[~inner]
    if background.size == 0:
        return None, None
    base = np.median(background.reshape(-1, 3), axis=0)
    distance = np.linalg.norm(crop.astype(np.float32) - base.astype(np.float32), axis=2)
    candidates = distance[inner]
    threshold = max(36.0, float(np.percentile(candidates, 70)))
    foreground = inner & (distance >= threshold)
    if int(foreground.sum()) < 12:
        return None, None

    rows = np.arange(crop.shape[0])[:, None] + top
    split_top = y0 + int(round((y1 - y0) / 3))
    split_bottom = y0 + int(round((y1 - y0) * 2 / 3))
    main = _median_color(crop[foreground])
    top_color = _median_color(crop[foreground & (rows <= split_top)])
    bottom_color = _median_color(crop[foreground & (rows >= split_bottom)])
    if not main and not top_color:
        return None, None
    color = top_color or main
    color2: Optional[str] = None
    if top_color and bottom_color:
        first = np.array([int(top_color[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)
        second = np.array([int(bottom_color[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)
        if float(np.linalg.norm(first - second)) >= 40:
            color2 = bottom_color
    return color, color2


def analyze(data: bytes, folder: Optional[Path] = None) -> Dict[str, Any]:
    """识别一张图上的全部文字行，坐标与字号都按原图像素给出。"""
    target = folder or model_dir()
    if not runtime_ready():
        raise ImageMakerError(503, "OCR 组件未安装", "缺少 rapidocr 依赖，请重新安装后再试")
    if not files_ready(target):
        raise ImageMakerError(409, "OCR 模型未下载", f"模型目录: {target}")

    img = _decode(data)
    height, width = img.shape[:2]
    engine = _ensure_engine(target)
    try:
        result = engine(img)
    except Exception as exc:  # noqa: BLE001 - 推理失败原因五花八门，统一转业务错误
        raise ImageMakerError(500, "文字识别失败", str(exc)) from exc

    lines: List[Dict[str, Any]] = []
    boxes = getattr(result, "boxes", None)
    txts = getattr(result, "txts", None)
    scores = getattr(result, "scores", None)
    if boxes is not None and txts is not None:
        for box, text, conf in zip(boxes, txts, scores or [1.0] * len(txts)):
            text = str(text or "").strip()
            if not text:
                continue
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            x0, x1 = min(xs), max(xs)
            y0, y1 = min(ys), max(ys)
            box_w, box_h = x1 - x0, y1 - y0
            if box_w <= 0 or box_h <= 0:
                continue
            angle = 0.0
            span_w, span_h = box_w, box_h
            if len(box) >= 4:
                p0, p1, p3 = box[0], box[1], box[3]
                span_w = math.hypot(float(p1[0]) - float(p0[0]), float(p1[1]) - float(p0[1]))
                span_h = math.hypot(float(p3[0]) - float(p0[0]), float(p3[1]) - float(p0[1]))
                if span_w <= 0 or span_h <= 0:
                    span_w, span_h = box_w, box_h
            vertical = span_h >= span_w * VERTICAL_ASPECT
            if len(box) >= 4:
                p0, p1, p3 = box[0], box[1], box[3]
                if vertical:
                    dx = float(p3[0]) - float(p0[0])
                    dy = float(p3[1]) - float(p0[1])
                    raw_deg = math.degrees(math.atan2(-dx, dy))
                else:
                    dx = float(p1[0]) - float(p0[0])
                    dy = float(p1[1]) - float(p0[1])
                    raw_deg = math.degrees(math.atan2(dy, dx))
                if abs(raw_deg) >= 1.5 and abs(raw_deg) <= 85.0:
                    angle = round(raw_deg, 1)
            points = [[int(round(p[0])), int(round(p[1]))] for p in box]
            color, color2 = _sample_colors(img, points)
            lines.append(
                {
                    "text": text,
                    "conf": round(float(conf), 3),
                    "cx": int(round((x0 + x1) / 2)),
                    "cy": int(round((y0 + y1) / 2)),
                    "size": _font_size(span_w, span_h),
                    "vertical": vertical,
                    "angle": angle,
                    "box": points,
                    "color": color,
                    "color2": color2,
                }
            )

    lines.sort(key=lambda item: (item["cy"], item["cx"]))
    return {
        "engine": "rapidocr",
        "width": int(width),
        "height": int(height),
        "elapsed": float(getattr(result, "elapse", 0.0) or 0.0),
        "lines": lines,
    }
