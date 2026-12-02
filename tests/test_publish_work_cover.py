# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布页缩略图必须和素材库用同一张封面。

``works.py`` 已经按素材库的封面给出 ``cover``（下载素材是
``/api/download/cover/{id}``，采集素材是 ``/api/data/thumb/...``）；
发布页只拿 ``/api/publish/works/thumb``（现抽视频帧）就会出现「同一个视频
素材库是海报、发布页是片头帧」。
"""

from __future__ import annotations

from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "webui/src/components/publish/PublishPage.tsx"


def test_publish_thumbnails_prefer_library_cover():
    source = PAGE.read_text(encoding="utf-8")
    assert "src={work.cover || publishApi.thumbUrl(work.id)}" in source
    assert "src={current.cover || publishApi.thumbUrl(current.id)}" in source


def test_no_publish_thumbnail_ignores_cover():
    source = PAGE.read_text(encoding="utf-8")
    assert "src={publishApi.thumbUrl(work.id)}" not in source
    assert "src={publishApi.thumbUrl(current.id)}" not in source
