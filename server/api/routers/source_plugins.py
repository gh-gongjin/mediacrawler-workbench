# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Sandboxed JS source plugin management and invocation endpoints."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
from typing import Any, Literal, Optional
from urllib.parse import quote, urljoin, urlparse, urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
import httpx
from pydantic import BaseModel, Field

from ..services import mobile_tunnel, net_guard, private_access, source_browser_fetch, source_runtime

router = APIRouter(prefix="/sources", tags=["sources"])


class InstallPluginPayload(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    code: str = Field(..., min_length=1)


class InvokePluginPayload(BaseModel):
    action: Literal[
        "search",
        "detail",
        "media",
        "reverseSearch",
        "comments",
        "textChapter",
        "chapter",
        "resolveImage",
        "onlineGame",
        "gameResources",
        "resolveGameResource",
        "tavernAsset",
    ]
    params: dict[str, Any] = Field(default_factory=dict)


class PluginConfigPayload(BaseModel):
    cookie: Optional[str] = None
    proxy_url: Optional[str] = None
    enabled: Optional[bool] = None
    pinned: Optional[bool] = None


class GlobalConfigPayload(BaseModel):
    default_proxy_url: Optional[str] = None
    health_interval_sec: Optional[int] = None


class ProxyTestPayload(BaseModel):
    proxy_url: Optional[str] = None


class HealthCheckPayload(BaseModel):
    only_enabled: bool = True
    background: bool = False


class ResolveLinkPayload(BaseModel):
    input: str = Field(..., min_length=1)


class ImportManifestPayload(BaseModel):
    manifest_url: str = Field(..., min_length=1)


@router.get("")
async def list_source_plugins():
    return {"plugins": await source_runtime.list_plugins()}


@router.get("/global-config")
def get_global_source_config():
    return source_runtime.get_global_config()


@router.put("/global-config")
async def update_global_source_config(body: GlobalConfigPayload):
    saved = source_runtime.save_global_config(
        default_proxy_url=body.default_proxy_url,
        health_interval_sec=body.health_interval_sec,
    )
    if body.health_interval_sec is not None:
        await source_runtime.reconfigure_health_scheduler(saved["health_interval_sec"])
    return saved


@router.get("/detect-proxy")
def detect_source_system_proxy():
    return source_runtime.detect_system_proxy()


_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


def _lan_ip_sort_key(ip_str: str) -> tuple[int, str]:
    addr = ipaddress.ip_address(ip_str)
    first = int(ip_str.split(".")[0])
    if ip_str.startswith("192.168."):
        return (0, ip_str)
    if first == 10:
        return (1, ip_str)
    if addr in _CGNAT_NET:
        return (2, ip_str)
    if addr.is_private:
        return (3, ip_str)
    return (4, ip_str)


def _detect_lan_ipv4_addresses() -> list[str]:
    found: list[str] = []

    def _add(ip_str: str) -> None:
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return
        if (
            addr.version != 4
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_unspecified
            or addr in _FAKE_IP_NET
        ):
            return
        if ip_str not in found:
            found.append(ip_str)

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            _add(sock.getsockname()[0])
        finally:
            sock.close()
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            _add(str(info[4][0]))
    except OSError:
        pass

    found.sort(key=_lan_ip_sort_key)
    return found


@router.get("/lan-access")
def get_lan_access_urls(request: Request):
    scheme = request.url.scheme or "http"
    port = request.url.port or int(os.environ.get("MW_PORT") or 8080)
    ips = _detect_lan_ipv4_addresses()
    token = private_access.get_access_token()
    urls = [
        private_access.build_private_entry_url(f"{scheme}://{ip}:{port}", token)
        for ip in ips
    ]
    primary_url = (
        urls[0]
        if urls
        else private_access.build_private_entry_url(f"{scheme}://127.0.0.1:{port}", token)
    )
    return {
        "primary_url": primary_url,
        "urls": urls,
        "port": port,
        "token_required": True,
    }


@router.get("/mobile-tunnel")
def get_mobile_tunnel_status():
    return mobile_tunnel.get_tunnel_status()


@router.post("/mobile-tunnel/start")
async def start_mobile_tunnel(request: Request):
    port = request.url.port or int(os.environ.get("MW_PORT") or 8080)
    try:
        return await mobile_tunnel.start_tunnel(port=port)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/mobile-tunnel/stop")
def stop_mobile_tunnel():
    return mobile_tunnel.stop_tunnel()


@router.post("/test-proxy")
async def test_source_proxy(body: Optional[ProxyTestPayload] = None):
    proxy = body.proxy_url if body is not None else None
    return await source_runtime.test_proxy_connectivity(proxy_url=proxy)


@router.get("/health-status")
def get_source_health_status():
    return source_runtime.get_health_scheduler_status()


@router.post("/health-check")
async def run_source_health_check(body: Optional[HealthCheckPayload] = None):
    only_enabled = body.only_enabled if body is not None else True
    background = body.background if body is not None else False
    if background:
        status = source_runtime.start_health_check_background(only_enabled=only_enabled)
        return {"ok": True, **status}
    summary = await source_runtime.run_health_check_all(only_enabled=only_enabled)
    return {"ok": True, **summary}


@router.post("/{plugin_id}/health-check")
async def run_single_source_health_check(plugin_id: str):
    res = await source_runtime.check_plugin_health(plugin_id)
    return {"ok": True, "health": res}


@router.post("/install")
async def install_source_plugin(body: InstallPluginPayload):
    try:
        return await source_runtime.install_plugin(body.id, body.code)
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{plugin_id}")
def delete_source_plugin(plugin_id: str):
    try:
        deleted = source_runtime.delete_plugin(plugin_id)
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="插件不存在")
    return {"ok": True}


