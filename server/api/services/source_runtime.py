# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Sandboxed JS source plugin runtime.

Plugins are stored under `paths.RUNTIME_DIR / "source_plugins"` and executed
in an isolated Node.js `vm.Context` subprocess. All network requests from a
plugin are routed back to Python via JSON-RPC and checked by `net_guard`
against SSRF and the plugin's declared domain allowlist.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import getproxies

import httpx

import paths
from . import net_guard, source_browser_fetch

_PLUGIN_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_RUNNER_PATH = Path(__file__).resolve().with_name("_source_sandbox_runner.mjs")
_ALLOWED_ACTIONS = {
    "__manifest__",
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
}
_MANIFEST_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_MANIFEST_LOCK = threading.RLock()
_CONFIG_LOCK = threading.RLock()
_HEALTH_LOCK = threading.RLock()


def _manifest_cache_path() -> Path:
    return paths.RUNTIME_DIR / "source_plugin_manifests.json"


def _load_disk_manifest_cache() -> dict[str, dict[str, Any]]:
    try:
        with open(_manifest_cache_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_disk_manifest_cache(data: dict[str, dict[str, Any]]) -> None:
    with _MANIFEST_LOCK:
        target = _manifest_cache_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{time.time_ns()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)


def _plugin_configs_path() -> Path:
    return paths.RUNTIME_DIR / "source_plugin_configs.json"


def _plugin_registry_path() -> Path:
    """Install-time pinned plugin metadata (code hash + allowed domains)."""
    return paths.RUNTIME_DIR / "source_plugin_registry.json"


def _load_plugin_registry() -> dict[str, dict[str, Any]]:
    try:
        with open(_plugin_registry_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_plugin_registry(data: dict[str, dict[str, Any]]) -> None:
    with _MANIFEST_LOCK:
        target = _plugin_registry_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{time.time_ns()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)


def _normalize_domains(domains: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(domains, (list, tuple, set)):
        return out
    for raw in domains:
        d = str(raw or "").strip().lower().lstrip(".")
        if d and d not in out:
            out.append(d)
    return out


def domains_from_manifest(manifest: Any) -> list[str]:
    """Allowed domains declared by a plugin manifest (+ homepage host fallback)."""
    if not isinstance(manifest, dict):
        return []
    domains = _normalize_domains(manifest.get("domains"))
    if not domains:
        homepage = str(manifest.get("homepage") or "").strip()
        host = (urlsplit(homepage).hostname or "").lower() if homepage else ""
        if host:
            domains = [host]
    return domains


def _host_matches_domains(host: str, allowed_domains: list[str]) -> bool:
    clean_host = str(host or "").strip().lower()
    if not clean_host:
        return False
    for domain in allowed_domains or []:
        d = str(domain or "").strip().lower().lstrip(".")
        if not d:
            continue
        if clean_host == d or clean_host.endswith(f".{d}"):
            return True
    return False


def _url_matches_domains(url: str, allowed_domains: list[str]) -> bool:
    host = (urlsplit(str(url or "")).hostname or "").lower()
    return _host_matches_domains(host, allowed_domains)


def _pin_plugin_registry(
    plugin_id: str,
    code: str,
    manifest: Any,
    *,
    raw_bytes: Optional[bytes] = None,
) -> dict[str, Any]:
    """Persist the install-time code hash and allowed domains for a plugin."""
    manifest_dict = manifest if isinstance(manifest, dict) else {}
    digest = hashlib.sha256(raw_bytes if raw_bytes is not None else str(code or "").encode("utf-8")).hexdigest()
    entry = {
        "sha256": digest,
        "domains": domains_from_manifest(manifest_dict),
        "homepage": str(manifest_dict.get("homepage") or "").strip(),
        "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with _MANIFEST_LOCK:
        registry = _load_plugin_registry()
        registry[plugin_id] = entry
        try:
            _save_plugin_registry(registry)
        except OSError:
            pass
    return entry


def _verify_plugin_integrity(path: Path, plugin_id: str) -> None:
    """Reject plugins whose file content changed after install (when pinned)."""
    if str(path).endswith(".tmp"):
        return
    with _MANIFEST_LOCK:
        entry = _load_plugin_registry().get(plugin_id)
    if not isinstance(entry, dict):
        return
    expected = str(entry.get("sha256") or "")
    if not expected:
        return
    try:
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise SourcePluginError(f"无法读取插件文件: {exc}") from exc
    if actual != expected:
        raise SourcePluginError("插件文件已被外部修改，与安装时记录的哈希不一致，请重新安装后再使用")


def _has_registry_entry(plugin_id: str) -> bool:
    with _MANIFEST_LOCK:
        entry = _load_plugin_registry().get(plugin_id)
    return isinstance(entry, dict) and bool(entry.get("sha256"))


def get_pinned_domains(plugin_id: str) -> list[str]:
    with _MANIFEST_LOCK:
        entry = _load_plugin_registry().get(plugin_id)
    if isinstance(entry, dict):
        domains = _normalize_domains(entry.get("domains"))
        if domains:
            return domains
    return []


async def get_plugin_allowed_domains(plugin_id: str) -> list[str]:
    """Return the install-time pinned domains, falling back to the manifest."""
    pinned = get_pinned_domains(plugin_id)
    if pinned:
        return pinned
    try:
        plugins = await list_plugins()
        match = next((p for p in plugins if p.get("id") == plugin_id), None)
        return domains_from_manifest((match or {}).get("manifest"))
    except Exception:
        return []


async def get_plugin_pinned_info(plugin_id: str) -> dict[str, Any]:
    """Return the pinned registry entry, backfilling legacy plugins on first use."""
    with _MANIFEST_LOCK:
        entry = _load_plugin_registry().get(plugin_id)
    if isinstance(entry, dict) and entry.get("sha256"):
        return entry
    path = _plugin_path(plugin_id)
    if not path.is_file():
        return {}
    try:
        raw_bytes = path.read_bytes()
        code = raw_bytes.decode("utf-8", errors="replace")
        manifest = await invoke_plugin(plugin_id, "__manifest__", timeout_sec=5.0)
    except Exception:
        return {}
    return _pin_plugin_registry(plugin_id, code, manifest, raw_bytes=raw_bytes)


def _load_all_plugin_configs() -> dict[str, dict[str, Any]]:
    try:
        with open(_plugin_configs_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


_LOCAL_PROXY_CANDIDATE_PORTS: tuple[tuple[int, str], ...] = (
    (7897, "http"),   # Clash Verge Rev / Mihomo Party
    (7890, "http"),   # Clash / Mihomo
    (10809, "http"),  # v2rayN HTTP
    (10808, "http"),  # v2rayN mixed
    (7891, "socks5"), # Clash SOCKS
    (1080, "socks5"), # Shadowsocks / V2Ray SOCKS
    (1081, "http"),   # Shadowsocks HTTP
    (20171, "http"),  # v2rayA HTTP
    (8889, "http"),   # Surge / Sing-box
    (6152, "http"),   # Surge macOS
    (9910, "http"),   # Common local proxy
    (2080, "http"),   # Nekoray
)
_LOCAL_PROXY_CACHE: tuple[float, str] = (0.0, "")
_LOCAL_PROXY_CACHE_TTL = 20.0


def _probe_local_proxy_port() -> str:
    global _LOCAL_PROXY_CACHE
    now = time.monotonic()
    if now - _LOCAL_PROXY_CACHE[0] < _LOCAL_PROXY_CACHE_TTL:
        return _LOCAL_PROXY_CACHE[1]

    detected = ""
    for port, scheme in _LOCAL_PROXY_CANDIDATE_PORTS:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.12)
        try:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                detected = f"{scheme}://127.0.0.1:{port}"
                break
        except OSError:
            continue
        finally:
            sock.close()

    _LOCAL_PROXY_CACHE = (now, detected)
    return detected


def detect_system_proxy() -> dict[str, str]:
    """Read active OS/env proxy settings, falling back to probing common local proxy ports."""
    try:
        raw_map = {str(k).lower(): str(v).strip() for k, v in (getproxies() or {}).items() if v}
    except Exception:
        raw_map = {}

    chosen_key = ""
    chosen_val = ""
    for key in ("https", "http", "all", "socks5", "socks"):
        val = raw_map.get(key)
        if val:
            chosen_key = key
            chosen_val = val
            break

    if chosen_val and "://" not in chosen_val:
        prefix = "socks5://" if "socks" in chosen_key else "http://"
        chosen_val = f"{prefix}{chosen_val}"

    env_has_proxy = any(
        bool(os.environ.get(k))
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")
    )
    if chosen_val:
        source = "env" if env_has_proxy else "system"
        return {"proxy_url": chosen_val, "source": source}

    local_val = _probe_local_proxy_port()
    if local_val:
        return {"proxy_url": local_val, "source": "local_port"}
    return {"proxy_url": "", "source": "none"}


def get_global_config() -> dict[str, Any]:
    cfg = _load_all_plugin_configs().get("__global__") or {}
    interval = cfg.get("health_interval_sec")
    return {
        "default_proxy_url": str(cfg.get("default_proxy_url") or ""),
        "health_interval_sec": int(interval) if interval is not None else DEFAULT_HEALTH_INTERVAL_SEC,
        "detected_system_proxy": detect_system_proxy()["proxy_url"],
    }


def save_global_config(
    default_proxy_url: Optional[str] = None,
    health_interval_sec: Optional[int] = None,
) -> dict[str, Any]:
    with _CONFIG_LOCK:
        all_cfg = _load_all_plugin_configs()
        cur = all_cfg.get("__global__") or {}
        entry = {
            "default_proxy_url": (
                str(cur.get("default_proxy_url") or "")
                if default_proxy_url is None
                else str(default_proxy_url).strip()
            ),
            "health_interval_sec": (
                int(cur.get("health_interval_sec", DEFAULT_HEALTH_INTERVAL_SEC))
                if health_interval_sec is None
                else max(0, int(health_interval_sec))
            ),
        }
        all_cfg["__global__"] = entry
        target = _plugin_configs_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{time.time_ns()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(all_cfg, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
        return entry


def get_plugin_config(plugin_id: str) -> dict[str, Any]:
    cfg = _load_all_plugin_configs().get(plugin_id) or {}
    return {
        "cookie": str(cfg.get("cookie") or ""),
        "proxy_url": str(cfg.get("proxy_url") or ""),
        "enabled": bool(cfg.get("enabled", True)),
        "pinned": bool(cfg.get("pinned", False)),
    }


def save_plugin_config(
    plugin_id: str,
    cookie: Optional[str] = None,
    proxy_url: Optional[str] = None,
    enabled: Optional[bool] = None,
    pinned: Optional[bool] = None,
) -> dict[str, Any]:
    if not _PLUGIN_ID_RE.match(plugin_id):
        raise SourcePluginError(f"无效的插件 ID: {plugin_id}")
    with _CONFIG_LOCK:
        all_cfg = _load_all_plugin_configs()
        cur = all_cfg.get(plugin_id) or {}
        entry = {
            "cookie": str(cur.get("cookie") or "") if cookie is None else str(cookie).strip(),
            "proxy_url": str(cur.get("proxy_url") or "") if proxy_url is None else str(proxy_url).strip(),
            "enabled": bool(cur.get("enabled", True)) if enabled is None else bool(enabled),
            "pinned": bool(cur.get("pinned", False)) if pinned is None else bool(pinned),
        }
        all_cfg[plugin_id] = entry
        target = _plugin_configs_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{time.time_ns()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(all_cfg, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
        return entry


def effective_global_proxy_url() -> Optional[str]:
    val = (
        str(get_global_config().get("default_proxy_url") or "").strip()
        or detect_system_proxy()["proxy_url"]
    )
    return val or None


def effective_proxy_url(plugin_id: str) -> Optional[str]:
    cfg = get_plugin_config(plugin_id)
    val = str(cfg.get("proxy_url") or "").strip() or (effective_global_proxy_url() or "")
    return val or None


def configured_proxy_url(plugin_id: str) -> Optional[str]:
    """Only an explicitly configured plugin/global proxy, never auto-detected.

    Public media CDNs should go direct unless the user configured a proxy;
    auto-detecting a local system proxy here makes playback depend on a port
    that may not be reachable for the CDN.
    """
    cfg = get_plugin_config(plugin_id)
    val = (
        str(cfg.get("proxy_url") or "").strip()
        or str(get_global_config().get("default_proxy_url") or "").strip()
    )
    return val or None


_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_SENSITIVE_HEADER_NAMES = {"cookie", "authorization", "proxy-authorization", "referer", "origin"}


async def build_plugin_request_headers(
    plugin_id: str,
    target_url: Optional[str] = None,
) -> dict[str, str]:
    """Build upstream request headers for a plugin.

    When ``target_url`` is given, plugin secrets (Cookie / Authorization /
    Referer / custom image headers) are only attached if the target host
    belongs to the plugin's pinned allowlist. Requests to any other host get
    only a generic User-Agent, preventing cookie exfiltration through the
    proxy endpoints or arbitrary redirect targets.
    """
    headers: dict[str, str] = {}
    if not plugin_id:
        return {"User-Agent": _DEFAULT_UA}
    cfg = get_plugin_config(plugin_id)
    domains: list[str] = []
    manifest: dict[str, Any] = {}
    try:
        domains = get_pinned_domains(plugin_id)
        if not domains:
            domains = await get_plugin_allowed_domains(plugin_id)
    except Exception:
        domains = []
    try:
        plugins = await list_plugins()
        match = next((p for p in plugins if p.get("id") == plugin_id), None)
        manifest = (match or {}).get("manifest") or {}
        if not domains:
            domains = domains_from_manifest(manifest)
    except Exception:
        manifest = {}
    homepage = str(manifest.get("homepage") or "").strip()
    if homepage and not homepage.startswith(("http://", "https://")):
        homepage = ""
    outside_allowlist = bool(target_url) and not _url_matches_domains(target_url, domains)
    if not outside_allowlist:
        if cfg.get("cookie"):
            headers["Cookie"] = cfg["cookie"]
        img_headers = manifest.get("imageHeaders")
        if isinstance(img_headers, dict):
            for k, v in img_headers.items():
                headers.setdefault(str(k), str(v))
        if homepage and "referer" not in {k.lower() for k in headers}:
            headers["Referer"] = homepage
    elif homepage:
        # Cross-host CDN resources (thumbnails / streams) often require a
        # Referer from the plugin site, but must never receive plugin secrets.
        headers["Referer"] = homepage
    headers = {
        str(k): str(v).replace("\r", "").replace("\n", "")
        for k, v in headers.items()
        if str(k) and v is not None and "\r" not in str(v) and "\n" not in str(v)
    }
    if "user-agent" not in {k.lower() for k in headers}:
        headers["User-Agent"] = _DEFAULT_UA
    return headers


def _detect_image_mime(raw: bytes) -> str:
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw.startswith(b"BM"):
        return "image/bmp"
    if raw.startswith(b"\x00\x00\x00") and b"ftypavif" in raw[:24]:
        return "image/avif"
    return ""


def decrypt_image_bytes(raw: bytes, spec: Optional[dict[str, Any]], fallback_ctype: str = "image/jpeg") -> tuple[bytes, str]:
    """Decrypt plugin image bytes (e.g. AES-CBC used by 91短剧/黄豆短剧/黄果短剧) if needed."""
    detected = _detect_image_mime(raw)
    if detected:
        return raw, detected
    if not isinstance(spec, dict) or not raw:
        return raw, fallback_ctype

    algo = str(spec.get("type") or "").lower().strip()
    if algo != "aes-cbc":
        return raw, fallback_ctype

    key_str = str(spec.get("key") or "")
    iv_str = str(spec.get("iv") or "")
    if not key_str or not iv_str:
        return raw, fallback_ctype

    key_bytes = key_str.encode("utf-8")
    iv_bytes = iv_str.encode("utf-8")
    if len(key_bytes) not in (16, 24, 32) or len(iv_bytes) != 16:
        return raw, fallback_ctype

    candidates: list[bytes] = [raw]
    stripped = raw.strip()
    if len(stripped) % 16 != 0:
        try:
            candidates.insert(0, base64.b64decode(stripped))
        except Exception:
            pass
    else:
        try:
            decoded = base64.b64decode(stripped, validate=True)
            if decoded and len(decoded) % 16 == 0:
                candidates.append(decoded)
        except Exception:
            pass

    from cryptography.hazmat.primitives import padding as crypto_padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    for payload in candidates:
        if not payload or len(payload) % 16 != 0:
            continue
        try:
            decryptor = Cipher(algorithms.AES(key_bytes), modes.CBC(iv_bytes)).decryptor()
            padded = decryptor.update(payload) + decryptor.finalize()
            try:
                unpadder = crypto_padding.PKCS7(128).unpadder()
                plain = unpadder.update(padded) + unpadder.finalize()
            except Exception:
                plain = padded

            # Some sites encrypt a `data:image/...;base64,...` string
            if plain.startswith(b"data:image/") and b";base64," in plain[:64]:
                header_part, b64_part = plain.split(b";base64,", 1)
                mime = header_part.decode("ascii", errors="ignore").replace("data:", "").strip() or "image/jpeg"
                img_bytes = base64.b64decode(b64_part.strip())
                return img_bytes, _detect_image_mime(img_bytes) or mime

            mime = _detect_image_mime(plain)
            if mime:
                return plain, mime
        except Exception:
            continue

    return raw, fallback_ctype


_IMAGE_DECRYPT_CACHE: dict[str, tuple[int, int, Optional[dict[str, Any]]]] = {}


async def maybe_decrypt_plugin_image(
    plugin_id: str,
    raw: bytes,
    fallback_ctype: str = "image/jpeg",
) -> tuple[bytes, str]:
    detected = _detect_image_mime(raw)
    if detected:
        return raw, detected
    spec: Optional[dict[str, Any]] = None
    try:
        p = _plugin_path(plugin_id)
        st = p.stat()
        cached = _IMAGE_DECRYPT_CACHE.get(plugin_id)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            spec = cached[2]
        else:
            manifest = await invoke_plugin(plugin_id, "__manifest__", timeout_sec=5.0)
            spec = manifest.get("imageDecrypt") if isinstance(manifest, dict) else None
            _IMAGE_DECRYPT_CACHE[plugin_id] = (st.st_mtime_ns, st.st_size, spec)
    except Exception:
        spec = None
    return decrypt_image_bytes(raw, spec, fallback_ctype=fallback_ctype)


def rewrite_m3u8_playlist(content: str, base_url: str, proxy_prefix: str) -> str:
    """Rewrite relative/absolute segment, key, and variant URLs inside an HLS playlist."""
    def _rewrite_attr_uri(match: re.Match[str]) -> str:
        abs_url = urljoin(base_url, match.group(1).strip())
        return f'URI="{proxy_prefix}{quote(abs_url, safe="")}"'

    out_lines: list[str] = []
    for raw_line in content.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            out_lines.append(raw_line)
            continue
        if stripped.startswith("#"):
            out_lines.append(re.sub(r'URI="([^"]+)"', _rewrite_attr_uri, raw_line))
        else:
            abs_url = urljoin(base_url, stripped)
            out_lines.append(f"{proxy_prefix}{quote(abs_url, safe='')}")
    return "\n".join(out_lines)


class SourcePluginError(RuntimeError):
    """Raised when loading or invoking a source plugin fails."""


def _plugins_dir() -> Path:
    return paths.RUNTIME_DIR / "source_plugins"


def _plugin_path(plugin_id: str) -> Path:
    pid = str(plugin_id or "").strip()
    if not _PLUGIN_ID_RE.match(pid):
        raise SourcePluginError(f"无效的插件 ID: {pid}")
    return _plugins_dir() / f"{pid}.js"


def _check_domain_allowlist(url: str, allowed_domains: list[str]) -> None:
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        raise net_guard.UnsafeNetworkTarget("URL 缺少主机名")
    clean_domains = _normalize_domains(allowed_domains)
    if not clean_domains:
        raise SourcePluginError("插件未声明允许访问的域名，已拒绝网络请求")
    if _host_matches_domains(host, clean_domains):
        return
    raise SourcePluginError(f"插件未声明访问域名 {host} 的权限")


async def _send_with_safe_redirects(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    allowed_domains: list[str],
    headers: dict[str, str],
    max_redirects: int = 5,
    max_bytes: int = 20 * 1024 * 1024,
    **request_kwargs: Any,
) -> httpx.Response:
    current_method = method
    current_url = url
    current_kwargs = dict(request_kwargs)
    current_headers = dict(headers or {})
    hops = 0
    while True:
        resp = await client.request(current_method, current_url, headers=current_headers, **current_kwargs)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location")
            if location and hops < max_redirects:
                next_url = urljoin(current_url, location.strip())
                net_guard.validate_external_url(next_url)
                _check_domain_allowlist(next_url, allowed_domains)
                if (urlsplit(next_url).hostname or "").lower() != (urlsplit(current_url).hostname or "").lower():
                    for key in list(current_headers.keys()):
                        if key.lower() in ("cookie", "authorization", "proxy-authorization"):
                            current_headers.pop(key, None)
                if resp.status_code == 303 or (resp.status_code in (301, 302) and current_method == "POST"):
                    current_method = "GET"
                    current_kwargs.pop("content", None)
                    current_kwargs.pop("data", None)
                    current_kwargs.pop("files", None)
                    current_kwargs.pop("json", None)
                current_url = next_url
                hops += 1
                continue
        if len(resp.content) > max_bytes:
            raise net_guard.ResponseTooLargeError(f"响应体超过大小上限 ({max_bytes} bytes)")
        return resp


async def _handle_rpc(
    method: str,
    args: dict[str, Any],
    allowed_domains: list[str],
    plugin_cfg: Optional[dict[str, Any]] = None,
    allow_browser: bool = True,
) -> dict[str, Any]:
    url = str(args.get("url") or "").strip()
    net_guard.validate_external_url(url)
    _check_domain_allowlist(url, allowed_domains)

    def _domain_validator(target_url: str) -> None:
        _check_domain_allowlist(target_url, allowed_domains)

    raw_headers = args.get("headers")
    headers = {str(k): str(v) for k, v in raw_headers.items()} if isinstance(raw_headers, dict) else {}
    cookie_val = str((plugin_cfg or {}).get("cookie") or "").strip()
    if cookie_val and "cookie" not in {k.lower() for k in headers}:
        headers["Cookie"] = cookie_val
    proxy_url = (
        str((plugin_cfg or {}).get("proxy_url") or "").strip()
        or str(get_global_config().get("default_proxy_url") or "").strip()
        or detect_system_proxy()["proxy_url"]
        or None
    )

    if method == "http_request":
        req_method = str(args.get("method") or "GET").upper()
        network_mode = str(args.get("networkMode") or "native").lower()
        params = args.get("params")
        if isinstance(params, dict) and params:
            clean_params = {str(k): str(v) for k, v in params.items() if v is not None}
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{urlencode(clean_params)}"
            net_guard.validate_external_url(url)
            _check_domain_allowlist(url, allowed_domains)
        if req_method in ("GET", "HEAD"):
            has_cf_cookie = "cf_clearance=" in cookie_val
            if allow_browser and network_mode in ("browser", "auto") and has_cf_cookie:
                return await source_browser_fetch.fetch_via_browser(
                    url,
                    method=req_method,
                    headers=headers,
                    proxy_url=proxy_url,
                    cookie_header=cookie_val,
                    timeout_sec=16.0,
                    url_validator=_domain_validator,
                )
            native_result: Optional[dict[str, Any]] = None
            native_error: Optional[Exception] = None
            try:
                raw, status, resp_headers = await net_guard.fetch_bytes_resilient(
                    url,
                    headers=headers,
                    idle_timeout=10.0,
                    max_retries=1,
                    validate_ssrf=True,
                    proxy_url=proxy_url,
                    url_validator=_domain_validator,
                )
                native_result = {
                    "status": status,
                    "headers": resp_headers,
                    "body": raw.decode("utf-8", errors="replace"),
                    "url": url,
                }
            except (net_guard.UnsafeNetworkTarget, SourcePluginError):
                raise
            except Exception as exc:
                native_error = exc

            need_browser = allow_browser and network_mode in ("browser", "auto") and (
                native_error is not None
                or (native_result is not None and int(native_result["status"]) in (403, 503, 429))
            )
            if need_browser:
                try:
                    return await source_browser_fetch.fetch_via_browser(
                        url,
                        method=req_method,
                        headers=headers,
                        proxy_url=proxy_url,
                        cookie_header=cookie_val,
                        timeout_sec=16.0,
                        url_validator=_domain_validator,
                    )
                except (net_guard.UnsafeNetworkTarget, SourcePluginError):
                    raise
                except Exception as browser_exc:
                    if native_result is not None:
                        return native_result
                    raise browser_exc

            if native_result is not None:
                return native_result
            assert native_error is not None
            raise native_error
        body = args.get("body")
        body_b64 = args.get("bodyBase64")
        multipart = args.get("multipart")
        if args.get("isJson"):
            headers.setdefault("Content-Type", "application/json")
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False, proxy=proxy_url) as client:
            if isinstance(multipart, dict):
                field_name = str(multipart.get("fieldName") or multipart.get("name") or "file")
                file_bytes = base64.b64decode(str(multipart.get("base64") or ""))
                fname = str(multipart.get("fileName") or "image.jpg")
                mtype = str(multipart.get("mimeType") or "image/jpeg")
                resp = await _send_with_safe_redirects(
                    client,
                    req_method,
                    url,
                    allowed_domains=allowed_domains,
                    headers=headers,
                    files={field_name: (fname, file_bytes, mtype)},
                    data={str(k): str(v) for k, v in (multipart.get("fields") or {}).items()},
                )
            elif body_b64:
                raw_bytes = base64.b64decode(str(body_b64))
                resp = await _send_with_safe_redirects(
                    client,
                    req_method,
                    url,
                    allowed_domains=allowed_domains,
                    headers=headers,
                    content=raw_bytes,
                )
            else:
                resp = await _send_with_safe_redirects(
                    client,
                    req_method,
                    url,
                    allowed_domains=allowed_domains,
                    headers=headers,
                    content=str(body or ""),
                )
            return {
                "status": resp.status_code,
                "headers": dict(resp.headers),
                "body": resp.text,
                "url": str(resp.url),
            }

    if method == "http_get":
        raw, status, resp_headers = await net_guard.fetch_bytes_resilient(
            url,
            headers=headers,
            idle_timeout=8.0,
            max_retries=1,
            validate_ssrf=True,
            proxy_url=proxy_url,
            url_validator=_domain_validator,
        )
        return {
            "status": status,
            "headers": resp_headers,
            "text": raw.decode("utf-8", errors="replace"),
        }

    if method == "http_post":
        body = args.get("body")
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False, proxy=proxy_url) as client:
            if isinstance(body, dict):
                resp = await _send_with_safe_redirects(
                    client,
                    "POST",
                    url,
                    allowed_domains=allowed_domains,
                    headers=headers,
                    json=body,
                )
            else:
                resp = await _send_with_safe_redirects(
                    client,
                    "POST",
                    url,
                    allowed_domains=allowed_domains,
                    headers=headers,
                    content=str(body or ""),
                )
            return {
                "status": resp.status_code,
                "headers": dict(resp.headers),
                "text": resp.text,
            }

    raise SourcePluginError(f"未知的宿主 RPC 方法: {method}")


def _sandbox_child_env() -> dict[str, str]:
    """Sanitized environment for the plugin runner child process.

    Never inherit arbitrary host environment variables (API keys, tokens) that
    an escaped plugin could read through ``process.env``.
    """
    env: dict[str, str] = {"NODE_NO_WARNINGS": "1"}
    for key in (
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "LANG",
        "LC_ALL",
    ):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


async def _invoke_plugin_path(
    path: Path,
    plugin_id: str,
    action: str,
    params: Optional[dict[str, Any]] = None,
    *,
    timeout_sec: float = 15.0,
    allowed_domains: Optional[list[str]] = None,
    allow_browser: bool = True,
) -> Any:
    if action not in _ALLOWED_ACTIONS:
        raise SourcePluginError(f"不支持的插件操作: {action}")
    if not path.is_file():
        raise SourcePluginError(f"插件不存在: {plugin_id}")
    _verify_plugin_integrity(path, plugin_id)

    resolved_path = path.resolve()
    proc = await asyncio.create_subprocess_exec(
        "node",
        "--permission",
        f"--allow-fs-read={_RUNNER_PATH}",
        f"--allow-fs-read={resolved_path}",
        str(_RUNNER_PATH),
        str(resolved_path),
        action,
        json.dumps(params or {}, ensure_ascii=False),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
        env=_sandbox_child_env(),
    )

    domains = list(allowed_domains or [])
    plugin_cfg = get_plugin_config(plugin_id)

    async def _run_loop() -> Any:
        assert proc.stdout is not None and proc.stdin is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                stderr_data = await proc.stderr.read() if proc.stderr else b""
                raise SourcePluginError(
                    f"插件进程异常退出: {stderr_data.decode('utf-8', errors='replace').strip()}"
                )
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            msg = json.loads(line)
            msg_type = msg.get("type")
            if msg_type == "done":
                return msg.get("result")
            if msg_type == "error":
                raise SourcePluginError(str(msg.get("error") or "Plugin error"))
            if msg_type == "rpc":
                req_id = msg.get("id")
                try:
                    res = await _handle_rpc(
                        str(msg.get("method") or ""),
                        msg.get("args") or {},
                        domains,
                        plugin_cfg=plugin_cfg,
                        allow_browser=allow_browser,
                    )
                    reply = {"type": "rpc_result", "id": req_id, "result": res}
                except Exception as exc:
                    reply = {"type": "rpc_result", "id": req_id, "error": str(exc)}
                if proc.returncode is not None or proc.stdin.is_closing():
                    raise SourcePluginError("插件进程已提前退出")
                try:
                    proc.stdin.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                    raise SourcePluginError("插件进程已提前退出") from exc

    try:
        return await asyncio.wait_for(_run_loop(), timeout=timeout_sec)
    except asyncio.TimeoutError as exc:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        raise SourcePluginError(f"插件执行超时 ({timeout_sec}s)") from exc
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


async def invoke_plugin(
    plugin_id: str,
    action: str,
    params: Optional[dict[str, Any]] = None,
    *,
    timeout_sec: float = 25.0,
    allowed_domains: Optional[list[str]] = None,
    allow_browser: bool = True,
) -> Any:
    path = _plugin_path(plugin_id)
    return await _invoke_plugin_path(
        path,
        plugin_id,
        action,
        params,
        timeout_sec=timeout_sec,
        allowed_domains=allowed_domains,
        allow_browser=allow_browser,
    )


async def install_plugin(plugin_id: str, code: str) -> dict[str, Any]:
    path = _plugin_path(plugin_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    tmp.write_text(code, encoding="utf-8")
    try:
        manifest = await _invoke_plugin_path(tmp, plugin_id, "__manifest__", timeout_sec=5.0)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    manifest_dict = manifest if isinstance(manifest, dict) else {}
    try:
        _pin_plugin_registry(plugin_id, code, manifest_dict, raw_bytes=path.read_bytes())
    except OSError:
        pass
    entry = {"id": plugin_id, "manifest": manifest_dict, "valid": True}
    try:
        st = path.stat()
        _MANIFEST_CACHE[str(path)] = (st.st_mtime_ns, st.st_size, entry)
        with _MANIFEST_LOCK:
            disk = _load_disk_manifest_cache()
            disk[plugin_id] = {"mtime_ns": st.st_mtime_ns, "size": st.st_size, "entry": entry}
            _save_disk_manifest_cache(disk)
    except OSError:
        _MANIFEST_CACHE.pop(str(path), None)
    return {"id": plugin_id, "manifest": manifest_dict}


# Built-in community popularity tiers for cold-start ranking (before local usage builds up).
_POPULAR_PLUGIN_TIERS: dict[str, int] = {
    # Tier 1 (60)
    **{
        pid: 60
        for pid in (
            "ehentai",
            "nhentai",
            "wnacg",
            "jm",
            "pica",
            "pixiv",
            "danbooru",
            "yandere",
            "gelbooru",
            "pornhub",
            "xvideos",
            "xhamster",
            "missav",
            "jable",
            "av123",
            "hanime",
            "hanime1",
            "book18",
            "cool18",
            "asmrhoney",
            "chub",
            "feed51cg",
            "feedheiliao",
            "asmr_one",
            "saucenao",
            "kemono",
            "mangadex",
            "konachan",
            "ao3",
        )
    },
    # Tier 2 (35)
    **{
        pid: 35
        for pid in (
            "xiuren",
            "cosplaytele",
            "pornpics",
            "porn91",
            "eporner",
            "supjav",
            "story69",
            "canovel",
            "storiesonline",
            "asmrmoon",
            "hentaiasmr",
            "eroasmr",
            "character_tavern",
            "galgamex",
            "shuishi",
            "feedmrds",
            "drama91",
            "huangdou",
            "huangguo",
            "redgifs",
            "spankbang",
            "iwara",
        )
    },
}


def _compute_local_usage_scores() -> dict[str, int]:
    """Derive per-source popularity scores from local favorites (+3), history (+1), and offline saves (+5)."""
    scores: dict[str, int] = {}
    try:
        from . import gallery_archive

        for fav in gallery_archive.load_private_favorites():
            sid = str(fav.get("source_id") or "").strip()
            if sid:
                scores[sid] = scores.get(sid, 0) + 3
        for hist in gallery_archive.load_private_history():
            sid = str(hist.get("source_id") or "").strip()
            if sid:
                scores[sid] = scores.get(sid, 0) + 1
        for off in gallery_archive.list_offline_galleries():
            item_key = str(off.get("item_key") or "").strip()
            if ":" in item_key:
                sid = item_key.split(":", 1)[0].strip()
                if sid and sid not in ("offline", "translated", "cbz"):
                    scores[sid] = scores.get(sid, 0) + 5
    except Exception:
        return {}
    return scores


_CATEGORY_LABELS_ZH: dict[str, str] = {
    "jav": "JAV",
    "adult": "成人视频",
    "asmr": "ASMR 音声",
    "novel": "小说",
    "doujin": "本子/漫画",
    "shortvideo": "短视频",
    "live": "直播",
    "gallery": "三次元美图",
    "anime": "里番",
    "game": "游戏资源",
    "aiDrama": "AI 短剧",
    "recording": "主播录播",
    "tavern": "AI 角色卡",
    "illustration": "二次元美图",
    "feed": "吃瓜资讯",
    "onlineGame": "在线游戏",
}

_FALLBACK_DESCRIPTIONS_ZH: dict[str, str] = {
    "cosplaytele": "Cosplay 角色扮演高清套图",
    "nudecosplay": "Cosplay 与写真高清图集",
    "pixibb": "三次元写真与 Cosplay 高清套图",
    "soop_recording": "SOOP 主播录播视频与回放",
    "soop_shortvideo": "SOOP 热门短视频与精彩切片",
    "xiuren": "秀人网等国内写真套图合集",
}


def _enrich_popularity(
    item: dict[str, Any],
    all_cfg: dict[str, dict[str, Any]],
    usage_scores: dict[str, int],
) -> dict[str, Any]:
    pid = str(item.get("id") or "")
    pinned = bool((all_cfg.get(pid) or {}).get("pinned", False))
    base_tier = _POPULAR_PLUGIN_TIERS.get(pid, 0)
    raw_usage = usage_scores.get(pid, 0)
    health = item.get("health") if isinstance(item.get("health"), dict) else {}
    latency = int(health.get("latency_ms") or 0)
    speed_bonus = 0
    if health.get("status") == "ok" and latency > 0:
        if latency <= 1500:
            speed_bonus = 10
        elif latency <= 4000:
            speed_bonus = 5
        elif latency > 10000:
            speed_bonus = -5
    manifest = item.get("manifest") if isinstance(item.get("manifest"), dict) else {}
    catalog_penalty = -25 if manifest.get("metadataOnly") else 0
    score = (1000 if pinned else 0) + base_tier + min(40, raw_usage) + speed_bonus + catalog_penalty
    raw_desc = str(manifest.get("description") or "").strip()
    description = raw_desc or _FALLBACK_DESCRIPTIONS_ZH.get(pid, "")
    raw_cat = str(manifest.get("category") or "").strip()
    if manifest.get("hasReverseSearch"):
        category_label = "以图反搜"
    else:
        category_label = _CATEGORY_LABELS_ZH.get(raw_cat, "")
    return {
        **item,
        "pinned": pinned,
        "is_popular": base_tier >= 35,
        "is_frequent": raw_usage >= 3,
        "popularity_score": score,
        "description": description,
        "category_label": category_label,
    }


async def list_plugins() -> list[dict[str, Any]]:
    root = _plugins_dir()
    if not root.is_dir():
        return []
    files = [f for f in sorted(root.glob("*.js")) if _PLUGIN_ID_RE.match(f.stem)]
    health_map = load_all_health()
    all_cfg = _load_all_plugin_configs()
    disk_cache = _load_disk_manifest_cache()
    disk_dirty = False
    default_health = {"status": "unknown", "latency_ms": 0, "error": "", "checked_at": ""}
    sem = asyncio.Semaphore(12)

    async def _inspect(file_path: Path) -> dict[str, Any]:
        nonlocal disk_dirty
        pid = file_path.stem
        enabled = bool((all_cfg.get(pid) or {}).get("enabled", True))
        st_mtime_ns = 0
        st_size = 0
        try:
            st = file_path.stat()
            st_mtime_ns = st.st_mtime_ns
            st_size = st.st_size
            _verify_plugin_integrity(file_path, pid)
            cached = _MANIFEST_CACHE.get(str(file_path))
            if cached and cached[0] == st_mtime_ns and cached[1] == st_size:
                return {
                    **cached[2],
                    "enabled": enabled,
                    "health": health_map.get(pid, default_health),
                }
            disk_row = disk_cache.get(pid)
            if (
                isinstance(disk_row, dict)
                and disk_row.get("mtime_ns") == st_mtime_ns
                and disk_row.get("size") == st_size
                and isinstance(disk_row.get("entry"), dict)
            ):
                entry = disk_row["entry"]
                manifest_obj = entry.get("manifest") if isinstance(entry.get("manifest"), dict) else {}
                if manifest_obj.get("format") != "park" or (
                    "metadataOnly" in manifest_obj
                    and "networkMode" in manifest_obj
                    and "imageDecrypt" in manifest_obj
                    and "feeds" in manifest_obj
                    and "description" in manifest_obj
                    and "category" in manifest_obj
                ):
                    _MANIFEST_CACHE[str(file_path)] = (st_mtime_ns, st_size, entry)
                    return {
                        **entry,
                        "enabled": enabled,
                        "health": health_map.get(pid, default_health),
                    }
        except SourcePluginError as exc:
            return {
                "id": pid,
                "manifest": {},
                "valid": False,
                "error": str(exc),
                "enabled": enabled,
                "health": health_map.get(pid, default_health),
            }
        except OSError:
            pass

        async with sem:
            try:
                manifest = await invoke_plugin(pid, "__manifest__", timeout_sec=5.0)
                entry = {
                    "id": pid,
                    "manifest": manifest if isinstance(manifest, dict) else {},
                    "valid": True,
                }
                # Trust-on-first-use pinning for plugins installed before the registry existed.
                if not _has_registry_entry(pid):
                    try:
                        _pin_plugin_registry(
                            pid,
                            "",
                            entry["manifest"],
                            raw_bytes=file_path.read_bytes(),
                        )
                    except OSError:
                        pass
            except SourcePluginError as exc:
                entry = {"id": pid, "manifest": {}, "valid": False, "error": str(exc)}
            except Exception as exc:
                entry = {"id": pid, "manifest": {}, "valid": False, "error": str(exc)}

        if st_mtime_ns or st_size:
            _MANIFEST_CACHE[str(file_path)] = (st_mtime_ns, st_size, entry)
            disk_cache[pid] = {"mtime_ns": st_mtime_ns, "size": st_size, "entry": entry}
            disk_dirty = True
        return {
            **entry,
            "enabled": enabled,
            "health": health_map.get(pid, default_health),
        }

    results = await asyncio.gather(*(_inspect(f) for f in files))
    valid_ids = {f.stem for f in files}
    stale_ids = [k for k in disk_cache.keys() if k not in valid_ids]
    if stale_ids:
        for k in stale_ids:
            disk_cache.pop(k, None)
        disk_dirty = True
    if disk_dirty:
        try:
            _save_disk_manifest_cache(disk_cache)
        except OSError:
            pass
    usage_scores = _compute_local_usage_scores()
    enriched = [_enrich_popularity(item, all_cfg, usage_scores) for item in results]
    enriched.sort(
        key=lambda item: (
            -int(item.get("popularity_score") or 0),
            str((item.get("manifest") or {}).get("name") or item.get("id") or "").lower(),
        )
    )
    return enriched


def delete_plugin(plugin_id: str) -> bool:
    path = _plugin_path(plugin_id)
    if not path.is_file():
        return False
    path.unlink()
    _MANIFEST_CACHE.pop(str(path), None)
    try:
        with _MANIFEST_LOCK:
            disk = _load_disk_manifest_cache()
            if plugin_id in disk:
                disk.pop(plugin_id, None)
                _save_disk_manifest_cache(disk)
            registry = _load_plugin_registry()
            if plugin_id in registry:
                registry.pop(plugin_id, None)
                _save_plugin_registry(registry)
    except OSError:
        pass
    return True


# --- Health persistence & periodic background check ---

DEFAULT_HEALTH_INTERVAL_SEC = 1800
_HEALTH_CHECK_RUNNING = False
_HEALTH_CHECK_TASK: Optional[asyncio.Task[Any]] = None
_HEALTH_SCHEDULER_TASK: Optional[asyncio.Task[None]] = None
_HEALTH_PROGRESS: dict[str, Any] = {
    "total": 0,
    "completed": 0,
    "ok_count": 0,
    "fail_count": 0,
    "active_ids": [],
    "started_at": "",
    "finished_at": "",
}


def _health_path() -> Path:
    return paths.RUNTIME_DIR / "source_plugin_health.json"


def load_all_health() -> dict[str, dict[str, Any]]:
    try:
        with open(_health_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_all_health(data: dict[str, dict[str, Any]]) -> None:
    with _HEALTH_LOCK:
        target = _health_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{time.time_ns()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)


async def check_plugin_health(
    plugin_id: str,
    timeout_sec: float = 25.0,
    allow_browser: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    domains: list[str] = get_pinned_domains(plugin_id)
    network_mode = "native"
    has_search = True
    homepage = ""
    try:
        manifest = await invoke_plugin(plugin_id, "__manifest__", timeout_sec=5.0)
        if isinstance(manifest, dict):
            if not domains:
                domains = domains_from_manifest(manifest)
            network_mode = str(manifest.get("networkMode") or "native").lower()
            if "hasSearch" in manifest:
                has_search = bool(manifest.get("hasSearch"))
            homepage = str(manifest.get("homepage") or "").strip()
    except Exception:
        pass

    effective_timeout = (
        max(timeout_sec, 25.0) if (allow_browser and network_mode in ("browser", "auto")) else timeout_sec
    )
    try:
        if not has_search:
            probe_url = homepage if homepage.startswith(("http://", "https://")) else (
                f"https://{domains[0]}" if domains else ""
            )
            if not probe_url:
                raise SourcePluginError("插件未提供可用的主页或域名用于探活")
            _raw, status, _hdrs = await net_guard.fetch_bytes_resilient(
                probe_url,
                headers=await build_plugin_request_headers(plugin_id),
                idle_timeout=min(effective_timeout, 15.0),
                max_retries=0,
                validate_ssrf=True,
                proxy_url=effective_proxy_url(plugin_id),
                max_bytes=65536,
            )
            if status < 200 or status >= 400:
                raise SourcePluginError(f"HTTP {status}")
        else:
            try:
                await invoke_plugin(
                    plugin_id,
                    "search",
                    {"query": "", "page": 1},
                    timeout_sec=effective_timeout,
                    allowed_domains=domains,
                    allow_browser=allow_browser,
                )
            except Exception as first_exc:
                msg = str(first_exc)
                if "HTTP 400" in msg or "HTTP 422" in msg:
                    await invoke_plugin(
                        plugin_id,
                        "search",
                        {"query": "a", "page": 1},
                        timeout_sec=effective_timeout,
                        allowed_domains=domains,
                        allow_browser=allow_browser,
                    )
                else:
                    raise
        entry = {
            "status": "ok",
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "error": "",
            "checked_at": now_iso,
        }
    except Exception as exc:
        entry = {
            "status": "fail",
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "error": str(exc)[:180],
            "checked_at": now_iso,
        }

    with _HEALTH_LOCK:
        all_health = load_all_health()
        all_health[plugin_id] = entry
        _save_all_health(all_health)
    return entry


async def run_health_check_all(
    only_enabled: bool = True,
    timeout_sec: float = 25.0,
    allow_browser: bool = False,
) -> dict[str, Any]:
    global _HEALTH_CHECK_RUNNING
    if _HEALTH_CHECK_RUNNING:
        return {
            "checked": _HEALTH_PROGRESS["completed"],
            "total": _HEALTH_PROGRESS["total"],
            "ok_count": _HEALTH_PROGRESS["ok_count"],
            "fail_count": _HEALTH_PROGRESS["fail_count"],
            "checked_at": "",
            "busy": True,
        }

    _HEALTH_CHECK_RUNNING = True
    started_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        plugins = await list_plugins()
        targets = [
            p
            for p in plugins
            if p.get("valid") and (not only_enabled or p.get("enabled", True))
        ]
        _HEALTH_PROGRESS.update(
            {
                "total": len(targets),
                "completed": 0,
                "ok_count": 0,
                "fail_count": 0,
                "active_ids": [],
                "started_at": started_iso,
                "finished_at": "",
            }
        )
        sem = asyncio.Semaphore(6)
        results: dict[str, dict[str, Any]] = {}

        async def _probe(p: dict[str, Any]) -> None:
            pid = str(p["id"])
            domains = get_pinned_domains(pid) or domains_from_manifest(p.get("manifest"))
            async with sem:
                if pid not in _HEALTH_PROGRESS["active_ids"]:
                    _HEALTH_PROGRESS["active_ids"].append(pid)
                t0 = time.monotonic()
                now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
                try:
                    await invoke_plugin(
                        pid,
                        "search",
                        {"query": "", "page": 1},
                        timeout_sec=timeout_sec,
                        allowed_domains=domains,
                        allow_browser=allow_browser,
                    )
                    entry = {
                        "status": "ok",
                        "latency_ms": int((time.monotonic() - t0) * 1000),
                        "error": "",
                        "checked_at": now_iso,
                    }
                    _HEALTH_PROGRESS["ok_count"] += 1
                except Exception as exc:
                    entry = {
                        "status": "fail",
                        "latency_ms": int((time.monotonic() - t0) * 1000),
                        "error": str(exc)[:180],
                        "checked_at": now_iso,
                    }
                    _HEALTH_PROGRESS["fail_count"] += 1
                finally:
                    if pid in _HEALTH_PROGRESS["active_ids"]:
                        _HEALTH_PROGRESS["active_ids"].remove(pid)

                results[pid] = entry
                _HEALTH_PROGRESS["completed"] += 1
                with _HEALTH_LOCK:
                    all_health = load_all_health()
                    all_health[pid] = entry
                    _save_all_health(all_health)

        await asyncio.gather(*(_probe(p) for p in targets))

        ok_cnt = sum(1 for v in results.values() if v.get("status") == "ok")
        fail_cnt = sum(1 for v in results.values() if v.get("status") == "fail")
        finished_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _HEALTH_PROGRESS["finished_at"] = finished_iso
        return {
            "checked": len(results),
            "total": len(targets),
            "ok_count": ok_cnt,
            "fail_count": fail_cnt,
            "checked_at": finished_iso,
        }
    finally:
        _HEALTH_PROGRESS["active_ids"] = []
        _HEALTH_CHECK_RUNNING = False


def start_health_check_background(only_enabled: bool = True, timeout_sec: float = 25.0) -> dict[str, Any]:
    global _HEALTH_CHECK_TASK
    if _HEALTH_CHECK_RUNNING:
        return {
            "started": False,
            "busy": True,
            **get_health_scheduler_status(),
        }
    _HEALTH_CHECK_TASK = asyncio.create_task(
        run_health_check_all(only_enabled=only_enabled, timeout_sec=timeout_sec)
    )
    return {
        "started": True,
        "busy": False,
        **get_health_scheduler_status(),
        "checking_now": True,
    }


def start_health_scheduler(interval_sec: int = DEFAULT_HEALTH_INTERVAL_SEC) -> None:
    global _HEALTH_SCHEDULER_TASK
    if _HEALTH_SCHEDULER_TASK is not None and not _HEALTH_SCHEDULER_TASK.done():
        return

    async def _loop() -> None:
        try:
            await asyncio.sleep(60)
            while True:
                try:
                    await run_health_check_all(only_enabled=True)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
                await asyncio.sleep(max(60, int(interval_sec)))
        except asyncio.CancelledError:
            return

    _HEALTH_SCHEDULER_TASK = asyncio.create_task(_loop())


async def stop_health_scheduler() -> None:
    global _HEALTH_SCHEDULER_TASK
    task = _HEALTH_SCHEDULER_TASK
    _HEALTH_SCHEDULER_TASK = None
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def get_health_scheduler_status() -> dict[str, Any]:
    running = _HEALTH_SCHEDULER_TASK is not None and not _HEALTH_SCHEDULER_TASK.done()
    return {
        "running": running,
        "checking_now": _HEALTH_CHECK_RUNNING,
        "interval_sec": get_global_config()["health_interval_sec"],
        "total": int(_HEALTH_PROGRESS.get("total") or 0),
        "completed": int(_HEALTH_PROGRESS.get("completed") or 0),
        "ok_count": int(_HEALTH_PROGRESS.get("ok_count") or 0),
        "fail_count": int(_HEALTH_PROGRESS.get("fail_count") or 0),
        "active_ids": list(_HEALTH_PROGRESS.get("active_ids") or []),
        "started_at": str(_HEALTH_PROGRESS.get("started_at") or ""),
        "finished_at": str(_HEALTH_PROGRESS.get("finished_at") or ""),
    }


async def reconfigure_health_scheduler(interval_sec: int) -> None:
    await stop_health_scheduler()
    if interval_sec > 0:
        start_health_scheduler(interval_sec=interval_sec)


async def test_proxy_connectivity(proxy_url: Optional[str] = None) -> dict[str, Any]:
    t0 = time.monotonic()
    clean_proxy = (
        str(proxy_url or "").strip()
        or str(get_global_config().get("default_proxy_url") or "").strip()
        or detect_system_proxy()["proxy_url"]
        or None
    )
    try:
        async with httpx.AsyncClient(timeout=8.0, proxy=clean_proxy) as client:
            resp = await client.get("https://www.gstatic.com/generate_204")
            return {
                "ok": 200 <= resp.status_code < 400,
                "status": resp.status_code,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "used_proxy": clean_proxy or "",
                "error": "",
            }
    except Exception as exc:
        return {
            "ok": False,
            "status": 0,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "used_proxy": clean_proxy or "",
            "error": str(exc)[:180],
        }
