# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

from __future__ import annotations


import sys
import re
from enum import Enum
from types import SimpleNamespace
from typing import Iterable, Optional, Sequence, Type, TypeVar

import typer
from typing_extensions import Annotated

import config
from paths import DATA_DIR
from tools.utils import str2bool


EnumT = TypeVar("EnumT", bound=Enum)


class PlatformEnum(str, Enum):
    """Supported media platform enumeration"""

    XHS = "xhs"
    DOUYIN = "dy"
    TOUTIAO = "tt"
    KUAISHOU = "ks"
    BILIBILI = "bili"
    WEIBO = "wb"
    TIEBA = "tieba"
    ZHIHU = "zhihu"
    YOUTUBE = "yt"
    REDDIT = "rdt"
    BLUESKY = "bsy"
    DEVTO = "dvt"
    MASTODON = "mst"
    FEED = "feed"
    INSTAGRAM = "ig"
    X = "x"
    TIKTOK = "tk"
    FACEBOOK = "fb"


class LoginTypeEnum(str, Enum):
    """Login type enumeration"""

    QRCODE = "qrcode"
    PHONE = "phone"
    COOKIE = "cookie"


class CrawlerTypeEnum(str, Enum):
    """Crawler type enumeration"""

    SEARCH = "search"
    DETAIL = "detail"
    CREATOR = "creator"
    HOME_FEED = "homefeed"


class SaveDataOptionEnum(str, Enum):
    """Data save option enumeration"""

    CSV = "csv"
    DB = "db"
    JSON = "json"
    JSONL = "jsonl"
    SQLITE = "sqlite"
    MONGODB = "mongodb"
    EXCEL = "excel"
    POSTGRES = "postgres"


class InitDbOptionEnum(str, Enum):
    """Database initialization option"""

    SQLITE = "sqlite"
    MYSQL = "mysql"
    POSTGRES = "postgres"


def _to_bool(value: bool | str) -> bool:
    if isinstance(value, bool):
        return value
    return str2bool(value)


def _coerce_enum(
    enum_cls: Type[EnumT],
    value: EnumT | str,
    default: EnumT,
) -> EnumT:
    """Safely convert a raw config value to an enum member."""

    if isinstance(value, enum_cls):
        return value

    try:
        return enum_cls(value)
    except ValueError:
        typer.secho(
            f"⚠️ Config value '{value}' is not within the supported range of {enum_cls.__name__}, falling back to default value '{default.value}'.",
            fg=typer.colors.YELLOW,
        )
        return default


def _normalize_argv(argv: Optional[Sequence[str]]) -> Iterable[str]:
    if argv is None:
        return list(sys.argv[1:])
    return list(argv)


def _inject_init_db_default(args: Sequence[str]) -> list[str]:
    """Ensure bare --init_db defaults to sqlite for backward compatibility."""

    normalized: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        normalized.append(arg)

        if arg == "--init_db":
            next_arg = args[i + 1] if i + 1 < len(args) else None
            if not next_arg or next_arg.startswith("-"):
                normalized.append(InitDbOptionEnum.SQLITE.value)
        i += 1

    return normalized


def _normalize_tieba_note_id(value: str) -> str:
    """Accept a raw Tieba thread id or a /p/<id> URL."""
    value = value.strip()
    match = re.search(r"/p/(\d+)", value)
    return match.group(1) if match else value


def _normalize_tieba_creator_url(value: str) -> str:
    """Accept a Tieba creator homepage URL or a portrait id."""
    value = value.strip()
    if value.startswith("http://") or value.startswith("https://"):
        return value
    return f"https://tieba.baidu.com/home/main?id={value}"