@router.post("/{plugin_id}/browser-login")
async def browser_login_source_plugin(plugin_id: str):
    try:
        manifest = await source_runtime.invoke_plugin(plugin_id, "__manifest__", timeout_sec=5.0)
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    manifest_dict = manifest if isinstance(manifest, dict) else {}
    try:
        pinned = await source_runtime.get_plugin_allowed_domains(plugin_id)
    except Exception:
        pinned = []
    domains = [str(d) for d in (pinned or manifest_dict.get("domains") or []) if d]
    homepage = str(manifest_dict.get("homepage") or "").strip()
    if not homepage.startswith(("http://", "https://")):
        homepage = f"https://{domains[0].lstrip('*.')}" if domains else ""
    if not homepage:
        raise HTTPException(status_code=400, detail="该插件未声明站点地址或域名")

    proxy_url = source_runtime.effective_proxy_url(plugin_id)
    raw_link_patterns = manifest_dict.get("linkPatterns") or manifest_dict.get("link_patterns") or []
    link_patterns = [str(p) for p in raw_link_patterns if isinstance(p, str) and p.strip()]
    try:
        # Release the offscreen pool first so the visible verification window
        # can open the same per-host persistent profile without a lock clash.
        await source_browser_fetch.close_browser_pool()
        captured = await source_browser_fetch.interactive_login_and_capture_cookies(
            homepage,
            domains=domains,
            proxy_url=proxy_url,
            timeout_sec=180.0,
            link_patterns=link_patterns,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"浏览器登录取证失败: {exc}") from exc

    cookie_header = str(captured.get("cookie") or "").strip()
    if cookie_header:
        source_runtime.save_plugin_config(plugin_id, cookie=cookie_header)
    return {
        "ok": bool(cookie_header),
        "cookie": cookie_header,
        "cookie_count": int(captured.get("cookie_count") or 0),
        "url": str(captured.get("url") or homepage),
    }


