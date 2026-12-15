# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作 OCR 接口的数据结构。

坐标与字号都是原图像素，前端按底图尺寸换算成百分比定位，不再二次缩放。
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class ImageMakerModelFile(BaseModel):
    name: str
    downloaded: bool = False
    bytes: int = 0


class ImageMakerDownloadState(BaseModel):
    status: str = "idle"
    error: str = ""
    # 断点续传与进度：file 是当前文件，done/total 是它的字节数（total 在拿到
    # Content-Length 之前是 0），percent 由服务端算好，前端直接画进度条
    file: str = ""
    file_index: int = 0
    file_total: int = 0
    done: int = 0
    total: int = 0
    percent: int = 0
    speed_bps: int = 0
    eta_seconds: int = 0
    resumable: bool = False


class ImageMakerInpaintStatus(BaseModel):
    ready: bool = False
    runtime: bool = False
    dir: str = ""
    model: str = ""
    bytes: int = 0
    download: ImageMakerDownloadState = Field(default_factory=ImageMakerDownloadState)


class ImageMakerMattingModelStatus(BaseModel):
    ready: bool = False
    loaded: bool = False
    model: str = ""
    bytes: int = 0
    download: ImageMakerDownloadState = Field(default_factory=ImageMakerDownloadState)


class ImageMakerMattingStatus(ImageMakerInpaintStatus):
    loaded: bool = False
    models: Dict[str, ImageMakerMattingModelStatus] = Field(default_factory=dict)


class ImageMakerStatus(BaseModel):
    ready: bool = False
    runtime: bool = False
    dir: str = ""
    models: List[ImageMakerModelFile] = Field(default_factory=list)
    downloaded_bytes: int = 0
    download: ImageMakerDownloadState = Field(default_factory=ImageMakerDownloadState)
    inpaint: ImageMakerInpaintStatus = Field(default_factory=ImageMakerInpaintStatus)
    matting: ImageMakerMattingStatus = Field(default_factory=ImageMakerMattingStatus)


class ImageMakerMattingRequest(BaseModel):
    model: Literal["birefnet", "ppmattingv2"] = "birefnet"
    roi: Optional[List[float]] = None
    decontaminate: bool = True
    feather: float = Field(0.0, ge=0.0, le=6.0)
    erode: float = Field(0.0, ge=0.0, le=4.0)
    force: bool = False


class ImageMakerLine(BaseModel):
    text: str = ""
    conf: float = 0.0
    cx: int = 0
    cy: int = 0
    size: int = 16
    vertical: bool = False
    angle: float = 0.0
    box: List[List[int]] = Field(default_factory=list)
    # 原文字采样色；取不出时为空，由工作项回落默认色
    color: Optional[str] = None
    color2: Optional[str] = None


class ImageMakerAnalyzeResponse(BaseModel):
    engine: str = "rapidocr"
    width: int = 0
    height: int = 0
    elapsed: float = 0.0
    lines: List[ImageMakerLine] = Field(default_factory=list)


class ImageMakerInpaintRequest(BaseModel):
    image: str = Field(..., min_length=1)
    boxes: List[List[float]] = Field(default_factory=list)
    pad: int = Field(6, ge=0, le=64)
    colors: List[Any] = Field(default_factory=list)


class ImageMakerInpaintResponse(BaseModel):
    engine: str = "lama"
    width: int = 0
    height: int = 0
    regions: int = 0
    elapsed: float = 0.0
    image: str = ""


class ImageMakerItemLine(BaseModel):
    id: str = ""
    text: str = ""
    cx: int = 0
    cy: int = 0
    size: int = 16
    color: str = "#fbe2a8"
    color2: Optional[str] = None
    weight: int = 600
    vertical: bool = False
    angle: float = 0.0
    align: str = "center"
    letter_spacing: float = 0.0
    # 字体键：song / kai / xingkai / lishu / hei，或自定义 font...
    font: str = "song"
    # 金属字描边
    stroke: bool = False
    # OCR 四点框；没有框的行（手动新增）不参与擦除
    box: List[List[int]] = Field(default_factory=list)
    # 是否擦掉这块区域的原文并重画；缺省按旧数据语义当作已擦除
    erase: bool = True


class ImageMakerItemUpdate(BaseModel):
    name: Optional[str] = None
    lines: Optional[List[ImageMakerItemLine]] = None


class ImageMakerRotateRequest(BaseModel):
    # 顺时针角度；90 多用于横拍/竖拍方向不对的照片
    degrees: int = 90


class ImageMakerItem(BaseModel):
    id: str = ""
    name: str = ""
    width: int = 0
    height: int = 0
    prepared: bool = False
    erased: bool = False
    matted: bool = False
    lines: List[ImageMakerItemLine] = Field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    image_stamp: str = ""
    matte_stamp: str = ""
    matte_model: Optional[str] = None
    matte_roi: Optional[List[int]] = None


class ImageMakerItemsResponse(BaseModel):
    items: List[ImageMakerItem] = Field(default_factory=list)


class ImageMakerFromSourceRequest(BaseModel):
    source_kind: str = Field(default="download", pattern="^(download|material)$")
    source_ref: str = Field(..., min_length=1, max_length=1024)


class ImageMakerSaveOutputResponse(BaseModel):
    job_id: str = ""
    filename: str = ""
    path: str = ""
