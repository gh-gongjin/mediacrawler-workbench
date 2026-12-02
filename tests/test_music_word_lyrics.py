# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2-c1 统一歌词 sidecar：LRC 解析、三轨合并、逐字能力、回落与索引隔离。

**不编造逐字时间**：三个平台在匿名权限下都拿不到 word-level 时间戳
（网易云 yrc / QQ qrc 实测返回空），所以普通 LRC 的 words[] 恒为空，
只有源数据自带增强逐字标记时才填。测试把这条当硬约束。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.routers import music as music_routes
from music import lyrics as lyrics_lib
from music.service import MusicManager
from music.types import MusicError

PLAIN_LRC = """[ti:晴天]
[ar:周杰伦]
[offset:0]
[00:15.69]今天我 寒夜里看雪飘过
[00:25.11]怀着冷却了的心窝漂远方
"""

WORD_LRC = """[00:10.00]今[00:10.30]天[00:10.62]我[00:10.95] 寒[00:11.20]夜
[00:12.00]怀[00:12.40]着
"""

TRANS_LRC = "[00:15.69]Today I watched snow drift in the cold night\n"
ROMA_LRC = "[00:15.69]gam tin o hon yei lei hon sv piu guo\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "data_home"
    folder = root / "data" / "downloads" / paths.MUSIC_DIR_NAME / "QQ音乐" / "周杰伦"
    folder.mkdir(parents=True)
    (root / ".runtime").mkdir()
    monkeypatch.setattr(paths, "DATA_HOME", root)
    monkeypatch.setattr(paths, "DATA_DIR", root / "data")
    monkeypatch.setattr(paths, "DOWNLOADS_DIR", root / "data" / "downloads")
    monkeypatch.setattr(paths, "RUNTIME_DIR", root / ".runtime")
    return root, folder


def make_track(folder: Path, *, stem="晴天", lrc=PLAIN_LRC, meta=True):
    audio = folder / f"{stem}.mp3"
    audio.write_bytes(b"fake-audio")
    if lrc is not None:
        audio.with_suffix(".lrc").write_text(lrc, encoding="utf-8")
    if meta:
        (folder / f"{stem}.json").write_text(
            json.dumps({"platform": "qq", "title": stem, "artist": "周杰伦"}),
            encoding="utf-8",
        )
    return audio


def rel(audio: Path, root: Path) -> str:
    return str(audio.resolve().relative_to(root.resolve()))


def manager_without_index() -> MusicManager:
    obj = object.__new__(MusicManager)
    obj._index = None
    obj._jobs = {}
    return obj


# ---------------------------------------------------------------- LRC 解析


def test_parse_plain_lrc_returns_sorted_lines():
    lines = lyrics_lib.parse_lines(PLAIN_LRC)
    assert [line["text"] for line in lines] == [
        "今天我 寒夜里看雪飘过",
        "怀着冷却了的心窝漂远方",
    ]
    assert lines[0]["t"] == pytest.approx(15.69)
    assert lines[1]["t"] == pytest.approx(25.11)


def test_plain_lrc_never_invents_word_timing():
    """匿名接口拿不到 word-level 数据，绝不能按字数均分猜时间。"""
    lines = lyrics_lib.parse_lines(PLAIN_LRC)
    assert all(line["words"] == [] for line in lines)
    doc = lyrics_lib.build_document(PLAIN_LRC)
    assert doc["has_word_timing"] is False
    assert all(line["words"] == [] for line in doc["lines"])


def test_parse_enhanced_word_lrc_fills_words():
    lines = lyrics_lib.parse_lines(WORD_LRC)
    assert lines[0]["text"] == "今天我 寒夜"
    assert [w["text"] for w in lines[0]["words"]] == ["今", "天", "我", " 寒", "夜"]
    assert lines[0]["words"][0]["t"] == pytest.approx(10.0)
    assert lines[0]["words"][2]["t"] == pytest.approx(10.62)
    doc = lyrics_lib.build_document(WORD_LRC)
    assert doc["has_word_timing"] is True