@router.post("/{plugin_id}/invoke")
async def invoke_source_plugin(plugin_id: str, body: InvokePluginPayload):
    try:
        # Use install-time pinned domains instead of trusting a fresh manifest read.
        allowed = await source_runtime.get_plugin_allowed_domains(plugin_id)
        result = await source_runtime.invoke_plugin(
            plugin_id,
            body.action,
            body.params,
            allowed_domains=allowed,
        )
        return {"ok": True, "result": result}
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import-remote-manifest")
async def import_remote_manifest(body: ImportManifestPayload):
    """Fetch a remote source index.json and download its .js plugins into RUNTIME_DIR."""
    proxy_url = source_runtime.effective_global_proxy_url()
    try:
        raw, status, _ = await net_guard.fetch_bytes_resilient(
            body.manifest_url.strip(),
            idle_timeout=15.0,
            max_retries=1,
            validate_ssrf=True,
            proxy_url=proxy_url,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"拉取清单失败: {exc}") from exc

    if status < 200 or status >= 300:
        raise HTTPException(status_code=400, detail=f"清单请求返回 HTTP {status}")

    try:
        manifest_data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="清单文件不是有效的 JSON") from exc

    entries = manifest_data.get("sources") if isinstance(manifest_data, dict) else None
    if not isinstance(entries, list):
        raise HTTPException(status_code=400, detail="清单缺少 sources 数组")

    sem = asyncio.Semaphore(12)
    imported: list[str] = []
    failed: list[dict[str, str]] = []
    manifest_host = (urlsplit(body.manifest_url.strip()).hostname or "").lower()

    async def _download_one(entry: dict[str, Any]) -> None:
        file_name = str(entry.get("file") or "").strip()
        pid = str(entry.get("key") or file_name.removesuffix(".js")).strip()
        if not file_name or not source_runtime._PLUGIN_ID_RE.match(pid):
            return
        target_url = urljoin(body.manifest_url.strip(), file_name)
        if (urlsplit(target_url).hostname or "").lower() != manifest_host:
            failed.append({"id": pid, "error": "插件文件地址必须与清单同域"})
            return
        async with sem:
            try:
                js_bytes, js_status, _ = await net_guard.fetch_bytes_resilient(
                    target_url,
                    idle_timeout=15.0,
                    max_retries=1,
                    validate_ssrf=True,
                    proxy_url=proxy_url,
                )
                if js_status < 200 or js_status >= 300:
                    failed.append({"id": pid, "error": f"HTTP {js_status}"})
                    return
                js_code = js_bytes.decode("utf-8", errors="replace")
                await source_runtime.install_plugin(pid, js_code)
                imported.append(pid)
            except Exception as exc:
                failed.append({"id": pid, "error": str(exc)})

    await asyncio.gather(*(_download_one(e) for e in entries if isinstance(e, dict)))
    return {
        "ok": True,
        "total": len(entries),
        "imported_count": len(imported),
        "failed_count": len(failed),
        "failed": failed[:10],
    }


@router.get("/{plugin_id}/config")
def get_source_plugin_config(plugin_id: str):
    return source_runtime.get_plugin_config(plugin_id)


@router.put("/{plugin_id}/config")
def update_source_plugin_config(plugin_id: str, body: PluginConfigPayload):
    try:
        return source_runtime.save_plugin_config(
            plugin_id,
            cookie=body.cookie,
            proxy_url=body.proxy_url,
            enabled=body.enabled,
            pinned=body.pinned,
        )
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _build_proxy_headers(plugin_id: str, target_url: str = "") -> dict[str, str]:
    return await source_runtime.build_plugin_request_headers(
        plugin_id,
        target_url=target_url or None,
    )


def _ensure_installed_plugin(plugin_id: str) -> None:
    try:
        path = source_runtime._plugin_path(plugin_id)
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="插件不存在")


