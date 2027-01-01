# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Headful offscreen Playwright browser fetcher for `network.mode === 'browser'` source plugins.

Design notes:
- Reuses `media_platform.douyin.human_verify.HEADFUL_OFFSCREEN_ARGS` so the Chromium
  window stays offscreen (`-32000,-32000`) and never pops up over the user's desktop,
  complying with AGENTS.md rule #4 (no duplicate launch-arg literals, no headless=True).
- Shares a lazy persistent browser context per proxy URL with idle auto-cleanup and
  bounded page concurrency.
- Enforces SSRF validation and declared domain allowlists before navigation and after
  redirects. Never attempts to solve, click through, or bypass CAPTCHAs or anti-bot
  challenges.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import paths
from media_platform.douyin.human_verify import HEADFUL_OFFSCREEN_ARGS

from . import net_guard

logger = logging.getLogger(__name__)

_IDLE_CLOSE_SECONDS = 120.0
_MAX_CONCURRENT_PAGES = 3
_ABORTED_RESOURCE_TYPES = frozenset({"image", "media", "font", "stylesheet"})
_SKIP_EXTRA_HEADERS = frozenset(
    {
        "cookie",
        "host",
        "user-agent",
        "content-length",
        "connection",
        "accept-encoding",
    }
)


def _is_context_closed_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return (
        "has been closed" in text
        or "browser has been closed" in text
        or "target closed" in text
        or "connection closed" in text
    )


def _profile_dir_for_proxy(proxy_url: Optional[str]) -> Path:
    key = (proxy_url or "direct").strip()
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    root = paths.RUNTIME_DIR / "source_browser_profiles" / f"ctx_{digest}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _login_profile_dir_for_host(host: str) -> Path:
    """Per-host profile also used by the visible browser-login verification."""
    clean_host = str(host or "").strip().lower()
    digest = hashlib.sha256(clean_host.encode("utf-8")).hexdigest()[:12]
    return paths.RUNTIME_DIR / "source_login_profiles" / digest


def _parse_cookie_header(cookie_header: str, target_url: str) -> list[dict[str, Any]]:
    parsed = urlparse(target_url)
    host = (parsed.hostname or "").strip().lower()
    if not host or not cookie_header.strip():
        return []
    secure = parsed.scheme.lower() == "https"
    parts = host.split(".")
    dot_domain = f".{'.'.join(parts[-2:])}" if len(parts) >= 2 else host
    cookies: list[dict[str, Any]] = []
    for part in cookie_header.split(";"):
        item = part.strip()
        if "=" not in item:
            continue
        name, val = item.split("=", 1)
        name = name.strip()
        if not name:
            continue
        is_cf = name == "cf_clearance" or name.startswith("__cf")
        cookies.append(
            {
                "name": name,
                "value": val.strip(),
                "domain": dot_domain if is_cf else host,
                "path": "/",
                "httpOnly": is_cf,
                "secure": True if is_cf else secure,
            }
        )
    return cookies