def test_parse_applies_offset_and_ignores_metadata():
    source = "[offset:500]\n[00:10.00]第一句\n"
    lines = lyrics_lib.parse_lines(source)
    assert len(lines) == 1
    assert lines[0]["t"] == pytest.approx(10.5)


def test_parse_multiple_timestamps_on_one_line():
    lines = lyrics_lib.parse_lines("[00:10.00][00:12.00]重复句\n")
    assert [line["t"] for line in lines] == [pytest.approx(10.0), pytest.approx(12.0)]
    assert all(line["text"] == "重复句" for line in lines)


def test_parse_drops_invalid_lines():
    source = "没有时间戳\n[bad]坏行\n[00:05.00]\n[00:06.00]正常\n"
    lines = lyrics_lib.parse_lines(source)
    assert [line["text"] for line in lines] == ["正常"]


def test_merge_aligns_trans_and_roma_by_time():
    doc = lyrics_lib.build_document(PLAIN_LRC, TRANS_LRC, ROMA_LRC)
    assert doc["lines"][0]["trans"] == "Today I watched snow drift in the cold night"
    assert doc["lines"][0]["roma"].startswith("gam tin o")
    assert doc["lines"][1]["trans"] == ""
    assert doc["lines"][1]["roma"] == ""


def test_build_document_shape_and_schema():
    doc = lyrics_lib.build_document(PLAIN_LRC)
    assert doc["schema_version"] == lyrics_lib.LYRICS_SCHEMA
    assert doc["source"] == "lrc"
    assert doc["has_word_timing"] is False
    assert set(doc["lines"][0]) == {"t", "text", "trans", "roma", "words"}


# ---------------------------------------------------------------- 落盘与自愈


def test_write_document_is_atomic_and_readable(tmp_path):
    path = tmp_path / "晴天.lyrics.json"
    doc = lyrics_lib.build_document(PLAIN_LRC)
    lyrics_lib.write_document(path, doc)
    assert path.is_file()
    assert not path.with_suffix(".tmp").exists()
    assert lyrics_lib.read_document(path) == doc


def test_read_document_rejects_bad_json_and_schema_drift(tmp_path):
    path = tmp_path / "晴天.lyrics.json"
    path.write_text("not-json", encoding="utf-8")
    assert lyrics_lib.read_document(path) is None
    # 带有效行的旧 schema 才测得出「是否真的校验版本号」
    drift = {
        "schema_version": "999",
        "source": "lrc",
        "has_word_timing": False,
        "lines": [{"t": 1.0, "text": "旧格式", "trans": "", "roma": "", "words": []}],
    }
    path.write_text(json.dumps(drift), encoding="utf-8")
    assert lyrics_lib.read_document(path) is None
    path.write_text(json.dumps({"schema_version": lyrics_lib.LYRICS_SCHEMA}), encoding="utf-8")
    assert lyrics_lib.read_document(path) is None


def test_read_document_skips_non_finite_timestamps(tmp_path):
    """坏文档里的 NaN / Infinity 不能混进逐字高亮，NaN 排序会打乱整行顺序。"""
    path = tmp_path / "晴天.lyrics.json"
    payload = {
        "schema_version": lyrics_lib.LYRICS_SCHEMA,
        "source": "lrc",
        "lines": [
            {"t": 1.0, "text": "有效", "words": [{"t": 1.0, "text": "有"}]},
            {"t": float("nan"), "text": "坏行", "words": []},
            {"t": float("inf"), "text": "坏行2", "words": []},
            {"t": 2.0, "text": "带坏字", "words": [{"t": float("nan"), "text": "坏"}]},
        ],
    }
    path.write_text(json.dumps(payload, allow_nan=True), encoding="utf-8")
    doc = lyrics_lib.read_document(path)
    assert doc is not None
    assert [line["t"] for line in doc["lines"]] == [1.0, 2.0]
    assert doc["lines"][0]["words"] == [{"t": 1.0, "text": "有"}]
    assert doc["lines"][1]["words"] == []


