# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# Basic configuration
import os

PLATFORM = "xhs"  # Platform, xhs | dy | ks | bili | wb | tieba | zhihu

# 是否使用海外版小红书 (rednote.com)
# 开启后 API 走 webapi.rednote.com，cookie 域使用 .rednote.com
XHS_INTERNATIONAL = False

KEYWORDS = "编程副业,编程兼职"  # Keyword search configuration, separated by English commas
LOGIN_TYPE = "qrcode"  # qrcode or phone or cookie
COOKIES = ""
CRAWLER_TYPE = (
    "search"  # Crawling type, search (keyword search) | detail (post details) | creator (creator homepage data) | homefeed (logged-in home recommendation feed)
)
# Whether to enable IP proxy
ENABLE_IP_PROXY = False

# Number of proxy IP pools
IP_PROXY_POOL_COUNT = 2

# Proxy IP provider name
IP_PROXY_PROVIDER_NAME = "kuaidaili"  # kuaidaili | wandouhttp | static

# Static proxy configuration (used when IP_PROXY_PROVIDER_NAME is set to "static")
# Format: "http://your_home_domain:port" or "http://user:password@your_home_domain:port"
STATIC_PROXY_URL = ""

# Setting to True will not open the browser (headless browser)
# Setting False will open a browser
# If Xiaohongshu keeps scanning the code to log in but fails, open the browser and manually pass the sliding verification code.
# If Douyin keeps prompting failure, open the browser and see if mobile phone number verification appears after scanning the QR code to log in. If it does, manually go through it and try again.
HEADLESS = False

# Whether to save login status
SAVE_LOGIN_STATE = True

# ==================== CDP (Chrome DevTools Protocol) 配置 ====================
# 是否启用 CDP 模式 - 使用用户本地的 Chrome/Edge 浏览器进行爬取，具有更好的反检测能力
# 开启后，会自动检测并启动用户的 Chrome/Edge 浏览器，通过 CDP 协议进行控制
# 该方式使用真实浏览器环境，包括用户的扩展、Cookie 和设置，大幅降低被风控检测的风险
ENABLE_CDP_MODE = True

# CDP 调试端口，用于与浏览器通信
# 如果端口被占用，系统会自动尝试下一个可用端口
CDP_DEBUG_PORT = 9222

# 自定义浏览器路径（可选）
# 如果为空，系统会自动检测 Chrome/Edge 的安装路径
# Windows 示例: "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
# macOS 示例: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
CUSTOM_BROWSER_PATH = ""

# 是否在 CDP 模式下启用无头模式
# 注意：即使设置为 True，某些反检测功能在无头模式下可能无法正常工作
CDP_HEADLESS = False

# 浏览器启动超时时间（秒）
BROWSER_LAUNCH_TIMEOUT = 60

# 是否连接用户已打开的浏览器，而不是启动新的浏览器
# 开启后，程序会连接一个已经启用了远程调试的浏览器
# 用户需要在 Chrome 中开启远程调试：chrome://inspect/#remote-debugging
# 或者使用命令行参数启动 Chrome：--remote-debugging-port=9222
# 这种方式反检测效果最好，因为直接使用用户真实浏览器的所有 Cookie、扩展和浏览历史
CDP_CONNECT_EXISTING = False

# 程序结束时是否自动关闭浏览器
# 设置为 False 可以保持浏览器运行，方便调试
AUTO_CLOSE_BROWSER = True

# Data saving type option configuration, supports: csv, db, json, jsonl, sqlite, excel, postgres. It is best to save to DB, with deduplication function.
SAVE_DATA_OPTION = "jsonl"  # csv or db or json or jsonl or sqlite or excel or postgres

# Data saving path, if not specified by default, it will be saved to the data folder.
SAVE_DATA_PATH = ""

# 首页推荐流预览模式：只抓取候选列表写进候选文件，不入库、不下载媒体、不取评论。
# 用户在前端勾选后再用 detail 任务按 id 复采。
PREVIEW_ONLY = False

# 预览模式的候选文件路径（由 api 侧注入，采集进程按此路径落盘）
HOMEFEED_PREVIEW_PATH = ""

# Browser file configuration cached by the user's browser
USER_DATA_DIR = "%s_user_data_dir"  # %s will be replaced by platform name

