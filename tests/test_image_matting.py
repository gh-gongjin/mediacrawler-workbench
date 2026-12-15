# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI 抠图服务与接口单元测试（不联网、不加载真实 BiRefNet 权重）。"""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.services import image_maker_store, image_matting


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(paths, "MODELS_DIR", tmp_path / "models")
    return tmp_path


@pytest.fixture
def client():
    return TestClient(app)


def _sample_png(w: int = 80, h: int = 60) -> bytes:
    img = np.full((h, w, 3), 255, dtype=np.uint8)
    # 红色前景块
    img[15:45, 20:60] = (20, 30, 220)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


class _FakeInput:
    name = "input_image"


class _FakeSession:
    def __init__(self):
        self.calls = 0

    def get_inputs(self):
        return [_FakeInput()]

    def run(self, _outputs, feeds):
        self.calls += 1
        tensor = feeds["input_image"]
        assert tensor.shape == (1, 3, image_matting.MATTING_INPUT, image_matting.MATTING_INPUT)
        assert tensor.dtype == np.float32
        # 输出中间亮 (+8 -> sigmoid≈1)、边缘暗 (-8 -> sigmoid≈0) 的 logits
        logits = np.full(
            (1, 1, image_matting.MATTING_INPUT, image_matting.MATTING_INPUT),
            -8.0,
            dtype=np.float32,
        )
        logits[:, :, 256:768, 256:768] = 8.0
        return [logits]


def test_status_reports_missing_matting(client):
    resp = client.get("/api/image-maker/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["matting"]["ready"] is False
    assert body["matting"]["model"] == image_matting.MATTING_FILE


def test_matte_without_model_returns_409():
    with pytest.raises(image_matting.ImageMakerError) as exc_info:
        image_matting.matte(_sample_png())
    assert exc_info.value.status_code == 409


def test_predict_alpha_full_and_roi(monkeypatch, isolated_dirs):
    model_dir = isolated_dirs / "models" / image_matting.MATTING_DIR_NAME
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / image_matting.MATTING_FILE).write_bytes(b"stub")

    fake_session = _FakeSession()
    monkeypatch.setattr(image_matting, "_ensure_session", lambda folder: fake_session)

    # 全图抠图
    res_full = image_matting.matte(_sample_png(), decontaminate=True, feather=1.0)
    assert res_full["width"] == 80
    assert res_full["height"] == 60
    rgba = cv2.imdecode(np.frombuffer(res_full["png_bytes"], np.uint8), cv2.IMREAD_UNCHANGED)
    assert rgba.shape == (60, 80, 4)
    assert rgba[30, 40, 3] > 200
    assert rgba[2, 2, 3] < 20

    # ROI 抠图：框外必须保持全透明
    res_roi = image_matting.matte(_sample_png(), roi=[10, 10, 50, 50], decontaminate=False)
    rgba_roi = cv2.imdecode(np.frombuffer(res_roi["png_bytes"], np.uint8), cv2.IMREAD_UNCHANGED)
    assert rgba_roi[5, 5, 3] == 0
    assert rgba_roi[55, 70, 3] == 0
    assert fake_session.calls == 2


def test_decontaminate_reduces_white_halo():
    # 白底上的纯红物体 + 一圈混入白色的半透明边缘像素
    img = np.full((40, 40, 3), 255, dtype=np.uint8)
    img[10:30, 10:30] = (0, 0, 220)
    img[10, 10:30] = (140, 140, 235)  # 浅粉红半透明混合像素

    alpha = np.zeros((40, 40), dtype=np.float32)
    alpha[11:30, 10:30] = 1.0
    alpha[10, 10:30] = 0.4

    cleaned = image_matting.decontaminate_foreground(img, alpha)
    # 去白边后，半透明边缘像素的白底蓝色分量应该显著降低，靠近内部纯红色
    assert int(cleaned[10, 20, 0]) < int(img[10, 20, 0])


def test_matting_endpoint_caches_alpha_and_rotate_clears(client, monkeypatch, isolated_dirs):
    model_dir = isolated_dirs / "models" / image_matting.MATTING_DIR_NAME
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / image_matting.MATTING_FILE).write_bytes(b"stub")

    fake_session = _FakeSession()
    monkeypatch.setattr(image_matting, "_ensure_session", lambda folder: fake_session)

    created = client.post("/api/image-maker/items", params={"name": "主体图"}, content=_sample_png()).json()
    item_id = created["id"]

    # 第一次执行抠图
    m1 = client.post(
        f"/api/image-maker/items/{item_id}/matting",
        json={"decontaminate": True, "feather": 0.0},
    )
    assert m1.status_code == 200, m1.text
    assert m1.json()["matted"] is True
    assert fake_session.calls == 1

    # 只调整去白边/羽化：命中 .matte_cache，不应再次调用模型推理
    m2 = client.post(
        f"/api/image-maker/items/{item_id}/matting",
        json={"decontaminate": False, "feather": 1.5},
    )
    assert m2.status_code == 200
    assert fake_session.calls == 1

    # 获取透明 RGBA PNG
    file_resp = client.get(f"/api/image-maker/items/{item_id}/file", params={"stage": "matte"})
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"] == "image/png"
    rgba = cv2.imdecode(np.frombuffer(file_resp.content, np.uint8), cv2.IMREAD_UNCHANGED)
    assert rgba.shape == (60, 80, 4)

    # 旋转后应清理旧抠图状态
    rot = client.post(f"/api/image-maker/items/{item_id}/rotate", json={"degrees": 90})
    assert rot.status_code == 200
    assert rot.json()["matted"] is False
    missing_matte = client.get(f"/api/image-maker/items/{item_id}/file", params={"stage": "matte"})
    assert missing_matte.status_code == 404


