# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Server-side access token gate for the private-content module.

Loopback desktop requests (127.0.0.1 / ::1) and direct LAN requests stay
frictionless, while public-tunnel / reverse-proxy requests must present the
per-install access token. The token is accepted from (in order) the
``X-MWB-Private-Token`` header, the ``pt`` query parameter, or the
``mwb_private_access`` HttpOnly cookie that the middleware sets after a valid
``?pt=`` visit.
"""

from __future__ import annotations

import hmac
import os
import secrets
from typing import Optional

from fastapi import Request

import paths

TOKEN_HEADER = "X-MWB-Private-Token"
LEGACY_LOCAL_HEADER = "X-Local-Token"
TOKEN_QUERY = "pt"
COOKIE_NAME = "mwb_private_access"
COOKIE_MAX_AGE = 60 * 60 * 24 * 30

# Only the private-content module's own APIs are gated here.
_PRIVATE_API_PREFIXES = ("/api/gallery", "/api/sources")

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}

# Headers added by reverse proxies / tunnels. Their presence means the request
# did not originate from a local desktop process even if the TCP peer is
# 127.0.0.1 (e.g. cloudflared forwarding to the local server).
_FORWARDED_HEADERS = (
    "cf-connecting-ip",
    "cf-ray",
    "cf-visitor",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
)


def _token_path():
    return paths.RUNTIME_DIR / "private_access_token.txt"


def get_access_token() -> str:
    """Return the install-wide private access token, creating it on first use."""
    path = _token_path()
    try:
        existing = path.read_text(encoding="utf-8").strip()
    except OSError:
        existing = ""
    if len(existing) >= 24:
        return existing

    token = secrets.token_urlsafe(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        tmp.write_text(token, encoding="utf-8")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return token


def verify_token(token: Optional[str]) -> bool:
    if not token:
        return False
    expected = get_access_token()
    try:
        return hmac.compare_digest(str(token), str(expected))
    except Exception:
        return False


def is_private_api_path(path: str) -> bool:
    clean = str(path or "")
    return any(
        clean == prefix or clean.startswith(prefix + "/")
        for prefix in _PRIVATE_API_PREFIXES
    )


def is_tunnel_request(request: Request) -> bool:
    """True when the request comes via a public tunnel / reverse proxy (not loopback or direct LAN)."""
    headers = request.headers
    if any(headers.get(name) for name in _FORWARDED_HEADERS):
        return True
    host_header = str(headers.get("host") or "").lower()
    if "trycloudflare.com" in host_header:
        return True
    return False


def is_external_request(request: Request) -> bool:
    """True when the request comes from LAN or a tunnel rather than this desktop."""
    client_host = (request.client.host if request.client else "") or "127.0.0.1"
    if client_host not in _LOOPBACK_HOSTS:
        return True
    return is_tunnel_request(request)


def extract_token(request: Request) -> str:
    header = request.headers.get(TOKEN_HEADER) or request.headers.get(LEGACY_LOCAL_HEADER) or ""
    if header.strip():
        return header.strip()
    query_token = request.query_params.get(TOKEN_QUERY) or ""
    if query_token.strip():
        return query_token.strip()
    cookie_token = request.cookies.get(COOKIE_NAME) or ""
    return cookie_token.strip()


def is_authorized(request: Request) -> bool:
    return verify_token(extract_token(request))


def is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    proto = str(request.headers.get("x-forwarded-proto") or "").lower()
    if "https" in proto:
        return True
    host_header = str(request.headers.get("host") or "").lower()
    return "trycloudflare.com" in host_header


def build_private_entry_url(base: str, token: Optional[str] = None) -> str:
    """Build ``<base>/?pt=<token>#private-content`` for QR / copy links."""
    clean_base = str(base or "").rstrip("/")
    tok = token if token is not None else get_access_token()
    return f"{clean_base}/?{TOKEN_QUERY}={tok}#private-content"