async def parse_cmd(argv: Optional[Sequence[str]] = None):
    """Parse command line arguments using Typer."""

    app = typer.Typer(add_completion=False)

    @app.callback(invoke_without_command=True)
    def main(
        platform: Annotated[
            PlatformEnum,
            typer.Option(
                "--platform",
                help="Media platform selection (xhs=XiaoHongShu | dy=Douyin | tt=Toutiao | ks=Kuaishou | bili=Bilibili | wb=Weibo | tieba=Baidu Tieba | zhihu=Zhihu | yt=YouTube | rdt=Reddit | bsy=Bluesky | dvt=Dev.to | mst=Mastodon | feed=RSS | ig=Instagram | x=X (Twitter) | tk=TikTok | fb=Facebook))",
                rich_help_panel="Basic Configuration",
            ),
        ] = _coerce_enum(PlatformEnum, config.PLATFORM, PlatformEnum.XHS),
        lt: Annotated[
            LoginTypeEnum,
            typer.Option(
                "--lt",
                help="Login type (qrcode=QR Code | phone=Phone | cookie=Cookie)",
                rich_help_panel="Account Configuration",
            ),
        ] = _coerce_enum(LoginTypeEnum, config.LOGIN_TYPE, LoginTypeEnum.QRCODE),
        crawler_type: Annotated[
            CrawlerTypeEnum,
            typer.Option(
                "--type",
                help="Crawler type (search=Search | detail=Detail | creator=Creator | homefeed=Home feed)",
                rich_help_panel="Basic Configuration",
            ),
        ] = _coerce_enum(CrawlerTypeEnum, config.CRAWLER_TYPE, CrawlerTypeEnum.SEARCH),
        start: Annotated[
            int,
            typer.Option(
                "--start",
                help="Starting page number",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.START_PAGE,
        resume_page: Annotated[
            int,
            typer.Option(
                "--resume_page",
                help="Resume a search crawl at this page (0 = start over)",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.RESUME_PAGE,
        resume_keyword_index: Annotated[
            int,
            typer.Option(
                "--resume_keyword_index",
                help="Skip this many leading keywords when resuming a search crawl (0 = start from the first)",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.RESUME_KEYWORD_INDEX,
        resume_detail_ids: Annotated[
            str,
            typer.Option(
                "--resume_detail_ids",
                help="Work IDs already processed by an interrupted detail crawl, comma-separated",
                rich_help_panel="Basic Configuration",
            ),
        ] = "",
        account_id: Annotated[
            str,
            typer.Option(
                "--account_id",
                help="Saved platform account ID to crawl with (empty = platform default)",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.ACCOUNT_ID,
        keywords: Annotated[
            str,
            typer.Option(
                "--keywords",
                help="Enter keywords, multiple keywords separated by commas",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.KEYWORDS,
        get_comment: Annotated[
            str,
            typer.Option(
                "--get_comment",
                help="Whether to crawl first-level comments, supports yes/true/t/y/1 or no/false/f/n/0",
                rich_help_panel="Comment Configuration",
                show_default=True,
            ),
        ] = str(config.ENABLE_GET_COMMENTS),
        get_sub_comment: Annotated[
            str,
            typer.Option(
                "--get_sub_comment",
                help="Whether to crawl second-level comments, supports yes/true/t/y/1 or no/false/f/n/0",
                rich_help_panel="Comment Configuration",
                show_default=True,
            ),
        ] = str(config.ENABLE_GET_SUB_COMMENTS),
        get_media: Annotated[
            str,
            typer.Option(
                "--get_media",
                help="Whether to download media files (cover/video/images of the post), supports yes/true/t/y/1 or no/false/f/n/0 (xhs/dy/ks/bili/wb/yt)",
                rich_help_panel="Storage Configuration",
                show_default=True,
            ),
        ] = str(config.ENABLE_GET_MEDIA),
        subtitle_langs: Annotated[
            str,
            typer.Option(
                "--subtitle_langs",
                help="YouTube only: download platform subtitles for these language families, comma separated (zh,en,ko,ja). Empty disables subtitle download",
                rich_help_panel="Storage Configuration",
                show_default=True,
            ),
        ] = str(config.SUBTITLE_LANGS),
        headless: Annotated[
            str,
            typer.Option(
                "--headless",
                help="Whether to enable headless mode (applies to both Playwright and CDP), supports yes/true/t/y/1 or no/false/f/n/0",
                rich_help_panel="Runtime Configuration",
                show_default=True,
            ),
        ] = str(config.HEADLESS),
        save_data_option: Annotated[
            SaveDataOptionEnum,
            typer.Option(
                "--save_data_option",
                help="Data save option (csv=CSV file | db=MySQL database | json=JSON file | jsonl=JSONL file | sqlite=SQLite database | mongodb=MongoDB database | excel=Excel file | postgres=PostgreSQL database)",
                rich_help_panel="Storage Configuration",
            ),
        ] = _coerce_enum(
            SaveDataOptionEnum, config.SAVE_DATA_OPTION, SaveDataOptionEnum.JSONL
        ),
        init_db: Annotated[
            Optional[InitDbOptionEnum],
            typer.Option(
                "--init_db",
                help="Initialize database table structure (sqlite | mysql | postgres)",
                rich_help_panel="Storage Configuration",
            ),
        ] = None,
        cookies: Annotated[
            str,
            typer.Option(
                "--cookies",
                help="Cookie value used for Cookie login method",
                rich_help_panel="Account Configuration",
            ),
        ] = config.COOKIES,
        specified_id: Annotated[
            str,
            typer.Option(
                "--specified_id",
                help="Post/video ID list in detail mode, multiple IDs separated by commas (supports full URL or ID)",
                rich_help_panel="Basic Configuration",
            ),
        ] = "",
        preview_only: Annotated[
            str,
            typer.Option(
                "--preview_only",
                help="Preview mode (homefeed/search): only dump the candidate list to --homefeed_preview_path (no store/download/comments), supports yes/true/t/y/1 or no/false/f/n/0",
                rich_help_panel="Basic Configuration",
                show_default=True,
            ),
        ] = str(config.PREVIEW_ONLY),
        homefeed_preview_path: Annotated[
            str,
            typer.Option(
                "--homefeed_preview_path",
                help="Candidate JSON path used when --preview_only is on",
                rich_help_panel="Storage Configuration",
            ),
        ] = config.HOMEFEED_PREVIEW_PATH,
        creator_id: Annotated[
            str,
            typer.Option(
                "--creator_id",
                help="Creator ID list in creator mode, multiple IDs separated by commas (supports full URL or ID)",
                rich_help_panel="Basic Configuration",
            ),
        ] = "",
        max_comments_count_singlenotes: Annotated[
            int,
            typer.Option(
                "--max_comments_count_singlenotes",
                help="Maximum number of first-level comments to crawl per post/video",
                rich_help_panel="Comment Configuration",
            ),
        ] = config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES,
        crawler_max_notes_count: Annotated[
            int,
            typer.Option(
                "--crawler_max_notes_count",
                help="Maximum number of videos/posts to crawl",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.CRAWLER_MAX_NOTES_COUNT,
        creator_scope: Annotated[
            str,
            typer.Option(
                "--creator_scope",
                help="Creator content scope (latest = newest N | all = every item | since = published after --creator_since_date)",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.CRAWLER_CREATOR_SCOPE,
        creator_since_date: Annotated[
            str,
            typer.Option(
                "--creator_since_date",
                help="Local cutoff date (YYYY-MM-DD) used when --creator_scope since",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.CRAWLER_CREATOR_SINCE_DATE,
        creator_resume: Annotated[
            str,
            typer.Option(
                "--creator_resume",
                help="Resume creator crawl from a local point (newer = after --creator_boundary | older = before it)",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.CRAWLER_CREATOR_RESUME,
        creator_boundary: Annotated[
            int,
            typer.Option(
                "--creator_boundary",
                help="Exclusive epoch-second boundary used by --creator_resume",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.CRAWLER_CREATOR_BOUNDARY,
        creator_boundary_id: Annotated[
            str,
            typer.Option(
                "--creator_boundary_id",
                help="Aweme ID at the boundary second, excluded from both directions",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.CRAWLER_CREATOR_BOUNDARY_ID,
        creator_skip_ids: Annotated[
            str,
            typer.Option(
                "--creator_skip_ids",
                help="JSON file listing aweme IDs already collected locally; those works are skipped",
                rich_help_panel="Basic Configuration",
            ),
        ] = config.CRAWLER_CREATOR_SKIP_IDS_PATH,
        max_concurrency_num: Annotated[
            int,
            typer.Option(
                "--max_concurrency_num",
                help="Maximum number of concurrent crawlers",
                rich_help_panel="Performance Configuration",
            ),
        ] = config.MAX_CONCURRENCY_NUM,
        save_data_path: Annotated[
            str,
            typer.Option(
                "--save_data_path",
                help="Data save path, default is empty and will save to data folder",
                rich_help_panel="Storage Configuration",
            ),
        ] = config.SAVE_DATA_PATH,
        enable_ip_proxy: Annotated[
            str,
            typer.Option(
                "--enable_ip_proxy",
                help="Whether to enable IP proxy, supports yes/true/t/y/1 or no/false/f/n/0",
                rich_help_panel="Proxy Configuration",
                show_default=True,
            ),
        ] = str(config.ENABLE_IP_PROXY),
        ip_proxy_pool_count: Annotated[
            int,
            typer.Option(
                "--ip_proxy_pool_count",
                help="IP proxy pool count",
                rich_help_panel="Proxy Configuration",
            ),
        ] = config.IP_PROXY_POOL_COUNT,
        ip_proxy_provider_name: Annotated[
            str,
            typer.Option(
                "--ip_proxy_provider_name",
                help="IP proxy provider name (kuaidaili | wandouhttp | static)",
                rich_help_panel="Proxy Configuration",
            ),
        ] = config.IP_PROXY_PROVIDER_NAME,
        static_proxy_url: Annotated[
            str,
            typer.Option(
                "--static_proxy_url",
                help="Static proxy URL, for example http://user:password@host:port",
                rich_help_panel="Proxy Configuration",
            ),
        ] = config.STATIC_PROXY_URL,
    ) -> SimpleNamespace:
        """MediaCrawler Workbench 命令行入口"""

        enable_comment = _to_bool(get_comment)
        enable_sub_comment = _to_bool(get_sub_comment)
        enable_media = _to_bool(get_media)
        enable_headless = _to_bool(headless)
        enable_ip_proxy_value = _to_bool(enable_ip_proxy)
        init_db_value = init_db.value if init_db else None

        # Parse specified_id and creator_id into lists
        specified_id_list = [id.strip() for id in re.split(r"[,\n]+", specified_id) if id.strip()] if specified_id else []
        creator_id_list = [id.strip() for id in re.split(r"[,\n]+", creator_id) if id.strip()] if creator_id else []

        # override global config
        config.PLATFORM = platform.value
        config.LOGIN_TYPE = lt.value
        config.CRAWLER_TYPE = crawler_type.value
        config.START_PAGE = start
        config.RESUME_PAGE = max(0, int(resume_page or 0))
        config.RESUME_KEYWORD_INDEX = max(0, int(resume_keyword_index or 0))
        config.RESUME_DETAIL_IDS = [
            item.strip()
            for item in re.split(r"[,\n]+", resume_detail_ids or "")
            if item.strip()
        ]
        config.ACCOUNT_ID = str(account_id or "").strip()
        config.KEYWORDS = keywords
        config.ENABLE_GET_COMMENTS = enable_comment
        config.ENABLE_GET_SUB_COMMENTS = enable_sub_comment
        config.ENABLE_GET_MEDIA = enable_media
        config.SUBTITLE_LANGS = str(subtitle_langs or "").strip()
        config.HEADLESS = enable_headless
        config.CDP_HEADLESS = enable_headless
        config.SAVE_DATA_OPTION = save_data_option.value
        config.PREVIEW_ONLY = _to_bool(preview_only)
        config.HOMEFEED_PREVIEW_PATH = str(homefeed_preview_path or "").strip()
        config.COOKIES = cookies
        config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES = max_comments_count_singlenotes
        config.CRAWLER_MAX_NOTES_COUNT = crawler_max_notes_count
        config.CRAWLER_CREATOR_SCOPE = creator_scope
        config.CRAWLER_CREATOR_SINCE_DATE = creator_since_date
        config.CRAWLER_CREATOR_RESUME = creator_resume
        config.CRAWLER_CREATOR_BOUNDARY = creator_boundary
        config.CRAWLER_CREATOR_BOUNDARY_ID = creator_boundary_id
        config.CRAWLER_CREATOR_SKIP_IDS_PATH = creator_skip_ids
        config.MAX_CONCURRENCY_NUM = max_concurrency_num
        config.SAVE_DATA_PATH = save_data_path or str(DATA_DIR)
        config.ENABLE_IP_PROXY = enable_ip_proxy_value
        config.IP_PROXY_POOL_COUNT = ip_proxy_pool_count
        config.IP_PROXY_PROVIDER_NAME = ip_proxy_provider_name
        config.STATIC_PROXY_URL = static_proxy_url

        # Set platform-specific ID lists for detail/creator mode
        if specified_id_list:
            if platform == PlatformEnum.XHS:
                config.XHS_SPECIFIED_NOTE_URL_LIST = specified_id_list
            elif platform == PlatformEnum.BILIBILI:
                config.BILI_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.DOUYIN:
                config.DY_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.TOUTIAO:
                config.TOUTIAO_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.WEIBO:
                config.WEIBO_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.KUAISHOU:
                config.KS_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.TIEBA:
                config.TIEBA_SPECIFIED_ID_LIST = [
                    _normalize_tieba_note_id(item) for item in specified_id_list
                ]
            elif platform == PlatformEnum.ZHIHU:
                config.ZHIHU_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.YOUTUBE:
                config.YT_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.REDDIT:
                config.REDDIT_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.BLUESKY:
                config.BLUESKY_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.DEVTO:
                config.DEVTO_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.MASTODON:
                config.MASTODON_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.FEED:
                config.FEED_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.INSTAGRAM:
                config.INSTAGRAM_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.X:
                config.X_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.TIKTOK:
                config.TIKTOK_SPECIFIED_ID_LIST = specified_id_list
            elif platform == PlatformEnum.FACEBOOK:
                config.FACEBOOK_SPECIFIED_ID_LIST = specified_id_list

        if creator_id_list:
            if platform == PlatformEnum.XHS:
                config.XHS_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.BILIBILI:
                config.BILI_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.DOUYIN:
                config.DY_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.TOUTIAO:
                config.TOUTIAO_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.WEIBO:
                config.WEIBO_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.KUAISHOU:
                config.KS_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.TIEBA:
                config.TIEBA_CREATOR_URL_LIST = [
                    _normalize_tieba_creator_url(item) for item in creator_id_list
                ]
            elif platform == PlatformEnum.YOUTUBE:
                config.YT_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.REDDIT:
                config.REDDIT_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.BLUESKY:
                config.BLUESKY_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.DEVTO:
                config.DEVTO_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.MASTODON:
                config.MASTODON_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.FEED:
                config.FEED_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.INSTAGRAM:
                config.INSTAGRAM_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.X:
                config.X_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.TIKTOK:
                config.TIKTOK_CREATOR_ID_LIST = creator_id_list
            elif platform == PlatformEnum.FACEBOOK:
                config.FACEBOOK_CREATOR_ID_LIST = creator_id_list

        return SimpleNamespace(
            platform=config.PLATFORM,
            lt=config.LOGIN_TYPE,
            type=config.CRAWLER_TYPE,
            start=config.START_PAGE,
            keywords=config.KEYWORDS,
            get_comment=config.ENABLE_GET_COMMENTS,
            get_sub_comment=config.ENABLE_GET_SUB_COMMENTS,
            get_media=config.ENABLE_GET_MEDIA,
            headless=config.HEADLESS,
            save_data_option=config.SAVE_DATA_OPTION,
            init_db=init_db_value,
            cookies=config.COOKIES,
            specified_id=specified_id,
            creator_id=creator_id,
        )

    command = typer.main.get_command(app)

    cli_args = _normalize_argv(argv)
    cli_args = _inject_init_db_default(cli_args)

    try:
        result = command.main(args=cli_args, standalone_mode=False)
        if isinstance(result, int):  # help/options handled by Typer; propagate exit code
            raise SystemExit(result)
        return result
    except typer.Exit as exc:  # pragma: no cover - CLI exit paths
        raise SystemExit(exc.exit_code) from exc