async def _allowed_proxy_domains(
    plugin_id: str, target_url: str
) -> tuple[list[str], dict[str, str], object]:
    """Resolve the plugin's pinned domains and build host-scoped headers.

    Raises 400 when the plugin declares no domains and 403 when the target URL
    is outside the declared allowlist. Returns ``(allowed, headers, validator)``.
    """
    allowed = await source_runtime.get_plugin_allowed_domains(plugin_id)
    if not allowed:
        raise HTTPException(status_code=400, detail="该插件未声明允许访问的域名，无法代理资源")
    try:
        source_runtime._check_domain_allowlist(target_url, allowed)
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    headers = await _build_proxy_headers(plugin_id, target_url)

    def _validator(next_url: str) -> None:
        source_runtime._check_domain_allowlist(next_url, allowed)

    return allowed, headers, _validator


@router.get("/{plugin_id}/image")
async def proxy_source_image(plugin_id: str, url: str = Query(..., min_length=1)):
    _ensure_installed_plugin(plugin_id)
    try:
        net_guard.validate_external_url(url)
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Image CDNs (e.g. 91's dynamic cdn77 hosts) are not always in the plugin
    # manifest allowlist. Fetch them only after public-URL/SSRF validation,
    # without plugin credentials (Referer is kept for hotlink checks), and
    # require the response to actually be an image.
    try:
        allowed = await source_runtime.get_plugin_allowed_domains(plugin_id)
    except Exception:
        allowed = []
    in_allowlist = bool(allowed) and source_runtime._url_matches_domains(url, allowed)
    headers = await _build_proxy_headers(plugin_id, url)
    proxy_url = source_runtime.effective_proxy_url(plugin_id)
    try:
        raw, status, resp_headers = await net_guard.fetch_bytes_resilient(
            url,
            headers=headers,
            idle_timeout=15.0,
            max_retries=1,
            validate_ssrf=True,
            proxy_url=proxy_url,
            max_bytes=30 * 1024 * 1024,
        )
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"图片代理请求失败: {exc}") from exc

    if status < 200 or status >= 400:
        raise HTTPException(status_code=502, detail=f"目标站返回 HTTP {status}")

    ctype = (resp_headers.get("content-type") or "image/jpeg").split(";")[0].strip()
    raw, media_type = await source_runtime.maybe_decrypt_plugin_image(
        plugin_id,
        raw,
        fallback_ctype=ctype,
    )
    if not media_type.lower().startswith("image/"):
        raise HTTPException(status_code=502, detail="目标资源不是图片")
    if not in_allowlist and not source_runtime._detect_image_mime(raw):
        raise HTTPException(status_code=502, detail="目标资源不是有效图片")
    return Response(
        content=raw,
        media_type=media_type,
        headers={
            "Cache-Control": "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _apply_stream_header_overrides(
    headers: dict[str, str],
    *,
    referer: str = "",
    origin: str = "",
) -> dict[str, str]:
    merged = dict(headers)
    clean_ref = referer.strip()
    if clean_ref and clean_ref.startswith(("http://", "https://")) and "\r" not in clean_ref and "\n" not in clean_ref:
        merged["Referer"] = clean_ref
    clean_orig = origin.strip()
    if clean_orig and clean_orig.startswith(("http://", "https://")) and "\r" not in clean_orig and "\n" not in clean_orig:
        merged["Origin"] = clean_orig
    return merged


async def _resolve_hls_proxy_policy(
    plugin_id: str,
    url: str,
    referer: str,
) -> tuple[list[str], dict[str, str], object, bool]:
    """Resolve HLS URL policy: allowlisted hosts keep credentials, dynamic CDNs
    (such as short-drama HLS hosts) are allowed only over public HTTPS when a
    referer from the plugin's allowlisted site is present.
    """
    try:
        allowed = await source_runtime.get_plugin_allowed_domains(plugin_id)
    except Exception:
        allowed = []
    if bool(allowed) and source_runtime._url_matches_domains(url, allowed):
        allowed2, headers, validator = await _allowed_proxy_domains(plugin_id, url)
        return allowed2, headers, validator, False

    parsed = urlparse(url)
    if parsed.scheme.lower() != "https" or parsed.username or parsed.password:
        raise source_runtime.SourcePluginError("HLS CDN 地址必须为公网 HTTPS")
    ref_parsed = urlparse(referer or "")
    ref_host = (ref_parsed.hostname or "").lower()
    if ref_parsed.scheme.lower() != "https" or not ref_host or not any(
        ref_host == str(d).lower().lstrip("*.") or ref_host.endswith("." + str(d).lower().lstrip("*."))
        for d in allowed
    ):
        raise source_runtime.SourcePluginError("HLS CDN 请求缺少合法的站点来源校验")
    headers = await _build_proxy_headers(plugin_id, url)

    def _validator(next_url: str) -> None:
        next_parsed = urlparse(next_url)
        if next_parsed.scheme.lower() != "https":
            raise net_guard.UnsafeNetworkTarget("HLS 重定向必须保持 HTTPS")
        net_guard.validate_external_url(next_url)

    return [], headers, _validator, True


@router.get("/{plugin_id}/hls")
async def proxy_source_hls(
    plugin_id: str,
    url: str = Query(..., min_length=1),
    referer: str = Query(""),
    origin: str = Query(""),
):
    _ensure_installed_plugin(plugin_id)
    try:
        net_guard.validate_external_url(url)
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        _allowed, base_headers, validator, allow_any_public = await _resolve_hls_proxy_policy(
            plugin_id, url, referer
        )
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    headers = _apply_stream_header_overrides(
        base_headers,
        referer=referer,
        origin=origin,
    )
    if allow_any_public:
        proxy_url = source_runtime.configured_proxy_url(plugin_id)
    else:
        proxy_url = source_runtime.effective_proxy_url(plugin_id)

    async def _fetch_hls(use_proxy: Optional[str]):
        return await net_guard.fetch_bytes_resilient(
            url,
            headers=headers,
            idle_timeout=15.0,
            max_retries=1,
            validate_ssrf=True,
            proxy_url=use_proxy,
            max_bytes=30 * 1024 * 1024,
            url_validator=validator,
            trust_env=False,
        )

    try:
        try:
            raw, status, resp_headers = await _fetch_hls(proxy_url)
        except Exception as first_exc:
            if allow_any_public and proxy_url:
                try:
                    raw, status, resp_headers = await _fetch_hls(None)
                except Exception:
                    raise first_exc
            else:
                raise
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"HLS 代理请求失败: {exc}") from exc

    if status < 200 or status >= 400:
        raise HTTPException(status_code=502, detail=f"目标站返回 HTTP {status}")

    is_m3u8 = ".m3u8" in url.lower() or raw.lstrip().startswith(b"#EXTM3U")
    if is_m3u8:
        extra_qs = ""
        if referer.strip():
            extra_qs += f"referer={quote(referer.strip(), safe='')}&"
        if origin.strip():
            extra_qs += f"origin={quote(origin.strip(), safe='')}&"
        rewritten = source_runtime.rewrite_m3u8_playlist(
            raw.decode("utf-8", errors="replace"),
            url,
            f"/api/sources/{quote(plugin_id, safe='')}/hls?{extra_qs}url=",
        )
        return Response(content=rewritten, media_type="application/vnd.apple.mpegurl")

    ctype = resp_headers.get("content-type") or "video/mp2t"
    return Response(content=raw, media_type=ctype.split(";")[0].strip())