def test_write_sidecars_keeps_lrc_and_adds_document(home):
    _, folder = home
    lyrics_lib.write_sidecars(folder, "晴天", PLAIN_LRC, TRANS_LRC, ROMA_LRC)
    assert (folder / "晴天.lrc").read_text(encoding="utf-8") == PLAIN_LRC
    doc = lyrics_lib.read_document(folder / "晴天.lyrics.json")
    assert doc is not None
    assert doc["lines"][0]["trans"].startswith("Today")
    assert (folder / "晴天.lyrics.json.tmp").exists() is False


# ---------------------------------------------------------------- 读取契约


def test_read_lyrics_default_contract_is_unchanged(home):
    root, folder = home
    audio = make_track(folder)
    data = manager_without_index().read_lyrics(rel(audio, root))
    assert data == {"filename": "晴天.lrc", "content": PLAIN_LRC}


def test_read_lyrics_json_prefers_the_document(home):
    root, folder = home
    audio = make_track(folder)
    lyrics_lib.write_sidecars(folder, "晴天", WORD_LRC)
    data = manager_without_index().read_lyrics(rel(audio, root), format="json")
    assert data["format"] == "json"
    assert data["filename"] == "晴天.lyrics.json"
    assert data["has_word_timing"] is True
    assert data["lines"][0]["words"][0]["text"] == "今"
    assert data["content"] == WORD_LRC  # download 分支仍可用


def test_read_lyrics_json_falls_back_for_legacy_tracks(home):
    """只有老 .lrc 的历史成品也要能吃到新 UI，不落盘、不 404。"""
    root, folder = home
    audio = make_track(folder)
    assert not (folder / "晴天.lyrics.json").exists()
    data = manager_without_index().read_lyrics(rel(audio, root), format="json")
    assert data["format"] == "json"
    assert data["source"] == "lrc-fallback"
    assert data["filename"] == "晴天.lrc"
    assert len(data["lines"]) == 2
    assert data["has_word_timing"] is False


def test_read_lyrics_json_recovers_from_corrupt_document(home):
    root, folder = home
    audio = make_track(folder)
    (folder / "晴天.lyrics.json").write_text("broken", encoding="utf-8")
    data = manager_without_index().read_lyrics(rel(audio, root), format="json")
    assert data["source"] == "lrc-fallback"
    assert len(data["lines"]) == 2


def test_read_lyrics_requires_the_lrc_sidecar(home):
    root, folder = home
    audio = make_track(folder, lrc=None)
    lyrics_lib.write_sidecars(folder, "晴天", PLAIN_LRC)
    (folder / "晴天.lrc").unlink()
    with pytest.raises(MusicError) as caught:
        manager_without_index().read_lyrics(rel(audio, root), format="json")
    assert caught.value.status_code == 404


def test_read_lyrics_rejects_path_outside_music_dir(home):
    root, _ = home
    outside = root / "outside.mp3"
    outside.write_bytes(b"x")
    with pytest.raises(MusicError) as caught:
        manager_without_index().read_lyrics("outside.mp3", format="json")
    assert caught.value.status_code == 400


# ---------------------------------------------------------------- 曲库隔离


def test_library_ignores_the_new_lyrics_json_sidecar(home):
    """_iter_meta_records 原本 glob */*/*.json，新增 sidecar 不能被当成曲目元数据。"""
    _, folder = home
    make_track(folder)
    lyrics_lib.write_sidecars(folder, "晴天", PLAIN_LRC)
    # 诱饵：没有显式过滤时，扫描器会把 晴天.lyrics.json 当成元数据，
    # 配上同名音频就会凭空多出一条「晴天.lyrics」曲目
    (folder / "晴天.lyrics.mp3").write_bytes(b"decoy")
    library = manager_without_index().library()
    assert library["total"] == 1
    assert library["groups"][0]["tracks"][0]["title"] == "晴天"
    assert library["groups"][0]["tracks"][0]["has_lyrics"] is True


