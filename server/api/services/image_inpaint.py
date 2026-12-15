# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作擦字：用 LaMa 生成式修补替代原型里的竖向插值。

原型按列取上下底色线性插值，只对纯色纸面成立；遇到渐变、纹理、图案会留下
一条条竖痕。LaMa（big-lama 的 ONNX 移植）看图补洞，纸纹能接上。

为什么是这块权重：官方只发 PyTorch，Carve-Photos 导出了 512×512 固定输入的
ONNX（opset 17，Apache-2.0），CPU 即可推理，不引入 torch。HF 直连在本机不通，
下载走 ``HF_ENDPOINT``（默认 hf-mirror.com）。

擦一张图不是把整图缩到 512：那样纸纹会糊。这里按每个文字框裁一块带上下文的
正方形，缩到 512 推理，再缩回原尺寸，用羽化掩码只合成洞里的像素，框外原图
一个像素都不动。
"""

from __future__ import annotations

import base64
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import paths
from tools import utils

from . import model_download
from .image_maker import ImageMakerError

LAMA_DIR_NAME = "lama"
LAMA_FILE = "lama_fp32.onnx"
LAMA_SHA256 = "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6"
LAMA_REPO = "Carve/LaMa-ONNX"
LAMA_INPUT = 512

# 裁切在文字框外再留的比例：太小没有上下文，太大浪费分辨率
CONTEXT_RATIO = 0.3
MIN_CROP_SIDE = 96
# 单次请求最多擦多少个框；海报通常十几行，超过这个数多半是误传整页截图
MAX_REGIONS = 60
# 合成羽化：把掩码边缘糊开，补丁与原图不留硬边；核心区域权重拉满
FEATHER_SIGMA = 2.0
SOFT_GAIN = 1.25
# 掩码外扩：小字至少 PAD 像素，大字按短边（字高）比例加边。按长边算会把细长
# 行的上下扩出几十像素、擦到相邻行；抗锯齿和阴影只跟字高有关
PAD_RATIO = 0.15
MAX_GROW = 48.0
# 笔画掩码：整块擦时 LaMa 看不到「字下面是底板」，会把徽章/卡片当成要移除的
# 物体整块补成背景（实测金色徽章被抹成一片暗红糊）。只在多边形内挑出与原文字
# 同色的像素交给模型，框内的底纹仍是可见上下文，模型就会补出同款底。
# 命中太少说明框里没有这种颜色（字色被用户改成别的色），命中太多说明字色与
# 底色几乎同色，两种情形都没有笔画语义，退回整块擦。
STROKE_DIST = 55.0
STROKE_GROW = 3
STROKE_MIN_RATIO = 0.04
STROKE_MAX_RATIO = 0.9
# 字色与底色几乎同色时整个框都会命中，而且命中是一片连在一起的大块，不是
# 笔画；汉字笔画总是断成若干块，最大一块通常不到命中面积的三分之一
STROKE_MAX_BLOB = 0.85
# 鬼影门控：洞比上下文大很多时 LaMa 会“脑补”出笔画（实测请柬大标题整块被
# 换成扭曲邻居文字），且这些幻觉是低频大块色差，高频检测看不见。做法是每个
# 补丁先用调和扩散算出无结构的平滑底，再按「补丁与平滑底的低频偏差」逐像素
# 取舍：偏差小说明模型补的是纹理/细节，保留；偏差大（凭空出现的笔画/色块）
# 用平滑底顶掉。宁可糊，也不能把不存在的字留在成品上
GHOST_TOL = 4.0
GHOST_SIGMA = 3.0
# 平滑底只锚定洞边一圈背景：整块裁切里通常还有上下相邻文字行，
# 拿它们当已知像素会把金色笔画的颜色扩散进洞里
SMOOTH_RING = 12
# 平滑铺底先把裁切缩到洞短边约 SMOOTH_SHORT 像素再扩散填充，
# 缩图后像素少，迭代收敛快且天然去掉高频
SMOOTH_SHORT = 32
SMOOTH_MAX_SIDE = 160


def model_dir() -> Path:
    return Path(paths.MODELS_DIR) / LAMA_DIR_NAME


def _model_url() -> str:
    base = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").strip()
    return f"{base.rstrip('/')}/{LAMA_REPO}/resolve/main/{LAMA_FILE}"


def _model_files() -> Tuple[Tuple[str, str, str], ...]:
    return ((LAMA_FILE, _model_url(), LAMA_SHA256),)


def files_ready(folder: Optional[Path] = None) -> bool:
    return ((folder or model_dir()) / LAMA_FILE).is_file()


def runtime_ready() -> bool:
    try:
        import onnxruntime  # noqa: F401
    except Exception:  # noqa: BLE001 - 缺包与 DLL 加载失败都算不可用
        return False
    return True


_download_state: Dict[str, Any] = {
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


def _download_payload(target: Path) -> Dict[str, Any]:
    state = dict(_download_state)
    if state.get("status") != "downloading":
        state["resumable"] = model_download.has_partial(target / LAMA_FILE)
        state["speed_bps"] = 0
        state["eta_seconds"] = 0
    return state


def status(folder: Optional[Path] = None) -> Dict[str, Any]:
    target = folder or model_dir()
    path = target / LAMA_FILE
    if path.is_file() and _session is None and _warm_state.get("status") == "idle":
        # 首次加载要 30 多秒（ORT 建图 + 载权重），提前在后台热起来，
        # 用户第一次点擦字就不用干等
        threading.Thread(target=warmup, args=(target,), daemon=True).start()
    return {
        "ready": path.is_file(),
        "runtime": runtime_ready(),
        "dir": str(target),
        "model": LAMA_FILE,
        "bytes": model_download.partial_bytes(path),
        "download": _download_payload(target),
    }


def start_download(folder: Optional[Path] = None) -> Dict[str, Any]:
    if _download_state.get("status") == "downloading":
        raise ImageMakerError(409, "擦字模型正在下载，请稍候", "")
    target = folder or model_dir()
    if files_ready(target):
        _download_state.update(status="completed", error="", percent=100)
        return status(target)
    # 上一轮进度清零，盘上的 .part 留着，下一轮从断点续
    resumed = model_download.has_partial(target / LAMA_FILE)
    _download_state.update(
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
    threading.Thread(target=_download_worker, args=(target,), daemon=True).start()
    return status(target)


def _download_worker(target: Path) -> None:
    tracker = model_download.ProgressTracker(_download_state, 1)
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
        warmup(target)
    except Exception as exc:  # noqa: BLE001 - 失败原因要带回前端
        message = getattr(exc, "message", "") or str(exc) or "模型下载失败"
        # 失败时 .part 保留，前端「继续下载」直接续传
        _download_state.update(
            status="failed",
            error=message,
            speed_bps=0,
            eta_seconds=0,
            resumable=True,
        )
        utils.logger.warning(f"[ImageInpaint] 擦字模型下载失败 {target}: {exc}")


_DOWNLOAD_LOCK = threading.Lock()


def download(
    folder: Optional[Path] = None,
    progress: Optional[Callable[[str, int, int], None]] = None,
) -> Path:
    target = folder or model_dir()
    with _DOWNLOAD_LOCK:
        try:
            model_download.download_files(target, _model_files(), progress)
        except model_download.ModelDownloadError as exc:
            raise ImageMakerError(502, exc.message, exc.detail) from exc
    utils.logger.info(f"[ImageInpaint] 擦字模型已就绪: {target}")
    return target


_SESSION_LOCK = threading.Lock()
_RUN_LOCK = threading.Lock()
_WARM_LOCK = threading.Lock()
_session: Optional[Any] = None
_session_dir = ""
_warm_state: Dict[str, str] = {"status": "idle"}


def warmup(folder: Optional[Path] = None) -> bool:
    """把会话建好并跑一次空推理，把 30 多秒的一次性开销挪到用户看不见的时候。"""
    target = folder or model_dir()
    if not files_ready(target):
        return False
    with _WARM_LOCK:
        if _warm_state["status"] == "ready" and _session is not None:
            return True
        if _warm_state["status"] == "warming":
            return False
        _warm_state["status"] = "warming"
    try:
        import numpy as np

        session = _ensure_session(target)
        inputs = session.get_inputs()
        with _RUN_LOCK:
            session.run(
                None,
                {
                    inputs[0].name: np.zeros((1, 3, LAMA_INPUT, LAMA_INPUT), np.float32),
                    inputs[1].name: np.zeros((1, 1, LAMA_INPUT, LAMA_INPUT), np.float32),
                },
            )
        _warm_state["status"] = "ready"
        return True
    except Exception as exc:  # noqa: BLE001 - 预热失败不影响真正擦除时再报错
        _warm_state["status"] = "failed"
        utils.logger.warning(f"[ImageInpaint] 擦字引擎预热失败: {exc}")
        return False


def _ensure_session(folder: Path) -> Any:
    global _session, _session_dir
    key = str(folder)
    with _SESSION_LOCK:
        if _session is not None and _session_dir == key:
            return _session
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, min(8, os.cpu_count() or 4))
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        _session = ort.InferenceSession(
            str(folder / LAMA_FILE), sess_options=options, providers=["CPUExecutionProvider"]
        )
        _session_dir = key
        return _session


def release() -> None:
    global _session, _session_dir
    with _SESSION_LOCK:
        _session = None
        _session_dir = ""
    with _WARM_LOCK:
        _warm_state["status"] = "idle"


def _decode(data: bytes) -> Any:
    import cv2
    import numpy as np

    if not data:
        raise ImageMakerError(400, "文件为空", "")
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ImageMakerError(400, "图片无法解码", "支持 JPG / PNG / WebP / BMP")
    return img


def _hex_lab(value: Any) -> Optional[Any]:
    """``#rrggbb`` → OpenCV Lab 三元组；不是合法颜色就返回 None。"""
    import cv2
    import numpy as np

    text = str(value or "").strip().lstrip("#")
    if len(text) != 6:
        return None
    try:
        r, g, b = int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except ValueError:
        return None
    bgr = np.array([[[b, g, r]]], dtype=np.uint8)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)[0, 0].astype(np.float32)


