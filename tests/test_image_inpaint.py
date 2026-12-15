# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作擦字接口：掩码/裁切规则、像素合成与错误码。

擦字用例用假会话替代 onnxruntime：不加载真实权重、不联网，只验证
「框内被补、框外不动、尺寸不变」这条硬约束。
"""

import base64
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.services import image_inpaint

FILL_RGB = np.array([255, 255, 255], dtype=np.uint8)  # 补回纸面白，模拟正常修补


class _FakeSession:
    def __init__(self):
        self.feed = {}

    def get_inputs(self):
        return [SimpleNamespace(name="image"), SimpleNamespace(name="mask")]

    def run(self, _outputs, feed):
        self.feed = feed
        image = feed["image"][0].transpose(1, 2, 0) * 255.0
        hole = feed["mask"][0, 0] > 0
        image[hole] = FILL_RGB
        return [image.transpose(2, 0, 1)[None]]


class _GhostSession(_FakeSession):
    """模拟 LaMa 在大洞上脑补：洞里补出黑白棋盘，洞外按下发图原样输出。"""

    def run(self, _outputs, feed):
        self.feed = feed
        image = feed["image"][0].transpose(1, 2, 0) * 255.0
        hole = feed["mask"][0, 0] > 0
        rows, cols = np.indices(hole.shape)
        checker = ((rows // 16) + (cols // 16)) % 2 == 0
        image[hole & checker] = 255.0
        image[hole & ~checker] = 0.0
        return [image.transpose(2, 0, 1)[None]]


def _png(width=80, height=80) -> bytes:
    """白底上一块黑字，模拟纸面上的文字块。"""
    img = np.full((height, width, 3), 255, dtype=np.uint8)
    img[30:45, 20:60] = 0
    return cv2.imencode(".png", img)[1].tobytes()


def _data_url(data: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def lama_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "MODELS_DIR", tmp_path)
    folder = tmp_path / image_inpaint.LAMA_DIR_NAME
    folder.mkdir()
    (folder / image_inpaint.LAMA_FILE).write_bytes(b"stub")
    monkeypatch.setattr(image_inpaint, "_session", None)
    monkeypatch.setattr(image_inpaint, "_session_dir", "")
    return folder


@pytest.fixture
def fake_session(monkeypatch):
    session = _FakeSession()
    monkeypatch.setattr(image_inpaint, "_ensure_session", lambda folder: session)
    return session


def test_status_reports_missing_lama(client, tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "MODELS_DIR", tmp_path)
    body = client.get("/api/image-maker/status").json()
    assert body["inpaint"]["ready"] is False
    assert body["inpaint"]["runtime"] is True
    assert body["inpaint"]["model"] == image_inpaint.LAMA_FILE
    assert set(body["inpaint"]["download"]) == {
        "status",
        "error",
        # 进度与断点续传字段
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


def test_inpaint_without_model_returns_409(client, tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "MODELS_DIR", tmp_path)
    resp = client.post(
        "/api/image-maker/inpaint",
        json={"image": _data_url(_png()), "boxes": [[20, 30, 60, 45]]},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["message"] == "擦字模型未下载"


def test_inpaint_patches_inside_and_leaves_outside(client, lama_dir, fake_session):
    resp = client.post(
        "/api/image-maker/inpaint",
        json={"image": _data_url(_png()), "boxes": [[20, 30, 60, 45]], "pad": 2},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine"] == "lama"
    assert (body["width"], body["height"]) == (80, 80)
    assert body["regions"] == 1

    encoded = body["image"].split(",", 1)[1]
    out = cv2.imdecode(np.frombuffer(base64.b64decode(encoded), np.uint8), cv2.IMREAD_COLOR)
    assert out.shape[:2] == (80, 80)
    # 框中心被补成模型输出（绿），框外纸面原样
    assert np.all(out[37, 40] == FILL_RGB[::-1])
    assert np.all(out[2, 2] == 255)
    # 送进模型的掩码与图都是 512×512，洞已被填
    assert fake_session.feed["mask"].shape == (1, 1, 512, 512)
    assert fake_session.feed["image"].shape == (1, 3, 512, 512)


def test_inpaint_rejects_empty_boxes(client, lama_dir, fake_session):
    resp = client.post(
        "/api/image-maker/inpaint", json={"image": _data_url(_png()), "boxes": []}
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["message"] == "没有需要擦除的区域"


def test_inpaint_rejects_bad_box_shape(client, lama_dir, fake_session):
    resp = client.post(
        "/api/image-maker/inpaint",
        json={"image": _data_url(_png()), "boxes": [[1, 2, 3]]},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["message"] == "文字框格式不对"


def test_inpaint_rejects_bad_base64(client, lama_dir, fake_session):
    resp = client.post(
        "/api/image-maker/inpaint",
        json={"image": "这不是base64", "boxes": [[1, 2, 30, 40]]},
    )
    assert resp.status_code == 400


def test_region_mask_grows_evenly_around_box():
    regions = image_inpaint._parse_regions(
        [[[100, 100], [300, 100], [300, 140], [100, 140]]], 400, 200, 4
    )
    assert len(regions) == 1
    # 按短边 40 × 15% = 6 扩，比 pad=4 大；且四边都要扩到（不按长边算）
    assert regions[0]["grow"] == 6
    mask = image_inpaint._build_mask(regions, 400, 200)
    assert mask[95, 200] == 255  # 上
    assert mask[145, 200] == 255  # 下
    assert mask[120, 95] == 255  # 左
    assert mask[120, 305] == 255  # 右
    assert mask[91, 200] == 0
    assert mask[120, 91] == 0


def test_small_text_keeps_minimum_pad():
    regions = image_inpaint._parse_regions(
        [[[100, 100], [120, 100], [120, 120], [100, 120]]], 400, 200, 8
    )
    assert regions[0]["grow"] == 8  # 短边 20 × 15% 只有 3，pad 兜底


def test_mask_follows_polygon_not_bounding_box():
    regions = image_inpaint._parse_regions(
        [[[100, 100], [200, 120], [100, 140]]], 400, 200, 0
    )
    mask = image_inpaint._build_mask(regions, 400, 200)
    assert mask[120, 105] == 255
    # 外接矩形右上方但不在三角形内，不能被擦
    assert mask[105, 195] == 0


def test_square_crop_stays_in_bounds():
    # 贴右下角的框，正方裁切要整体回移，不能越界
    left, top, right, bottom = image_inpaint._square_crop((70, 70, 79, 79), 80, 80)
    assert (left, top, right, bottom) == (0, 0, 80, 80)
    # 小框也要有最小上下文
    x0, y0, x1, y1 = image_inpaint._square_crop((100, 100, 110, 108), 400, 300)
    assert x1 - x0 == image_inpaint.MIN_CROP_SIDE
    assert y1 - y0 == x1 - x0


def _flat_crop_and_mask():
    """红底纸面 + 矩形掩码，模拟大标题擦除的裁切块。"""
    crop = np.full((200, 200, 3), (40, 40, 220), dtype=np.uint8)  # BGR 红
    mask = np.zeros((200, 200), dtype=np.uint8)
    mask[60:140, 40:160] = 255
    return crop, mask


def test_ghost_merge_replaces_hallucinated_strokes():
    patch, mask = _flat_crop_and_mask()
    # 补丁 = 原图 + 洞里凭空长出的白字，模拟 LaMa 在洞内的幻觉
    ghost = patch.copy()
    cv2.putText(ghost, "HI", (75, 115), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255), 3)
    merged = image_inpaint._ghost_merge(patch, ghost, mask)
    inside = merged[60:140, 40:160].astype(np.int16)
    # 幻觉笔画被平滑底顶掉，洞内回到红底
    assert np.abs(inside - np.array([40, 40, 220])).max() < 10
    # 洞外仍是原图
    outside = mask == 0
    assert np.array_equal(merged[outside], patch[outside])


def test_ghost_merge_keeps_texture_when_low_frequency_matches():
    patch, mask = _flat_crop_and_mask()
    rng = np.random.default_rng(7)
    noise = rng.integers(-24, 25, size=patch.shape, dtype=np.int16)
    textured = np.clip(patch.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    merged = image_inpaint._ghost_merge(patch, textured, mask)
    inside = merged[80:120, 60:140].astype(np.int16)
    # 低频与平滑底一致：纸纹细节保留，不被打成一块死糊
    assert inside.std() > 8


def test_smooth_fill_paints_only_the_hole():
    crop, mask = _flat_crop_and_mask()
    cv2.putText(crop, "HI", (75, 115), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255), 3)
    filled = image_inpaint._smooth_fill(crop, mask)
    # 洞内被平滑成底色，不留任何笔画
    inside = filled[60:140, 40:160].astype(np.int16)
    assert np.abs(inside - np.array([40, 40, 220])).max() < 10
    # 洞外一个像素都不动
    outside = mask == 0
    assert np.array_equal(filled[outside], crop[outside])


def test_inpaint_falls_back_when_patch_hallucinates(client, lama_dir, monkeypatch):
    monkeypatch.setattr(image_inpaint, "_ensure_session", lambda folder: _GhostSession())
    resp = client.post(
        "/api/image-maker/inpaint",
        json={"image": _data_url(_png()), "boxes": [[20, 30, 60, 45]], "pad": 2},
    )
    assert resp.status_code == 200
    encoded = resp.json()["image"].split(",", 1)[1]
    out = cv2.imdecode(np.frombuffer(base64.b64decode(encoded), np.uint8), cv2.IMREAD_COLOR)
    # 棋盘鬼影被平滑铺底顶掉，文字块区域回到纸面白
    block = out[30:45, 20:60]
    assert int(block.min(axis=(0, 1)).min()) > 240


def _badge(width=100, height=60):
    """暗红徽章底 + 两块分离的亮金色笔画块，模拟「字压在图腾底板上」。"""
    img = np.full((height, width, 3), (20, 30, 90), dtype=np.uint8)
    cv2.rectangle(img, (22, 20), (42, 40), (150, 200, 230), -1)
    cv2.rectangle(img, (60, 20), (80, 40), (150, 200, 230), -1)
    return img


SQUARE = [[10, 10], [90, 10], [90, 50], [10, 50]]
TEXT_COLOR = "#e6c896"  # 与亮金文字块同色


def test_stroke_mask_covers_text_and_keeps_backing():
    img = _badge()
    regions = image_inpaint._parse_regions([SQUARE], 100, 60, 4, [[TEXT_COLOR]])
    mask = image_inpaint._build_mask(regions, 100, 60, img)
    assert regions[0]["stroke"] is True
    # 文字位置被选中，远离文字的底板一个像素都不碰
    assert mask[30, 32] == 255
    assert mask[30, 70] == 255
    assert mask[12, 12] == 0
    assert float((mask > 0).mean()) < 0.5


def test_stroke_mask_falls_back_when_color_unknown():
    img = _badge()
    regions = image_inpaint._parse_regions([SQUARE], 100, 60, 4, [["#123456"]])
    mask = image_inpaint._build_mask(regions, 100, 60, img)
    # 框里几乎找不到这个颜色：没有笔画语义，退回整块擦
    assert "stroke" not in regions[0]
    assert mask[12, 12] == 255


def test_stroke_mask_falls_back_when_color_is_backing():
    img = _badge()
    regions = image_inpaint._parse_regions([SQUARE], 100, 60, 4, [["#5a1e14"]])
    mask = image_inpaint._build_mask(regions, 100, 60, img)
    # 字色与底色几乎一样，整框命中：同样退回整块
    assert "stroke" not in regions[0]
    assert mask[12, 12] == 255


def test_stroke_mask_without_image_keeps_whole_block():
    regions = image_inpaint._parse_regions([SQUARE], 100, 60, 4, [[TEXT_COLOR]])
    mask = image_inpaint._build_mask(regions, 100, 60)
    assert "stroke" not in regions[0]
    assert mask[12, 12] == 255


def test_parse_regions_keeps_line_colors():
    regions = image_inpaint._parse_regions([SQUARE], 100, 60, 0, ["#ffffff"])
    assert regions[0]["colors"] == ["#ffffff"]
    regions = image_inpaint._parse_regions([SQUARE], 100, 60, 0, [[TEXT_COLOR, None]])
    assert regions[0]["colors"] == [TEXT_COLOR]


def _png_strokes(width=80, height=80) -> bytes:
    """白底上两笔分离的黑字，模拟真实笔画（单个连通块只占字面积一半）。"""
    img = np.full((height, width, 3), 255, dtype=np.uint8)
    img[30:45, 20:35] = 0
    img[30:45, 45:60] = 0
    return cv2.imencode(".png", img)[1].tobytes()


def test_stroke_regions_skip_ghost_merge(client, lama_dir, fake_session, monkeypatch):
    called = []
    original = image_inpaint._ghost_merge

    def spy(*args, **kwargs):
        called.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(image_inpaint, "_ghost_merge", spy)
    payload = {"image": _data_url(_png_strokes()), "boxes": [[15, 25, 65, 50]], "pad": 2}
    resp = client.post(
        "/api/image-maker/inpaint", json={**payload, "colors": [["#000000"]]}
    )
    assert resp.status_code == 200
    # 笔画洞周围底纹还在，模型不会脑补整块结构，不需要低频门控
    assert called == []

    resp = client.post("/api/image-maker/inpaint", json=payload)
    assert resp.status_code == 200
    assert called == [1]


def test_brush_erase_endpoint_patches_painted_mask(client, lama_dir, fake_session):
    created = client.post("/api/image-maker/items", params={"name": "去水印图"}, content=_png(100, 80)).json()
    item_id = created["id"]

    mask = np.zeros((80, 100), dtype=np.uint8)
    mask[28:47, 18:62] = 255
    mask_bytes = cv2.imencode(".png", mask)[1].tobytes()

    resp = client.post(
        f"/api/image-maker/items/{item_id}/brush-erase",
        content=mask_bytes,
        headers={"Content-Type": "image/png"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["erased"] is True

    base_resp = client.get(f"/api/image-maker/items/{item_id}/file", params={"stage": "base"})
    assert base_resp.status_code == 200
    out = cv2.imdecode(np.frombuffer(base_resp.content, np.uint8), cv2.IMREAD_COLOR)
    assert int(out[30, 40, 0]) > 200
