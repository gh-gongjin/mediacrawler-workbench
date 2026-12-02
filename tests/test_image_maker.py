# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作 OCR 接口：状态、缺模型报错与识别结果整形。

全部用例都不联网、不加载真实权重：识别用例把引擎换成假对象，
只验证「行 → 坐标 / 字号 / 横竖排」的整形规则。
"""

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.services import image_maker

# 一张真实可解码的 4×4 PNG，够 cv2.imdecode 走通
PNG_4PX = cv2.imencode(".png", np.zeros((4, 4, 3), np.uint8))[1].tobytes()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def models_dir(tmp_path, monkeypatch):
    """把模型目录指到临时目录，绝不碰用户真实权重。"""
    monkeypatch.setattr(paths, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(image_maker, "_engine", None)
    monkeypatch.setattr(image_maker, "_engine_dir", "")
    folder = tmp_path / image_maker.OCR_DIR_NAME
    folder.mkdir()
    return folder


def test_status_without_models_reports_not_ready(client, models_dir):
    resp = client.get("/api/image-maker/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ready"] is False
    assert body["runtime"] is True
    assert body["dir"].endswith("ocr")
    assert [item["downloaded"] for item in body["models"]] == [False, False]
    assert set(body["download"]) == {
        "status",
        "error",
        # 进度与断点续传：前端按这些字段画进度条 / 显示「继续下载」
        "file",
        "file_index",
        "file_total",
        "done",
        "total",
        "percent",
        "speed_bps",
        "eta_seconds",
        "resumable",
    }


def test_analyze_without_models_returns_409(client, models_dir):
    resp = client.post("/api/image-maker/analyze", content=PNG_4PX)
    assert resp.status_code == 409
    assert resp.json()["detail"]["message"] == "OCR 模型未下载"


def test_analyze_rejects_undecodable_bytes(client, models_dir):
    for name, _, _ in image_maker.OCR_MODELS:
        (models_dir / name).write_bytes(b"stub")
    resp = client.post("/api/image-maker/analyze", content=b"not an image")
    assert resp.status_code == 400
    assert resp.json()["detail"]["message"] == "图片无法解码"


class _FakeResult:
    elapse = 0.12
    boxes = np.array(
        [
            [[200, 10], [212, 12], [210, 110], [198, 108]],  # 竖排：h=100 > w=12*1.2
            [[10, 10], [110, 12], [108, 30], [8, 28]],  # 横排：h=20 < w=100*1.2
        ],
        dtype=np.float32,
    )
    txts = ("寿宴邀请函", "龚进")
    scores = (0.981, 0.954)


def test_analyze_shapes_lines_from_engine_output(client, models_dir, monkeypatch):
    for name, _, _ in image_maker.OCR_MODELS:
        (models_dir / name).write_bytes(b"stub")
    monkeypatch.setattr(image_maker, "_build_engine", lambda folder: (lambda img: _FakeResult()))

    resp = client.post("/api/image-maker/analyze", content=PNG_4PX)
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine"] == "rapidocr"
    assert (body["width"], body["height"]) == (4, 4)
    assert [line["text"] for line in body["lines"]] == ["龚进", "寿宴邀请函"]

    horizontal, vertical = body["lines"]
    assert horizontal["vertical"] is False
    assert horizontal["size"] == 16  # 20 * 0.78 取整
    assert horizontal["cx"] == 59
    assert vertical["vertical"] is True
    assert vertical["size"] == 12  # 竖排取列宽 12 * 0.78 ≈ 9，落到下限
    assert vertical["box"][0] == [200, 10]
    assert horizontal["conf"] == 0.954


def test_sample_colors_swaps_bgr_back_to_rgb():
    img = np.zeros((120, 200, 3), np.uint8)
    img[:, :] = (0, 0, 255)  # 红底（BGR）
    cv2.rectangle(img, (20, 40), (180, 80), (120, 190, 230), -1)  # 金色字块（BGR）
    color, color2 = image_maker._sample_colors(
        img, [[20, 40], [180, 40], [180, 80], [20, 80]]
    )
    assert color == "#e6be78"  # RGB(230,190,120)，不是倒过来的浅蓝
    assert color2 is None


def test_download_endpoint_refuses_second_start(client, models_dir, monkeypatch):
    for name, _, _ in image_maker.OCR_MODELS:
        (models_dir / name).write_bytes(b"stub")
    monkeypatch.setattr(image_maker, "files_ready", lambda folder=None: False)
    monkeypatch.setattr(
        image_maker,
        "_download_worker",
        lambda target: None,  # 不起线程、不联网
    )
    monkeypatch.setattr(image_maker, "_download_state", {"status": "downloading", "error": ""})
    resp = client.post("/api/image-maker/models/download")
    assert resp.status_code == 409
