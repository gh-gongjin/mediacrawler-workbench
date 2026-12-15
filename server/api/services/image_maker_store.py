# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作工作项：源图、擦字底图与可编辑文字行，跟随数据目录。

布局（``DATA_DIR/image_maker/<id>/``）::

    source.png   上传时的原图（统一转成 PNG，尺寸即坐标基准）
    base.png     擦掉原文字后的底图，没有就是源图
    meta.json    名称、尺寸、文字行

浏览器不再用 IndexedDB 存图：桌面壳与网页端共用同一份数据，换机器/清缓存不丢。
写入一律 ``.tmp`` 后 ``os.replace``。``prepare`` 串行执行，OCR 与 LaMa 都不便宜，
而且同一时刻抢 CPU 只会让单张更慢。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import paths

from . import image_inpaint, image_maker, image_matting

DIR_NAME = "image_maker"
OUTPUT_DIR = paths.DOWNLOADS_DIR / "图片制作"
MAX_ITEMS = 200
MAX_LINES = 200
MAX_PIXELS = 50_000_000
MAX_TEXT = 200
MAX_ERASE_CACHE = 6
DEFAULT_COLOR = "#fbe2a8"
DEFAULT_WEIGHT = 600
DEFAULT_FONT = "song"
FONT_KEYS = ("song", "kai", "xingkai", "lishu", "hei")
ALIGN_VALUES = ("left", "center", "right")
PAD = 8

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_LINE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_CUSTOM_FONT_RE = re.compile(r"^font[0-9a-f]{12,24}$")
_WEIGHTS = (400, 500, 600, 700, 800, 900)

_LOCK = threading.RLock()
_PREPARE_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def root() -> Path:
    return Path(paths.DATA_DIR) / DIR_NAME


def _item_dir(item_id: str) -> Path:
    if not _ID_RE.match(str(item_id or "")):
        raise image_maker.ImageMakerError(404, "图片不存在", "工作项编号不合法")
    return root() / item_id


def _meta_path(item_id: str) -> Path:
    return _item_dir(item_id) / "meta.json"


def _read_meta(item_id: str) -> Dict[str, Any]:
    path = _meta_path(item_id)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            meta = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise image_maker.ImageMakerError(404, "图片不存在", "") from exc
    return meta if isinstance(meta, dict) else {}


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    os.replace(temp_path, path)


def _write_meta(meta: Dict[str, Any]) -> Dict[str, Any]:
    _write_json(_meta_path(str(meta["id"])), meta)
    return meta


def _decode_image(data: bytes) -> Tuple[Any, int, int]:
    import cv2
    import numpy as np

    if not data:
        raise image_maker.ImageMakerError(400, "文件为空", "")
    buffer = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if img is None:
        raise image_maker.ImageMakerError(400, "图片无法解码", "支持 JPG / PNG / WebP / BMP")
    height, width = img.shape[:2]
    if width * height > MAX_PIXELS:
        raise image_maker.ImageMakerError(
            400, "图片像素过大", f"{width}×{height}，请控制在 5000 万像素以内"
        )
    return img, width, height


def _encode_png(img: Any) -> bytes:
    import cv2

    ok, buffer = cv2.imencode(".png", img)
    if not ok:
        raise image_maker.ImageMakerError(500, "图片保存失败", "")
    return buffer.tobytes()


def _read_view(item_id: str) -> Dict[str, Any]:
    """对外返回前把行补齐到当前字段集：旧工作项没有 erase/box，读出来也得是完整的。"""
    meta = _read_meta(item_id)
    meta["lines"] = _clean_lines(
        meta.get("lines") or [], int(meta.get("width") or 0), int(meta.get("height") or 0)
    )
    return meta