# Which saved platform account this run uses (empty = the platform default)
ACCOUNT_ID = ""

# The number of pages to start crawling starts from the first page by default
START_PAGE = 1

# Resume point for page-based search crawls (0 = no resume; page numbers still start at 1)
RESUME_PAGE = 0

# Which keyword of this search run to resume from (0 = start from the first keyword).
# Keywords before this index are already done in the interrupted run and get skipped.
RESUME_KEYWORD_INDEX = 0

# Resume point for detail crawls: works the interrupted run already finished.
RESUME_DETAIL_IDS = []

# Control the number of crawled videos/posts
CRAWLER_MAX_NOTES_COUNT = 15

# Creator-mode content scope (Douyin):
# latest = newest CRAWLER_MAX_NOTES_COUNT items per creator
# all = every item on the creator page
# since = items published on/after CRAWLER_CREATOR_SINCE_DATE
CRAWLER_CREATOR_SCOPE = "latest"
CRAWLER_CREATOR_SINCE_DATE = ""

# Creator-mode resume (Douyin): continue from a local collection point.
# newer = items newer than CRAWLER_CREATOR_BOUNDARY (epoch seconds)
# older = items older than that boundary
# Empty = disabled; scope settings above apply.
CRAWLER_CREATOR_RESUME = ""
CRAWLER_CREATOR_BOUNDARY = 0
CRAWLER_CREATOR_BOUNDARY_ID = ""

# Creator-mode "all" runs may be told which works are already local so they are
# not fetched again. Points at a JSON file ({"ids": [...]}) written per run.
CRAWLER_CREATOR_SKIP_IDS_PATH = ""

# Controlling the number of concurrent crawlers
MAX_CONCURRENCY_NUM = int(os.environ.get("MW_MAX_CONCURRENCY", "1") or 1)

# 是否启用媒体下载（封面、视频，以及图文帖的图片），默认关闭。
# 开启后媒体文件按 {SAVE_DATA_PATH 或 data}/{platform}/media/{内容ID}/ 目录聚合存放。
# 支持的平台：xhs / dy / ks / bili / wb / yt（tieba、zhihu 的数据结构中没有媒体字段，不支持）。
# 命令行开关：--get_media
ENABLE_GET_MEDIA = False

# YouTube 下载媒体时额外拉取平台自带字幕（含自动字幕），逗号分隔的语言族，如 zh,en。
# 只对 yt 生效；空串表示不下载字幕。命令行开关：--subtitle_langs
SUBTITLE_LANGS = ""

# Whether to enable comment crawling mode. Comment crawling is enabled by default.
ENABLE_GET_COMMENTS = True

# Control the number of crawled first-level comments (single video/post)
CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES = 10

# Whether to enable the mode of crawling second-level comments. By default, crawling of second-level comments is not enabled.
# If the old version of the project uses db, you need to refer to schema/tables.sql line 287 to add table fields.
ENABLE_GET_SUB_COMMENTS = False

# Custom words and their groups
# Add rule: xx:yy where xx is a custom-added phrase, and yy is the group name to which the phrase xx is assigned.
CUSTOM_WORDS = {
    "零几": "年份",  # Recognize "zero points" as a whole
    "高频词": "专业术语",  # Example custom words
}

# Deactivate (disabled) word file path
STOP_WORDS_FILE = "./docs/hit_stopwords.txt"

# Crawl interval
CRAWLER_MAX_SLEEP_SEC = float(os.environ.get("MW_SLEEP_INTERVAL_SEC", "2") or 2)

# 是否禁用 SSL 证书验证。仅在使用企业代理、Burp Suite、mitmproxy 等会注入自签名证书的中间人代理时设为 True。
# 警告：禁用 SSL 验证将使所有流量暴露于中间人攻击风险，请勿在生产环境中开启。
DISABLE_SSL_VERIFY = False

from .bilibili_config import *
from .xhs_config import *
from .dy_config import *
from .ks_config import *
from .weibo_config import *
from .tieba_config import *
from .zhihu_config import *
from .youtube_config import *
from .reddit_config import *
from .bluesky_config import *
from .devto_config import *
from .mastodon_config import *
from .feed_config import *
from .instagram_config import *
from .x_config import *
from .tiktok_config import *
from .facebook_config import *
from .toutiao_config import *
