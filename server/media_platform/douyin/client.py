# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import asyncio
import copy
import json
import re
import urllib.parse
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Union, Optional

import httpx
from playwright.async_api import BrowserContext

from base.base_crawler import AbstractApiClient
from media_platform.creator_resume import within_resume
from proxy.proxy_mixin import ProxyRefreshMixin
from tools import utils
from tools.httpx_util import make_async_client
from var import request_keyword_var

if TYPE_CHECKING:
    from proxy.proxy_ip_pool import ProxyIpPool

from .exception import *
from .field import *
from .help import *
from .human_verify import (
    browser_is_headless,
    detect_human_verification,
    wait_for_human_verification,
)

# 抖音边缘网关 ArgusSecurityPlugin 要求的请求头。网关目前不校验取值，
# 传固定字符串即可；将来若开始真校验，会重新出现 "Signature Not Found"。
DOUYIN_ARGUS_HEADER_VALUE = "1"

# 抖音风控会用 200 + 空 body 应答；短间隔重试通常能直接恢复，
# 因此单个请求最多再试 2 次（退避 2s、4s）后才判定为被拦截。
EMPTY_BODY_RETRIES = 2
EMPTY_BODY_RETRY_DELAY_SECONDS = 2.0

# 抖音 secsdk 在页面里劫持 fetch/XHR 并补 x-secsdk-web-signature 等签名材料；
# 进程外 httpx 请求只带 a_bogus，详情/评论接口会 200 + 空 body 静默拒绝
# （douyin_resolver 已在创作者接口上踩过同一个坑）。采集器手上有登录页，
# 读接口优先回到页面上下文里发，签名交给抖音自己的 SDK。
# 页面内 fetch 自带超时：抖音无感框架可能把请求挂起不响应，Promise 若一直 pending，
# 外层既不会超时也回退不到 httpx，整轮会僵在第一次请求上。脚本内 AbortController 先
# 断一次，Python 侧 asyncio.wait_for 再兜一层，避免 evaluate 本身也挂死。
PAGE_FETCH_TIMEOUT_SEC = 15.0
_PAGE_FETCH_SCRIPT = """
async (url) => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 15000);
    try {
        const resp = await fetch(url, {
            credentials: 'include',
            headers: { Referer: location.href },
            signal: ctrl.signal,
        });
        return { status: resp.status, body: await resp.text() };
    } catch (e) {
        return { status: 0, body: '', error: String((e && e.name) || e) };
    } finally {
        clearTimeout(timer);
    }
}
"""

# 设备指纹类基础参数，取自抖音网页自身的请求；签名参数由 secsdk 补。
_PAGE_BASE_PARAMS = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "pc_client_type": "1",
    "version_code": "170400",
    "version_name": "17.4.0",
    "cookie_enabled": "true",
    "platform": "PC",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
}

# 这三个参数是给进程外 httpx 补 Argus 校验的；页面内请求由 secsdk 自己签名，
# 再带上它们反而被判 "Sign Invalid"（403）。
_PAGE_DROP_PARAMS = {"uifid", "verifyFp", "fp"}


def _aweme_create_time(item: Dict) -> int:
    try:
        return int(item.get("create_time") or 0)
    except (TypeError, ValueError):
        return 0


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _first_url(value: Any) -> str:
    if isinstance(value, dict):
        urls = value.get("url_list") or []
        if isinstance(urls, list) and urls:
            return str(urls[0] or "")
    return ""


def extract_aweme_count(payload: Any) -> int:
    """The platform's public work count from a user-profile response; 0 when refused."""
    if not isinstance(payload, dict) or payload.get("status_code") != 0:
        return 0
    user = payload.get("user")
    if not isinstance(user, dict):
        return 0
    return max(0, _to_int(user.get("aweme_count")))


def _extract_douyin_live_info(info: Dict[str, Any]) -> Dict[str, Any]:
    """Extract live room status and web_rid from a Douyin user_info dict."""
    raw_room_id = info.get("room_id_str") or info.get("room_id") or 0
    room_id_str = (
        str(raw_room_id).strip()
        if str(raw_room_id).strip().isdigit() and str(raw_room_id).strip() != "0"
        else ""
    )
    room_data = info.get("room_data")
    if isinstance(room_data, str) and room_data.strip():
        try:
            room_data = json.loads(room_data)
        except (ValueError, TypeError):
            room_data = {}
    if not isinstance(room_data, dict):
        room_data = {}
    owner = room_data.get("owner") if isinstance(room_data.get("owner"), dict) else {}
    web_rid = str(
        room_data.get("web_rid")
        or owner.get("web_rid")
        or info.get("web_rid")
        or ""
    ).strip()
    live_title = str(room_data.get("title") or "").strip()
    return {
        "is_live": bool(web_rid or room_id_str),
        "web_rid": web_rid,
        "live_room_id": room_id_str,
        "live_title": live_title,
    }