def list_items() -> List[Dict[str, Any]]:
    folder = root()
    if not folder.is_dir():
        return []
    items: List[Dict[str, Any]] = []
    for child in folder.iterdir():
        if not child.is_dir() or not _ID_RE.match(child.name):
            continue
        try:
            meta = _read_view(child.name)
        except image_maker.ImageMakerError:
            continue
        if meta:
            items.append(meta)
    return sorted(items, key=lambda item: str(item.get("updated_at") or ""), reverse=True)


def get_item(item_id: str) -> Dict[str, Any]:
    return _read_view(item_id)


def image_path(item_id: str, stage: str = "base") -> Path:
    folder = _item_dir(item_id)
    if not (folder / "meta.json").is_file():
        raise image_maker.ImageMakerError(404, "图片不存在", "")
    if stage == "source":
        return folder / "source.png"
    if stage == "matte":
        matte_file = folder / "matte.png"
        if not matte_file.is_file():
            raise image_maker.ImageMakerError(404, "尚未生成抠图结果", "")
        return matte_file
    base = folder / "base.png"
    return base if base.is_file() else folder / "source.png"


def create_item(data: bytes, name: str = "") -> Dict[str, Any]:
    img, width, height = _decode_image(data)
    with _LOCK:
        existing = list_items()
        if len(existing) >= MAX_ITEMS:
            raise image_maker.ImageMakerError(
                400, "图片数量已达上限", f"最多保存 {MAX_ITEMS} 张，请先删除不用的图片"
            )
        item_id = uuid.uuid4().hex
        folder = root() / item_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "source.png").write_bytes(_encode_png(img))
        stamp = _now()
        meta = {
            "id": item_id,
            "name": (str(name or "").strip() or "未命名图片")[:80],
            "width": width,
            "height": height,
            "prepared": False,
            "erased": False,
            "lines": [],
            "created_at": stamp,
            "updated_at": stamp,
            "image_stamp": stamp,
        }
        return _write_meta(meta)


def _clean_box(raw: Any, width: int, height: int) -> List[List[int]]:
    """OCR 四点框原样留着，擦字时按它做多边形掩码；不合法就当没有框。"""
    if not isinstance(raw, (list, tuple)) or len(raw) < 3:
        return []
    points: List[List[int]] = []
    try:
        for point in raw:
            x, y = float(point[0]), float(point[1])
            points.append(
                [max(0, min(int(width), int(round(x)))), max(0, min(int(height), int(round(y))))]
            )
    except (TypeError, ValueError, IndexError):
        return []
    return points


def _clean_color(raw: Any) -> str:
    color = str(raw or "")
    return color.lower() if _COLOR_RE.match(color) else ""


def _clean_line(raw: Dict[str, Any], width: int, height: int) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise image_maker.ImageMakerError(400, "文字行格式不正确", "")
    text = str(raw.get("text") or "")[:MAX_TEXT]
    try:
        cx = float(raw.get("cx") or 0)
        cy = float(raw.get("cy") or 0)
        size = float(raw.get("size") or 16)
    except (TypeError, ValueError) as exc:
        raise image_maker.ImageMakerError(400, "文字行坐标不合法", "") from exc
    cx = max(0.0, min(float(width), cx))
    cy = max(0.0, min(float(height), cy))
    size = max(6.0, min(600.0, size))
    line_id = str(raw.get("id") or "")
    if not _LINE_ID_RE.match(line_id):
        line_id = uuid.uuid4().hex[:12]
    color = _clean_color(raw.get("color")) or DEFAULT_COLOR
    try:
        weight = int(raw.get("weight") or DEFAULT_WEIGHT)
    except (TypeError, ValueError):
        weight = DEFAULT_WEIGHT
    if weight not in _WEIGHTS:
        weight = DEFAULT_WEIGHT
    font = str(raw.get("font") or DEFAULT_FONT)
    if font not in FONT_KEYS and not _CUSTOM_FONT_RE.match(font):
        font = DEFAULT_FONT
    try:
        angle = float(raw.get("angle") or 0.0)
    except (TypeError, ValueError):
        angle = 0.0
    angle = round(max(-180.0, min(180.0, angle)), 1)
    align = str(raw.get("align") or "center").lower()
    if align not in ALIGN_VALUES:
        align = "center"
    try:
        letter_spacing = float(raw.get("letter_spacing") or 0.0)
    except (TypeError, ValueError):
        letter_spacing = 0.0
    letter_spacing = round(max(-5.0, min(40.0, letter_spacing)), 1)
    erase = raw.get("erase")
    return {
        "id": line_id,
        "text": text,
        "cx": int(round(cx)),
        "cy": int(round(cy)),
        "size": int(round(size)),
        "color": color,
        # 渐变字的下端色；单色字为空
        "color2": _clean_color(raw.get("color2")) or None,
        "weight": weight,
        "vertical": bool(raw.get("vertical")),
        "angle": angle,
        "align": align,
        "letter_spacing": letter_spacing,
        "font": font,
        "stroke": bool(raw.get("stroke")),
        "box": _clean_box(raw.get("box"), width, height),
        # 旧数据没有这个字段时按「已擦除」处理，保持原有显示
        "erase": True if erase is None else bool(erase),
    }