def _parse_regions(
    boxes: Sequence[Sequence[float]],
    width: int,
    height: int,
    pad: int,
    colors: Optional[Sequence[Any]] = None,
) -> List[Dict[str, Any]]:
    """支持两种框：``[x0, y0, x1, y1]`` 矩形，或至少 3 个顶点的多边形。

    OCR 给的是贴字形的四边形；用外接矩形会连行间空隙一起擦掉，多边形只罩住
    笔画。外扩量取 ``max(pad, 短边 × 15%)``，按掩码等距膨胀：只沿顶点方向放大
    的话，细长行上下两侧几乎扩不动，笔画抗锯齿边会留下一圈灰。

    ``colors`` 与 ``boxes`` 同序，每项是该行的文字颜色（十六进制字符串或列表），
    供笔画掩码判断哪些像素属于原文字。
    """
    regions: List[Dict[str, Any]] = []
    for index, raw in enumerate(boxes or []):
        if not isinstance(raw, (list, tuple)) or len(raw) < 3:
            raise ImageMakerError(400, "文字框格式不对", "每个框需要 4 个数字或至少 3 个顶点")
        if len(raw) == 4 and all(isinstance(value, (int, float)) for value in raw):
            try:
                x0, y0, x1, y1 = (float(value) for value in raw)
            except (TypeError, ValueError):
                raise ImageMakerError(400, "文字框格式不对", "每个框需要 4 个数字") from None
            points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        else:
            try:
                points = [(float(point[0]), float(point[1])) for point in raw]
            except (TypeError, ValueError, IndexError):
                raise ImageMakerError(
                    400, "文字框格式不对", "多边形顶点需要 x、y 两个数字"
                ) from None
        if not all(math.isfinite(value) for point in points for value in point):
            raise ImageMakerError(400, "文字框格式不对", "坐标必须是有限数字")
        points = [
            (max(0, min(width, int(round(x)))), max(0, min(height, int(round(y)))))
            for x, y in points
        ]
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        short = min(max(xs) - min(xs), max(ys) - min(ys))
        grow = int(max(float(max(0, int(pad))), min(MAX_GROW, round(short * PAD_RATIO))))
        bbox = (
            max(0, min(xs) - grow),
            max(0, min(ys) - grow),
            min(width, max(xs) + grow),
            min(height, max(ys) + grow),
        )
        if bbox[2] > bbox[0] and bbox[3] > bbox[1]:
            values: List[str] = []
            if colors is not None and index < len(colors):
                entry = colors[index]
                if isinstance(entry, str):
                    values = [entry]
                elif isinstance(entry, (list, tuple)):
                    values = [str(value) for value in entry if value]
            regions.append({"points": points, "box": bbox, "grow": grow, "colors": values})
    if not regions:
        raise ImageMakerError(400, "没有需要擦除的区域", "")
    if len(regions) > MAX_REGIONS:
        raise ImageMakerError(
            400, f"文字行过多（{len(regions)} 行）", f"单次最多擦除 {MAX_REGIONS} 行，请分批处理"
        )
    return regions


