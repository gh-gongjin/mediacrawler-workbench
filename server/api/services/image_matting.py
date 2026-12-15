# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作 AI 抠图：用 BiRefNet_lite ONNX 生成高精 Alpha 遮罩并做前景去白边。

说明：
- 模型选用 `onnx-community/BiRefNet_lite-ONNX`（MIT 协议，1024×1024 输入，约 224MB），
  不引入 torch，CPU 经 onnxruntime 即可推理；
- 权重不随安装包分发，由用户显式下载到 ``paths.MODELS_DIR/matting``（遵守 AGENTS.md 规则 3）；
- 支持可选局部 ROI 框（只针对框内主体推理并裁剪回原图）与前景颜色净化（去白边），
  在深色背景叠加发丝/半透明边缘时不会留下灰白毛边。
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

import paths
from tools import utils

from . import model_download
from .image_maker import ImageMakerError

MATTING_DIR_NAME = "matting"
MATTING_FILE = "birefnet_lite_fp32.onnx"
MATTING_SHA256 = "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333"
MATTING_REPO = "onnx-community/BiRefNet_lite-ONNX"
MATTING_REMOTE = "onnx/model.onnx"
MATTING_INPUT = 1024

DEFAULT_MODEL = "birefnet"
_MODELS: Dict[str, Dict[str, Any]] = {
    "birefnet": {
        "engine": "birefnet_lite",
        "file": MATTING_FILE,
        "sha256": MATTING_SHA256,
        "repo": MATTING_REPO,
        "remote": MATTING_REMOTE,
        "input_size": MATTING_INPUT,
        "mean": (0.485, 0.456, 0.406),
        "std": (0.229, 0.224, 0.225),
    },
    "ppmattingv2": {
        "engine": "ppmattingv2",
        "file": "ppmattingv2_stdc1_human_512.onnx",
        "sha256": "448d0a5d143426057e6cedbd1711ee8059b4f7057e030f0a33cab3a1ed141567",
        "repo": "pstic/spatialthings-onnx",
        "remote": "ppmattingv2-stdc1-human_512.onnx",
        "input_size": 512,
        "mean": (0.5, 0.5, 0.5),
        "std": (0.5, 0.5, 0.5),
    },
}

_MEAN = (0.485, 0.456, 0.406)
_STD = (0.229, 0.224, 0.225)
_ROI_CONTEXT = 0.12


def _empty_download_state() -> Dict[str, Any]:
    return {
        "status": "idle",
        "error": "",
        "file": "",
        "file_index": 0,
        "file_total": 1,
        "done": 0,
        "total": 0,
        "percent": 0,
        "speed_bps": 0,
        "eta_seconds": 0,
        "resumable": False,
    }


_download_states: Dict[str, Dict[str, Any]] = {k: _empty_download_state() for k in _MODELS}
_download_state = _download_states[DEFAULT_MODEL]

_DOWNLOAD_LOCK = threading.Lock()
_SESSION_LOCK = threading.Lock()
_sessions: Dict[Tuple[str, str], Any] = {}


def normalize_model(model: Optional[str]) -> str:
    key = str(model or DEFAULT_MODEL).strip().lower()
    if key in _MODELS:
        return key
    raise ImageMakerError(400, "不支持的抠图模型", f"未知模型: {model}")


def model_dir() -> Path:
    return Path(paths.MODELS_DIR) / MATTING_DIR_NAME


def _model_url(model: str = DEFAULT_MODEL) -> str:
    spec = _MODELS[normalize_model(model)]
    base = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").strip()
    return f"{base.rstrip('/')}/{spec['repo']}/resolve/main/{spec['remote']}"


def _model_files(model: str = DEFAULT_MODEL) -> Tuple[Tuple[str, str, str], ...]:
    spec = _MODELS[normalize_model(model)]
    return ((spec["file"], _model_url(model), spec["sha256"]),)


def files_ready(folder: Optional[Path] = None, model: str = DEFAULT_MODEL) -> bool:
    spec = _MODELS[normalize_model(model)]
    return ((folder or model_dir()) / spec["file"]).is_file()


def runtime_ready() -> bool:
    try:
        import onnxruntime  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _download_payload(target: Path, model: str = DEFAULT_MODEL) -> Dict[str, Any]:
    key = normalize_model(model)
    spec = _MODELS[key]
    state = dict(_download_states[key])
    if state.get("status") != "downloading":
        state["resumable"] = model_download.has_partial(target / spec["file"])
        state["speed_bps"] = 0
        state["eta_seconds"] = 0
    return state


def _model_status(target: Path, model: str) -> Dict[str, Any]:
    spec = _MODELS[model]
    path = target / spec["file"]
    return {
        "ready": path.is_file(),
        "loaded": session_loaded(model, target),
        "model": spec["file"],
        "bytes": model_download.partial_bytes(path),
        "download": _download_payload(target, model),
    }


