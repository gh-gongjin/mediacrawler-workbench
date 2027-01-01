# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from .audio_extract import router as audio_extract_router
from .briefing import router as briefing_router
from .cloud_protocol import router as cloud_protocol_router
from .companion import router as companion_router
from .content import router as content_router
from .content_favorites import router as content_favorites_router
from .crawler import router as crawler_router
from .creators import router as creators_router
from .data import router as data_router
from .discover import router as discover_router
from .ebooks import router as ebooks_router
from .engines import router as engines_router
from .extension import router as extension_router
from .gallery import router as gallery_router
from .highlights import router as highlights_router
from .image_maker import router as image_maker_router
from .library import router as library_router
from .knowledge import router as knowledge_router
from .link_download import router as link_download_router
from .live import router as live_router
from .mcp import mcp_http_router, router as mcp_router
from .media_outputs import router as media_outputs_router
from .model_settings import router as model_settings_router
from .music import router as music_router
from .notifications import router as notifications_router
from .obs import router as obs_router
from .openai_tts import router as openai_tts_router
from .pan import router as pan_router
from .platform_auth import router as platform_auth_router
from .publish import router as publish_router
from .semantic import router as semantic_router
from .source_plugins import router as source_plugins_router
from .subtitle import router as subtitle_router
from .summary import router as summary_router
from .system_ops import router as system_ops_router
from .tag_filter import router as tag_filter_router
from .text_extract import router as text_extract_router
from .tracking import router as tracking_router
from .tts import router as tts_router
from .video_compose import router as video_compose_router
from .video_site import router as video_site_router
from .watermark import router as watermark_router
from .websocket import router as websocket_router
from .wordcloud import router as wordcloud_router
from .workflows import router as workflows_router
from .youtube_insights import router as youtube_insights_router

__all__ = [
    "audio_extract_router",
    "briefing_router",
    "cloud_protocol_router",
    "companion_router",
    "content_favorites_router",
    "content_router",
    "crawler_router",
    "creators_router",
    "data_router",
    "discover_router",
    "ebooks_router",
    "engines_router",
    "extension_router",
    "gallery_router",
    "highlights_router",
    "image_maker_router",
    "library_router",
    "knowledge_router",
    "link_download_router",
    "live_router",
    "mcp_http_router",
    "mcp_router",
    "media_outputs_router",
    "model_settings_router",
    "music_router",
    "notifications_router",
    "obs_router",
    "openai_tts_router",
    "pan_router",
    "platform_auth_router",
    "publish_router",
    "semantic_router",
    "source_plugins_router",
    "subtitle_router",
    "summary_router",
    "system_ops_router",
    "tag_filter_router",
    "text_extract_router",
    "tracking_router",
    "tts_router",
    "video_compose_router",
    "video_site_router",
    "watermark_router",
    "websocket_router",
    "wordcloud_router",
    "workflows_router",
    "youtube_insights_router",
]
