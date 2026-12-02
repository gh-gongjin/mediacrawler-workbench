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

from . import image_inpaint, image_maker

DIR_NAME = "image_maker"
MAX_ITEMS = 200
MAX_LINES = 200
MAX_PIXELS = 50_000_000
MAX_TEXT = 200
DEFAULT_COLOR = "#fbe2a8"
DEFAULT_WEIGHT = 600
DEFAULT_FONT = "song"
FONT_KEYS = ("song", "kai", "xingkai", "lishu", "hei")
PAD = 8

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_LINE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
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
    if font not in FONT_KEYS:
        font = DEFAULT_FONT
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


def erase_item(item_id: str) -> Dict[str, Any]:
    """按当前标记为替换的文字行重新生成底图。

    底图始终从源图重算：把要替换的行框并集交给 LaMa，其它区域一个像素都不动。
    没有要替换的行就删掉底图回到原图；擦失败时保留上一次的底图并抛出错误，
    由页面把这行的开关退回去，不留下「以为擦了其实没擦」的状态。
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
                if not (image_inpaint.runtime_ready() and image_inpaint.files_ready()):
                    raise image_maker.ImageMakerError(
                        409, "擦字模型未下载", "下载擦字模型后才能替换原文字"
                    )
                data = (folder / "source.png").read_bytes()
                boxes = [box for box, _colors in entries]
                colors = [_colors for _box, _colors in entries]
                painted = image_inpaint.inpaint(data, boxes, PAD, colors=colors)
                base_bytes = _b64_png(painted.get("image") or "")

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