def _clean_lines(lines: Any, width: int, height: int) -> List[Dict[str, Any]]:
    if not isinstance(lines, list):
        raise image_maker.ImageMakerError(400, "文字行格式不正确", "")
    if len(lines) > MAX_LINES:
        raise image_maker.ImageMakerError(400, "文字行太多", f"最多 {MAX_LINES} 行")
    return [_clean_line(item, width, height) for item in lines]


def update_item(
    item_id: str,
    name: Optional[str] = None,
    lines: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    with _LOCK:
        meta = _read_meta(item_id)
        if name is not None:
            meta["name"] = (str(name).strip() or meta.get("name") or "未命名图片")[:80]
        if lines is not None:
            meta["lines"] = _clean_lines(lines, int(meta.get("width") or 0), int(meta.get("height") or 0))
        meta["updated_at"] = _now()
        return _write_meta(meta)


def delete_item(item_id: str) -> bool:
    folder = _item_dir(item_id)
    if not (folder / "meta.json").is_file():
        raise image_maker.ImageMakerError(404, "图片不存在", "")
    with _LOCK:
        shutil.rmtree(folder, ignore_errors=True)
    return True


_ROTATE_NAMES = {90: "ROTATE_90_CLOCKWISE", 180: "ROTATE_180", 270: "ROTATE_90_COUNTERCLOCKWISE"}


def _rotate_xy(x: float, y: float, width: int, height: int, degrees: int) -> Tuple[float, float]:
    """顺时针旋转后的连续坐标；新图宽高互换。"""
    if degrees == 90:
        return height - y, x
    if degrees == 180:
        return width - x, height - y
    return y, width - x


def _rotate_line(line: Dict[str, Any], width: int, height: int, degrees: int) -> Dict[str, Any]:
    rotated = dict(line)
    cx, cy = _rotate_xy(
        float(line.get("cx") or 0), float(line.get("cy") or 0), width, height, degrees
    )
    rotated["cx"] = int(round(cx))
    rotated["cy"] = int(round(cy))
    box: List[List[int]] = []
    for point in line.get("box") or []:
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError):
            box = []
            break
        px, py = _rotate_xy(x, y, width, height, degrees)
        box.append([int(round(px)), int(round(py))])
    rotated["box"] = box
    if degrees in (90, 270):
        # 横排竖排跟着图一起转
        rotated["vertical"] = not bool(line.get("vertical"))
    return rotated