def status(folder: Optional[Path] = None) -> Dict[str, Any]:
    target = folder or model_dir()
    primary = _model_status(target, DEFAULT_MODEL)
    return {
        "ready": primary["ready"],
        "loaded": primary["loaded"],
        "runtime": runtime_ready(),
        "dir": str(target),
        "model": primary["model"],
        "bytes": primary["bytes"],
        "download": primary["download"],
        "models": {key: _model_status(target, key) for key in _MODELS},
    }


def start_download(folder: Optional[Path] = None, model: str = DEFAULT_MODEL) -> Dict[str, Any]:
    key = normalize_model(model)
    spec = _MODELS[key]
    state = _download_states[key]
    if state.get("status") == "downloading":
        raise ImageMakerError(409, "抠图模型正在下载，请稍候", "")
    target = folder or model_dir()
    if files_ready(target, key):
        state.update(status="completed", error="", percent=100)
        return status(target)
    resumed = model_download.has_partial(target / spec["file"])
    state.update(
        status="downloading",
        error="",
        file="",
        file_index=0,
        file_total=1,
        done=0,
        total=0,
        percent=0,
        speed_bps=0,
        eta_seconds=0,
        resumable=resumed,
    )
    threading.Thread(target=_download_worker, args=(target, key), daemon=True).start()
    return status(target)


def _download_worker(target: Path, model: str = DEFAULT_MODEL) -> None:
    state = _download_states[model]
    tracker = model_download.ProgressTracker(state, 1)
    try:
        download(target, tracker, model=model)
        state.update(
            status="completed",
            error="",
            percent=100,
            speed_bps=0,
            eta_seconds=0,
            resumable=False,
        )
    except Exception as exc:  # noqa: BLE001
        message = getattr(exc, "message", "") or str(exc) or "模型下载失败"
        state.update(
            status="failed",
            error=message,
            speed_bps=0,
            eta_seconds=0,
            resumable=True,
        )
        utils.logger.warning(f"[ImageMatting:{model}] 抠图模型下载失败 {target}: {exc}")


def download(
    folder: Optional[Path] = None,
    progress: Optional[Callable[[str, int, int], None]] = None,
    model: str = DEFAULT_MODEL,
) -> Path:
    key = normalize_model(model)
    target = folder or model_dir()
    with _DOWNLOAD_LOCK:
        try:
            model_download.download_files(target, _model_files(key), progress)
        except model_download.ModelDownloadError as exc:
            raise ImageMakerError(502, exc.message, exc.detail) from exc
    return target


def _ensure_session(folder: Path, model: str = DEFAULT_MODEL) -> Any:
    import onnxruntime as ort

    key = normalize_model(model)
    spec = _MODELS[key]
    cache_key = (key, str(folder))
    with _SESSION_LOCK:
        if cache_key in _sessions:
            return _sessions[cache_key]
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        threads = max(1, min(6, os.cpu_count() or 4))
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        session = ort.InferenceSession(
            str(folder / spec["file"]),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        _sessions[cache_key] = session
        return session


def session_loaded(model: str = DEFAULT_MODEL, folder: Optional[Path] = None) -> bool:
    key = normalize_model(model)
    target = str(folder or model_dir())
    with _SESSION_LOCK:
        return (key, target) in _sessions


def release() -> None:
    with _SESSION_LOCK:
        _sessions.clear()


def _decode(data: bytes) -> Any:
    import cv2
    import numpy as np

    arr = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ImageMakerError(400, "无法读取图片", "请确认上传的是完整的 JPG / PNG / WebP / BMP 图片")
    return img


def _normalize_roi(roi: Optional[Sequence[float]], width: int, height: int) -> Optional[Tuple[int, int, int, int]]:
    if not roi or len(roi) < 4:
        return None
    try:
        x0, y0, x1, y1 = [float(v) for v in roi[:4]]
    except (TypeError, ValueError) as exc:
        raise ImageMakerError(400, "抠图区域格式不正确", "") from exc
    rx0 = max(0, min(width, int(round(min(x0, x1)))))
    ry0 = max(0, min(height, int(round(min(y0, y1)))))
    rx1 = max(0, min(width, int(round(max(x0, x1)))))
    ry1 = max(0, min(height, int(round(max(y0, y1)))))
    if rx1 - rx0 < 8 or ry1 - ry0 < 8:
        raise ImageMakerError(400, "抠图框选区域过小", "请至少框选 8×8 像素以上的区域")
    return rx0, ry0, rx1, ry1


def _run_patch(session: Any, bgr_crop: Any, model: str = DEFAULT_MODEL) -> Any:
    import cv2
    import numpy as np

    key = normalize_model(model)
    spec = _MODELS[key]
    input_size = int(spec["input_size"])
    crop_h, crop_w = bgr_crop.shape[:2]
    rgb = cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2RGB)
    interp = cv2.INTER_AREA if max(crop_h, crop_w) > input_size else cv2.INTER_CUBIC
    resized = cv2.resize(rgb, (input_size, input_size), interpolation=interp)

    x = resized.astype(np.float32) / 255.0
    x -= np.array(spec["mean"], dtype=np.float32)
    x /= np.array(spec["std"], dtype=np.float32)
    tensor = np.ascontiguousarray(np.transpose(x, (2, 0, 1))[None, ...], dtype=np.float32)

    input_name = session.get_inputs()[0].name
    outputs = session.run(None, {input_name: tensor})
    raw = np.asarray(outputs[-1], dtype=np.float32).squeeze()
    if raw.ndim != 2:
        raise ImageMakerError(500, "抠图模型输出形状异常", str(raw.shape))
    if key == "birefnet" or float(raw.min()) < -0.05 or float(raw.max()) > 1.05:
        logits = np.clip(raw, -60.0, 60.0)
        prob = 1.0 / (1.0 + np.exp(-logits))
    else:
        prob = np.clip(raw, 0.0, 1.0)
    alpha = cv2.resize(prob, (crop_w, crop_h), interpolation=cv2.INTER_LINEAR)
    return np.clip(alpha, 0.0, 1.0).astype(np.float32)


