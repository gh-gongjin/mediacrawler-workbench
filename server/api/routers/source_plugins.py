# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Sandboxed JS source plugin management and invocation endpoints."""

from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
from datetime import datetime, timezone
import hashlib
import io
import ipaddress
import json
import os
import re
import socket
import struct
import time
from typing import Any, Literal, Optional
from urllib.parse import quote, urljoin, urlparse, urlsplit
import zipfile
import zlib

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
import httpx
from pydantic import BaseModel, Field

import paths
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


class ImportPluginBundlePayload(BaseModel):
    archive_b64: str = Field(..., min_length=1)
    restore_configs: bool = True
    restore_cookies: bool = False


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


def _detect_mdns_hostname() -> tuple[str, str]:
    raw = (socket.gethostname() or "").strip().rstrip(".")
    if raw.lower().endswith(".local"):
        raw = raw[:-6].rstrip(".")
    if not raw or raw.lower() == "localhost":
        return "", ""
    # iOS / Android mDNS (Bonjour) does not reliably resolve Punycode xn--...local
    # hostnames derived from Chinese Windows PC names; only emit pure ASCII labels.
    if not re.fullmatch(r"[A-Za-z0-9-]+", raw):
        return "", ""
    return f"{raw.lower()}.local", f"{raw}.local"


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
    mdns_ascii, mdns_display_host = _detect_mdns_hostname()
    mdns_url = ""
    mdns_display = ""
    if mdns_ascii:
        mdns_url = private_access.build_private_entry_url(
            f"{scheme}://{mdns_ascii}:{port}", token
        )
        mdns_display = f"{mdns_display_host}:{port}"
        if urls:
            urls.insert(1, mdns_url)
        else:
            urls.append(mdns_url)
    primary_url = (
        urls[0]
        if urls
        else private_access.build_private_entry_url(f"{scheme}://127.0.0.1:{port}", token)
    )
    return {
        "primary_url": primary_url,
        "urls": urls,
        "mdns_url": mdns_url,
        "mdns_display": mdns_display,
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
    res = await source_runtime.check_plugin_health(plugin_id, allow_browser=True)
    return {"ok": True, "health": res}


@router.get("/export-bundle")
def export_source_plugin_bundle(
    include_configs: bool = Query(True),
    include_cookies: bool = Query(False),
):
    """Export all installed JS source plugins as a portable ZIP archive."""
    root = source_runtime._plugins_dir()
    files = (
        [f for f in sorted(root.glob("*.js")) if source_runtime._PLUGIN_ID_RE.match(f.stem)]
        if root.is_dir()
        else []
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            try:
                zf.writestr(f"plugins/{f.stem}.js", f.read_bytes())
            except OSError:
                continue
        if include_configs:
            safe_cfgs: dict[str, dict[str, Any]] = {}
            all_cfg = source_runtime._load_all_plugin_configs()
            for f in files:
                pid = f.stem
                raw = all_cfg.get(pid)
                if not isinstance(raw, dict):
                    continue
                row: dict[str, Any] = {}
                if "enabled" in raw:
                    row["enabled"] = bool(raw["enabled"])
                if "pinned" in raw:
                    row["pinned"] = bool(raw["pinned"])
                if raw.get("proxy_url"):
                    row["proxy_url"] = str(raw["proxy_url"])
                if include_cookies and raw.get("cookie"):
                    row["cookie"] = str(raw["cookie"])
                if row:
                    safe_cfgs[pid] = row
            zf.writestr("configs.json", json.dumps(safe_cfgs, ensure_ascii=False, indent=2))
        manifest = {
            "version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "plugin_count": len(files),
            "include_configs": include_configs,
            "include_cookies": include_cookies,
        }
        zf.writestr("bundle_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="shiliu-source-plugins.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/import-bundle")
async def import_source_plugin_bundle(body: ImportPluginBundlePayload):
    """Import a ZIP bundle of JS source plugins via install_plugin (with integrity pinning)."""
    try:
        raw = base64.b64decode(body.archive_b64.encode("ascii"), validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="插件包编码无效") from exc
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="插件包超过 25MB 上限")

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw), "r")
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=400, detail="插件包不是有效的 ZIP 文件") from exc

    imported: list[str] = []
    failed: list[dict[str, str]] = []
    config_restored = 0

    with zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or ".." in name.split("/") or not name.startswith("plugins/") or not name.endswith(".js"):
                continue
            rel = name[len("plugins/") :]
            if "/" in rel:
                continue
            pid = rel[:-3]
            if not source_runtime._PLUGIN_ID_RE.match(pid):
                failed.append({"id": pid, "error": "插件 ID 不合法"})
                continue
            if info.file_size > 2 * 1024 * 1024:
                failed.append({"id": pid, "error": "单个插件文件超过 2MB 上限"})
                continue
            try:
                js_code = zf.read(info).decode("utf-8", errors="replace")
                await source_runtime.install_plugin(pid, js_code)
                imported.append(pid)
            except Exception as exc:
                failed.append({"id": pid, "error": str(exc)})

        if body.restore_configs and "configs.json" in zf.namelist():
            try:
                cfg_map = json.loads(zf.read("configs.json").decode("utf-8"))
                if isinstance(cfg_map, dict):
                    for pid, cfg in cfg_map.items():
                        if not source_runtime._PLUGIN_ID_RE.match(str(pid)) or not isinstance(cfg, dict):
                            continue
                        try:
                            source_runtime.save_plugin_config(
                                str(pid),
                                enabled=bool(cfg["enabled"]) if "enabled" in cfg else None,
                                pinned=bool(cfg["pinned"]) if "pinned" in cfg else None,
                                proxy_url=str(cfg["proxy_url"]) if "proxy_url" in cfg else None,
                                cookie=(
                                    str(cfg["cookie"])
                                    if body.restore_cookies and "cookie" in cfg
                                    else None
                                ),
                            )
                            config_restored += 1
                        except Exception:
                            continue
            except Exception:
                pass

    return {
        "ok": True,
        "imported_count": len(imported),
        "failed_count": len(failed),
        "config_restored_count": config_restored,
        "failed": failed[:20],
    }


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
    health: Optional[dict[str, Any]] = None
    if cookie_header:
        source_runtime.save_plugin_config(plugin_id, cookie=cookie_header)
        try:
            health = await source_runtime.check_plugin_health(plugin_id, allow_browser=True)
        except Exception:
            health = None
    return {
        "ok": bool(cookie_header),
        "cookie": cookie_header,
        "cookie_count": int(captured.get("cookie_count") or 0),
        "url": str(captured.get("url") or homepage),
        **({"health": health} if health is not None else {}),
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


_IMG_CACHE_MAX_BYTES = 200 * 1024 * 1024
_IMG_CACHE_TTL_SEC = 7 * 86400
_IMG_CACHE_MAX_SINGLE = 10 * 1024 * 1024
_IMG_CACHE_LAST_EVICT = 0.0


def _img_cache_dir():
    return paths.RUNTIME_DIR / "source_image_cache"


def _img_cache_key(plugin_id: str, url: str) -> str:
    return hashlib.sha256(f"{plugin_id}\0{url}".encode("utf-8")).hexdigest()


def _img_cache_get(plugin_id: str, url: str) -> Optional[tuple[bytes, str]]:
    cache_dir = _img_cache_dir()
    key = _img_cache_key(plugin_id, url)
    bin_path = cache_dir / f"{key}.bin"
    meta_path = cache_dir / f"{key}.meta.json"
    if not bin_path.is_file() or not meta_path.is_file():
        return None
    try:
        st = bin_path.stat()
        if time.time() - st.st_mtime > _IMG_CACHE_TTL_SEC:
            bin_path.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        media_type = str(meta.get("media_type") or "image/jpeg")
        raw = bin_path.read_bytes()
        try:
            os.utime(bin_path, None)
        except OSError:
            pass
        return raw, media_type
    except (OSError, json.JSONDecodeError):
        return None


def _img_cache_evict_if_needed(force: bool = False) -> None:
    global _IMG_CACHE_LAST_EVICT
    now = time.monotonic()
    if not force and (now - _IMG_CACHE_LAST_EVICT) < 60.0:
        return
    _IMG_CACHE_LAST_EVICT = now
    cache_dir = _img_cache_dir()
    if not cache_dir.is_dir():
        return
    entries: list[tuple[float, int, Any]] = []
    total_bytes = 0
    wall_now = time.time()
    for bin_path in cache_dir.glob("*.bin"):
        try:
            st = bin_path.stat()
        except OSError:
            continue
        if wall_now - st.st_mtime > _IMG_CACHE_TTL_SEC:
            bin_path.unlink(missing_ok=True)
            bin_path.with_suffix(".meta.json").unlink(missing_ok=True)
            continue
        entries.append((st.st_mtime, st.st_size, bin_path))
        total_bytes += st.st_size
    if total_bytes <= _IMG_CACHE_MAX_BYTES:
        return
    entries.sort(key=lambda item: item[0])
    for _mtime, size, bin_path in entries:
        if total_bytes <= _IMG_CACHE_MAX_BYTES:
            break
        try:
            bin_path.unlink(missing_ok=True)
            bin_path.with_suffix(".meta.json").unlink(missing_ok=True)
            total_bytes -= size
        except OSError:
            pass


def _img_cache_put(plugin_id: str, url: str, raw: bytes, media_type: str) -> None:
    if not raw or len(raw) > _IMG_CACHE_MAX_SINGLE:
        return
    try:
        cache_dir = _img_cache_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
        key = _img_cache_key(plugin_id, url)
        bin_path = cache_dir / f"{key}.bin"
        meta_path = cache_dir / f"{key}.meta.json"
        bin_tmp = cache_dir / f"{key}.{os.getpid()}.{time.time_ns()}.bin.tmp"
        meta_tmp = cache_dir / f"{key}.{os.getpid()}.{time.time_ns()}.meta.tmp"
        bin_tmp.write_bytes(raw)
        os.replace(bin_tmp, bin_path)
        meta_tmp.write_text(
            json.dumps({"media_type": media_type}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(meta_tmp, meta_path)
        _img_cache_evict_if_needed()
    except OSError:
        pass


@router.get("/{plugin_id}/image")
async def proxy_source_image(plugin_id: str, url: str = Query(..., min_length=1)):
    _ensure_installed_plugin(plugin_id)
    try:
        net_guard.validate_external_url(url)
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    cached_img = _img_cache_get(plugin_id, url)
    if cached_img is not None:
        raw_cached, media_type_cached = cached_img
        return Response(
            content=raw_cached,
            media_type=media_type_cached,
            headers={
                "Cache-Control": "public, max-age=86400",
                "X-Content-Type-Options": "nosniff",
                "X-Image-Cache": "HIT",
            },
        )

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
    _img_cache_put(plugin_id, url, raw, media_type)
    return Response(
        content=raw,
        media_type=media_type,
        headers={
            "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "X-Image-Cache": "MISS",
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


_HLS_CLIENTS: dict[str, httpx.AsyncClient] = {}
_HLS_SEG_CACHE: OrderedDict[str, tuple[float, bytes, str]] = OrderedDict()
_HLS_INFLIGHT: dict[str, asyncio.Task[Optional[tuple[bytes, str]]]] = {}
_HLS_NEXT_MAP: OrderedDict[str, list[str]] = OrderedDict()
_HLS_PREFETCH_SEM: Optional[asyncio.Semaphore] = None
_HLS_CACHE_MAX_ITEMS = 8
_HLS_CACHE_MAX_BYTES = 32 * 1024 * 1024
_HLS_CACHE_TTL_SEC = 120.0
_HLS_NEXT_MAX_ITEMS = 2000
_HLS_PREFETCH_MAX_BYTES = 16 * 1024 * 1024
_HLS_KEY_URI_RE = re.compile(r'URI="([^"]+)"', re.IGNORECASE)
_CDN_NEEDS_PROXY_HOSTS: OrderedDict[str, float] = OrderedDict()
_CDN_PROXY_HOST_MAX = 256
_CDN_PROXY_HOST_TTL_SEC = 1800.0


def _host_prefers_proxy(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    ts = _CDN_NEEDS_PROXY_HOSTS.get(host)
    if ts is None:
        return False
    if time.monotonic() - ts > _CDN_PROXY_HOST_TTL_SEC:
        _CDN_NEEDS_PROXY_HOSTS.pop(host, None)
        return False
    _CDN_NEEDS_PROXY_HOSTS.move_to_end(host)
    return True


def _mark_host_needs_proxy(url: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return
    _CDN_NEEDS_PROXY_HOSTS[host] = time.monotonic()
    _CDN_NEEDS_PROXY_HOSTS.move_to_end(host)
    while len(_CDN_NEEDS_PROXY_HOSTS) > _CDN_PROXY_HOST_MAX:
        _CDN_NEEDS_PROXY_HOSTS.popitem(last=False)


_MEDIA_CLIENTS: dict[str, httpx.AsyncClient] = {}


def _proxy_candidates(plugin_id: str, url: str, allow_any_public: bool) -> list[Optional[str]]:
    if not allow_any_public:
        return [source_runtime.effective_proxy_url(plugin_id)]
    configured = source_runtime.configured_proxy_url(plugin_id)
    auto_proxy = source_runtime.effective_proxy_url(plugin_id)
    if configured:
        return [configured, None]
    if auto_proxy and (_host_prefers_proxy(url) or source_runtime.plugin_prefers_proxy(plugin_id)):
        return [auto_proxy, None]
    if auto_proxy:
        return [None, auto_proxy]
    return [None]


def _get_media_client(proxy_url: Optional[str]) -> httpx.AsyncClient:
    key = proxy_url or "__direct__"
    client = _MEDIA_CLIENTS.get(key)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=15.0),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=60.0),
            follow_redirects=False,
            proxy=proxy_url or None,
            trust_env=False,
        )
        _MEDIA_CLIENTS[key] = client
    return client


def _get_hls_client(proxy_url: Optional[str]) -> httpx.AsyncClient:
    key = proxy_url or "__direct__"
    client = _HLS_CLIENTS.get(key)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=25.0, write=10.0, pool=10.0),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=60.0),
            follow_redirects=False,
            proxy=proxy_url,
            trust_env=False,
        )
        _HLS_CLIENTS[key] = client
    return client


def _get_hls_prefetch_sem() -> asyncio.Semaphore:
    global _HLS_PREFETCH_SEM
    if _HLS_PREFETCH_SEM is None:
        _HLS_PREFETCH_SEM = asyncio.Semaphore(3)
    return _HLS_PREFETCH_SEM


def _hls_cache_get(url: str) -> Optional[tuple[bytes, str]]:
    entry = _HLS_SEG_CACHE.get(url)
    if entry is None:
        return None
    ts, raw, ctype = entry
    if time.monotonic() - ts > _HLS_CACHE_TTL_SEC:
        _HLS_SEG_CACHE.pop(url, None)
        return None
    _HLS_SEG_CACHE.move_to_end(url)
    return raw, ctype


def _hls_cache_put(url: str, raw: bytes, ctype: str) -> None:
    if not raw or len(raw) > _HLS_PREFETCH_MAX_BYTES:
        return
    _HLS_SEG_CACHE[url] = (time.monotonic(), raw, ctype)
    _HLS_SEG_CACHE.move_to_end(url)
    while len(_HLS_SEG_CACHE) > _HLS_CACHE_MAX_ITEMS:
        _HLS_SEG_CACHE.popitem(last=False)
    total_bytes = sum(len(item[1]) for item in _HLS_SEG_CACHE.values())
    while total_bytes > _HLS_CACHE_MAX_BYTES and _HLS_SEG_CACHE:
        _, (_, evicted, _) = _HLS_SEG_CACHE.popitem(last=False)
        total_bytes -= len(evicted)


def _extract_m3u8_prefetch_targets(playlist_text: str, base_url: str) -> tuple[list[str], list[str]]:
    key_urls: list[str] = []
    seg_urls: list[str] = []
    for raw_line in playlist_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-KEY"):
            m = _HLS_KEY_URI_RE.search(line)
            if m and m.group(1):
                key_urls.append(urljoin(base_url, m.group(1).strip()))
            continue
        if line.startswith("#"):
            continue
        resolved = urljoin(base_url, line)
        if ".m3u8" not in resolved.lower():
            seg_urls.append(resolved)
    return key_urls, seg_urls


def _schedule_hls_prefetch(
    urls: list[str],
    *,
    plugin_id: str,
    headers: dict[str, str],
    allowed_domains: list[str],
    allow_any_public: bool,
) -> None:
    for u in urls:
        if not u or _hls_cache_get(u) is not None or u in _HLS_INFLIGHT:
            continue

        async def _worker(target_url: str) -> Optional[tuple[bytes, str]]:
            sem = _get_hls_prefetch_sem()
            try:
                async with sem:
                    net_guard.validate_external_url(target_url)

                    async def _open(use_proxy: Optional[str]):
                        return await _open_stream_safe_redirects(
                            _get_hls_client(use_proxy),
                            "GET",
                            target_url,
                            headers=headers,
                            allowed_domains=allowed_domains,
                            allow_any_public=allow_any_public,
                        )

                    candidates = _proxy_candidates(plugin_id, target_url, allow_any_public)
                    resp = None
                    for use_proxy in candidates:
                        try:
                            resp, _ = await _open(use_proxy)
                            if allow_any_public and use_proxy and candidates[0] is None:
                                _mark_host_needs_proxy(target_url)
                            break
                        except Exception:
                            resp = None
                            continue
                    if resp is None:
                        return None
                    try:
                        if resp.status_code < 200 or resp.status_code >= 400:
                            return None
                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            total += len(chunk)
                            if total > _HLS_PREFETCH_MAX_BYTES:
                                return None
                            chunks.append(chunk)
                        raw = b"".join(chunks)
                        ctype = (resp.headers.get("content-type") or "video/mp2t").split(";")[0].strip()
                        if ctype.lower() == "image/png" or raw.startswith(b"\x89PNG\r\n\x1a\n"):
                            unwrapped = _unwrap_png_hls_payload(raw)
                            if unwrapped is not None:
                                raw = unwrapped
                                ctype = "video/mp2t"
                        _hls_cache_put(target_url, raw, ctype)
                        return raw, ctype
                    finally:
                        await resp.aclose()
            except Exception:
                return None
            finally:
                _HLS_INFLIGHT.pop(target_url, None)

        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_worker(u))
            _HLS_INFLIGHT[u] = task
        except RuntimeError:
            pass


