# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Network safety guard (SSRF protection with proxy fake-ip allowlist) and
resilient streaming fetch with idle-timeout + connection pool rebuild.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urljoin, urlsplit

import httpx

_FAKE_IP_V4 = ipaddress.ip_network("198.18.0.0/15")
_FAKE_IP_V6 = ipaddress.ip_network("2001:2::/48")
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_CREDENTIAL_HEADERS = {"cookie", "authorization", "proxy-authorization"}
DEFAULT_MAX_BYTES = 50 * 1024 * 1024


class UnsafeNetworkTarget(ValueError):
    """Raised when a URL points to a disallowed or unresolvable network target."""


class ResponseTooLargeError(ValueError):
    """Raised when an HTTP response exceeds the allowed byte limit."""


class _RouteTooSlow(Exception):
    """Internal signal: current proxy route is crawling, switch route instead."""


def _unwrap_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def is_allowed_ip(raw_ip: str) -> bool:
    """Return True if the IP is public or belongs to a proxy fake-ip benchmark range."""
    try:
        parsed = _unwrap_ip(ipaddress.ip_address(raw_ip.strip()))
    except ValueError:
        return False

    if isinstance(parsed, ipaddress.IPv4Address):
        if parsed in _FAKE_IP_V4:
            return True
    else:
        if parsed in _FAKE_IP_V6:
            return True

    if (
        parsed.is_private
        or parsed.is_loopback
        or parsed.is_link_local
        or parsed.is_multicast
        or parsed.is_reserved
        or parsed.is_unspecified
    ):
        return False
    return True


def validate_external_url(url: str) -> list[str]:
    """Validate URL scheme and resolved DNS addresses; return allowed IP strings."""
    parts = urlsplit(str(url or "").strip())
    if parts.scheme.lower() not in ("http", "https"):
        raise UnsafeNetworkTarget(f"不支持的协议: {parts.scheme or '(empty)'}")
    host = parts.hostname
    if not host:
        raise UnsafeNetworkTarget("URL 缺少主机名")

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
        if not is_allowed_ip(host):
            raise UnsafeNetworkTarget(f"拒绝访问受限 IP 地址: {host}")
        return [host]
    except ValueError:
        pass

    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeNetworkTarget(f"DNS 解析失败 ({host}): {exc}") from exc

    allowed: list[str] = []
    seen: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        ip_str = str(sockaddr[0])
        if ip_str in seen:
            continue
        seen.add(ip_str)
        if is_allowed_ip(ip_str):
            allowed.append(ip_str)

    if not allowed:
        raise UnsafeNetworkTarget(f"目标主机 {host} 解析结果全部为受限内网或保留地址")
    return allowed


async def fetch_bytes_resilient(
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    idle_timeout: float = 8.0,
    total_timeout: float = 45.0,
    max_retries: int = 1,
    validate_ssrf: bool = True,
    proxy_url: Optional[str] = None,
    max_bytes: Optional[int] = DEFAULT_MAX_BYTES,
    max_redirects: int = 5,
    url_validator: Optional[Callable[[str], None]] = None,
    trust_env: bool = True,
) -> tuple[bytes, int, dict[str, str]]:
    """Fetch GET resource with pre-redirect SSRF checks, byte cap, and retry on transient failure."""
    def _validate(target_url: str) -> None:
        if validate_ssrf:
            validate_external_url(target_url)
        if url_validator is not None:
            url_validator(target_url)

    _validate(url)

    last_exc: Optional[Exception] = None
    for attempt in range(max_retries + 1):
        timeout = httpx.Timeout(connect=idle_timeout, read=idle_timeout, write=idle_timeout, pool=idle_timeout)
        deadline = time.monotonic() + total_timeout if total_timeout and total_timeout > 0 else None
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                proxy=proxy_url or None,
                trust_env=trust_env,
            ) as client:
                current_url = url
                current_headers = dict(headers or {})
                hops = 0
                while True:
                    async with client.stream("GET", current_url, headers=current_headers) as resp:
                        if resp.status_code in _REDIRECT_STATUSES:
                            location = resp.headers.get("location")
                            if location and hops < max_redirects:
                                next_url = urljoin(current_url, location.strip())
                                _validate(next_url)
                                if (urlsplit(next_url).hostname or "").lower() != (
                                    urlsplit(current_url).hostname or ""
                                ).lower():
                                    # Never forward credentials to a different host on redirect.
                                    for key in list(current_headers.keys()):
                                        if key.lower() in (
                                            "cookie",
                                            "authorization",
                                            "proxy-authorization",
                                        ):
                                            current_headers.pop(key, None)
                                current_url = next_url
                                hops += 1
                                continue
                        chunks: list[bytes] = []
                        total_bytes = 0
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            if deadline is not None and time.monotonic() > deadline:
                                raise httpx.ReadTimeout(f"请求总耗时超过 {total_timeout}s")
                            if chunk:
                                total_bytes += len(chunk)
                                if max_bytes is not None and total_bytes > max_bytes:
                                    raise ResponseTooLargeError(f"响应体超过大小上限 ({max_bytes} bytes)")
                                chunks.append(chunk)
                        return b"".join(chunks), resp.status_code, dict(resp.headers)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt >= max_retries:
                raise
    assert last_exc is not None
    raise last_exc


