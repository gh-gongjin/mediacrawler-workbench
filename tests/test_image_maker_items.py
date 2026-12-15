# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""图片制作工作项：存取、字段整形、prepare 只识别与按行擦字。

不联网、不加载真实权重：识别与擦字都换成假实现，只验工作项落盘与接口语义。
"""

import base64
import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.services import image_inpaint, image_maker, image_maker_store

PNG_4PX = cv2.imencode(".png", np.zeros((4, 4, 3), np.uint8))[1].tobytes()
PNG_GREEN = cv2.imencode(".png", np.full((4, 4, 3), (0, 255, 0), np.uint8))[1].tobytes()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(image_maker_store, "OUTPUT_DIR", tmp_path / "downloads" / "图片制作")
    return tmp_path / image_maker_store.DIR_NAME


def _create(client, name="海报"):
    resp = client.post("/api/image-maker/items", params={"name": name}, content=PNG_4PX)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_item_roundtrip_crud(client, data_dir):
    item = _create(client, "寿宴海报")
    assert item["name"] == "寿宴海报"
    assert (item["width"], item["height"]) == (4, 4)
    assert item["prepared"] is False
    assert item["lines"] == []
    assert data_dir.joinpath(item["id"], "source.png").is_file()

    listed = client.get("/api/image-maker/items").json()["items"]
    assert [row["id"] for row in listed] == [item["id"]]

    image = client.get(f"/api/image-maker/items/{item['id']}/file", params={"stage": "base"})
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    decoded = cv2.imdecode(np.frombuffer(image.content, np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape == (4, 4, 3)

    patched = client.patch(
        f"/api/image-maker/items/{item['id']}",
        json={
            "name": "改名海报",
            "lines": [
                {"text": "龚进", "cx": 10, "cy": -3, "size": 900, "color": "red", "weight": 123},
            ],
        },
    )
    assert patched.status_code == 200
    line = patched.json()["lines"][0]
    assert line["cx"] == 4  # 夹到图宽
    assert line["cy"] == 0
    assert line["size"] == 600  # 上限
    assert line["color"] == "#fbe2a8"  # 非法颜色回落默认
    assert line["weight"] == 600
    assert line["font"] == "song"
    assert line["erase"] is True  # 老调用方没传 erase，按已替换处理
    assert line["id"]  # 没给编号就生成

    assert client.delete(f"/api/image-maker/items/{item['id']}").json() == {"ok": True}
    assert client.get("/api/image-maker/items").json()["items"] == []
    assert client.get(f"/api/image-maker/items/{item['id']}/file").status_code == 404


def test_bad_item_id_is_404(client, data_dir):
    assert client.get("/api/image-maker/items/..%2Fescape/file").status_code == 404
    assert client.get("/api/image-maker/items/not-a-valid-id/file").status_code == 404
    assert client.patch("/api/image-maker/items/not-a-valid-id", json={"name": "x"}).status_code == 404


def test_create_rejects_undecodable_bytes(client, data_dir):
    resp = client.post("/api/image-maker/items", content=b"not an image")
    assert resp.status_code == 400
    assert resp.json()["detail"]["message"] == "图片无法解码"


def _fake_analyze(calls):
    def run(data, folder=None):
        calls.append(len(data))
        return {
            "engine": "rapidocr",
            "width": 4,
            "height": 4,
            "lines": [
                {
                    "text": "甲",
                    "cx": 1,
                    "cy": 1,
                    "size": 20,
                    "vertical": False,
                    "box": [[0, 0], [2, 0], [2, 2], [0, 2]],
                    "color": "#112233",
                    "color2": "#445566",
                },
                {
                    "text": "乙",
                    "cx": 3,
                    "cy": 3,
                    "size": 18,
                    "vertical": True,
                    "box": [[2, 2], [4, 2], [4, 4], [2, 4]],
                    "color": None,
                    "color2": None,
                },
            ],
        }

    return run


@pytest.fixture
def erase_stub(monkeypatch):
    """记下每次擦字收到的框与颜色，返回整块绿色底图。"""
    spoken = []
    monkeypatch.setattr(image_inpaint, "runtime_ready", lambda: True)
    monkeypatch.setattr(image_inpaint, "files_ready", lambda folder=None: True)
    monkeypatch.setattr(
        image_inpaint,
        "inpaint",
        lambda data, boxes, pad=6, folder=None, colors=None: spoken.append(
            (list(boxes), colors)
        )
        or {
            "engine": "lama",
            "width": 4,
            "height": 4,
            "regions": len(boxes),
            "elapsed": 1.0,
            "image": "data:image/png;base64," + base64.b64encode(PNG_GREEN).decode(),
        },
    )
    return spoken


def _set_erase(client, item_id, lines, index, value):
    payload = [dict(line) for line in lines]
    payload[index]["erase"] = value
    resp = client.patch(
        f"/api/image-maker/items/{item_id}",
        json={"lines": payload},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_prepare_only_detects_without_touching_image(client, data_dir, monkeypatch):
    item = _create(client)
    calls = []
    monkeypatch.setattr(image_maker, "analyze", _fake_analyze(calls))

    resp = client.post(f"/api/image-maker/items/{item['id']}/prepare")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["prepared"] is True
    assert body["erased"] is False
    assert [line["text"] for line in body["lines"]] == ["甲", "乙"]
    assert [line["vertical"] for line in body["lines"]] == [False, True]
    assert [line["erase"] for line in body["lines"]] == [False, False]
    assert body["lines"][0]["color"] == "#112233"
    assert body["lines"][0]["color2"] == "#445566"
    assert body["lines"][1]["color"] == image_maker_store.DEFAULT_COLOR
    assert body["lines"][1]["color2"] is None
    assert len(calls) == 1
    # 只识别不动图：没有底图，页面拿到的仍是源图
    assert not data_dir.joinpath(item["id"], "base.png").exists()
    base = client.get(f"/api/image-maker/items/{item['id']}/file", params={"stage": "base"})
    assert base.content == PNG_4PX

    # 已识别过就不再跑一遍 OCR
    def no_rerun(data, folder=None):
        raise AssertionError("不该重跑")

    monkeypatch.setattr(image_maker, "analyze", no_rerun)
    again = client.post(f"/api/image-maker/items/{item['id']}/prepare")
    assert again.status_code == 200
    assert again.json()["erased"] is False


def test_erase_paints_only_marked_lines(client, data_dir, monkeypatch, erase_stub):
    item = _create(client)
    monkeypatch.setattr(image_maker, "analyze", _fake_analyze([]))
    lines = client.post(f"/api/image-maker/items/{item['id']}/prepare").json()["lines"]

    _set_erase(client, item["id"], lines, 0, True)
    resp = client.post(f"/api/image-maker/items/{item['id']}/erase")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["erased"] is True
    assert [line["erase"] for line in body["lines"]] == [True, False]
    # 只把要替换的那一行的框交出去，第二行一个像素都不动；颜色同序带上，
    # 擦除时据此只挑原文字笔画，保住字底下的底板
    assert erase_stub == [
        (
            [[[0, 0], [2, 0], [2, 2], [0, 2]]],
            [["#112233", "#445566"]],
        )
    ]

    base = cv2.imdecode(
        np.frombuffer(data_dir.joinpath(item["id"], "base.png").read_bytes(), np.uint8),
        cv2.IMREAD_COLOR,
    )
    assert base[0, 0].tolist() == [0, 255, 0]

    # 取消替换后再擦一次：底图删掉，回到原图
    _set_erase(client, item["id"], body["lines"], 0, False)
    back = client.post(f"/api/image-maker/items/{item['id']}/erase").json()
    assert back["erased"] is False
    assert not data_dir.joinpath(item["id"], "base.png").exists()
    assert len(erase_stub) == 1


def test_erase_without_model_keeps_base_state(client, data_dir, monkeypatch):
    item = _create(client)
    monkeypatch.setattr(image_maker, "analyze", _fake_analyze([]))
    lines = client.post(f"/api/image-maker/items/{item['id']}/prepare").json()["lines"]
    _set_erase(client, item["id"], lines, 0, True)

    monkeypatch.setattr(image_inpaint, "runtime_ready", lambda: True)
    monkeypatch.setattr(image_inpaint, "files_ready", lambda folder=None: False)
    resp = client.post(f"/api/image-maker/items/{item['id']}/erase")
    assert resp.status_code == 409
    assert resp.json()["detail"]["message"] == "擦字模型未下载"
    # 失败不落底图，页面据此把开关退回去
    assert not data_dir.joinpath(item["id"], "base.png").exists()
    meta = json.loads(data_dir.joinpath(item["id"], "meta.json").read_text(encoding="utf-8"))
    assert meta["erased"] is False


def test_prepare_propagates_ocr_not_ready(client, data_dir, monkeypatch):
    item = _create(client)

    def boom(data, folder=None):
        raise image_maker.ImageMakerError(409, "OCR 模型未下载", "")

    monkeypatch.setattr(image_maker, "analyze", boom)
    resp = client.post(f"/api/image-maker/items/{item['id']}/prepare")
    assert resp.status_code == 409
    assert resp.json()["detail"]["message"] == "OCR 模型未下载"
    meta = json.loads(data_dir.joinpath(item["id"], "meta.json").read_text(encoding="utf-8"))
    assert meta["prepared"] is False


def test_force_prepare_reruns_from_source(client, data_dir, monkeypatch):
    item = _create(client)
    calls = []
    monkeypatch.setattr(image_maker, "analyze", _fake_analyze(calls))
    assert client.post(f"/api/image-maker/items/{item['id']}/prepare").status_code == 200
    assert client.post(f"/api/image-maker/items/{item['id']}/prepare", params={"force": True}).status_code == 200
    assert len(calls) == 2


def test_legacy_item_without_erase_flag_keeps_working(client, data_dir):
    """旧工作项（行里没有 erase、已有底图）打开后仍按「已替换」显示。"""
    item = _create(client)
    folder = data_dir.joinpath(item["id"])
    folder.joinpath("base.png").write_bytes(PNG_GREEN)
    meta = json.loads(folder.joinpath("meta.json").read_text(encoding="utf-8"))
    meta["prepared"] = True
    meta["erased"] = True
    meta["lines"] = [
        {"id": "old1", "text": "旧", "cx": 2, "cy": 2, "size": 16, "box": [[0, 0], [4, 0], [4, 4], [0, 4]]}
    ]
    folder.joinpath("meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    loaded = client.get(f"/api/image-maker/items/{item['id']}").json()
    assert loaded["erased"] is True
    assert loaded["lines"][0]["erase"] is True
    assert loaded["lines"][0]["font"] == "song"
    assert loaded["lines"][0]["color"] == image_maker_store.DEFAULT_COLOR


def _marked_png() -> bytes:
    """4×4 黑底，左上红、右上绿，用来核对旋转方向。"""
    img = np.zeros((4, 4, 3), np.uint8)
    img[0, 0] = (0, 0, 255)
    img[0, 3] = (0, 255, 0)
    return cv2.imencode(".png", img)[1].tobytes()


def _rotate(client, item_id, degrees):
    resp = client.post(f"/api/image-maker/items/{item_id}/rotate", json={"degrees": degrees})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_rotate_90_turns_image_base_and_lines(client, data_dir):
    item = client.post(
        "/api/image-maker/items", params={"name": "侧拍"}, content=_marked_png()
    ).json()
    folder = data_dir.joinpath(item["id"])
    folder.joinpath("base.png").write_bytes(_marked_png())
    client.patch(
        f"/api/image-maker/items/{item['id']}",
        json={
            "lines": [
                {
                    "id": "l1",
                    "text": "姓名",
                    "cx": 1,
                    "cy": 1,
                    "size": 20,
                    "vertical": False,
                    "box": [[0, 0], [2, 0], [2, 2], [0, 2]],
                    "erase": False,
                }
            ]
        },
    )

    body = _rotate(client, item["id"], 90)
    line = body["lines"][0]
    # 顺时针 90°：横排转竖排，坐标 (x, y) -> (H - y, x)
    assert line["vertical"] is True
    assert (line["cx"], line["cy"]) == (3, 1)
    assert line["box"] == [[4, 0], [4, 2], [2, 2], [2, 0]]

    rotated = cv2.imdecode(
        np.frombuffer(folder.joinpath("source.png").read_bytes(), np.uint8), cv2.IMREAD_COLOR
    )
    assert rotated[0, 3].tolist() == [0, 0, 255]  # 原左上红 -> 右上
    assert rotated[3, 3].tolist() == [0, 255, 0]  # 原右上绿 -> 右下
    # 底图跟着一起转，否则按行擦除会拿旧方向的底图补新位置
    base = cv2.imdecode(
        np.frombuffer(folder.joinpath("base.png").read_bytes(), np.uint8), cv2.IMREAD_COLOR
    )
    assert base[0, 3].tolist() == [0, 0, 255]


def test_rotate_180_and_270_keep_or_flip_vertical(client, data_dir):
    item = _create(client)
    client.patch(
        f"/api/image-maker/items/{item['id']}",
        json={
            "lines": [
                {
                    "id": "l1",
                    "text": "竖排",
                    "cx": 1,
                    "cy": 1,
                    "size": 20,
                    "vertical": True,
                    "box": [[0, 0], [2, 0], [2, 2], [0, 2]],
                    "erase": False,
                }
            ]
        },
    )

    flipped = _rotate(client, item["id"], 180)
    line = flipped["lines"][0]
    assert (line["cx"], line["cy"]) == (3, 3)
    assert line["vertical"] is True  # 180° 不改变文字走向

    quarter = _rotate(client, item["id"], 270)
    line = quarter["lines"][0]
    assert line["vertical"] is False
    assert (line["cx"], line["cy"]) == (3, 1)


def test_rotate_rejects_unsupported_degrees(client, data_dir):
    item = _create(client)
    resp = client.post(f"/api/image-maker/items/{item['id']}/rotate", json={"degrees": 45})
    assert resp.status_code == 400
    assert resp.json()["detail"]["message"] == "旋转角度不支持"
    # 角度不合法时图片与元数据都不该动
    assert client.get(f"/api/image-maker/items/{item['id']}").json()["width"] == 4


def test_line_layout_fields_and_custom_font(client):
    item = _create(client)
    resp = client.patch(
        f"/api/image-maker/items/{item['id']}",
        json={
            "lines": [
                {
                    "id": "l_style",
                    "text": "倾斜文字",
                    "cx": 2,
                    "cy": 2,
                    "size": 24,
                    "angle": -15.4,
                    "align": "left",
                    "letter_spacing": 3.5,
                    "font": "fontabcdef012345",
                    "erase": True,
                }
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    line = resp.json()["lines"][0]
    assert line["angle"] == -15.4
    assert line["align"] == "left"
    assert line["letter_spacing"] == 3.5
    assert line["font"] == "fontabcdef012345"


def test_erase_uses_cache_when_boxes_unchanged(client, data_dir, monkeypatch):
    import base64

    item = _create(client)
    monkeypatch.setattr(image_maker, "analyze", _fake_analyze([]))
    lines = client.post(f"/api/image-maker/items/{item['id']}/prepare").json()["lines"]
    _set_erase(client, item["id"], lines, 0, True)

    calls = []
    monkeypatch.setattr(image_inpaint, "runtime_ready", lambda: True)
    monkeypatch.setattr(image_inpaint, "files_ready", lambda folder=None: True)

    def fake_inpaint(data, boxes, pad, colors=None):
        calls.append(len(boxes))
        return {"image": "data:image/png;base64," + base64.b64encode(PNG_GREEN).decode("ascii")}

    monkeypatch.setattr(image_inpaint, "inpaint", fake_inpaint)

    assert client.post(f"/api/image-maker/items/{item['id']}/erase").status_code == 200
    # 关掉再重新打开同一组擦除框，应该直接命中局部缓存，不再重复调 LaMa
    _set_erase(client, item["id"], lines, 0, False)
    assert client.post(f"/api/image-maker/items/{item['id']}/erase").status_code == 200
    _set_erase(client, item["id"], lines, 0, True)
    assert client.post(f"/api/image-maker/items/{item['id']}/erase").status_code == 200
    assert len(calls) == 1


def test_create_from_source_and_save_output(client, tmp_path, monkeypatch):
    from api.routers import image_maker as im_router
    from api.services import watermark as wm_service
    from api.services.link_download import link_download_manager

    src_img = tmp_path / "poster.png"
    src_img.write_bytes(_marked_png())
    monkeypatch.setattr(
        im_router.watermark_manager,
        "_media",
        lambda kind, ref: wm_service._Media(
            download_id="",
            path=src_img,
            title="海报名",
            url="",
            media_kind="image",
            entry_hint="web",
        ),
    )

    created = client.post(
        "/api/image-maker/items/from-source",
        json={"source_kind": "material", "source_ref": "dy/media/1/poster.png"},
    )
    assert created.status_code == 200, created.text
    item_id = created.json()["id"]
    assert created.json()["name"] == "海报名"

    out_dir = tmp_path / "downloads" / "图片制作"
    monkeypatch.setattr(image_maker_store, "OUTPUT_DIR", out_dir)
    registered = []
    monkeypatch.setattr(
        link_download_manager,
        "register_watermark_output",
        lambda source_id, output, entry_hint, title="": registered.append((output, title)) or type("J", (), {"id": "dl_im_1"})(),
    )

    saved = client.post(
        f"/api/image-maker/items/{item_id}/save-output",
        params={"format": "jpg", "name": "成品"},
        content=_marked_png(),
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["job_id"] == "dl_im_1"
    assert body["filename"].endswith(".jpg")
    assert len(registered) == 1
    assert registered[0][0].is_file()
