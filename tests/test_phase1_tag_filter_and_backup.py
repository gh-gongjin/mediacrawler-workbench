# -*- coding: utf-8 -*-

import base64
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

import paths
from api.routers.data import router as data_router
from api.routers.tag_filter import router as tag_filter_router
from api.services import content_favorites, creator_favorites, tag_filter


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(tag_filter_router, prefix="/api")
    app.include_router(data_router, prefix="/api")
    return TestClient(app)


def test_tag_filter_rule_matching_and_invalid_regex(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", tmp_path / "creator_favorites.json")

    items = [
        {"id": "1", "title": "Clean Tutorial", "author": "Alice", "platform": "bili", "tags": ["python", "fastapi"]},
        {"id": "2", "title": "Major Spoiler Ending", "author": "Bob", "platform": "dy", "tags": ["review"]},
        {"id": "3", "title": "AI Generated Art", "author": "Carol", "platform": "xhs", "tags": ["ai_art", "female:cosplay"]},
        {"id": "4", "title": "Normal Post", "author": "SpamBot", "platform": "wb", "tags": ["daily"]},
    ]

    cfg = {
        "enabled": True,
        "match_title": True,
        "strong_enabled": True,
        "rules": [
            "spoiler",
            "author:Spam*",
            "female:cosplay",
            "title:regex:[broken(",  # invalid regex must be ignored gracefully
        ],
        "strong_rules": ["tag:regex:^ai_.*"],
        "aliases": {"spoiler": ["剧透"]},
        "tag_translations": {"python": "Python编程", "ai_art": "AI绘画"},
    }

    res = tag_filter.filter_items(items, config=cfg)
    assert res["filtered_count"] == 3
    assert [it["id"] for it in res["items"]] == ["1"]
    assert len(res["invalid_rules"]) == 1
    assert "broken(" in res["invalid_rules"][0]

    # When strong_enabled is False, item 3 only matches female:cosplay; test without it
    cfg_no_strong = {**cfg, "strong_enabled": False, "rules": ["spoiler", "author:Spam*"]}
    res2 = tag_filter.filter_items(items, config=cfg_no_strong)
    assert [it["id"] for it in res2["items"]] == ["1", "3"]


def test_tag_filter_api_and_translation(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    client = _make_client()

    put_resp = client.put(
        "/api/tag-filter/config",
        json={
            "enabled": True,
            "match_title": False,
            "strong_enabled": False,
            "rules": ["tag:nsfw"],
            "strong_rules": [],
            "aliases": {},
            "tag_translations": {"nsfw": "限制级", "landscape": "风景"},
        },
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["rules"] == ["tag:nsfw"]

    get_resp = client.get("/api/tag-filter/config")
    assert get_resp.status_code == 200
    assert get_resp.json()["match_title"] is False

    tr_resp = client.post("/api/tag-filter/translate", json={"tags": ["nsfw", "unknown"]})
    assert tr_resp.status_code == 200
    tr_items = tr_resp.json()["items"]
    assert tr_items[0] == {"tag": "nsfw", "translated": "限制级", "matched": True}
    assert tr_items[1] == {"tag": "unknown", "translated": "unknown", "matched": False}


def test_encrypted_backup_export_and_incremental_restore(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", tmp_path / "creator_favorites.json")
    client = _make_client()

    content_favorites.save_content("bili", "BV1xx", {"title": "Saved Video", "tags": ["tech"]})
    tag_filter.save_config({"rules": ["spoiler"], "tag_translations": {"tech": "科技"}})

    # Credentials without password must be rejected
    bad_export = client.post("/api/data/backup/export", json={"password": "", "include_credentials": True})
    assert bad_export.status_code == 400

    # Encrypted export
    exp_resp = client.post("/api/data/backup/export", json={"password": "secret-pass", "include_credentials": False})
    assert exp_resp.status_code == 200
    assert exp_resp.headers["x-backup-encrypted"] == "true"
    archive_b64 = base64.b64encode(exp_resp.content).decode("ascii")

    # Wrong password fails
    wrong_imp = client.post("/api/data/backup/import", json={"archive_b64": archive_b64, "password": "wrong"})
    assert wrong_imp.status_code == 400

    # Clear local state and add a different item, then restore to test incremental merge
    (tmp_path / "content_favorites.json").write_text("[]", encoding="utf-8")
    content_favorites.save_content("dy", "7788", {"title": "Newer Local Item"})
    tag_filter.save_config({"rules": ["ads"]})

    ok_imp = client.post("/api/data/backup/import", json={"archive_b64": archive_b64, "password": "secret-pass"})
    assert ok_imp.status_code == 200
    report = ok_imp.json()["report"]
    assert report["content_favorites"]["added"] == 1
    assert report["tag_filter"]["rules_added"] == 1

    restored_contents = content_favorites.load_contents()
    assert {c["note_id"] for c in restored_contents} == {"BV1xx", "7788"}
    restored_rules = tag_filter.load_config()["rules"]
    assert set(restored_rules) == {"ads", "spoiler"}


def test_backup_includes_source_plugins_and_respects_cookie_credential_flag(tmp_path, monkeypatch):
    from api.services import source_runtime

    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", tmp_path / "creator_favorites.json")
    client = _make_client()

    plugins_dir = tmp_path / "source_plugins"
    plugins_dir.mkdir(parents=True, exist_ok=True)
    plugin_code = "module.exports = { manifest: { id: 'p1', name: 'P1' }, async search() { return { items: [] }; } };"
    (plugins_dir / "p1.js").write_text(plugin_code, encoding="utf-8")
    source_runtime.save_global_config(default_proxy_url="http://127.0.0.1:7890", health_interval_sec=900)
    source_runtime.save_plugin_config("p1", cookie="sid=topsecret", proxy_url="http://127.0.0.1:7891", enabled=False)

    # Export WITHOUT credentials: cookie must be stripped
    no_cred_exp = client.post("/api/data/backup/export", json={"password": "pw", "include_credentials": False})
    assert no_cred_exp.status_code == 200
    no_cred_b64 = base64.b64encode(no_cred_exp.content).decode("ascii")

    # Export WITH credentials: cookie included
    with_cred_exp = client.post("/api/data/backup/export", json={"password": "pw", "include_credentials": True})
    assert with_cred_exp.status_code == 200
    with_cred_b64 = base64.b64encode(with_cred_exp.content).decode("ascii")

    # Wipe plugins & config, then restore non-credential backup
    (plugins_dir / "p1.js").unlink()
    (tmp_path / "source_plugin_configs.json").unlink()

    imp1 = client.post(
        "/api/data/backup/import",
        json={"archive_b64": no_cred_b64, "password": "pw", "restore_credentials": True},
    )
    assert imp1.status_code == 200
    rep1 = imp1.json()["report"]
    assert rep1["source_plugins"]["added"] == 1
    assert rep1["source_plugin_configs"]["merged"] >= 2
    assert (plugins_dir / "p1.js").read_text(encoding="utf-8") == plugin_code
    cfg1 = source_runtime.get_plugin_config("p1")
    assert cfg1["enabled"] is False
    assert cfg1["proxy_url"] == "http://127.0.0.1:7891"
    assert cfg1["cookie"] == ""

    # Restore credential backup with restore_credentials=True -> cookie restored
    imp2 = client.post(
        "/api/data/backup/import",
        json={"archive_b64": with_cred_b64, "password": "pw", "restore_credentials": True},
    )
    assert imp2.status_code == 200
    assert source_runtime.get_plugin_config("p1")["cookie"] == "sid=topsecret"