_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _unwrap_png_hls_payload(raw: bytes) -> Optional[bytes]:
    """Decode ``roUd`` custom PNG chunk wrapping HLS playlists or MPEG-TS segments."""
    if not raw or not raw.startswith(_PNG_SIG):
        return None
    off = 8
    total = len(raw)
    while off + 8 <= total:
        length, ctype = struct.unpack(">I4s", raw[off : off + 8])
        data_start = off + 8
        data_end = data_start + length
        if data_end > total:
            break
        if ctype == b"roUd" and length >= 2:
            flag = raw[data_start]
            payload = raw[data_start + 1 : data_end]
            if flag == 0x00:
                return payload
            if flag == 0x01:
                try:
                    return zlib.decompress(payload)
                except zlib.error:
                    return None
            return None
        off = data_end + 4
        if ctype == b"IEND":
            break
    return None


_HLS_SEGMENT_EXTENSIONS = (
    ".ts",
    ".m4s",
    ".mp4",
    ".m4a",
    ".aac",
    ".key",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bin",
)


def _is_hls_playlist_candidate(url: str) -> bool:
    parsed = urlsplit(str(url or ""))
    path_low = parsed.path.lower()
    full_low = str(url or "").lower()
    if any(path_low.endswith(ext) for ext in _HLS_SEGMENT_EXTENSIONS):
        return False
    return (
        ".m3u8" in full_low
        or "/hls/" in path_low
        or path_low.endswith("/hls")
        or "/m3u8" in path_low
    )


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
        allowed_domains, base_headers, validator, allow_any_public = await _resolve_hls_proxy_policy(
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
    proxy_order = _proxy_candidates(plugin_id, url, allow_any_public)

    if not _is_hls_playlist_candidate(url):
        next_urls = _HLS_NEXT_MAP.get(url)
        if next_urls:
            _schedule_hls_prefetch(
                next_urls,
                plugin_id=plugin_id,
                headers=headers,
                allowed_domains=allowed_domains,
                allow_any_public=allow_any_public,
            )
        cached = _hls_cache_get(url)
        if cached is not None:
            raw_cached, ctype_cached = cached
            return Response(
                content=raw_cached,
                media_type=ctype_cached,
                headers={"Cache-Control": "private, max-age=120"},
            )
        inflight = _HLS_INFLIGHT.get(url)
        if inflight is not None:
            fetched = await inflight
            if fetched is not None:
                raw_inf, ctype_inf = fetched
                return Response(
                    content=raw_inf,
                    media_type=ctype_inf,
                    headers={"Cache-Control": "private, max-age=120"},
                )

        async def _open_seg(use_proxy: Optional[str]):
            return await _open_stream_safe_redirects(
                _get_hls_client(use_proxy),
                "GET",
                url,
                headers=headers,
                allowed_domains=allowed_domains,
                allow_any_public=allow_any_public,
            )

        seg_resp = None
        last_exc: Optional[Exception] = None
        try:
            for idx, use_proxy in enumerate(proxy_order):
                try:
                    seg_resp, _ = await _open_seg(use_proxy)
                    if (
                        (seg_resp.status_code in (403, 410, 451) or seg_resp.status_code >= 500)
                        and idx + 1 < len(proxy_order)
                    ):
                        code = seg_resp.status_code
                        await seg_resp.aclose()
                        seg_resp = None
                        last_exc = RuntimeError(f"目标站返回 HTTP {code}")
                        continue
                    if allow_any_public and use_proxy and idx > 0 and proxy_order[0] is None:
                        _mark_host_needs_proxy(url)
                    break
                except (net_guard.UnsafeNetworkTarget, source_runtime.SourcePluginError):
                    raise
                except Exception as exc:
                    last_exc = exc
            if seg_resp is None:
                raise last_exc or RuntimeError("无法连接 HLS 分片源")
        except net_guard.UnsafeNetworkTarget as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except source_runtime.SourcePluginError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"HLS 代理请求失败: {exc}") from exc

        if seg_resp.status_code < 200 or seg_resp.status_code >= 400:
            code = seg_resp.status_code
            await seg_resp.aclose()
            raise HTTPException(status_code=502, detail=f"目标站返回 HTTP {code}")

        seg_ctype = (seg_resp.headers.get("content-type") or "video/mp2t").split(";")[0].strip()

        if seg_ctype.lower() == "image/png" or urlsplit(url).path.lower().endswith(".png"):
            chunks_seg: list[bytes] = []
            seg_total = 0
            try:
                async for chunk in seg_resp.aiter_bytes(chunk_size=65536):
                    seg_total += len(chunk)
                    if seg_total > 32 * 1024 * 1024:
                        raise HTTPException(status_code=502, detail="HLS 分片超过大小限制")
                    chunks_seg.append(chunk)
            finally:
                await seg_resp.aclose()
            seg_raw = b"".join(chunks_seg)
            unwrapped_seg = _unwrap_png_hls_payload(seg_raw)
            if unwrapped_seg is not None:
                return Response(
                    content=unwrapped_seg,
                    media_type="video/mp2t",
                    headers={"Cache-Control": "private, max-age=120"},
                )
            return Response(
                content=seg_raw,
                media_type=seg_ctype,
                headers={"Cache-Control": "private, max-age=120"},
            )

        async def _stream_seg():
            try:
                async for chunk in seg_resp.aiter_bytes(chunk_size=65536):
                    yield chunk
            finally:
                await seg_resp.aclose()

        return StreamingResponse(
            _stream_seg(),
            media_type=seg_ctype,
            headers={"Cache-Control": "private, max-age=120"},
        )

    redirect_allow_any_public = allow_any_public or urlparse(url).scheme.lower() == "https"

    async def _fetch_hls(use_proxy: Optional[str]):
        resp, final_u = await _open_stream_safe_redirects(
            _get_hls_client(use_proxy),
            "GET",
            url,
            headers=headers,
            allowed_domains=allowed_domains,
            allow_any_public=redirect_allow_any_public,
        )
        try:
            st_code = resp.status_code
            hdrs = dict(resp.headers)
            if (st_code in (403, 410, 451) or st_code >= 500):
                return b"", st_code, hdrs, final_u
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes(chunk_size=65536):
                total += len(chunk)
                if total > 30 * 1024 * 1024:
                    raise RuntimeError("HLS 播放列表超过大小限制")
                chunks.append(chunk)
            return b"".join(chunks), st_code, hdrs, final_u
        finally:
            await resp.aclose()

    raw = b""
    status = 0
    resp_headers: dict[str, str] = {}
    final_url = url
    last_m3u8_exc: Optional[Exception] = None
    got_m3u8 = False
    try:
        for idx, use_proxy in enumerate(proxy_order):
            try:
                raw, status, resp_headers, final_url = await _fetch_hls(use_proxy)
                if (
                    (status in (403, 410, 451) or status >= 500)
                    and idx + 1 < len(proxy_order)
                ):
                    last_m3u8_exc = RuntimeError(f"目标站返回 HTTP {status}")
                    continue
                if allow_any_public and use_proxy and idx > 0 and proxy_order[0] is None:
                    _mark_host_needs_proxy(url)
                got_m3u8 = True
                break
            except (net_guard.UnsafeNetworkTarget, source_runtime.SourcePluginError):
                raise
            except Exception as exc:
                last_m3u8_exc = exc
        if not got_m3u8:
            raise last_m3u8_exc or RuntimeError("无法获取 HLS 播放列表")
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"HLS 代理请求失败: {exc}") from exc

    if status < 200 or status >= 400:
        raise HTTPException(status_code=502, detail=f"目标站返回 HTTP {status}")

    if raw.startswith(_PNG_SIG):
        unwrapped_playlist = _unwrap_png_hls_payload(raw)
        if unwrapped_playlist is not None:
            raw = unwrapped_playlist

    is_m3u8 = ".m3u8" in final_url.lower() or raw.lstrip().startswith(b"#EXTM3U")
    if is_m3u8:
        raw_text = raw.decode("utf-8", errors="replace")
        key_urls, seg_urls = _extract_m3u8_prefetch_targets(raw_text, final_url)
        for idx, seg_u in enumerate(seg_urls):
            nxt = seg_urls[idx + 1 : idx + 3]
            if nxt:
                _HLS_NEXT_MAP[seg_u] = nxt
                _HLS_NEXT_MAP.move_to_end(seg_u)
        while len(_HLS_NEXT_MAP) > _HLS_NEXT_MAX_ITEMS:
            _HLS_NEXT_MAP.popitem(last=False)
        prefetch_list = key_urls[:2] + seg_urls[:2]
        if prefetch_list:
            _schedule_hls_prefetch(
                prefetch_list,
                plugin_id=plugin_id,
                headers=headers,
                allowed_domains=allowed_domains,
                allow_any_public=redirect_allow_any_public,
            )
        effective_ref = referer.strip()
        if not effective_ref and not allow_any_public and urlparse(url).hostname:
            effective_ref = f"https://{urlparse(url).hostname}/"
        extra_qs = ""
        if effective_ref:
            extra_qs += f"referer={quote(effective_ref, safe='')}&"
        if origin.strip():
            extra_qs += f"origin={quote(origin.strip(), safe='')}&"
        rewritten = source_runtime.rewrite_m3u8_playlist(
            raw_text,
            final_url,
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
    proxy_order = _proxy_candidates(plugin_id, url, allow_any_public)
    has_fallback = len(proxy_order) > 1

    async def _open_upstream(use_proxy: Optional[str]):
        client = _get_media_client(use_proxy)
        upstream, _final_url = await _open_stream_safe_redirects(
            client,
            "GET",
            url,
            headers=headers,
            allowed_domains=allowed,
            allow_any_public=allow_any_public,
        )
        return upstream

    upstream = None
    last_exc: Optional[Exception] = None
    try:
        for idx, use_proxy in enumerate(proxy_order):
            try:
                upstream = await _open_upstream(use_proxy)
                if (
                    (upstream.status_code in (403, 410, 451) or upstream.status_code >= 500)
                    and idx + 1 < len(proxy_order)
                ):
                    code = upstream.status_code
                    await upstream.aclose()
                    upstream = None
                    last_exc = RuntimeError(f"目标站返回 HTTP {code}")
                    continue
                if allow_any_public and use_proxy and idx > 0 and proxy_order[0] is None:
                    _mark_host_needs_proxy(url)
                break
            except (net_guard.UnsafeNetworkTarget, source_runtime.SourcePluginError):
                raise
            except Exception as exc:
                last_exc = exc
        if upstream is None:
            raise last_exc or RuntimeError("无法连接媒体源")
    except net_guard.UnsafeNetworkTarget as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except source_runtime.SourcePluginError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"媒体代理请求失败: {exc}") from exc
    assert upstream is not None

    if upstream.status_code < 200 or upstream.status_code >= 400:
        status_code = upstream.status_code
        await upstream.aclose()
        raise HTTPException(status_code=502, detail=f"目标站返回 HTTP {status_code}")

    passthrough_headers: dict[str, str] = {}
    for h in ("content-length", "content-range", "accept-ranges", "etag", "last-modified"):
        val = upstream.headers.get(h)
        if val:
            passthrough_headers[h] = val
    passthrough_headers.setdefault("accept-ranges", "bytes")
    media_type = (upstream.headers.get("content-type") or "video/mp4").split(";")[0].strip()
    if allow_any_public and not media_type.lower().startswith(
        ("video/", "audio/", "application/octet-stream")
    ):
        await upstream.aclose()
        raise HTTPException(status_code=502, detail="目标资源不是音视频文件")

    async def _iter_stream():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            await upstream.aclose()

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
