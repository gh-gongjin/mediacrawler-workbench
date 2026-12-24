# -*- coding: utf-8 -*-
"""素材库 5 项扩展功能的单元测试。"""

import io
import json
import zipfile

from api.services import library_extensions


def test_scan_duplicates_and_space():
    materials = [
        {
            "id": "social:1",
            "title": "AI 剪辑教程",
            "source": "social",
            "platform_label": "抖音",
            "type": "video",
            "url": "https://example.com/v/1",
            "local": True,
            "size": 102400,
            "collected_at": 200,
        },
        {
            "id": "video:2",
            "title": "AI 剪辑教程",
            "source": "video",
            "platform_label": "视频下载",
            "type": "video",
            "url": "https://example.com/v/1",
            "local": True,
            "size": 102400,
            "collected_at": 100,
        },
    ]
    res = library_extensions.scan_duplicates_and_space(materials)
    assert res["total_groups"] == 1
    assert res["reclaimable_bytes"] == 102400
    assert res["space_by_source"]["social"]["bytes"] == 102400
    assert res["groups"][0]["items"][0]["id"] == "social:1"


def test_local_import_and_remove(tmp_path, monkeypatch):
    monkeypatch.setattr(library_extensions, "RUNTIME_DIR", tmp_path)
    media_dir = tmp_path / "external"
    media_dir.mkdir()
    clip = media_dir / "demo.mp4"
    clip.write_bytes(b"fake-mp4")
    (media_dir / "ignore.txt").write_text("hi", encoding="utf-8")

    res = library_extensions.import_local_paths([str(media_dir)], tags=["实拍"])
    assert res["added"] == 1
    assert res["skipped"] == 0
    items = library_extensions.get_local_import_materials()
    assert len(items) == 1
    assert items[0]["type"] == "video"
    assert items[0]["local"] is True
    assert library_extensions.load_tags_map()[items[0]["id"]] == ["实拍"]

    assert library_extensions.remove_local_import(items[0]["id"]) is True
    assert library_extensions.get_local_import_materials() == []
    assert clip.exists()  # 外部原文件不被删除


def test_collections_crud(tmp_path, monkeypatch):
    monkeypatch.setattr(library_extensions, "RUNTIME_DIR", tmp_path)
    col = library_extensions.create_collection("本周选题")
    assert col["name"] == "本周选题"

    updated = library_extensions.update_collection_items(col["id"], ["social:1", "web:2"], "add")
    assert updated is not None
    assert library_extensions.collection_item_id_set(col["id"]) == {"social:1", "web:2"}

    library_extensions.update_collection_items(col["id"], ["web:2"], "remove")
    assert library_extensions.collection_item_id_set(col["id"]) == {"social:1"}
    assert library_extensions.delete_collection(col["id"]) is True


def test_auto_tag_and_manual_tags(tmp_path, monkeypatch):
    monkeypatch.setattr(library_extensions, "RUNTIME_DIR", tmp_path)
    updated = library_extensions.auto_tag_materials(
        [
            {
                "id": "social:9",
                "title": "DeepSeek 大模型剪辑实战教程 #AI工具",
                "type": "video",
                "duration": 45,
            }
        ]
    )
    tags = updated["social:9"]
    assert "AI工具" in tags
    assert "AI" in tags
    assert "教程" in tags
    assert "短视频" in tags

    manual = library_extensions.set_item_tags(["social:9"], ["精选"])
    assert manual["social:9"] == ["精选"]


def test_build_export_zip_and_archive_knowledge(tmp_path, monkeypatch):
    sample = tmp_path / "clip.mp4"
    sample.write_bytes(b"video-bytes")
    materials = [
        {
            "id": "social:1",
            "title": "测试导出",
            "source": "social",
            "platform": "dy",
            "author": "作者",
            "url": "https://example.com/1",
            "local": True,
            "local_path": str(sample),
            "excerpt": "摘要钩子",
            "tags": ["AI"],
        }
    ]
    fname, data = library_extensions.build_export_zip(materials, lambda p: tmp_path / p)
    assert fname.endswith(".zip")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        assert "metadata.json" in names
        assert "files/01_clip.mp4" in names
        meta = json.loads(zf.read("metadata.json").decode("utf-8"))
        assert meta[0]["id"] == "social:1"

    upserted = []
    monkeypatch.setattr(
        library_extensions.knowledge_store,
        "upsert_pool",
        lambda item: upserted.append(item) or item,
    )
    archived = library_extensions.archive_to_knowledge_pool(materials)
    assert archived == {"added": 1}
    assert upserted[0]["title"] == "测试导出"