def test_decontaminate_removes_blue_spill_on_boundary():
    # 蓝底 (BGR: 230, 120, 30) 上的人像深色边缘 (45, 55, 65)
    img = np.zeros((40, 40, 3), dtype=np.uint8)
    img[:, :] = (230, 120, 30)
    img[11:30, 10:30] = (45, 55, 65)
    # 1px 边缘即使 alpha=0.96 仍带有蓝色溢色
    img[10, 10:30] = (170, 95, 50)

    alpha = np.zeros((40, 40), dtype=np.float32)
    alpha[11:30, 10:30] = 1.0
    alpha[10, 10:30] = 0.96

    cleaned = image_matting.decontaminate_foreground(img, alpha)
    assert int(cleaned[10, 20, 0]) < int(img[10, 20, 0]) - 50


def test_erode_shrinks_alpha_rim():
    img = np.full((40, 40, 3), 128, dtype=np.uint8)
    alpha = np.zeros((40, 40), dtype=np.float32)
    alpha[10:30, 10:30] = 1.0

    raw_bytes = image_matting.compose_rgba(img, alpha, decontaminate=False, feather=0.0, erode=0.0)
    eroded_bytes = image_matting.compose_rgba(img, alpha, decontaminate=False, feather=0.0, erode=1.0)
    rgba_raw = cv2.imdecode(np.frombuffer(raw_bytes, np.uint8), cv2.IMREAD_UNCHANGED)
    rgba_eroded = cv2.imdecode(np.frombuffer(eroded_bytes, np.uint8), cv2.IMREAD_UNCHANGED)

    assert int(rgba_raw[10, 20, 3]) == 255
    assert int(rgba_eroded[10, 20, 3]) == 0
    assert int(rgba_eroded[20, 20, 3]) == 255


def test_ppmattingv2_model_inference_and_separate_cache(client, monkeypatch, isolated_dirs):
    model_dir = isolated_dirs / "models" / image_matting.MATTING_DIR_NAME
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / image_matting.MATTING_FILE).write_bytes(b"stub")
    (model_dir / image_matting._MODELS["ppmattingv2"]["file"]).write_bytes(b"stub")

    st = client.get("/api/image-maker/status").json()
    assert st["matting"]["models"]["birefnet"]["ready"] is True
    assert st["matting"]["models"]["ppmattingv2"]["ready"] is True

    recorded_shapes = []

    class _ModelFakeSession:
        def __init__(self, as_prob: bool):
            self.as_prob = as_prob

        def get_inputs(self):
            return [type("Inp", (), {"name": "input_image"})()]

        def run(self, _outputs, feed):
            tensor = next(iter(feed.values()))
            _, _, h, w = tensor.shape
            recorded_shapes.append((h, w))
            out = np.zeros((1, 1, h, w), dtype=np.float32)
            out[0, 0, h // 4 : (3 * h) // 4, w // 4 : (3 * w) // 4] = 1.0 if self.as_prob else 8.0
            if not self.as_prob:
                out[out == 0.0] = -8.0
            return [out]

    monkeypatch.setattr(
        image_matting,
        "_ensure_session",
        lambda folder, model=image_matting.DEFAULT_MODEL: _ModelFakeSession(as_prob=(model == "ppmattingv2")),
    )

    created = client.post("/api/image-maker/items", params={"name": "人像"}, content=_sample_png()).json()
    item_id = created["id"]

    r1 = client.post(f"/api/image-maker/items/{item_id}/matting", json={"model": "birefnet"})
    assert r1.status_code == 200
    assert r1.json()["matte_model"] == "birefnet"
    assert recorded_shapes == [(1024, 1024)]

    # 切换到 PP-MattingV2：不命中 birefnet 缓存，且按 512x512 推理
    r2 = client.post(f"/api/image-maker/items/{item_id}/matting", json={"model": "ppmattingv2"})
    assert r2.status_code == 200
    assert r2.json()["matte_model"] == "ppmattingv2"
    assert recorded_shapes == [(1024, 1024), (512, 512)]