def _square_crop(
    box: Tuple[int, int, int, int], width: int, height: int
) -> Tuple[int, int, int, int]:
    """以文字框为中心裁一块正方形，给模型留上下文；贴边时整体回移。"""
    x0, y0, x1, y1 = box
    side = max(x1 - x0, y1 - y0) * (1 + 2 * CONTEXT_RATIO)
    side = int(round(min(max(side, MIN_CROP_SIDE), min(width, height))))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left = max(0, min(int(round(cx - side / 2)), width - side))
    top = max(0, min(int(round(cy - side / 2)), height - side))
    return left, top, left + side, top + side


def _stroke_layer(
    region: Dict[str, Any], img: Any, x0: int, y0: int, x1: int, y1: int
) -> Optional[Any]:
    """多边形内只挑出与原文字同色的像素；不够像文字就返回 None 走整块擦。"""
    import cv2
    import numpy as np

    refs = [ref for ref in map(_hex_lab, region.get("colors") or []) if ref is not None]
    if not refs:
        return None
    crop = img[y0:y1, x0:x1]
    if crop.size == 0:
        return None
    base = np.zeros(crop.shape[:2], dtype=np.uint8)
    polygon = np.array(region["points"], dtype=np.int32) - np.array([x0, y0], dtype=np.int32)
    cv2.fillPoly(base, [polygon], 255)
    inside = base > 0
    area = int(inside.sum())
    if area < 64:
        return None
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    dist = np.min(np.stack([np.linalg.norm(lab - ref, axis=2) for ref in refs]), axis=0)
    layer = ((dist <= STROKE_DIST) & inside).astype(np.uint8) * 255
    hits = int((layer > 0).sum())
    ratio = float(hits) / area
    if ratio < STROKE_MIN_RATIO or ratio > STROKE_MAX_RATIO:
        return None
    count, _, sizes, _ = cv2.connectedComponentsWithStats(layer)
    if count > 1 and float(sizes[1:, cv2.CC_STAT_AREA].max()) / hits > STROKE_MAX_BLOB:
        return None
    kernel = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (STROKE_GROW * 2 + 1, STROKE_GROW * 2 + 1)
    )
    return cv2.bitwise_and(cv2.dilate(layer, kernel), base)


