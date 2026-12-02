# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""MSE 播放页要能从页面源码里找回主清单，且长连接 JSON 不许把嗅探拖死。

现场：``dsdj.ai`` 播放页的 ``<video>`` 是 ``blob:``（MSE），播放器只拉
``.ts`` 分片、从不请求 ``master.m3u8``；主清单地址只内嵌在 HTML / RSC 载荷里。
同时页面里有一条不结束的 JSON 流，``_collect_json_media`` 无上限地
``await response.text()`` 会一直挂着，整次嗅探 75 秒后报「页面加载时间过长」。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from api.services import link_download as ld

SOURCE_PATH = (
    Path(__file__).resolve().parents[1] / "server" / "api" / "services" / "link_download.py"
)
SOURCE = SOURCE_PATH.read_text(encoding="utf-8")

MASTER = (
    "https://media.example.com/media/v2/g/grant/p/46233726/master.m3u8"
    "?media_grant=pg2.tok.en"
)
VARIANT = (
    "https://media.example.com/media/v2/g/grant/p/46233726/variants/480p_low.m3u8"
    "?media_grant=pg2.tok.en"
)


def test_extracts_escaped_playlist_from_page_payload() -> None:
    html = (
        '{"manifest_url":"https:\\/\\/media.example.com\\/media\\/v2\\/g\\/grant\\/'
        'p\\/46233726\\/master.m3u8?media_grant=pg2.tok.en\\u0026source=1"}'
    )
    assert ld._m3u8_urls_in_text(html) == [MASTER + "&source=1"]


def test_unescapes_html_entities_and_dedupes() -> None:
    html = (
        f'<meta content="{MASTER}&amp;x=1"><meta content="{MASTER}&amp;x=1">'
        f'<meta content="{VARIANT}">'
    )
    assert ld._m3u8_urls_in_text(html) == [MASTER + "&x=1", VARIANT]


def test_ignores_pages_without_playlist_and_caps_candidates() -> None:
    assert ld._m3u8_urls_in_text("") == []
    assert ld._m3u8_urls_in_text("https://cdn.example.com/a.mp4") == []
    html = "".join(
        f"https://media.example.com/p/{index}/master.m3u8 "
        for index in range(6)
    )
    assert len(ld._m3u8_urls_in_text(html)) == 3


@pytest.mark.parametrize(
    "url,headers",
    [
        ("https://media.example.com/a/segment_00001.ts", {}),
        ("https://media.example.com/a/segment_00001.ts", {"content-type": "video/mp2t"}),
        ("https://media.example.com/a/seg.m4s", {"content-type": "video/iso.segment"}),
    ],
)
def test_hls_segments_are_not_offered_as_direct_files(
    url: str, headers: dict
) -> None:
    assert ld._classify_response(url, headers, "media") is None


def test_real_mp4_still_classified_as_direct() -> None:
    assert ld._classify_response(
        "https://cdn.example.com/a.mp4", {"content-type": "video/mp4"}, "media"
    ) == {"kind": "direct", "size": None}


class _HangingResponse:
    headers = {"content-type": "application/json"}

    async def text(self) -> str:
        await asyncio.sleep(30)
        return "{}"


class _StreamResponse:
    headers = {"content-type": "text/event-stream"}

    def __init__(self) -> None:
        self.read = False

    async def text(self) -> str:
        self.read = True
        return "data: {}\n\n"


def test_json_body_read_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ld, "JSON_BODY_TIMEOUT", 0.05)
    out: list = []
    asyncio.run(asyncio.wait_for(ld._collect_json_media(_HangingResponse(), out, {}), 5))
    assert out == []


def test_event_stream_is_skipped_without_reading() -> None:
    response = _StreamResponse()
    out: list = []
    asyncio.run(ld._collect_json_media(response, out, {}))
    assert response.read is False
    assert out == []