def test_library_has_lyrics_still_depends_only_on_lrc(home):
    _, folder = home
    make_track(folder, lrc=None)
    lyrics_lib.write_sidecars(folder, "晴天", PLAIN_LRC)
    (folder / "晴天.lrc").unlink()
    library = manager_without_index().library()
    assert library["total"] == 1
    assert library["groups"][0]["tracks"][0]["has_lyrics"] is False


# ---------------------------------------------------------------- 路由


@pytest.fixture
def client(home, monkeypatch):
    monkeypatch.setattr(music_routes, "music_manager", manager_without_index())
    return TestClient(app)


def test_lyrics_route_default_still_returns_lrc(client, home):
    root, folder = home
    audio = make_track(folder)
    response = client.get("/api/music/lyrics", params={"path": rel(audio, root)})
    assert response.status_code == 200
    assert response.json() == {"filename": "晴天.lrc", "content": PLAIN_LRC}


def test_lyrics_route_returns_document_with_format_json(client, home):
    root, folder = home
    audio = make_track(folder)
    lyrics_lib.write_sidecars(folder, "晴天", WORD_LRC)
    response = client.get(
        "/api/music/lyrics", params={"path": rel(audio, root), "format": "json"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["has_word_timing"] is True
    assert body["lines"][0]["words"][1]["text"] == "天"


def test_lyrics_download_still_serves_lrc_attachment(client, home):
    root, folder = home
    audio = make_track(folder)
    response = client.get(
        "/api/music/lyrics", params={"path": rel(audio, root), "download": True}
    )
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert response.text == PLAIN_LRC


# ---------------------------------------------------------------- 译文 / 罗马音数据源


def test_netease_attaches_trans_and_roma_but_never_invents_words(monkeypatch):
    from music.providers.netease import LYRIC_URL, NeteaseProvider

    provider = object.__new__(NeteaseProvider)

    async def fake_get_json(url, *, params=None, with_cookie=True):
        assert url == LYRIC_URL
        assert params["id"] == "185809"
        return {
            "tlyric": {"lyric": TRANS_LRC},
            "romalrc": {"lyric": ROMA_LRC},
            "yrc": {"lyric": ""},
        }

    monkeypatch.setattr(provider, "_get_json", fake_get_json)
    result = {"lyrics": PLAIN_LRC}
    asyncio.run(provider._attach_lyric_extras(result, {"songmid": "185809"}))
    assert result["lyrics_trans"] == TRANS_LRC
    assert result["lyrics_roma"] == ROMA_LRC
    assert "lyrics_words" not in result  # 匿名 yrc 为空，不编造逐字时间
    doc = lyrics_lib.build_document(
        result["lyrics"], result["lyrics_trans"], result["lyrics_roma"]
    )
    assert doc["has_word_timing"] is False
    assert doc["lines"][0]["roma"].startswith("gam tin o")


def test_netease_lyric_extras_failure_does_not_break_download(monkeypatch):
    from music.providers.netease import NeteaseProvider

    provider = object.__new__(NeteaseProvider)

    async def fake_get_json(url, *, params=None, with_cookie=True):
        raise MusicError("网易云音乐接口请求失败", status_code=502)

    monkeypatch.setattr(provider, "_get_json", fake_get_json)
    result = {"lyrics": PLAIN_LRC, "path": "somewhere.mp3"}
    asyncio.run(provider._attach_lyric_extras(result, {"songmid": "185809"}))
    assert result == {"lyrics": PLAIN_LRC, "path": "somewhere.mp3"}