async def _open_stream_safe_redirects(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    allowed_domains: list[str],
    max_redirects: int = 5,
    allow_any_public: bool = False,
) -> tuple[httpx.Response, str]:
    """Open a streaming upstream while validating every redirect hop.

    Sensitive headers (Cookie / Authorization) are stripped whenever the hop
    crosses to a different host, and every hop must stay inside the plugin's
    pinned domain allowlist. Dynamic media CDNs can opt into public HTTPS
    validation only (with no plugin credentials sent).
    """
    current_url = url
    current_headers = dict(headers)
    hops = 0
    while True:
        req = client.build_request(method, current_url, headers=current_headers)
        upstream = await client.send(req, stream=True)
        if upstream.status_code in (301, 302, 303, 307, 308):
            location = upstream.headers.get("location")
            if location and hops < max_redirects:
                next_url = urljoin(current_url, location.strip())
                net_guard.validate_external_url(next_url)
                if allow_any_public:
                    if urlsplit(next_url).scheme.lower() != "https":
                        raise net_guard.UnsafeNetworkTarget("媒体重定向必须保持 HTTPS")
                else:
                    source_runtime._check_domain_allowlist(next_url, allowed_domains)
                if (urlsplit(next_url).hostname or "").lower() != (urlsplit(current_url).hostname or "").lower():
                    for key in list(current_headers.keys()):
                        if key.lower() in ("cookie", "authorization", "proxy-authorization"):
                            current_headers.pop(key, None)
                await upstream.aclose()
                current_url = next_url
                hops += 1
                continue
        return upstream, current_url