def extract_douyin_user_candidates(payload: Any, limit: int = 8) -> List[Dict]:
    """Normalize a Douyin user-search response into deduplicated creator candidates."""
    if not isinstance(payload, dict):
        return []

    infos: List[Dict] = []

    def collect(entry: Any) -> None:
        if not isinstance(entry, dict):
            return
        info = entry.get("user_info")
        if not isinstance(info, dict):
            info = entry
        if info.get("sec_uid"):
            infos.append(info)

    data = payload.get("data")
    if isinstance(data, list):
        for group in data:
            if isinstance(group, dict):
                for entry in group.get("user_list") or []:
                    collect(entry)
    for entry in payload.get("user_list") or []:
        collect(entry)

    candidates: List[Dict] = []
    seen = set()
    for info in infos:
        sec_uid = str(info.get("sec_uid") or "")
        if not sec_uid or sec_uid in seen:
            continue
        seen.add(sec_uid)
        live_info = _extract_douyin_live_info(info)
        candidates.append(
            {
                "sec_uid": sec_uid,
                "nickname": str(info.get("nickname") or ""),
                "unique_id": str(info.get("unique_id") or ""),
                "short_id": str(info.get("short_id") or ""),
                "follower_count": _to_int(info.get("follower_count") or info.get("mplatform_followers_count")),
                "aweme_count": _to_int(info.get("aweme_count")),
                "avatar": (
                    _first_url(info.get("avatar_thumb"))
                    or _first_url(info.get("avatar_larger"))
                    or _first_url(info.get("avatar_medium"))
                ),
                **live_info,
            }
        )
        if len(candidates) >= limit:
            break
    return candidates


def _aweme_page_tail(aweme_list: List[Dict]) -> Optional[int]:
    """Earliest create_time on the page, ignoring pinned items that break the time order."""
    times = []
    for item in aweme_list:
        if item.get("is_top"):
            continue
        created = _aweme_create_time(item)
        if created > 0:
            times.append(created)
    if not times:
        times = [t for t in (_aweme_create_time(item) for item in aweme_list) if t > 0]
    return min(times) if times else None


def _within_resume(
    item: Dict, resume: str, boundary: int, boundary_id: str, published_after: int = 0
) -> bool:
    """Whether an item falls on the requested side of the local resume point."""
    return within_resume(
        _aweme_create_time(item),
        str(item.get("aweme_id") or ""),
        resume,
        boundary,
        boundary_id,
        published_after,
    )


def page_payload_block_reason(uri: str, payload: Any) -> str:
    """为什么页面内这次请求算「没拿到数据」；正常响应返回空串。

    抖音会给出 200 + 空 ``aweme_list`` 的静默降级（签名失效或风控），把它当成
    正常响应会让整轮采集变成「成功但 0 条」，所以作品列表端点必须校验列表本身。
    """
    if not isinstance(payload, dict):
        return "响应不是 JSON 对象"
    status_code = payload.get("status_code")
    status_msg = str(payload.get("status_msg") or "")
    if isinstance(status_code, int) and status_code != 0:
        return f"status_code={status_code} status_msg={status_msg}"
    if "/aweme/post/" in uri:
        aweme_list = payload.get("aweme_list")
        if not isinstance(aweme_list, list):
            return f"aweme_list 缺失 status_msg={status_msg}"
        if not aweme_list:
            return f"aweme_list 为空 status_msg={status_msg}"
    return ""


def douyin_search_block_reason(payload: Any) -> str:
    """Return why the search payload was rejected, or '' when it is a normal response."""
    if not isinstance(payload, dict):
        return ""
    if str(payload.get("status_msg") or "") == "blocked":
        return "blocked"
    nil_info = payload.get("search_nil_info")
    if isinstance(nil_info, dict) and nil_info.get("search_nil_type") == "verify_check":
        return "verify_check"
    return ""