def predict_alpha(
    data: bytes,
    roi: Optional[Sequence[float]] = None,
    folder: Optional[Path] = None,
    model: str = DEFAULT_MODEL,
) -> Tuple[Any, Any]:
    """推理原图对应的全幅 float32 Alpha（0..1）；若指定 roi，只抠框内主体。"""
    import numpy as np

    key = normalize_model(model)
    target = folder or model_dir()
    if not runtime_ready():
        raise ImageMakerError(503, "抠图组件未安装", "缺少 onnxruntime 依赖，请重新安装后再试")
    if not files_ready(target, key):
        raise ImageMakerError(409, "抠图模型未下载", f"模型目录: {target}")

    img = _decode(data)
    height, width = img.shape[:2]
    session = _ensure_session(target) if key == DEFAULT_MODEL else _ensure_session(target, key)
    box = _normalize_roi(roi, width, height)
    if box is None:
        return img, _run_patch(session, img, model=key)

    rx0, ry0, rx1, ry1 = box
    pad_x = max(16, int(round((rx1 - rx0) * _ROI_CONTEXT)))
    pad_y = max(16, int(round((ry1 - ry0) * _ROI_CONTEXT)))
    cx0 = max(0, rx0 - pad_x)
    cy0 = max(0, ry0 - pad_y)
    cx1 = min(width, rx1 + pad_x)
    cy1 = min(height, ry1 + pad_y)

    patch_alpha = _run_patch(session, img[cy0:cy1, cx0:cx1], model=key)
    # 严守用户框选边界：上下文边距仅提供参考，框外区域屏蔽掉避免相邻主体串入
    full_alpha = np.zeros((height, width), dtype=np.float32)
    full_alpha[ry0:ry1, rx0:rx1] = patch_alpha[
        ry0 - cy0 : ry1 - cy0, rx0 - cx0 : rx1 - cx0
    ]
    return img, full_alpha


