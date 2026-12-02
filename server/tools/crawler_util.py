# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
# @Time    : 2023/12/2 12:53
# @Desc    : Crawler utility functions

import base64
import json
import random
import re
import urllib
import urllib.parse
from io import BytesIO
from typing import Dict, List, Optional, Tuple, cast

import httpx
from PIL import Image, ImageDraw, ImageShow
from playwright.async_api import BrowserContext, Cookie, Page

from . import utils
from .httpx_util import make_async_client


async def find_login_qrcode(page: Page, selector: str) -> str:
    """find login qrcode image from target selector"""
    try:
        elements = await page.wait_for_selector(
            selector=selector,
        )
        login_qrcode_img = str(await elements.get_property("src"))  # type: ignore
        if "http://" in login_qrcode_img or "https://" in login_qrcode_img:
            async with make_async_client(follow_redirects=True) as client:
                utils.logger.info(f"[find_login_qrcode] get qrcode by url:{login_qrcode_img}")
                resp = await client.get(login_qrcode_img, headers={"User-Agent": get_user_agent()})
                if resp.status_code == 200:
                    image_data = resp.content
                    base64_image = base64.b64encode(image_data).decode('utf-8')
                    return base64_image
                raise Exception(f"fetch login image url failed, response message:{resp.text}")
        return login_qrcode_img

    except Exception as e:
        print(e)
        return ""


async def find_qrcode_img_from_canvas(page: Page, canvas_selector: str) -> str:
    """
    find qrcode image from canvas element
    Args:
        page:
        canvas_selector:

    Returns:

    """

    # Wait for Canvas element to load
    canvas = await page.wait_for_selector(canvas_selector)

    # Take screenshot of Canvas element
    screenshot = await canvas.screenshot()

    # Convert screenshot to base64 format
    base64_image = base64.b64encode(screenshot).decode('utf-8')
    return base64_image


def show_qrcode(qr_code) -> None:  # type: ignore
    """parse base64 encode qrcode image and show it"""
    if "," in qr_code:
        qr_code = qr_code.split(",")[1]
    qr_code = base64.b64decode(qr_code)
    image = Image.open(BytesIO(qr_code))

    # Add a square border around the QR code and display it within the border to improve scanning accuracy.
    width, height = image.size
    new_image = Image.new('RGB', (width + 20, height + 20), color=(255, 255, 255))
    new_image.paste(image, (10, 10))
    draw = ImageDraw.Draw(new_image)
    draw.rectangle((0, 0, width + 19, height + 19), outline=(0, 0, 0), width=1)
    del ImageShow.UnixViewer.options["save_all"]
    new_image.show()


def get_user_agent() -> str:
    ua_list = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.5112.79 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_14_6) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/103.0.5060.53 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_3) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/99.0.4844.84 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.5112.79 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_14_6) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.5060.53 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_3) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.4844.84 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/117.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/116.0.5112.79 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_14_6) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/113.0.0.0 Safari/537.36",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/112.0.5060.53 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_3) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/111.0.4844.84 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/110.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/109.0.5112.79 Safari/537.36"
    ]
    return random.choice(ua_list)


def get_mobile_user_agent() -> str:
    ua_list = [
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1"
    ]
    return random.choice(ua_list)


def convert_cookies(cookies: Optional[List[Cookie]]) -> Tuple[str, Dict]:
    if not cookies:
        return "", {}
    cookies_str = ";".join([f"{cookie.get('name')}={cookie.get('value')}" for cookie in cookies])
    cookie_dict = dict()
    for cookie in cookies:
        cookie_dict[cookie.get('name')] = cookie.get('value')
    return cookies_str, cookie_dict


def _filter_cookies_by_urls(cookies: List[Dict], urls: Optional[List[str]]) -> List[Dict]:
    if not urls or not cookies:
        return cookies
    from urllib.parse import urlparse

    hosts = []
    for u in urls:
        h = (urlparse(u).hostname or "").lower().lstrip(".")
        if h:
            hosts.append(h)
    if not hosts:
        return cookies
    filtered: List[Dict] = []
    for c in cookies:
        domain = str(c.get("domain") or "").lower().lstrip(".")
        if not domain or any(h == domain or h.endswith("." + domain) or domain.endswith("." + h) for h in hosts):
            filtered.append(c)
    return filtered


PLATFORM_COOKIE_DOMAINS: Dict[str, List[str]] = {
    "dy": [".douyin.com"],
    "xhs": [".xiaohongshu.com"],
    "ks": [".kuaishou.com"],
    "bili": [".bilibili.com"],
    "wb": [".weibo.com", ".weibo.cn", ".sina.com.cn"],
    "tieba": [".baidu.com", ".tieba.baidu.com"],
    "zhihu": [".zhihu.com"],
    "tt": [".toutiao.com"],
}