_MEDIA_EXTENSIONS = (
    ".mp4",
    ".m4v",
    ".webm",
    ".mov",
    ".mp3",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".wav",
    ".flac",
)


async def _resolve_media_proxy_policy(
    plugin_id: str,
    url: str,
    referer: str,
) -> tuple[list[str], dict[str, str], bool]:
    """Return (allowed_domains, headers, allow_any_public) for the media proxy.

    Dynamic video CDNs are often outside the plugin's pinned manifest domains.
    For those we only allow public HTTPS media URLs requested from an
    allowlisted site page (Referer), and never attach plugin Cookie/Authorization.
    """
    try:
        allowed = await source_runtime.get_plugin_allowed_domains(plugin_id)
    except Exception:
        allowed = []
    in_allowlist = bool(allowed) and source_runtime._url_matches_domains(url, allowed)
    if in_allowlist:
        allowed2, headers, _validator = await _allowed_proxy_domains(plugin_id, url)
        return allowed2, headers, False

    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        raise source_runtime.SourcePluginError("插件未声明访问该媒体域名的权限")
    if not parsed.path.lower().endswith(_MEDIA_EXTENSIONS):
        raise source_runtime.SourcePluginError("目标媒体地址不是支持的音视频文件")
    ref_parsed = urlparse(referer or "")
    ref_host = (ref_parsed.hostname or "").lower()
    if ref_parsed.scheme.lower() != "https" or not ref_host or not any(
        ref_host == str(d).lower().lstrip("*.") or ref_host.endswith("." + str(d).lower().lstrip("*."))
        for d in allowed
    ):
        raise source_runtime.SourcePluginError("媒体 CDN 请求缺少合法的站点来源校验")
    headers = await _build_proxy_headers(plugin_id, url)
    return [], headers, True