class _BrowserFetchPool:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._page_sem = asyncio.Semaphore(_MAX_CONCURRENT_PAGES)
        self._playwright: Any = None
        self._context: Any = None
        self._proxy_key: Optional[str] = None
        self._profile_key: Optional[str] = None
        self._warmed_hosts: set[str] = set()
        self._last_used: float = 0.0
        self._cleanup_task: Optional[asyncio.Task[None]] = None

    async def _ensure_context(
        self,
        proxy_url: Optional[str],
        profile_dir: Optional[Path] = None,
    ) -> Any:
        norm_proxy = (proxy_url or "").strip() or None
        target_dir = profile_dir or _profile_dir_for_proxy(norm_proxy)
        profile_key = str(target_dir)
        async with self._lock:
            if (
                self._context is not None
                and self._proxy_key == norm_proxy
                and self._profile_key == profile_key
            ):
                # 浏览器可能已被外部关闭或崩溃，残留的 context 句柄不可再用。
                try:
                    await self._context.cookies()
                except Exception:
                    await self._close_locked()
                else:
                    self._last_used = time.monotonic()
                    return self._context

            await self._close_locked()

            from tools.stealth_playwright import async_playwright

            pw = await async_playwright().start()
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": profile_key,
                "headless": False,
                "no_viewport": True,
                "args": list(HEADFUL_OFFSCREEN_ARGS),
                "ignore_https_errors": False,
            }
            if norm_proxy:
                launch_kwargs["proxy"] = {"server": norm_proxy}

            try:
                ctx = await pw.chromium.launch_persistent_context(**launch_kwargs)
            except Exception:
                await pw.stop()
                raise

            self._playwright = pw
            self._context = ctx
            self._proxy_key = norm_proxy
            self._profile_key = profile_key
            self._warmed_hosts = set()
            self._last_used = time.monotonic()
            self._schedule_idle_cleanup()
            return ctx

    def _schedule_idle_cleanup(self) -> None:
        if self._cleanup_task is not None and not self._cleanup_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._cleanup_task = loop.create_task(self._idle_watcher())
        except RuntimeError:
            pass

    async def _idle_watcher(self) -> None:
        try:
            while True:
                await asyncio.sleep(30.0)
                async with self._lock:
                    if self._context is None:
                        return
                    if time.monotonic() - self._last_used >= _IDLE_CLOSE_SECONDS:
                        await self._close_locked()
                        return
        except asyncio.CancelledError:
            return

    async def _close_locked(self) -> None:
        ctx = self._context
        pw = self._playwright
        self._context = None
        self._playwright = None
        self._proxy_key = None
        self._profile_key = None
        self._warmed_hosts = set()
        if ctx is not None:
            try:
                await ctx.close()
            except Exception:
                pass
        if pw is not None:
            try:
                await pw.stop()
            except Exception:
                pass

    async def close(self) -> None:
        async with self._lock:
            await self._close_locked()
        if self._cleanup_task is not None and not self._cleanup_task.done():
            self._cleanup_task.cancel()
            self._cleanup_task = None

    async def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: Optional[dict[str, str]] = None,
        proxy_url: Optional[str] = None,
        cookie_header: str = "",
        timeout_sec: float = 18.0,
        url_validator: Optional[Callable[[str], None]] = None,
    ) -> dict[str, Any]:
        net_guard.validate_external_url(url)
        if url_validator is not None:
            url_validator(url)

        req_method = str(method or "GET").upper()
        target_host = (urlparse(url).hostname or "").strip().lower()
        login_dir = _login_profile_dir_for_host(target_host)
        use_login_profile = login_dir.exists() and any(login_dir.iterdir())

        extra_headers = {
            str(k): str(v)
            for k, v in (headers or {}).items()
            if str(k).lower() not in _SKIP_EXTRA_HEADERS
        }
        parsed_cookies = _parse_cookie_header(cookie_header, url) if cookie_header.strip() else []

        for attempt in range(2):
            ctx = await self._ensure_context(
                proxy_url,
                profile_dir=login_dir if use_login_profile else None,
            )
            try:
                if parsed_cookies:
                    try:
                        cookies_to_add = parsed_cookies
                        if use_login_profile:
                            # The verified login profile may hold partitioned
                            # Cloudflare clearance cookies; injecting a flat copy
                            # under the same name can shadow/invalidate them.
                            existing = await ctx.cookies([url])
                            existing_names = {
                                str(c.get("name") or "")
                                for c in existing
                                if c.get("value")
                            }
                            cookies_to_add = [
                                c for c in parsed_cookies if c["name"] not in existing_names
                            ]
                        if cookies_to_add:
                            await ctx.add_cookies(cookies_to_add)
                    except Exception as exc:
                        if _is_context_closed_error(exc):
                            raise
                        logger.debug("source_browser_fetch add_cookies skipped: %s", exc)

                async with self._page_sem:
                    self._last_used = time.monotonic()
                    if req_method != "GET":
                        resp = await ctx.request.fetch(
                            url,
                            method=req_method,
                            headers=extra_headers or None,
                            timeout=int(timeout_sec * 1000),
                        )
                        final_url = str(resp.url or url)
                        net_guard.validate_external_url(final_url)
                        if url_validator is not None:
                            url_validator(final_url)
                        body_text = await resp.text()
                        return {
                            "status": int(resp.status),
                            "headers": dict(resp.headers),
                            "body": body_text,
                            "url": final_url,
                        }

                    page = await ctx.new_page()
                    try:
                        if extra_headers:
                            await page.set_extra_http_headers(extra_headers)

                        async def _route_handler(route: Any) -> None:
                            req = route.request
                            if req.resource_type in _ABORTED_RESOURCE_TYPES:
                                await route.abort()
                                return
                            try:
                                net_guard.validate_external_url(req.url)
                            except Exception:
                                await route.abort()
                                return
                            await route.continue_()

                        await page.route("**/*", _route_handler)

                        parsed_target = urlparse(url)
                        target_path = parsed_target.path or "/"
                        needs_warmup = (
                            req_method == "GET"
                            and (use_login_profile or "cf_clearance=" in cookie_header)
                            and target_host not in self._warmed_hosts
                            and target_path != "/index.php"
                            and parsed_target.scheme in ("http", "https")
                            and bool(parsed_target.netloc)
                        )
                        if needs_warmup:
                            warm_url = f"{parsed_target.scheme}://{parsed_target.netloc}/index.php"
                            try:
                                net_guard.validate_external_url(warm_url)
                                if url_validator is not None:
                                    url_validator(warm_url)
                                self._warmed_hosts.add(target_host)
                                await page.goto(
                                    warm_url,
                                    wait_until="domcontentloaded",
                                    timeout=max(5000, int(timeout_sec * 1000)),
                                )
                                # Give the site's first-party session cookies/challenge
                                # state time to settle before opening deep pages.
                                await asyncio.sleep(1.0)
                            except Exception:
                                self._warmed_hosts.add(target_host)

                        resp = await page.goto(
                            url,
                            wait_until="domcontentloaded",
                            timeout=int(timeout_sec * 1000),
                        )
                        final_url = str(page.url or (resp.url if resp else url))
                        net_guard.validate_external_url(final_url)
                        if url_validator is not None:
                            url_validator(final_url)

                        status = int(resp.status) if resp is not None else 200
                        resp_headers = dict(resp.headers) if resp is not None else {}
                        ctype = str(resp_headers.get("content-type") or "").lower()

                        if resp is not None and any(
                            tok in ctype for tok in ("application/json", "text/plain", "application/xml", "text/xml")
                        ):
                            try:
                                body_text = await resp.text()
                            except Exception:
                                body_text = await page.content()
                        else:
                            body_text = await page.content()

                        return {
                            "status": status,
                            "headers": resp_headers,
                            "body": body_text,
                            "url": final_url,
                        }
                    finally:
                        self._last_used = time.monotonic()
                        try:
                            await page.close()
                        except Exception:
                            pass
            except Exception as exc:
                if attempt == 0 and _is_context_closed_error(exc):
                    async with self._lock:
                        if self._context is ctx:
                            await self._close_locked()
                    continue
                raise
        raise RuntimeError("浏览器上下文不可用")