def auto_persist_scan_cookies(
    cookies: List[Dict], cookies_str: str, cookie_dict: Dict[str, str], force: bool = False
) -> None:
    """当爬虫在浏览器中检测到已登录状态时，自动将有效凭证持久化到 platform_auth.json。"""
    try:
        import config
        from api.services import platform_auth
        from api.services.login_probe import LOGIN_COOKIE_NAMES, has_valid_login

        platform = str(getattr(config, "PLATFORM", "") or "").strip()
        if not platform or platform not in platform_auth.PLATFORM_CATALOG:
            return
        check_list = cookies or [
            {"name": k, "value": v, "expires": None} for k, v in (cookie_dict or {}).items()
        ]
        if platform in LOGIN_COOKIE_NAMES:
            is_logged_in = has_valid_login(platform, check_list)
        else:
            is_logged_in = bool(force and cookie_dict)
        if not is_logged_in:
            return
        if not cookies_str and cookie_dict:
            cookies_str = "; ".join(f"{k}={v}" for k, v in cookie_dict.items() if k)
        platform_auth.sync_scan_credentials(
            platform=platform,
            cookies=cookies_str,
            profile_logged_in=True,
            account_id=str(getattr(config, "ACCOUNT_ID", "") or ""),
        )
    except Exception:
        pass


async def inject_configured_cookies(
    browser_context: BrowserContext,
    platform: Optional[str] = None,
    account_id: Optional[str] = None,
) -> bool:
    """在打开目标平台首页前，自动读取并注入已配置的 Cookie（手填或平台配置保存的登录态）。

    传 ``account_id`` 时直接取该账号保存的登录态（取数路径跟随默认账号用），
    不读也不写 ``config.COOKIES``；不传时沿用采集任务的 config 语义。
    """
    try:
        import config
        from api.services import platform_auth

        plat = str(platform or getattr(config, "PLATFORM", "") or "").strip()
        if not plat:
            return False
        if account_id is not None:
            cookie_str = platform_auth.get_cookies(plat, account_id)
        else:
            cookie_str = str(getattr(config, "COOKIES", "") or "").strip()
            if not cookie_str:
                cookie_str = platform_auth.get_cookies(
                    plat, str(getattr(config, "ACCOUNT_ID", "") or "")
                )
                if cookie_str:
                    config.COOKIES = cookie_str
        if not cookie_str:
            return False

        cookie_dict = convert_str_cookie_to_dict(cookie_str)
        if not cookie_dict:
            return False

        domains = list(PLATFORM_COOKIE_DOMAINS.get(plat, []))
        if plat == "xhs" and getattr(config, "XHS_INTERNATIONAL", False):
            domains = [".rednote.com"]
        if not domains:
            meta = platform_auth.PLATFORM_CATALOG.get(plat, {})
            dom = str(meta.get("domain") or "").strip().lstrip(".")
            if dom:
                domains = [f".{dom}"]
        if not domains:
            return False

        to_add = []
        for domain in domains:
            for key, value in cookie_dict.items():
                if not key or value is None:
                    continue
                item = {
                    "name": key,
                    "value": str(value),
                    "domain": domain,
                    "path": "/",
                }
                # __Secure-* 必须带 Secure，否则 Chrome 会以 "Invalid cookie fields"
                # 拒绝整批 add_cookies，结果是一条 cookie 让所有登录态都没注入。
                if key.startswith("__Secure-"):
                    item["secure"] = True
                to_add.append(item)
        if to_add:
            try:
                await browser_context.add_cookies(to_add)
            except Exception:
                # 逐条补投：坏的那条跳过，别让它拖垮整批登录态。
                injected = 0
                for item in to_add:
                    try:
                        await browser_context.add_cookies([item])
                        injected += 1
                    except Exception as exc:
                        utils.logger.warning(
                            f"[inject_configured_cookies] Skip invalid cookie {item['name']}: {exc}"
                        )
                if not injected:
                    raise
            utils.logger.info(
                f"[inject_configured_cookies] Injected {len(cookie_dict)} configured cookies for platform={plat}"
            )
            return True
    except Exception as exc:
        utils.logger.warning(f"[inject_configured_cookies] Failed to inject cookies: {exc}")
    return False


def _run_is_headless() -> bool:
    """当前整理进程用的是不是无头浏览器（CDP 模式下以 CDP_HEADLESS 为准）。"""
    try:
        import config

        if getattr(config, "ENABLE_CDP_MODE", False):
            return bool(getattr(config, "CDP_HEADLESS", False))
        return bool(getattr(config, "HEADLESS", False))
    except Exception:
        return False