class DouYinClient(AbstractApiClient, ProxyRefreshMixin):

    def __init__(
        self,
        timeout=60,  # If the crawl media option is turned on, Douyin’s short videos will require a longer timeout.
        proxy=None,
        *,
        headers: Dict,
        playwright_page: Optional[Page],
        cookie_dict: Dict,
        proxy_ip_pool: Optional["ProxyIpPool"] = None,
        headless: bool = False,
    ):
        self.proxy = proxy
        self.timeout = timeout
        self.headers = headers
        # 抖音边缘网关的 ArgusSecurityPlugin 会对这批接口做业务前置校验，缺少
        # x-tt-argus 头时直接 403，响应体为
        # "Blocked by ArgusSecurityPlugin Uifid Not Found"（补了 uifid 但没这个头则是
        # "... Signature Not Found"）。当前网关尚未校验该头的值，可传任意字符串；
        # 一旦升级到真校验，需要改为 WebView 内注入 JS 让页面自带 SDK 补齐。
        self.headers.setdefault("x-tt-argus", DOUYIN_ARGUS_HEADER_VALUE)
        uifid = cookie_dict.get("UIFID") or cookie_dict.get("UIFID_TEMP", "")
        if uifid:
            self.headers.setdefault("uifid", uifid)
        self._host = "https://www.douyin.com"
        self.cookie_urls = [
            "https://douyin.com",
            self._host,
            "https://creator.douyin.com",
            "https://douhot.douyin.com",
            "https://live.douyin.com",
        ]
        self.playwright_page = playwright_page
        self.cookie_dict = cookie_dict
        # 最近一次作品列表请求被抖音拒掉的原因（空响应 / status_code 非 0），
        # 采集层拿它写进 stop_detail，避免再把「没数据」说成「没有新作品」。
        self.last_post_block = ""
        # 无头模式没有可操作的窗口：遇到人机验证只能把原因交回上层去重跑有头
        self.headless = headless
        # Initialize proxy pool (from ProxyRefreshMixin)
        self.init_proxy_pool(proxy_ip_pool)

    async def __process_req_params(
        self,
        uri: str,
        params: Optional[Dict] = None,
        headers: Optional[Dict] = None,
        request_method="GET",
    ):

        if not params:
            return
        headers = headers or self.headers
        local_storage: Dict = await self.playwright_page.evaluate("() => window.localStorage")  # type: ignore
        common_params = {
            "device_platform": "webapp",
            "aid": "6383",
            "channel": "channel_pc_web",
            "version_code": "190600",
            "version_name": "19.6.0",
            "update_version_code": "170400",
            "pc_client_type": "1",
            "cookie_enabled": "true",
            "browser_language": "zh-CN",
            "browser_platform": "MacIntel",
            "browser_name": "Chrome",
            "browser_version": "125.0.0.0",
            "browser_online": "true",
            "engine_name": "Blink",
            "os_name": "Mac OS",
            "os_version": "10.15.7",
            "cpu_core_num": "8",
            "device_memory": "8",
            "engine_version": "109.0",
            "platform": "PC",
            "screen_width": "2560",
            "screen_height": "1440",
            'effective_type': '4g',
            "round_trip_time": "50",
            "webid": get_web_id(),
            "msToken": local_storage.get("xmst"),
        }
        params.update(common_params)
        query_string = urllib.parse.urlencode(params)

        # 20240927 a-bogus update (JS version)
        post_data = {}
        if request_method == "POST":
            post_data = params

        if "/v1/web/general/search" not in uri:
            a_bogus = await get_a_bogus(uri, query_string, post_data, headers["User-Agent"], self.playwright_page)
            params["a_bogus"] = a_bogus

    async def request(self, method, url, **kwargs):
        # Check whether the proxy has expired before each request
        await self._refresh_proxy_if_expired()

        attempts = EMPTY_BODY_RETRIES + 1
        response = None
        for attempt in range(1, attempts + 1):
            async with make_async_client(proxy=self.proxy) as client:
                response = await client.request(method, url, timeout=self.timeout, **kwargs)
            if response.text != "" and response.text != "blocked":
                try:
                    return response.json()
                except Exception as e:
                    raise DataFetchError(f"{e}, {response.text}")
            utils.logger.warning(
                f"empty response from {url} (attempt {attempt}/{attempts})"
            )
            if attempt < attempts:
                await asyncio.sleep(EMPTY_BODY_RETRY_DELAY_SECONDS * attempt)
        utils.logger.error(
            f"request params incrr, response.text: {response.text if response is not None else ''}"
        )
        # 不要写成「account blocked」：空 body 是现象，风控只是最可能的解释之一。
        raise DouYinEmptyResponseError(
            url=url,
            attempts=attempts,
            status=getattr(response, "status_code", None),
        )

    async def _wait_for_verification(self) -> bool:
        """页面要求人工验证时把窗口交给人；返回 True 表示验证已过、可以重试请求。

        没有验证时返回 False，调用方按原来的兜底逻辑处理；有验证但当前窗口
        无法操作（无头）或等待超时，抛 ``DouYinHumanVerificationRequired``，
        由上层落成 ``human_verification`` 原因并改用有头重跑。
        """
        page = self.playwright_page
        if page is None or not await detect_human_verification(page):
            return False
        if self.headless or await browser_is_headless(page):
            raise DouYinHumanVerificationRequired(
                "抖音要求人机验证（滑块），后台无头模式没有可操作的窗口；"
                "请重新开始采集，程序会自动改用有头模式并把验证窗口显示出来"
            )
        if await wait_for_human_verification(page):
            return True
        raise DouYinHumanVerificationRequired(
            "抖音要求人机验证，浏览器窗口已显示但验证未完成（等待超时或窗口被关闭）；"
            "请重新开始采集，并在弹出的窗口里拖动滑块完成验证"
        )

    async def _get_via_page(self, uri: str, params: Optional[Dict]) -> Optional[Dict]:
        """在抖音页面上下文里发 GET；拿不到可用 JSON 时返回 None 交给 httpx 兜底。

        请求被「验证码中间页」挡住时先让人过验证，再原地重试一次 —— 这时重试
        才有意义；没有检测到验证就不重试，避免把普通风控空响应拖成两次请求。
        """
        page = self.playwright_page
        if page is None:
            return None
        query = dict(_PAGE_BASE_PARAMS)
        query.update(
            {
                key: value
                for key, value in (params or {}).items()
                if value not in (None, "") and key not in _PAGE_DROP_PARAMS
            }
        )
        url = f"{self._host}{uri}?{urllib.parse.urlencode(query)}"
        for attempt in range(2):
            body = ""
            status = None
            try:
                result = await asyncio.wait_for(
                    page.evaluate(_PAGE_FETCH_SCRIPT, url),
                    timeout=PAGE_FETCH_TIMEOUT_SEC + 3.0,
                ) or {}
                status = result.get("status")
                body = str(result.get("body") or "").strip()
                if result.get("error"):
                    utils.logger.warning(
                        f"[DouYinClient] page fetch aborted/errored for {uri}: {result.get('error')}"
                    )
            except asyncio.TimeoutError:
                utils.logger.warning(f"[DouYinClient] page fetch timed out for {uri}")
            except Exception as exc:  # noqa: BLE001 - 页面不可用/已关闭时退回 httpx
                utils.logger.warning(f"[DouYinClient] page fetch failed for {uri}: {exc}")
            payload = None
            if body and body != "blocked":
                try:
                    payload = json.loads(body)
                except json.JSONDecodeError:
                    utils.logger.warning(f"[DouYinClient] page fetch returned non-JSON for {uri}")
            else:
                utils.logger.warning(
                    f"[DouYinClient] page fetch empty for {uri} (status={status})"
                )
            if isinstance(payload, dict):
                block = page_payload_block_reason(uri, payload)
                if not block:
                    return payload
                # 200 但没带回数据：别把它当成功，交给带签名的 httpx 请求再试一次
                if "/aweme/post/" in uri:
                    self.last_post_block = block
                utils.logger.warning(
                    f"[DouYinClient] page fetch unusable for {uri}: {block}; retrying with signed request"
                )
            if attempt == 0 and await self._wait_for_verification():
                continue
            break
        return None

    async def get(self, uri: str, params: Optional[Dict] = None, headers: Optional[Dict] = None):
        """
        GET请求
        """
        payload = await self._get_via_page(uri, params)
        if payload is not None:
            return payload
        await self.__process_req_params(uri, params, headers)
        headers = headers or self.headers
        try:
            result = await self.request(
                method="GET", url=f"{self._host}{uri}", params=params, headers=headers
            )
        except DouYinEmptyResponseError as exc:
            # 页面请求和签名请求都没拿到内容：保留原因供采集层写 stop_detail，
            # 返回空载荷让这一轮按「没有可采内容」收尾，而不是把整轮采集打断。
            if "/aweme/post/" in uri:
                self.last_post_block = self.last_post_block or f"空响应（{exc}）"
            utils.logger.warning(f"[DouYinClient] signed request empty for {uri}: {exc}")
            return {}
        if "/aweme/post/" in uri:
            block = page_payload_block_reason(uri, result)
            if block:
                self.last_post_block = block
                utils.logger.warning(
                    f"[DouYinClient] signed request returned no posts for {uri}: {block}"
                )
            else:
                # 签名请求拿到了数据，页面那次失败不该再算在本轮原因里
                self.last_post_block = ""
        return result

    async def post(self, uri: str, data: dict, headers: Optional[Dict] = None):
        await self.__process_req_params(uri, data, headers)
        headers = headers or self.headers
        return await self.request(method="POST", url=f"{self._host}{uri}", data=data, headers=headers)

    async def pong(self, browser_context: BrowserContext) -> bool:
        cookie_str, cookie_dict = await utils.convert_browser_context_cookies(
            browser_context,
            urls=self.cookie_urls,
            persist_auth=True,
        )
        if cookie_str:
            self.headers["Cookie"] = cookie_str
            self.cookie_dict = cookie_dict
        has_auth_cookie = bool(
            cookie_dict.get("sessionid")
            or cookie_dict.get("sid_guard")
            or cookie_dict.get("sessionid_ss")
            or cookie_dict.get("LOGIN_STATUS") == "1"
        )
        if has_auth_cookie:
            return True
        # 若浏览器缺少真实登录 Cookie，清除残留的 HasUserLogin 标记，防止伪登录假阳性
        try:
            await self.playwright_page.evaluate(
                "() => { try { window.localStorage.removeItem('HasUserLogin'); } catch (e) {} }"
            )
        except Exception:
            pass
        return False

    async def update_cookies(self, browser_context: BrowserContext, urls: Optional[list[str]] = None):
        cookie_str, cookie_dict = await utils.convert_browser_context_cookies(
            browser_context,
            urls=urls or self.cookie_urls,
            persist_auth=True,
        )
        self.headers["Cookie"] = cookie_str
        self.cookie_dict = cookie_dict

    async def search_info_by_keyword(
        self,
        keyword: str,
        offset: int = 0,
        search_channel: SearchChannelType = SearchChannelType.GENERAL,
        sort_type: SearchSortType = SearchSortType.GENERAL,
        publish_time: PublishTimeType = PublishTimeType.UNLIMITED,
        search_id: str = "",
    ):
        """
        DouYin Web Search API
        :param keyword:
        :param offset:
        :param search_channel:
        :param sort_type:
        :param publish_time: ·
        :param search_id: ·
        :return:
        """
        query_params = {
            'search_channel': search_channel.value,
            'enable_history': '1',
            'keyword': keyword,
            'search_source': 'tab_search',
            'query_correct_type': '1',
            'is_filter_search': '0',
            'from_group_id': '7378810571505847586',
            'offset': offset,
            'count': '15',
            'need_filter_settings': '1',
            'list_type': 'multi',
            'search_id': search_id,
        }
        if sort_type.value != SearchSortType.GENERAL.value or publish_time.value != PublishTimeType.UNLIMITED.value:
            query_params["filter_selected"] = json.dumps({"sort_type": str(sort_type.value), "publish_time": str(publish_time.value)})
            query_params["is_filter_search"] = 1
            query_params["search_source"] = "tab_search"
        referer_url = f"https://www.douyin.com/search/{keyword}?aid=f594bbd9-a0e2-4651-9319-ebe3cb6298c1&type=general"
        headers = copy.copy(self.headers)
        headers["Referer"] = urllib.parse.quote(referer_url, safe=':/')
        return await self.get("/aweme/v1/web/general/search/single/", query_params, headers=headers)

    async def search_users(self, keyword: str, limit: int = 8) -> List[Dict]:
        """Search creators by nickname / Douyin ID and return normalized candidates."""
        payload = await self.search_info_by_keyword(
            keyword,
            search_channel=SearchChannelType.USER,
        )
        block_reason = douyin_search_block_reason(payload)
        if block_reason:
            raise DouYinSearchBlocked(
                "抖音搜索触发了安全验证，请稍后再试，或直接粘贴主页链接 / sec_uid"
                f"（{block_reason}）"
            )
        return extract_douyin_user_candidates(payload, limit=limit)

    async def get_video_by_id(self, aweme_id: str) -> Any:
        """
        DouYin Video Detail API
        :param aweme_id:
        :return:
        """
        # 抖音 detail 接口的 Argus 风控要求这两个参数成套出现，缺一则直接 403
        # （响应体为 "Blocked by ArgusSecurityPlugin Uifid Not Found"）：
        #   uifid         = UIFID cookie，没有时退到 UIFID_TEMP
        #   verifyFp / fp = s_v_web_id cookie
        # 必须用 cookie 里的 s_v_web_id：实测 uifid 搭配自生成的 verifyFp 会被判成
        # "Signature Not Found"，两者同源才能通过。
        s_v_web_id = self.cookie_dict.get("s_v_web_id", "")
        params = {
            "aweme_id": aweme_id,
            "uifid": self.cookie_dict.get("UIFID") or self.cookie_dict.get("UIFID_TEMP", ""),
            "verifyFp": s_v_web_id,
            "fp": s_v_web_id,
        }
        headers = copy.copy(self.headers)
        del headers["Origin"]
        res = await self.get("/aweme/v1/web/aweme/detail/", params, headers)
        detail = res.get("aweme_detail")
        if not detail:
            status_code = res.get("status_code")
            status_msg = res.get("status_msg")
            filter_detail = res.get("filter_detail")
            detail_msg = ""
            filter_reason = ""
            if isinstance(filter_detail, dict):
                detail_msg = str(filter_detail.get("detail_msg") or "").strip()
                filter_reason = str(filter_detail.get("filter_reason") or "").strip()
            utils.logger.warning(
                f"[DouYinClient.get_video_by_id] aweme_detail missing for {aweme_id}: "
                f"status_code={status_code}, status_msg={status_msg!r}, "
                f"filter_detail={filter_detail!r}, "
                f"aweme_status={res.get('aweme_status')!r}, keys={sorted(res.keys())[:12]}"
            )
            if detail_msg:
                raise DouYinAwemeUnavailable(aweme_id, detail_msg, filter_reason)
            raise DataFetchError(
                f"aweme_detail missing for {aweme_id} "
                f"(status_code={status_code}, status_msg={status_msg!r})"
            )
        return detail

    async def get_aweme_comments(self, aweme_id: str, cursor: int = 0):
        """get note comments

        """
        uri = "/aweme/v1/web/comment/list/"
        params = {"aweme_id": aweme_id, "cursor": cursor, "count": 20, "item_type": 0}
        keywords = request_keyword_var.get()
        referer_url = "https://www.douyin.com/search/" + keywords + '?aid=3a3cec5a-9e27-4040-b6aa-ef548c2c1138&publish_time=0&sort_type=0&source=search_history&type=general'
        headers = copy.copy(self.headers)
        headers["Referer"] = urllib.parse.quote(referer_url, safe=':/')
        return await self.get(uri, params)

    async def get_sub_comments(self, aweme_id: str, comment_id: str, cursor: int = 0):
        """
            获取子评论
        """
        uri = "/aweme/v1/web/comment/list/reply/"
        params = {
            'comment_id': comment_id,
            "cursor": cursor,
            "count": 20,
            "item_type": 0,
            "item_id": aweme_id,
        }
        keywords = request_keyword_var.get()
        referer_url = "https://www.douyin.com/search/" + keywords + '?aid=3a3cec5a-9e27-4040-b6aa-ef548c2c1138&publish_time=0&sort_type=0&source=search_history&type=general'
        headers = copy.copy(self.headers)
        headers["Referer"] = urllib.parse.quote(referer_url, safe=':/')
        return await self.get(uri, params)

    async def get_aweme_all_comments(
        self,
        aweme_id: str,
        crawl_interval: float = 1.0,
        is_fetch_sub_comments=False,
        callback: Optional[Callable] = None,
        max_count: int = 10,
        start_cursor: str = "",
        on_cursor: Optional[Callable[[str], Any]] = None,
    ):
        """
        获取帖子的所有评论，包括子评论
        :param aweme_id: 帖子ID
        :param crawl_interval: 抓取间隔
        :param is_fetch_sub_comments: 是否抓取子评论
        :param callback: 回调函数，用于处理抓取到的评论
        :param max_count: 一次帖子爬取的最大评论数量
        :param start_cursor: 续采位置，下一页的数字游标（"" = 从头开始）
        :param on_cursor: 每页落库后回调下一页游标
        :return: 评论列表
        """
        result = []
        comments_has_more = 1
        comments_cursor = 0
        if str(start_cursor or "").strip():
            try:
                comments_cursor = int(str(start_cursor).strip())
            except ValueError:
                comments_cursor = 0
        while comments_has_more and len(result) < max_count:
            comments_res = await self.get_aweme_comments(aweme_id, comments_cursor)
            comments_has_more = comments_res.get("has_more", 0)
            comments_cursor = comments_res.get("cursor", 0)
            comments = comments_res.get("comments", [])
            if not comments:
                continue
            if len(result) + len(comments) > max_count:
                comments = comments[:max_count - len(result)]
            result.extend(comments)
            if callback:  # If there is a callback function, execute the callback function
                await callback(aweme_id, comments)
            if on_cursor and comments_has_more and comments_cursor:
                await on_cursor(str(comments_cursor))

            await asyncio.sleep(crawl_interval)
            if not is_fetch_sub_comments:
                continue
            # Get secondary reviews
            for comment in comments:
                reply_comment_total = comment.get("reply_comment_total")

                if reply_comment_total > 0:
                    comment_id = comment.get("cid")
                    sub_comments_has_more = 1
                    sub_comments_cursor = 0

                    while sub_comments_has_more:
                        sub_comments_res = await self.get_sub_comments(aweme_id, comment_id, sub_comments_cursor)
                        sub_comments_has_more = sub_comments_res.get("has_more", 0)
                        sub_comments_cursor = sub_comments_res.get("cursor", 0)
                        sub_comments = sub_comments_res.get("comments", [])

                        if not sub_comments:
                            continue
                        result.extend(sub_comments)
                        if callback:  # If there is a callback function, execute the callback function
                            await callback(aweme_id, sub_comments)
                        await asyncio.sleep(crawl_interval)
        return result

    async def get_user_info(self, sec_user_id: str):
        uri = "/aweme/v1/web/user/profile/other/"
        params = {
            "sec_user_id": sec_user_id,
            "publish_video_strategy_type": 2,
            "personal_center_strategy": 1,
        }
        return await self.get(uri, params)

    async def get_home_feed(self, count: int = 10, refresh_index: int = 1) -> Dict:
        """登录态首页推荐流；每次刷新返回一批新作品，靠 refresh_index 换批。"""
        uri = "/aweme/v1/web/tab/feed/"
        params = {
            "count": count,
            "refresh_index": refresh_index,
            "refer_id": "",
            "refer_type": "10",
            "video_type_select": 1,
        }
        return await self.get(uri, params)

    async def get_user_aweme_posts(self, sec_user_id: str, max_cursor: str = "") -> Dict:
        uri = "/aweme/v1/web/aweme/post/"
        params = {
            "sec_user_id": sec_user_id,
            "count": 18,
            "max_cursor": max_cursor,
            "locate_query": "false",
            "publish_video_strategy_type": 2,
        }
        return await self.get(uri, params)

    async def get_all_user_aweme_posts(
        self,
        sec_user_id: str,
        callback: Optional[Callable] = None,
        max_count: int = 0,
        published_after: int = 0,
        resume: str = "",
        boundary: int = 0,
        boundary_id: str = "",
        on_page: Optional[Callable[[List[Dict], str], Any]] = None,
    ):
        """
        Fetch a creator's posts.

        max_count > 0 keeps the newest N posts by create_time.
        published_after > 0 keeps posts published on/after that epoch second.
        resume="newer"/"older" continues from a local collection point and keeps
        posts after/before the exclusive epoch-second boundary (pinned repeats
        are skipped when moving older), capped by max_count. When combined with
        published_after, an older scan stops at that lower bound.
        All zero keeps the original page-by-page streaming behavior.
        """
        resume = str(resume or "").strip().lower()
        if resume not in {"", "newer", "older"}:
            raise ValueError(f"Unknown resume direction {resume!r}")
        if resume:
            if max_count < 0:
                raise ValueError("resume cannot be combined with a negative max_count")
            if boundary <= 0:
                raise ValueError("resume requires a positive boundary timestamp")
            return await self._collect_resumed_posts(
                sec_user_id,
                callback,
                max_count,
                resume,
                boundary,
                boundary_id,
                published_after,
                on_page,
            )

        if max_count > 0 and published_after > 0:
            raise ValueError("max_count and published_after cannot be combined")

        if max_count <= 0 and published_after <= 0:
            posts_has_more = 1
            max_cursor = ""
            result = []
            while posts_has_more == 1:
                aweme_post_res = await self.get_user_aweme_posts(sec_user_id, max_cursor)
                posts_has_more = aweme_post_res.get("has_more", 0)
                max_cursor = aweme_post_res.get("max_cursor")
                aweme_list = aweme_post_res.get("aweme_list") if aweme_post_res.get("aweme_list") else []
                utils.logger.info(f"[DouYinClient.get_all_user_aweme_posts] get sec_user_id:{sec_user_id} video len : {len(aweme_list)}")
                if callback:
                    await callback(aweme_list)
                if on_page:
                    await on_page(aweme_list, str(max_cursor or ""))
                result.extend(aweme_list)
            return result

        collected: List[Dict] = []
        seen_ids = set()
        posts_has_more = 1
        max_cursor = ""
        while posts_has_more == 1:
            aweme_post_res = await self.get_user_aweme_posts(sec_user_id, max_cursor)
            posts_has_more = aweme_post_res.get("has_more", 0)
            max_cursor = aweme_post_res.get("max_cursor")
            raw_list = aweme_post_res.get("aweme_list") or []
            page_items: List[Dict] = []
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                aweme_id = str(item.get("aweme_id") or "")
                if aweme_id and aweme_id in seen_ids:
                    continue
                if aweme_id:
                    seen_ids.add(aweme_id)
                page_items.append(item)
            collected.extend(page_items)
            if on_page:
                await on_page(page_items, str(max_cursor or ""))
            utils.logger.info(
                f"[DouYinClient.get_all_user_aweme_posts] get sec_user_id:{sec_user_id} "
                f"page len : {len(page_items)}, collected: {len(collected)}"
            )

            page_tail = _aweme_page_tail(page_items)
            if max_count > 0:
                if len(collected) >= max_count:
                    ranked = sorted(collected, key=_aweme_create_time, reverse=True)
                    cutoff = _aweme_create_time(ranked[max_count - 1])
                    # Later pages are older than this page's non-pinned tail, so they cannot beat the cutoff.
                    if page_tail is None or page_tail <= cutoff:
                        collected = ranked[:max_count]
                        break
            elif page_tail is None or page_tail < published_after:
                break

        if max_count > 0:
            selected = sorted(collected, key=_aweme_create_time, reverse=True)[:max_count]
        else:
            selected = [item for item in collected if _aweme_create_time(item) >= published_after]

        utils.logger.info(
            f"[DouYinClient.get_all_user_aweme_posts] selected {len(selected)} posts "
            f"(max_count={max_count}, published_after={published_after})"
        )
        if callback:
            await callback(selected)
        return selected

    async def _collect_resumed_posts(
        self,
        sec_user_id: str,
        callback: Optional[Callable],
        max_count: int,
        resume: str,
        boundary: int,
        boundary_id: str,
        published_after: int = 0,
        on_page: Optional[Callable[[List[Dict], str], Any]] = None,
    ) -> List[Dict]:
        collected: List[Dict] = []
        seen_ids = set()
        posts_has_more = 1
        max_cursor = ""
        while posts_has_more == 1:
            aweme_post_res = await self.get_user_aweme_posts(sec_user_id, max_cursor)
            posts_has_more = aweme_post_res.get("has_more", 0)
            max_cursor = aweme_post_res.get("max_cursor")
            raw_list = aweme_post_res.get("aweme_list") or []
            page_items: List[Dict] = []
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                aweme_id = str(item.get("aweme_id") or "")
                if aweme_id and aweme_id in seen_ids:
                    continue
                if aweme_id:
                    seen_ids.add(aweme_id)
                page_items.append(item)

            page_tail = _aweme_page_tail(page_items)
            for item in page_items:
                if resume == "older" and item.get("is_top"):
                    # Pinned repeats are already surfaced by regular crawls and sit far
                    # above the resume point; including them would save duplicates.
                    continue
                if _within_resume(item, resume, boundary, boundary_id, published_after):
                    collected.append(item)

            if on_page:
                await on_page(page_items, str(max_cursor or ""))

            utils.logger.info(
                f"[DouYinClient.get_all_user_aweme_posts] resume={resume} "
                f"sec_user_id:{sec_user_id} page len: {len(page_items)}, "
                f"matched: {len(collected)}, tail: {page_tail}, boundary: {boundary}"
            )

            if not posts_has_more:
                break
            if page_tail is None:
                break
            if resume == "newer" and page_tail <= boundary:
                break
            if resume == "older" and published_after > 0 and page_tail < published_after:
                break
            if max_count > 0 and len(collected) >= max_count:
                if resume == "older":
                    break
                ranked = sorted(collected, key=_aweme_create_time, reverse=True)
                cutoff = _aweme_create_time(ranked[max_count - 1])
                if page_tail <= cutoff:
                    break

        selected = sorted(collected, key=_aweme_create_time, reverse=True)
        if max_count > 0:
            selected = selected[:max_count]
        utils.logger.info(
            f"[DouYinClient.get_all_user_aweme_posts] resumed {resume} "
            f"selected {len(selected)} posts (max_count={max_count}, boundary={boundary})"
        )
        if callback:
            await callback(selected)
        return selected

    async def resolve_short_url(self, short_url: str) -> str:
        """
        解析抖音短链接,获取重定向后的真实URL
        Args:
            short_url: 短链接,如 https://v.douyin.com/iF12345ABC/
        Returns:
            重定向后的完整URL
        """
        url = short_url.strip()
        if not re.match(r"https?://", url, re.IGNORECASE):
            url = f"https://{url}"
        async with make_async_client(proxy=self.proxy, follow_redirects=False) as client:
            try:
                utils.logger.info(f"[DouYinClient.resolve_short_url] Resolving short URL: {url}")
                response = await client.get(url, timeout=10)

                # Short links usually return a 302 redirect
                if response.status_code in [301, 302, 303, 307, 308]:
                    redirect_url = response.headers.get("Location", "")
                    utils.logger.info(f"[DouYinClient.resolve_short_url] Resolved to: {redirect_url}")
                    return redirect_url
                else:
                    utils.logger.warning(f"[DouYinClient.resolve_short_url] Unexpected status code: {response.status_code}")
                    return ""
            except Exception as e:
                utils.logger.error(f"[DouYinClient.resolve_short_url] Failed to resolve short URL: {e}")
                return ""