_POOL = _BrowserFetchPool()


async def fetch_via_browser(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict[str, str]] = None,
    proxy_url: Optional[str] = None,
    cookie_header: str = "",
    timeout_sec: float = 18.0,
    url_validator: Optional[Callable[[str], None]] = None,
) -> dict[str, Any]:
    """Fetch a URL using the shared headful offscreen Chromium context."""
    return await _POOL.fetch(
        url,
        method=method,
        headers=headers,
        proxy_url=proxy_url,
        cookie_header=cookie_header,
        timeout_sec=timeout_sec,
        url_validator=url_validator,
    )


async def close_browser_pool() -> None:
    """Close the shared browser context (for shutdown or test teardown)."""
    await _POOL.close()


def _cookie_matches_domains(cookie_domain: str, target_hosts: list[str]) -> bool:
    cd = str(cookie_domain or "").strip().lower().lstrip(".")
    if not cd:
        return False
    if not target_hosts:
        return True
    for h in target_hosts:
        clean_h = str(h or "").strip().lower().lstrip("*.")
        if not clean_h:
            continue
        if clean_h == cd or clean_h.endswith("." + cd) or cd.endswith("." + clean_h):
            return True
    return False


async def interactive_login_and_capture_cookies(
    url: str,
    *,
    domains: Optional[list[str]] = None,
    proxy_url: Optional[str] = None,
    timeout_sec: float = 180.0,
    link_patterns: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Open a visible headful browser for the user to log in and capture site cookies on close."""
    from tools.stealth_playwright import async_playwright
    from media_platform.douyin import human_verify

    target_url = str(url or "").strip()
    if not target_url:
        raise ValueError("缺少可登录的站点地址")
    parsed_host = (urlparse(target_url).hostname or "").lower()
    target_hosts = [d for d in (domains or []) if d]
    if parsed_host and parsed_host not in target_hosts:
        target_hosts.append(parsed_host)

    profile_dir = paths.RUNTIME_DIR / "source_login_profiles" / hashlib.sha256(
        (parsed_host or target_url).encode("utf-8")
    ).hexdigest()[:12]
    profile_dir.mkdir(parents=True, exist_ok=True)

    launch_kwargs: dict[str, Any] = {
        "headless": False,
        "no_viewport": True,
        "args": list(human_verify.HEADFUL_VISIBLE_ARGS),
    }
    if proxy_url:
        launch_kwargs["proxy"] = {"server": proxy_url}

    pw = await async_playwright().start()
    context = None
    last_cookies: list[dict[str, Any]] = []
    last_url = target_url
    try:
        context = await pw.chromium.launch_persistent_context(str(profile_dir), **launch_kwargs)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.bring_to_front()
        try:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        except Exception:
            pass

        # Anti-bot challenges are often applied to detail pages only. After the
        # homepage loads, open the first link matching the plugin's linkPatterns
        # so the user can pass verification on a real detail page in this same
        # browser (same UA/UA-CH/IP -> resulting clearance works for plugin calls).
        if link_patterns:
            safe_patterns = [str(p) for p in link_patterns if isinstance(p, str) and p.strip()][:12]
            if safe_patterns:
                match_js = """(patterns) => {
                  for (const a of document.querySelectorAll('a[href]')) {
                    const href = a.href;
                    if (!href || !/^https?:/i.test(href)) continue;
                    for (const p of patterns) {
                      try { if (new RegExp(p).test(href)) return href; } catch (e) {}
                    }
                  }
                  return '';
                }"""
                nav_js = """() => {
                  const out = [];
                  const skip = /(logout|signout|login|register|signup|exit|delete|quit)/i;
                  for (const a of document.querySelectorAll('a[href]')) {
                    try {
                      const u = new URL(a.href, location.href);
                      if (u.origin !== location.origin) continue;
                      if (skip.test(u.pathname + u.search)) continue;
                      if (u.pathname === '/' && !u.search) continue;
                      const v = u.pathname + u.search;
                      if (!out.includes(v)) out.push(v);
                    } catch (e) {}
                  }
                  return out.slice(0, 6);
                }"""
                detail_href = ""
                try:
                    detail_href = await page.evaluate(match_js, safe_patterns)
                    if not detail_href:
                        # Many sites serve a landing/login page at `/`; try its
                        # same-origin navigation links (e.g. /index.php) to reach
                        # a listing page that contains real detail links.
                        candidates = await page.evaluate(nav_js)
                        for rel in (candidates or [])[:6]:
                            try:
                                candidate_url = str(rel)
                                if candidate_url.startswith("/"):
                                    from urllib.parse import urljoin as _urljoin

                                    candidate_url = _urljoin(page.url, candidate_url)
                                cand_host = (urlparse(candidate_url).hostname or "").lower()
                                if not any(
                                    cand_host == h.lstrip("*.") or cand_host.endswith("." + h.lstrip("*."))
                                    for h in target_hosts
                                ):
                                    continue
                                await page.goto(candidate_url, wait_until="domcontentloaded", timeout=20000)
                                await asyncio.sleep(0.5)
                                detail_href = await page.evaluate(match_js, safe_patterns)
                                if detail_href:
                                    break
                            except Exception:
                                continue
                    if isinstance(detail_href, str) and detail_href:
                        parsed_detail = urlparse(detail_href)
                        detail_host = (parsed_detail.hostname or "").lower()
                        if detail_host and any(
                            detail_host == h.lstrip("*.") or detail_host.endswith("." + h.lstrip("*."))
                            for h in target_hosts
                        ):
                            await page.goto(detail_href, wait_until="domcontentloaded", timeout=30000)
                except Exception:
                    pass

        deadline = time.monotonic() + max(15.0, float(timeout_sec))
        while time.monotonic() < deadline:
            if page.is_closed():
                break
            try:
                cur_url = page.url or last_url
                last_url = cur_url
                cur_host = (urlparse(cur_url).hostname or "").lower()
                if cur_host and cur_host not in target_hosts:
                    target_hosts.append(cur_host)
                raw_cookies = await context.cookies()
                if raw_cookies:
                    last_cookies = raw_cookies
            except Exception:
                break
            await asyncio.sleep(0.8)
    finally:
        if context is not None:
            try:
                raw_cookies = await context.cookies()
                if raw_cookies:
                    last_cookies = raw_cookies
            except Exception:
                pass
            try:
                await context.close()
            except Exception:
                pass
        try:
            await pw.stop()
        except Exception:
            pass

    dedup: dict[str, str] = {}
    # Prefer regular top-level cookies; partitioned (CHIPS) cookies cannot be
    # replayed faithfully via a flat Cookie header.
    for partitioned_pass in (False, True):
        for c in last_cookies:
            name = str(c.get("name") or "").strip()
            val = str(c.get("value") or "")
            dom = str(c.get("domain") or "")
            if not name or name in dedup:
                continue
            is_partitioned = bool(c.get("partitionKey"))
            if is_partitioned != partitioned_pass:
                continue
            if _cookie_matches_domains(dom, target_hosts):
                dedup[name] = val

    cookie_header = "; ".join(f"{k}={v}" for k, v in dedup.items())
    return {
        "cookie": cookie_header,
        "cookie_count": len(dedup),
        "url": last_url,
    }