def rotate_item(item_id: str, degrees: int) -> Dict[str, Any]:
    """图片与底图一起顺时针旋转，文字行坐标同步变换。

    行坐标相对图片，图转了坐标不跟着转会整体错位；源图和底图也必须一起转，
    否则按行擦除会拿旧方向的底图去补新位置。
    """
    import cv2

    name = _ROTATE_NAMES.get(degrees)
    if name is None:
        raise image_maker.ImageMakerError(400, "旋转角度不支持", "只支持顺时针 90°、180°、270°")
    folder = _item_dir(item_id)
    with _LOCK:
        meta = _read_meta(item_id)
        img = cv2.imread(str(folder / "source.png"), cv2.IMREAD_COLOR)
        if img is None:
            raise image_maker.ImageMakerError(500, "源图无法读取", "")
        height, width = img.shape[:2]
        flag = getattr(cv2, name)
        rotated = cv2.rotate(img, flag)
        new_width, new_height = int(rotated.shape[1]), int(rotated.shape[0])
        base_path = folder / "base.png"
        if base_path.is_file():
            base = cv2.imread(str(base_path), cv2.IMREAD_COLOR)
            if base is not None:
                base_path.write_bytes(_encode_png(cv2.rotate(base, flag)))
        (folder / "source.png").write_bytes(_encode_png(rotated))
        shutil.rmtree(folder / ".cache", ignore_errors=True)
        shutil.rmtree(folder / ".matte_cache", ignore_errors=True)
        (folder / "matte.png").unlink(missing_ok=True)
        meta["matted"] = False
        meta["matte_stamp"] = ""
        meta["matte_roi"] = None
        meta["lines"] = _clean_lines(
            [_rotate_line(line, width, height, degrees) for line in meta.get("lines") or []],
            new_width,
            new_height,
        )
        meta["width"] = new_width
        meta["height"] = new_height
        meta["updated_at"] = _now()
        meta["image_stamp"] = meta["updated_at"]
        return _write_meta(meta)


def _b64_png(data_url: str) -> bytes:
    payload = str(data_url or "").strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise image_maker.ImageMakerError(500, "擦字结果不是合法图片", "") from exc