@router.get("/{plugin_id}/media")
async def proxy_source_media(
    plugin_id: str,
    request: Request,
    url: str = Query(..., min_length=1),
    referer: str = Query(""),
    origin: str = Query(""),
):
    """Stream external MP4/audio through the plugin's proxy & headers with HTTP Range support."""
    _ensure_installed_plugin(plugin_id)
    try:
        net_guard.validate_external_url(url)
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        allowed, base_headers, allow_any_public = await _resolve_media_proxy_policy(
            plugin_id, url, referer
        )
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    headers = _apply_stream_header_overrides(
        base_headers,
        referer=referer,
        origin=origin,
    )
    range_header = request.headers.get("range")
    if range_header:
        headers["Range"] = range_header
    if allow_any_public:
        # 公网视频 CDN 默认直连，避免系统里自动探测到的本地代理拖慢或卡死首帧。
        proxy_url = source_runtime.configured_proxy_url(plugin_id)
    else:
        proxy_url = source_runtime.effective_proxy_url(plugin_id)

    async def _open_upstream(use_proxy: Optional[str]):
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=15.0, read=30.0, write=15.0, pool=15.0),
            follow_redirects=False,
            proxy=use_proxy or None,
            trust_env=False,
        )
        try:
            upstream, _final_url = await _open_stream_safe_redirects(
                client,
                "GET",
                url,
                headers=headers,
                allowed_domains=allowed,
                allow_any_public=allow_any_public,
            )
            return upstream, client
        except Exception:
            await client.aclose()
            raise

    upstream = None
    client = None
    try:
        try:
            upstream, client = await _open_upstream(proxy_url)
        except Exception as first_exc:
            # 显式配置的代理也可能临时不可用：公网 CDN 无凭据直连再试一次。
            if allow_any_public and proxy_url:
                try:
                    upstream, client = await _open_upstream(None)
                except Exception:
                    raise first_exc
            else:
                raise
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"媒体代理请求失败: {exc}") from exc
    assert upstream is not None and client is not None

    if upstream.status_code < 200 or upstream.status_code >= 400:
        status_code = upstream.status_code
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"目标站返回 HTTP {status_code}")

    passthrough_headers: dict[str, str] = {}
    for h in ("content-length", "content-range", "accept-ranges", "etag", "last-modified"):
        val = upstream.headers.get(h)
        if val:
            passthrough_headers[h] = val
    media_type = (upstream.headers.get("content-type") or "video/mp4").split(";")[0].strip()
    if allow_any_public and not media_type.lower().startswith(
        ("video/", "audio/", "application/octet-stream")
    ):
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail="目标资源不是音视频文件")

    async def _iter_stream():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        _iter_stream(),
        status_code=upstream.status_code,
        media_type=media_type,
        headers=passthrough_headers,
    )


@router.post("/resolve-link")
async def resolve_source_link(body: ResolveLinkPayload):
    """Match a pasted URL against installed plugins' linkPatterns, or recognize work codes (JAV/FC2/RJ)."""
    text = body.input.strip()
    plugins = await source_runtime.list_plugins()
    for p in plugins:
        if not p.get("valid"):
            continue
        manifest = p.get("manifest") or {}
        patterns = manifest.get("linkPatterns") or []
        for pat in patterns:
            try:
                m = re.search(str(pat), text, re.IGNORECASE)
            except re.error:
                continue
            if m:
                item_id = m.group(1) if m.lastindex and m.lastindex >= 1 else m.group(0)
                return {
                    "matched": True,
                    "match_type": "url",
                    "plugin_id": p["id"],
                    "plugin_name": manifest.get("name") or p["id"],
                    "item_id": item_id,
                }

    # Recognize standard work codes (voice RJ/VJ/BJ, FC2-PPV, JAV codes like SSIS-001 / 300MIUM-123)
    if re.match(r"^(?:RJ|VJ|BJ)\d{5,10}$", text, re.IGNORECASE):
        return {
            "matched": True,
            "match_type": "code",
            "code_kind": "voice",
            "code": text.upper(),
            "preferred_kind": "audio",
        }
    m_fc2 = re.match(r"^FC2[-_\s]?(?:PPV[-_\s]?)?(\d{5,8})$", text, re.IGNORECASE)
    if m_fc2:
        return {
            "matched": True,
            "match_type": "code",
            "code_kind": "jav",
            "code": f"FC2-PPV-{m_fc2.group(1)}",
            "preferred_kind": "video",
        }
    if re.match(r"^(?:\d{2,3})?[A-Z]{2,6}-\d{2,5}[A-Z]?$", text, re.IGNORECASE):
        return {
            "matched": True,
            "match_type": "code",
            "code_kind": "jav",
            "code": text.upper(),
            "preferred_kind": "video",
        }

    return {"matched": False}