def decontaminate_foreground(bgr_img: Any, alpha: Any) -> Any:
    """用内缩后的纯前景像素外推边缘颜色，消除浅底白边及蓝/红底色边溢出。"""
    import cv2
    import numpy as np

    h, w = bgr_img.shape[:2]
    # 512/1024 模型输出放大到高清原图时，色边过渡带可达 3-4px，按分辨率自适应边界宽度
    rim_r = max(2, min(6, int(round(max(h, w) / 360.0))))

    fg_core = (alpha >= 0.96).astype(np.float32)
    if float(fg_core.sum()) < 16.0:
        fg_core = (alpha >= 0.85).astype(np.float32)
    if float(fg_core.sum()) < 16.0:
        return bgr_img

    # 采样核需比污染带更靠内缩，避免外圈已混入底色的像素污染前景样本
    sample_r = rim_r + 1
    k_sample = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (sample_r * 2 + 1, sample_r * 2 + 1))
    eroded_core = cv2.erode(fg_core, k_sample, iterations=1)
    if float(eroded_core.sum()) < 16.0:
        k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        eroded_core = cv2.erode(fg_core, k5, iterations=1)
    sample_mask = eroded_core if float(eroded_core.sum()) >= 16.0 else fg_core

    img_f = bgr_img.astype(np.float32)
    fg_rgb = img_f * sample_mask[..., None]

    sigma_near = max(6.0, float(rim_r) * 2.0)
    sigma_far = max(18.0, float(rim_r) * 5.0)
    num_near = cv2.GaussianBlur(fg_rgb, (0, 0), sigma_near)
    den_near = cv2.GaussianBlur(sample_mask, (0, 0), sigma_near)
    num_far = cv2.GaussianBlur(fg_rgb, (0, 0), sigma_far)
    den_far = cv2.GaussianBlur(sample_mask, (0, 0), sigma_far)

    est_far = np.where(den_far[..., None] > 1e-4, num_far / np.maximum(den_far[..., None], 1e-4), img_f)
    est_fg = np.where(den_near[..., None] > 1e-3, num_near / np.maximum(den_near[..., None], 1e-3), est_far)

    # 估算外侧背景局部颜色，覆盖整个 rim_r 边界带以彻底替换底色溢出（如蓝底证件照的蓝边）
    bg_mask = (alpha <= 0.05).astype(np.float32)
    k_rim = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (rim_r * 2 + 1, rim_r * 2 + 1))
    rim_mask = (alpha > 0.01) & (cv2.erode((alpha >= 0.92).astype(np.float32), k_rim, iterations=1) < 0.5)

    mix = np.clip((0.98 - alpha) / 0.70, 0.0, 1.0) * (alpha > 0.01).astype(np.float32)
    if float(bg_mask.sum()) >= 16.0:
        bg_num = cv2.GaussianBlur(img_f * bg_mask[..., None], (0, 0), max(10.0, float(rim_r) * 3.0))
        bg_den = cv2.GaussianBlur(bg_mask, (0, 0), max(10.0, float(rim_r) * 3.0))
        est_bg = np.where(bg_den[..., None] > 1e-4, bg_num / np.maximum(bg_den[..., None], 1e-4), img_f)
        dist_bg = np.linalg.norm(img_f - est_bg, axis=2)
        dist_fg = np.linalg.norm(img_f - est_fg, axis=2)
        spill = rim_mask & (dist_bg < dist_fg * 1.15)
        mix = np.where(spill, 1.0, mix)

    out = img_f * (1.0 - mix[..., None]) + est_fg * mix[..., None]
    return np.clip(out.round(), 0, 255).astype(np.uint8)


def _erode_alpha(alpha: Any, erode: float) -> Any:
    import cv2
    import numpy as np

    radius = max(0.0, min(float(erode), 4.0))
    if radius <= 0.05:
        return alpha
    whole = int(radius)
    frac = radius - whole
    out = alpha
    if whole > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (whole * 2 + 1, whole * 2 + 1))
        out = cv2.erode(out, k, iterations=1)
    if frac > 0.05:
        k1 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        eroded1 = cv2.erode(out, k1, iterations=1)
        out = out * (1.0 - frac) + eroded1 * frac
    return np.clip(out, 0.0, 1.0).astype(np.float32)


def compose_rgba(
    bgr_img: Any,
    alpha: Any,
    *,
    decontaminate: bool = True,
    feather: float = 0.0,
    erode: float = 0.0,
) -> bytes:
    """把原图与 float32 Alpha 合成为带透明通道的 RGBA PNG 字节。"""
    import cv2
    import numpy as np

    work_alpha = np.clip(alpha, 0.0, 1.0).astype(np.float32)
    work_alpha = _erode_alpha(work_alpha, erode)
    feather = max(0.0, min(float(feather), 6.0))
    if feather > 0.05:
        work_alpha = cv2.GaussianBlur(work_alpha, (0, 0), feather)
        work_alpha = np.clip(work_alpha, 0.0, 1.0)
    rgb_bgr = decontaminate_foreground(bgr_img, work_alpha) if decontaminate else bgr_img
    alpha_u8 = np.clip((work_alpha * 255.0).round(), 0, 255).astype(np.uint8)
    rgba = cv2.merge([rgb_bgr[:, :, 0], rgb_bgr[:, :, 1], rgb_bgr[:, :, 2], alpha_u8])
    ok, buf = cv2.imencode(".png", rgba)
    if not ok:
        raise ImageMakerError(500, "抠图结果编码失败", "")
    return buf.tobytes()


def matte(
    data: bytes,
    roi: Optional[Sequence[float]] = None,
    *,
    model: str = DEFAULT_MODEL,
    decontaminate: bool = True,
    feather: float = 0.0,
    erode: float = 0.0,
    folder: Optional[Path] = None,
) -> Dict[str, Any]:
    started = time.perf_counter()
    key = normalize_model(model)
    img, alpha = predict_alpha(data, roi=roi, folder=folder, model=key)
    png_bytes = compose_rgba(
        img, alpha, decontaminate=decontaminate, feather=feather, erode=erode
    )
    height, width = img.shape[:2]
    return {
        "engine": _MODELS[key]["engine"],
        "width": int(width),
        "height": int(height),
        "elapsed": round(time.perf_counter() - started, 3),
        "png_bytes": png_bytes,
        "alpha": alpha,
    }