def _build_mask(
    regions: Sequence[Dict[str, Any]], width: int, height: int, img: Any = None
) -> Any:
    import cv2
    import numpy as np

    mask = np.zeros((height, width), dtype=np.uint8)
    for region in regions:
        x0, y0, x1, y1 = region["box"]
        if x1 <= x0 or y1 <= y0:
            continue
        # 只在外扩后的框内画：几十行字时避免每行都开一张整图临时数组
        layer = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
        polygon = np.array(region["points"], dtype=np.int32) - np.array(
            [x0, y0], dtype=np.int32
        )
        cv2.fillPoly(layer, [polygon], 255)
        grow = int(region.get("grow") or 0)
        if grow > 0:
            kernel = cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (grow * 2 + 1, grow * 2 + 1)
            )
            layer = cv2.dilate(layer, kernel)
        if img is not None:
            stroke = _stroke_layer(region, img, x0, y0, x1, y1)
            if stroke is not None:
                layer = stroke
                region["stroke"] = True
        np.maximum(mask[y0:y1, x0:x1], layer, out=mask[y0:y1, x0:x1])
    return mask


def _run_patch(session: Any, crop: Any, crop_mask: Any) -> Any:
    import cv2
    import numpy as np

    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    rgb = cv2.resize(rgb, (LAMA_INPUT, LAMA_INPUT), interpolation=cv2.INTER_AREA)
    hole = cv2.resize(crop_mask, (LAMA_INPUT, LAMA_INPUT), interpolation=cv2.INTER_NEAREST)
    image_t = (rgb.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
    mask_t = (hole > 127).astype(np.float32)[None, None]

    inputs = session.get_inputs()
    with _RUN_LOCK:
        pred = session.run(None, {inputs[0].name: image_t, inputs[1].name: mask_t})[0][0]
    pred = np.clip(pred.transpose(1, 2, 0), 0, 255).astype(np.uint8)
    pred = cv2.resize(pred, (crop.shape[1], crop.shape[0]), interpolation=cv2.INTER_LINEAR)
    return cv2.cvtColor(pred, cv2.COLOR_RGB2BGR)


def _ghost_merge(patch: Any, result: Any, mask: Any) -> Any:
    """按低频一致性取舍：补丁偏离平滑底越大，越像是模型脑补出来的结构。

    纹理/纸面细节与平滑底的低频一致，会被保留；幻觉笔画是一整块低频色差，
    偏差超容差后完全换成平滑底，中间灰阶线性过渡。
    """
    import cv2
    import numpy as np

    smooth = _smooth_fill(patch, mask)
    lo_result = cv2.GaussianBlur(result.astype(np.float32), (0, 0), GHOST_SIGMA)
    lo_smooth = cv2.GaussianBlur(smooth.astype(np.float32), (0, 0), GHOST_SIGMA)
    dev = np.abs(lo_result - lo_smooth).max(axis=2)
    keep = np.clip(1.0 - dev / GHOST_TOL, 0.0, 1.0)[..., None]
    merged = result.astype(np.float32) * keep + smooth.astype(np.float32) * (1 - keep)
    merged = np.clip(merged, 0, 255).round().astype(np.uint8)
    outside = mask == 0
    merged[outside] = patch[outside]
    return merged


def _smooth_fill(crop: Any, mask: Any) -> Any:
    """调和扩散铺底：洞内像素只由洞边一圈背景平滑过渡而来，不含任何生成结构。"""
    import cv2
    import numpy as np

    height, width = crop.shape[:2]
    ring = cv2.dilate(
        mask, np.ones((SMOOTH_RING * 2 + 1, SMOOTH_RING * 2 + 1), np.uint8)
    )
    known = (ring > 0) & (mask == 0)
    if not known.any():
        known = mask == 0
    if not known.any():
        result = np.empty_like(crop)
        result[:] = np.median(crop.reshape(-1, 3), axis=0).astype(np.uint8)
        return result

    ys, xs = np.nonzero(mask > 127)
    short = int(min(xs.max() - xs.min() + 1, ys.max() - ys.min() + 1))
    scale = max(1, int(round(short / SMOOTH_SHORT)))
    scale = max(scale, int(math.ceil(max(height, width) / SMOOTH_MAX_SIDE)))
    if scale > 1:
        small = cv2.resize(
            crop,
            (max(8, width // scale), max(8, height // scale)),
            interpolation=cv2.INTER_AREA,
        )
        small_mask = cv2.resize(
            mask, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST
        )
        small_known = (
            cv2.resize(
                known.astype(np.uint8),
                (small.shape[1], small.shape[0]),
                interpolation=cv2.INTER_NEAREST,
            )
            > 0
        )
    else:
        small, small_mask, small_known = crop, mask, known
    if not small_known.any():
        small_known = small_mask == 0
    # TELEA 先给个像样的初值，再扩散平滑掉它的方向性条纹
    init = cv2.inpaint(
        small, small_mask, max(2, int(round(short / 2 / scale))), cv2.INPAINT_TELEA
    )
    fill = init.astype(np.float32)
    fill[~small_known] = np.median(fill[small_known].reshape(-1, 3), axis=0)
    for _ in range(min(240, 2 * max(small.shape[:2]))):
        blurred = cv2.blur(fill, (3, 3))
        fill[~small_known] = blurred[~small_known]
    back = cv2.resize(fill, (width, height), interpolation=cv2.INTER_LINEAR)
    back = np.clip(back, 0, 255).round().astype(np.uint8)
    # 只回填洞里：洞外保持原像素，羽化合成时不会带出缩放差异
    result = crop.copy()
    inside = mask > 127
    result[inside] = back[inside]
    return result


def _inpaint_region(
    session: Any,
    out: Any,
    img: Any,
    mask: Any,
    box: Sequence[int],
    *,
    use_ghost_merge: bool,
) -> bool:
    import cv2
    import numpy as np

    height, width = img.shape[:2]
    x0, y0, x1, y1 = _square_crop(box, width, height)
    crop_mask = mask[y0:y1, x0:x1]
    if not crop_mask.any():
        return False
    crop = img[y0:y1, x0:x1]
    patch = _run_patch(session, crop, crop_mask)
    if use_ghost_merge:
        patch = _ghost_merge(crop, patch, crop_mask)
    soft = cv2.GaussianBlur(
        crop_mask.astype(np.float32) / 255.0, (0, 0), FEATHER_SIGMA
    )
    soft = np.clip(soft * SOFT_GAIN, 0.0, 1.0)[..., None]
    blended = crop.astype(np.float32) * (1 - soft) + patch.astype(np.float32) * soft
    out[y0:y1, x0:x1] = blended.round().astype(np.uint8)
    return True


def inpaint_mask(
    data: bytes,
    mask_data: bytes,
    folder: Optional[Path] = None,
) -> bytes:
    """按用户涂抹的灰度掩码（>127 为擦除区）分连通域调用 LaMa 修补，返回 PNG 字节。"""
    import cv2
    import numpy as np

    target = folder or model_dir()
    if not runtime_ready():
        raise ImageMakerError(503, "擦字组件未安装", "缺少 onnxruntime 依赖，请重新安装后再试")
    if not files_ready(target):
        raise ImageMakerError(409, "擦字模型未下载", f"模型目录: {target}")
    if not mask_data:
        raise ImageMakerError(400, "涂抹掩码为空", "")

    img = _decode(data)
    height, width = img.shape[:2]
    mask_u8 = cv2.imdecode(np.frombuffer(mask_data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if mask_u8 is None:
        raise ImageMakerError(400, "涂抹掩码无法解码", "")
    if mask_u8.shape[:2] != (height, width):
        mask_u8 = cv2.resize(mask_u8, (width, height), interpolation=cv2.INTER_NEAREST)

    mask = np.where(mask_u8 > 127, np.uint8(255), np.uint8(0))
    num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num_labels <= 1:
        raise ImageMakerError(400, "请先涂抹需要消除的区域", "")

    # 按连通域面积降序取前 MAX_REGIONS 个区域，各自就近正方形裁切以保住局部纹理清晰度
    comps = sorted(range(1, num_labels), key=lambda idx: int(stats[idx, cv2.CC_STAT_AREA]), reverse=True)
    session = _ensure_session(target)
    out = img.copy()
    for idx in comps[:MAX_REGIONS]:
        x = int(stats[idx, cv2.CC_STAT_LEFT])
        y = int(stats[idx, cv2.CC_STAT_TOP])
        w = int(stats[idx, cv2.CC_STAT_WIDTH])
        h = int(stats[idx, cv2.CC_STAT_HEIGHT])
        _inpaint_region(session, out, img, mask, (x, y, x + w, y + h), use_ghost_merge=True)

    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise ImageMakerError(500, "擦除结果编码失败", "")
    return buf.tobytes()


def inpaint(
    data: bytes,
    boxes: Sequence[Sequence[float]],
    pad: int = 6,
    folder: Optional[Path] = None,
    colors: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """boxes 为原图像素坐标文字框；返回擦除后的原尺寸 PNG（data URL）。

    ``colors`` 与 boxes 同序，给出每行原文字颜色时走笔画掩码，保住字底下的
    底板；没给或判不出笔画时退回整块擦。
    """
    import cv2

    target = folder or model_dir()
    if not runtime_ready():
        raise ImageMakerError(503, "擦字组件未安装", "缺少 onnxruntime 依赖，请重新安装后再试")
    if not files_ready(target):
        raise ImageMakerError(409, "擦字模型未下载", f"模型目录: {target}")

    started = time.perf_counter()
    img = _decode(data)
    height, width = img.shape[:2]
    regions = _parse_regions(boxes, width, height, max(0, min(int(pad), 64)), colors)
    mask = _build_mask(regions, width, height, img)
    session = _ensure_session(target)

    out = img.copy()
    patched = 0
    for region in regions:
        if _inpaint_region(
            session,
            out,
            img,
            mask,
            region["box"],
            use_ghost_merge=not region.get("stroke"),
        ):
            patched += 1

    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise ImageMakerError(500, "擦除结果编码失败", "")
    encoded = base64.b64encode(buf.tobytes()).decode("ascii")
    return {
        "engine": "lama",
        "width": int(width),
        "height": int(height),
        "regions": patched,
        "elapsed": round(time.perf_counter() - started, 3),
        "image": "data:image/png;base64," + encoded,
    }