def _ocr_lines(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    lines: List[Dict[str, Any]] = []
    for row in result.get("lines") or []:
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        lines.append(
            {
                "id": uuid.uuid4().hex[:12],
                "text": text,
                "cx": int(row.get("cx") or 0),
                "cy": int(row.get("cy") or 0),
                "size": int(row.get("size") or 16),
                # 颜色取自原文字，取不出才回落默认色
                "color": _clean_color(row.get("color")) or DEFAULT_COLOR,
                "color2": _clean_color(row.get("color2")) or None,
                "weight": DEFAULT_WEIGHT,
                "vertical": bool(row.get("vertical")),
                "angle": float(row.get("angle") or 0.0),
                "align": "center",
                "letter_spacing": 0.0,
                "font": DEFAULT_FONT,
                "stroke": False,
                "box": row.get("box") or [],
                # 识别只准备行，不动原图；用户改到哪一行才擦哪一块
                "erase": False,
            }
        )
    return lines


def prepare(item_id: str, force: bool = False) -> Dict[str, Any]:
    """只识别文字行，不动原图。

    擦字改由用户逐行决定（``erase_item``）：默认整张图保持原样，改到哪块才擦
    哪块，避免「只是想改一行，结果整页艺术字都被重排」。
    """
    with _LOCK:
        meta = _read_meta(item_id)
    if meta.get("prepared") and not force:
        return meta

    folder = _item_dir(item_id)
    data = (folder / "source.png").read_bytes()
    with _PREPARE_LOCK:
        result = image_maker.analyze(data)
        lines = _ocr_lines(result)

        with _LOCK:
            meta = _read_meta(item_id)
            # 重新识别后旧底图对应的行已经不存在，直接丢掉
            (folder / "base.png").unlink(missing_ok=True)
            shutil.rmtree(folder / ".cache", ignore_errors=True)
            meta["lines"] = _clean_lines(lines, int(meta.get("width") or 0), int(meta.get("height") or 0))
            meta["prepared"] = True
            meta["erased"] = False
            meta["updated_at"] = _now()
            # 图片地址靠这个字段换缓存，改文字不该让浏览器重下底图
            meta["image_stamp"] = meta["updated_at"]
            return _write_meta(meta)


def _erase_entries(meta: Dict[str, Any]) -> List[Tuple[Any, List[str]]]:
    """要替换的行：框 + 原文字颜色（供擦除时只挑笔画，保住字下的底板）。"""
    return [
        (line["box"], [str(line.get(key) or "") for key in ("color", "color2")])
        for line in meta.get("lines") or []
        if line.get("erase") and line.get("box")
    ]


def _erase_cache_key(entries: List[Tuple[Any, List[str]]]) -> str:
    payload = json.dumps(entries, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _write_erase_cache(folder: Path, key: str, data: bytes) -> None:
    cache_dir = folder / ".cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{key}.png").write_bytes(data)
    files = sorted(
        cache_dir.glob("*.png"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for stale in files[MAX_ERASE_CACHE:]:
        stale.unlink(missing_ok=True)


def erase_item(item_id: str) -> Dict[str, Any]:
    """按当前标记为替换的文字行重新生成底图。

    底图始终从源图重算：把要替换的行框并集交给 LaMa，其它区域一个像素都不动。
    同一组擦除框与文字颜色会命中局部缓存，撤销/切换替换开关时无需反复跑 LaMa。
    """
    folder = _item_dir(item_id)
    with _LOCK:
        meta = _read_meta(item_id)
    base_bytes: Optional[bytes] = None
    if _erase_entries(meta):
        with _PREPARE_LOCK:
            # 排队等锁的这段时间里用户可能又改了行，进锁后必须重读再算并集
            with _LOCK:
                meta = _read_meta(item_id)
            entries = _erase_entries(meta)
            if entries:
                cache_key = _erase_cache_key(entries)
                cached_file = folder / ".cache" / f"{cache_key}.png"
                if cached_file.is_file():
                    base_bytes = cached_file.read_bytes()
                else:
                    if not (image_inpaint.runtime_ready() and image_inpaint.files_ready()):
                        raise image_maker.ImageMakerError(
                            409, "擦字模型未下载", "下载擦字模型后才能替换原文字"
                        )
                    data = (folder / "source.png").read_bytes()
                    boxes = [box for box, _colors in entries]
                    colors = [_colors for _box, _colors in entries]
                    painted = image_inpaint.inpaint(data, boxes, PAD, colors=colors)
                    base_bytes = _b64_png(painted.get("image") or "")
                    _write_erase_cache(folder, cache_key, base_bytes)

    with _LOCK:
        meta = _read_meta(item_id)
        if base_bytes:
            (folder / "base.png").write_bytes(base_bytes)
        else:
            (folder / "base.png").unlink(missing_ok=True)
        meta["erased"] = bool(base_bytes)
        meta["updated_at"] = _now()
        meta["image_stamp"] = meta["updated_at"]
        return _write_meta(meta)


def brush_erase_item(item_id: str, mask_bytes: bytes) -> Dict[str, Any]:
    """按用户涂抹的灰度掩码擦除底图上的水印、Logo 或杂物，保留原图 source.png。"""
    folder = _item_dir(item_id)
    with _PREPARE_LOCK:
        with _LOCK:
            _read_meta(item_id)
        base_path = folder / "base.png"
        target_bytes = base_path.read_bytes() if base_path.is_file() else (folder / "source.png").read_bytes()
        out_bytes = image_inpaint.inpaint_mask(target_bytes, mask_bytes)
        base_path.write_bytes(out_bytes)

    with _LOCK:
        meta = _read_meta(item_id)
        meta["erased"] = True
        meta["updated_at"] = _now()
        meta["image_stamp"] = meta["updated_at"]
        return _write_meta(meta)


def _matte_cache_key(roi_norm: Optional[Tuple[int, int, int, int]], model: str = "birefnet") -> str:
    payload = json.dumps({"model": model, "roi": list(roi_norm) if roi_norm else "full"}, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def matte_item(
    item_id: str,
    *,
    model: str = "birefnet",
    roi: Optional[List[float]] = None,
    decontaminate: bool = True,
    feather: float = 0.0,
    erode: float = 0.0,
    force: bool = False,
) -> Dict[str, Any]:
    """执行或调参更新工作项的 AI 抠图结果。

    原始 Alpha 遮罩按模型与 ROI 缓存在 ``.matte_cache/`` 下；当用户调整「去白边」或
    「边缘羽化」时直接从缓存合成 RGBA PNG，无需重新跑 ONNX 推理。
    """
    import cv2
    import numpy as np

    model_key = image_matting.normalize_model(model)
    folder = _item_dir(item_id)
    with _LOCK:
        meta = _read_meta(item_id)
        width = int(meta.get("width") or 0)
        height = int(meta.get("height") or 0)

    roi_norm = image_matting._normalize_roi(roi, width, height)
    cache_key = _matte_cache_key(roi_norm, model=model_key)
    cache_dir = folder / ".matte_cache"
    alpha_cache = cache_dir / f"{cache_key}.png"

    with _PREPARE_LOCK:
        source_bytes = (folder / "source.png").read_bytes()
        if not force and alpha_cache.is_file():
            img = image_matting._decode(source_bytes)
            alpha_u8 = cv2.imread(str(alpha_cache), cv2.IMREAD_GRAYSCALE)
            if alpha_u8 is not None and alpha_u8.shape[:2] == img.shape[:2]:
                alpha = alpha_u8.astype(np.float32) / 255.0
            else:
                img, alpha = image_matting.predict_alpha(source_bytes, roi=roi, model=model_key)
                cache_dir.mkdir(parents=True, exist_ok=True)
                ok, abuf = cv2.imencode(".png", np.clip((alpha * 255.0).round(), 0, 255).astype(np.uint8))
                if ok:
                    alpha_cache.write_bytes(abuf.tobytes())
        else:
            img, alpha = image_matting.predict_alpha(source_bytes, roi=roi, model=model_key)
            cache_dir.mkdir(parents=True, exist_ok=True)
            ok, abuf = cv2.imencode(".png", np.clip((alpha * 255.0).round(), 0, 255).astype(np.uint8))
            if ok:
                alpha_cache.write_bytes(abuf.tobytes())

        rgba_bytes = image_matting.compose_rgba(
            img, alpha, decontaminate=decontaminate, feather=feather, erode=erode
        )

    with _LOCK:
        meta = _read_meta(item_id)
        (folder / "matte.png").write_bytes(rgba_bytes)
        stamp = _now()
        meta["matted"] = True
        meta["matte_stamp"] = stamp
        meta["matte_model"] = model_key
        meta["matte_roi"] = list(roi_norm) if roi_norm else None
        meta["updated_at"] = stamp
        return _write_meta(meta)


def save_output(
    item_id: str,
    data: bytes,
    fmt: str = "png",
    name: str = "",
) -> Dict[str, Any]:
    """把导出的成品图写入下载目录并登记进下载库，打通素材闭环。"""
    import cv2

    from .link_download import link_download_manager

    with _LOCK:
        meta = _read_meta(item_id)
    img, _, _ = _decode_image(data)
    ext = "jpg" if str(fmt or "").lower() in ("jpg", "jpeg") else "png"
    base_name = re.sub(r'[\\/:*?"<>|]+', "_", (name or meta.get("name") or "未命名图片")).strip(" ._") or "未命名图片"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / f"{base_name}-制作-{uuid.uuid4().hex[:6]}.{ext}"
    if ext == "jpg":
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 94])
    else:
        ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise image_maker.ImageMakerError(500, "成品图片编码失败", "")
    out_path.write_bytes(buf.tobytes())
    job = link_download_manager.register_watermark_output(
        "",
        out_path,
        "web",
        title=base_name,
    )
    return {
        "job_id": job.id if job else "",
        "filename": out_path.name,
        "path": str(out_path),
    }