async def handle_expired_login(platform: Optional[str] = None, detail: str = "") -> None:
    """当检测到已配置的登录态失效时，更新 platform_auth 状态并写入采集停止原因以提醒用户。

    无头模式的空响应分不清「登录态真失效」和「平台认出了无头」：这里先记 risk_control
    并保留登录态，交给整理器自动改用有头重跑一次；有头仍拿不到数据，才由整理器落成
    login_expired 并标记平台失效。否则每次无头被拦都会把好好的登录态污染成「已失效」。
    """
    try:
        import config
        from api.services import platform_auth
        from tools.crawl_progress import set_stop_reason

        plat = str(platform or getattr(config, "PLATFORM", "") or "").strip()
        msg = (
            detail
            or "该平台已保存的登录态已失效或过期，请前往「平台登录配置」更新登录态后再开始采集"
        )
        if _run_is_headless():
            await set_stop_reason("risk_control", msg)
            utils.logger.error(f"[AuthExpired] platform={plat} (headless, 待有头重试): {msg}")
            return
        if plat:
            # 带上运行启动时间，避免本次运行（可能用的是旧凭据）把之后重新保存的
            # 登录态覆盖成失效
            from tools.crawl_progress import current_started_at

            platform_auth.mark_login_expired(
                plat,
                msg,
                run_started_at=current_started_at(),
                account_id=str(getattr(config, "ACCOUNT_ID", "") or ""),
            )
        await set_stop_reason("login_expired", msg)
        utils.logger.error(f"[AuthExpired] platform={plat}: {msg}")
    except Exception as exc:
        utils.logger.warning(f"[handle_expired_login] Failed: {exc}")


async def convert_browser_context_cookies(
    browser_context: BrowserContext, urls: Optional[List[str]] = None, persist_auth: bool = False
) -> Tuple[str, Dict]:
    cookies: List[Dict] = []
    all_cookies: List[Dict] = []
    try:
        all_cookies = await browser_context.cookies()
        cookies = _filter_cookies_by_urls(all_cookies, urls) if urls else all_cookies
    except Exception:
        # Chrome 136+/156 CDP mode may reject Storage.getCookies(urls=...) with
        # "Browser context management is not supported". Fall back to CDP Network.getAllCookies.
        try:
            pages = getattr(browser_context, "pages", []) or []
            if pages:
                cdp = await browser_context.new_cdp_session(pages[0])
                res = await cdp.send("Network.getAllCookies")
                all_cookies = res.get("cookies", [])
                cookies = _filter_cookies_by_urls(all_cookies, urls)
        except Exception:
            cookies = []
            all_cookies = []

    cookies_str, cookie_dict = convert_cookies(cookies)
    all_str, all_dict = convert_cookies(all_cookies or cookies)
    auto_persist_scan_cookies(all_cookies or cookies, all_str, all_dict, force=persist_auth)
    return cookies_str, cookie_dict


def convert_str_cookie_to_dict(cookie_str: str) -> Dict:
    cookie_dict: Dict[str, str] = dict()
    if not cookie_str:
        return cookie_dict
    for cookie in cookie_str.split(";"):
        cookie = cookie.strip()
        if not cookie:
            continue
        name, sep, cookie_value = cookie.partition("=")
        name = name.strip()
        if not sep or not name:
            continue
        cookie_dict[name] = cookie_value.strip()
    return cookie_dict


def match_interact_info_count(count_str: str) -> int:
    if not count_str:
        return 0

    match = re.search(r'\d+', count_str)
    if match:
        number = match.group()
        return int(number)
    else:
        return 0


def format_proxy_info(ip_proxy_info) -> Tuple[Optional[Dict], Optional[str]]:
    """format proxy info for playwright and httpx"""
    # fix circular import issue
    from proxy.proxy_ip_pool import IpInfoModel
    ip_proxy_info = cast(IpInfoModel, ip_proxy_info)

    # Playwright proxy server should be in format "host:port" without protocol prefix
    server = f"{ip_proxy_info.ip}:{ip_proxy_info.port}"
    
    playwright_proxy = {
        "server": server,
    }
    
    # Only add username and password if they are not empty
    if ip_proxy_info.user and ip_proxy_info.password:
        playwright_proxy["username"] = ip_proxy_info.user
        playwright_proxy["password"] = ip_proxy_info.password
    
    # httpx 0.28.1 requires passing proxy URL string directly, not a dictionary
    if ip_proxy_info.user and ip_proxy_info.password:
        httpx_proxy = f"http://{ip_proxy_info.user}:{ip_proxy_info.password}@{ip_proxy_info.ip}:{ip_proxy_info.port}"
    else:
        httpx_proxy = f"http://{ip_proxy_info.ip}:{ip_proxy_info.port}"
    return playwright_proxy, httpx_proxy


def extract_text_from_html(html: str) -> str:
    """Extract text from HTML, removing all tags."""
    if not html:
        return ""

    # Remove script and style elements
    clean_html = re.sub(r'<(script|style)[^>]*>.*?</\1>', '', html, flags=re.DOTALL)
    # Remove all other tags
    clean_text = re.sub(r'<[^>]+>', '', clean_html).strip()
    return clean_text

def extract_url_params_to_dict(url: str) -> Dict:
    """Extract URL parameters to dict"""
    url_params_dict = dict()
    if not url:
        return url_params_dict
    parsed_url = urllib.parse.urlparse(url)
    url_params_dict = dict(urllib.parse.parse_qsl(parsed_url.query))
    return url_params_dict