def test_source_guards_are_wired_in() -> None:
    assert "await asyncio.wait_for(response.text(), timeout=JSON_BODY_TIMEOUT)" in SOURCE
    assert "JSON_BODY_TIMEOUT = 6" in SOURCE and "JSON_GATHER_TIMEOUT = 10" in SOURCE
    assert "timeout=JSON_GATHER_TIMEOUT" in SOURCE, "JSON 汇总必须限时"
    assert "_m3u8_urls_in_text(html_text)" in SOURCE, "capture 要扫页面源码补清单"
    assert 'if "#EXTM3U" not in playlist:' in SOURCE, "内嵌清单必须验过再收"
    assert "played_refs" in SOURCE and "_playlist_matches(" in SOURCE, (
        "内嵌清单要按播放器实际剧集过滤，别把推荐位当成当前这集"
    )
    assert "_finalize_hls_variants(" in SOURCE, "主清单变体要按真实 rendition 去重"
    assert "_is_generic_stem(" in SOURCE, "清晰度文件名不能当作品名"


EPISODE = "55077289-033b-4dbc-9d6f-2e5cf5f4805d"
OTHER = "552d6682-1db4-4efd-acb2-7a22ef33f02b"


def test_episode_refs_cover_segments_keys_and_playback_paths() -> None:
    text = (
        f"/media/v2/free/e/{EPISODE}/r/x/a/y/f/hls_aes128_ts_v1/n/480p_low/o/segment_0.ts "
        f"/media/v2/g/g/p/46233726/objects/e/{EPISODE.upper()}/r/x/k.key "
        f"/api/v1/playback/g/episodes/{EPISODE}/master.m3u8?inline=1 "
        f"/api/v1/playback/g/episodes/{OTHER}/master.m3u8"
    )
    assert ld._episode_refs(text) == [EPISODE, OTHER]


def test_episode_refs_dedupes_and_ignores_non_uuid_paths() -> None:
    assert ld._episode_refs(f"/e/{EPISODE}/ /e/{EPISODE}/ /e/short/") == [EPISODE]
    assert ld._episode_refs("") == []


def test_first_media_segment_skips_playlist_directives() -> None:
    playlist = (
        "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"/k.key\"\n"
        f"/media/v2/free/e/{EPISODE}/n/480p_low/segment_00000.ts?g=1\n"
        "/media/v2/free/e/x/n/480p_low/segment_00001.ts\n"
    )
    assert ld._first_media_segment(playlist).startswith("/media/v2/free/e/")
    assert ld._first_media_segment("#EXTM3U\n") == ""


def test_rendition_height_comes_from_segment_path_not_file_name() -> None:
    segment = (
        f"/media/v2/free/e/{EPISODE}/r/x/a/y/f/hls_aes128_ts_v1/n/480p_low/"
        "o/480p_low/segment_00000.ts?route_scope=1"
    )
    path, height = ld._rendition_of_segment(segment)
    assert height == 480 and path.endswith("segment_00000.ts")
    # 变体文件名里的 1080p 不是分片目录，不能当成实际清晰度
    assert ld._rendition_of_segment(
        "https://cdn.example.com/p/x/variants/1080p.m3u8?g=1"
    ) == ("/p/x/variants/1080p.m3u8", None)
    assert ld._rendition_of_segment("") == ("", None)


def test_master_items_prefers_corrected_display_name() -> None:
    items = ld._master_items(
        [
            {
                "height": 480,
                "bandwidth": 4055168,
                "url": "https://cdn.example.com/variants/1080p.m3u8?g=1",
                "name": "480p.m3u8",
            }
        ]
    )
    assert items[0].name == "480p.m3u8"
    assert items[0].label == "480p · HLS"


def test_quality_stems_are_not_used_as_work_title() -> None:
    assert ld._is_generic_stem("1080p") is True
    assert ld._is_generic_stem("480p_low") is True
    assert ld._is_generic_stem("master") is True
    assert ld._is_generic_stem("为母则淫-第2集") is False