async def download_file_resilient(
    url: str,
    dest_path: Path,
    *,
    headers: Optional[dict[str, str]] = None,
    idle_timeout: float = 20.0,
    max_retries: int = 4,
    max_total_attempts: int = 500,
    validate_ssrf: bool = True,
    proxy_url: Optional[str] = None,
    max_bytes: Optional[int] = 512 * 1024 * 1024,
    max_redirects: int = 5,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    fallback_direct: bool = True,
) -> tuple[int, dict[str, str]]:
    """Download a resource to disk with Range resume, idle timeout and retry.

    Writes to ``<dest>.part`` and atomically promotes it on completion. Transient
    connection drops keep the downloaded prefix and resume with ``Range`` from
    the current offset instead of restarting or buffering the whole file.

    When ``proxy_url`` is set, a no-progress failure rotates to a direct
    connection (``fallback_direct=True``); a dead local proxy or a proxy exit
    blocked by the media CDN therefore no longer fails the whole download.
    """
    def _validate(target_url: str) -> None:
        if validate_ssrf:
            validate_external_url(target_url)

    _validate(url)
    base_headers = dict(headers or {})
    lower_keys = {str(k).lower() for k in base_headers}
    if "accept" not in lower_keys:
        base_headers["Accept"] = "*/*"
    if "accept-encoding" not in lower_keys:
        base_headers["Accept-Encoding"] = "identity"

    part_path = dest_path.with_name(dest_path.name + ".part")
    part_path.parent.mkdir(parents=True, exist_ok=True)
    if part_path.exists() and max_bytes is not None and part_path.stat().st_size > max_bytes:
        part_path.unlink(missing_ok=True)

    routes: list[Optional[str]] = [proxy_url or None]
    if proxy_url and fallback_direct:
        routes.append(None)
    route_index = 0
    attempts = 0
    consecutive_failures = 0
    while True:
        attempts += 1
        active_proxy = routes[route_index % len(routes)]
        attempt_start_size = part_path.stat().st_size if part_path.exists() else 0
        try:
            offset = attempt_start_size
            timeout = httpx.Timeout(
                connect=min(idle_timeout, 15.0),
                read=idle_timeout,
                write=idle_timeout,
                pool=idle_timeout,
            )
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                proxy=active_proxy,
                trust_env=False,
            ) as client:
                current_url = url
                current_headers = dict(base_headers)
                hops = 0
                while True:
                    req_headers = dict(current_headers)
                    req_headers["Range"] = f"bytes={offset}-"
                    async with client.stream("GET", current_url, headers=req_headers) as resp:
                        status = resp.status_code
                        if status in _REDIRECT_STATUSES:
                            location = resp.headers.get("location")
                            if location and hops < max_redirects:
                                next_url = urljoin(current_url, location.strip())
                                _validate(next_url)
                                if (urlsplit(next_url).hostname or "").lower() != (
                                    urlsplit(current_url).hostname or ""
                                ).lower():
                                    for key in list(current_headers.keys()):
                                        if key.lower() in _CREDENTIAL_HEADERS:
                                            current_headers.pop(key, None)
                                current_url = next_url
                                hops += 1
                                continue
                        if status == 416 and offset > 0:
                            part_path.unlink(missing_ok=True)
                            raise httpx.RemoteProtocolError("分段下载范围失效，将从头重试")
                        if status not in (200, 206):
                            if status in (401, 403, 408, 425, 429, 500, 502, 503, 504):
                                raise httpx.RemoteProtocolError(f"媒体服务器暂时不可用: HTTP {status}")
                            raise ValueError(f"媒体下载失败: HTTP {status}")

                        content_type = str(resp.headers.get("content-type") or "").lower()
                        if "text/html" in content_type or "application/json" in content_type:
                            raise ValueError("媒体下载失败: 目标地址返回了网页或接口数据")

                        total = 0
                        if status == 206:
                            content_range = str(resp.headers.get("content-range") or "")
                            match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range, re.I)
                            if match:
                                start = int(match.group(1))
                                if match.group(3).isdigit():
                                    total = int(match.group(3))
                                if start == 0 and offset > 0:
                                    part_path.unlink(missing_ok=True)
                                    offset = 0
                                elif start != offset:
                                    part_path.unlink(missing_ok=True)
                                    raise httpx.RemoteProtocolError("分段偏移不一致，将从头重试")
                            elif offset > 0:
                                part_path.unlink(missing_ok=True)
                                raise httpx.RemoteProtocolError("缺少分段信息，将从头重试")
                        else:
                            if offset > 0:
                                part_path.unlink(missing_ok=True)
                                offset = 0
                            content_length = str(resp.headers.get("content-length") or "")
                            if content_length.isdigit():
                                total = int(content_length)

                        if total and max_bytes is not None and total > max_bytes:
                            raise ResponseTooLargeError(f"响应体超过大小上限 ({max_bytes} bytes)")

                        written = offset
                        window_started = time.monotonic()
                        window_bytes = 0
                        with part_path.open("ab" if offset > 0 else "wb") as fh:
                            async for chunk in resp.aiter_bytes(chunk_size=None):
                                if not chunk:
                                    continue
                                written += len(chunk)
                                if max_bytes is not None and written > max_bytes:
                                    raise ResponseTooLargeError(f"响应体超过大小上限 ({max_bytes} bytes)")
                                fh.write(chunk)
                                if progress_callback is not None:
                                    try:
                                        progress_callback(written, total)
                                    except Exception:
                                        pass
                                # A proxy that suddenly throttles to ~1 KB/s near
                                # the tail (while direct stays usable) would make
                                # no progress for minutes; rotate after 8s of slow
                                # transfer instead of waiting for a hard timeout.
                                window_bytes += len(chunk)
                                if active_proxy is not None and len(routes) > 1:
                                    window_elapsed = time.monotonic() - window_started
                                    if window_elapsed >= 8.0:
                                        if window_bytes < 24 * 1024 * window_elapsed:
                                            raise _RouteTooSlow("当前下载线路速度过慢，切换线路")
                                        window_started = time.monotonic()
                                        window_bytes = 0
                            fh.flush()

                        if total and written < total:
                            raise httpx.RemoteProtocolError(f"媒体连接中断 ({written}/{total} bytes)")
                        part_path.replace(dest_path)
                        return written, dict(resp.headers)
        except ResponseTooLargeError:
            part_path.unlink(missing_ok=True)
            raise
        except ValueError:
            part_path.unlink(missing_ok=True)
            raise
        except _RouteTooSlow as exc:
            # Keep every byte already on disk; immediately try the other route.
            consecutive_failures += 1
            if len(routes) > 1:
                route_index = (route_index + 1) % len(routes)
            if consecutive_failures > max_retries or attempts >= max_total_attempts:
                kept = part_path.stat().st_size if part_path.exists() else 0
                kept_note = (
                    f"，已保留 {kept / (1024 * 1024):.1f} MB 断点，重试可继续"
                    if kept > 0 else ""
                )
                raise ValueError(
                    f"媒体下载线路过慢，自动断点续传 {attempts} 次后仍失败{kept_note}"
                ) from exc
            await asyncio.sleep(0.2)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            current_size = part_path.stat().st_size if part_path.exists() else 0
            made_progress = current_size > attempt_start_size
            if made_progress:
                # The server dropped the connection mid-way but we kept bytes;
                # resume from the new offset without consuming the retry budget.
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                if len(routes) > 1:
                    route_index = (route_index + 1) % len(routes)
            if consecutive_failures > max_retries or attempts >= max_total_attempts:
                kept = part_path.stat().st_size if part_path.exists() else 0
                detail = (
                    "媒体下载超时（服务器长时间无响应）"
                    if isinstance(exc, httpx.TimeoutException)
                    else "媒体连接被服务器中断"
                )
                kept_note = (
                    f"，已保留 {kept / (1024 * 1024):.1f} MB 断点，重试可继续"
                    if kept > 0 else ""
                )
                raise ValueError(
                    f"{detail}，自动断点续传 {attempts} 次后仍失败{kept_note}"
                ) from exc
            delay = 0.2 if made_progress else min(1.0 * (2 ** max(0, consecutive_failures - 1)), 8.0)
            await asyncio.sleep(delay)
