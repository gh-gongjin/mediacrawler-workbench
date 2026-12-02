# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube Data API v3 通道的本机回环 OAuth（用户自建 Cloud 项目）。

关键约束（docs/14 §11 陷阱 1）：回调**不能挂在 /api/\\***。主服务的
``lan_local_token_middleware`` 在局域网直连且 MWB_ENFORCE_LAN_TOKEN=1 时要求
``X-Local-Token``，系统浏览器回调不会带这个头；即便本机免检，把临时端口混进
FastAPI 路由也会让端口与主服务绑死。因此这里单独起一个只监听 127.0.0.1
随机端口的临时 HTTP server，拿到 code 换完 token 就自己关掉。

流程：填 client_id / client_secret → start() 起 loopback + 打开系统浏览器 →
浏览器在 /callback 带 code+state 回来 → 校验 state → PKCE code_verifier 换
token → credentials.save_youtube_tokens() 落盘 → 前端轮询 status() 收尾。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import threading
import urllib.parse
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

import httpx

from . import credentials
from .base import PublishError

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"

# youtube.upload 用于上传；youtube.force-ssl 用于字幕 / 播放列表（原型 :1149）。
# yt-analytics.readonly 只读播放分析，增长诊断要用展现/CTR/留存，不含任何写入。
SCOPES: Tuple[str, ...] = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    credentials.ANALYTICS_SCOPE,
)
SESSION_TIMEOUT_SECONDS = 300

_LOGGER = logging.getLogger(__name__)


def make_pkce() -> Tuple[str, str]:
    """生成 PKCE verifier / S256 challenge（桌面应用不该依赖内嵌 secret 之外的方式）。"""
    verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def make_state() -> str:
    return secrets.token_urlsafe(32)


def build_auth_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    """拼授权 URL。access_type=offline + prompt=consent 才拿得到 refresh_token。"""
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{AUTH_URL}?{query}"


def exchange_code(
    code: str,
    verifier: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> Dict[str, Any]:
    """用授权码换令牌；不落盘，交给 credentials.save_youtube_tokens()。"""
    try:
        response = httpx.post(
            TOKEN_URL,
            data={
                "code": code,
                "code_verifier": verifier,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            proxy=credentials.proxy_for(TOKEN_URL),
            timeout=20.0,
        )
        data = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise PublishError("换取 YouTube 授权令牌失败", str(exc)) from exc
    if response.status_code != 200 or not isinstance(data, dict) or not data.get("access_token"):
        error = str((data or {}).get("error") or "") if isinstance(data, dict) else ""
        raise PublishError(
            "换取 YouTube 授权令牌失败",
            f"HTTP {response.status_code} {error}".strip(),
        )
    return data


def fetch_account_info(access_token: str) -> Tuple[str, str]:
    """读回频道名与 ID；失败不影响授权本身，只留空展示字段。"""
    try:
        response = httpx.get(
            CHANNELS_URL,
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
            proxy=credentials.proxy_for(CHANNELS_URL),
            timeout=15.0,
        )
        items = (response.json() or {}).get("items") or []
        if response.status_code == 200 and items:
            item = items[0]
            return str((item.get("snippet") or {}).get("title") or ""), str(item.get("id") or "")
    except (httpx.HTTPError, ValueError, AttributeError, IndexError) as exc:
        _LOGGER.warning("读取 YouTube 频道信息失败：%s", type(exc).__name__)
    return "", ""


class _CallbackHandler(BaseHTTPRequestHandler):
    """临时 server 的 GET 处理；``flow`` 由 start() 动态绑定到子类上。"""

    flow: "OAuthFlow" = None  # type: ignore[assignment]
    server_version = "MediaWorkbenchOAuth/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        # query 里有 code 与 state，绝不写进日志（docs/14 §11 陷阱 8）
        return

    def do_GET(self) -> None:  # noqa: N802 - http.server 约定
        parsed = urllib.parse.urlparse(self.path)
        if not parsed.path.startswith("/callback"):
            self.send_error(404)
            return
        query = {key: values[0] for key, values in urllib.parse.parse_qs(parsed.query).items()}
        ok, message = self.flow.handle_callback(query)
        body = (
            "<!doctype html><html lang=\"zh-CN\"><meta charset=\"utf-8\">"
            "<title>授权完成</title><body style=\"font:14px/1.7 system-ui;padding:40px\">"
            f"<h2>{'授权完成' if ok else '授权失败'}</h2><p>{message}</p>"
            "<p>可以关闭此页，回到应用继续。</p></body></html>"
        ).encode("utf-8")
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        # 不能在请求线程里直接 shutdown（会等 serve_forever 退出而自锁）
        threading.Timer(0.3, self.flow.shutdown_server).start()


class OAuthFlow:
    """进程内单次授权会话。同一时间只允许一个，重复 start 会复用未过期的会话。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._session: Optional[Dict[str, Any]] = None

    def start(self) -> Dict[str, Any]:
        client = credentials.youtube_client()
        client_id = client["client_id"]
        client_secret = client["client_secret"]
        if not client_id or not client_secret:
            raise PublishError(
                "尚未配置 Cloud 项目凭据",
                "请先在「发布设置」填写 Client ID 与 Client secret。",
            )

        with self._lock:
            existing = self._session
            if existing and existing.get("status") == "pending":
                if datetime.now(timezone.utc) < existing["expires_at_dt"]:
                    return self._public_start(existing)
        # 关旧 server 必须在锁外做：shutdown() 会等 serve_forever 退出，
        # 而回调线程可能正想拿这把锁，持锁关会自锁。
        self.shutdown_server()

        state = make_state()
        verifier, challenge = make_pkce()
        handler = type("BoundCallbackHandler", (_CallbackHandler,), {"flow": self})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        port = int(server.server_address[1])
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        created = datetime.now(timezone.utc)
        expires = created + timedelta(seconds=SESSION_TIMEOUT_SECONDS)
        session: Dict[str, Any] = {
            "state": state,
            "verifier": verifier,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "port": port,
            "status": "pending",
            "message": "等待系统浏览器完成授权",
            "account_name": "",
            "created_at_dt": created,
            "expires_at_dt": expires,
            "server": server,
            "timer": None,
        }
        session["auth_url"] = build_auth_url(client_id, redirect_uri, state, challenge)

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        session["thread"] = thread
        timer = threading.Timer(SESSION_TIMEOUT_SECONDS, self._expire, args=(state,))
        timer.daemon = True
        session["timer"] = timer
        timer.start()
        with self._lock:
            self._session = session

        try:
            webbrowser.open(session["auth_url"])
        except Exception as exc:  # noqa: BLE001 - 没有系统浏览器时仍允许手动打开
            _LOGGER.warning("无法自动打开系统浏览器：%s", type(exc).__name__)
        return self._public_start(session)

    @staticmethod
    def _public_start(session: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "auth_url": session["auth_url"],
            "state": session["state"],
            "expires_at": session["expires_at_dt"].isoformat(timespec="seconds"),
            "port": session["port"],
            "redirect_uri": session["redirect_uri"],
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            session = self._session
            if not session:
                return {
                    "status": "idle",
                    "message": "",
                    "state": "",
                    "account_name": "",
                    "expires_at": "",
                    "port": 0,
                    "auth_url": "",
                }
            return {
                "status": session["status"],
                "message": session["message"],
                "state": session["state"],
                "account_name": session.get("account_name", ""),
                "expires_at": session["expires_at_dt"].isoformat(timespec="seconds"),
                "port": session["port"],
                "auth_url": session["auth_url"] if session["status"] == "pending" else "",
            }

    def handle_callback(self, query: Dict[str, str]) -> Tuple[bool, str]:
        with self._lock:
            session = self._session
            if not session or session.get("status") != "pending":
                return False, "授权会话已结束，请回到应用重新发起授权。"
            expected = session["state"]
        returned = str(query.get("state") or "")
        if not returned or not hmac.compare_digest(returned, expected):
            self._finish("failed", "state 校验失败，已忽略该回调。")
            return False, "state 校验失败，请回到应用重新发起授权。"
        error = str(query.get("error") or "")
        if error:
            self._finish("failed", f"Google 返回错误：{error}")
            return False, f"Google 返回错误：{error}"
        code = str(query.get("code") or "")
        if not code:
            self._finish("failed", "回调缺少授权码。")
            return False, "回调缺少授权码，请重新发起授权。"

        try:
            tokens = exchange_code(
                code,
                session["verifier"],
                session["client_id"],
                session["client_secret"],
                session["redirect_uri"],
            )
            account_name, channel_id = fetch_account_info(str(tokens.get("access_token") or ""))
            tokens["account_name"] = account_name
            tokens["channel_id"] = channel_id
            credentials.save_youtube_tokens(tokens)
        except PublishError as exc:
            self._finish("failed", exc.message)
            return False, exc.message
        except Exception as exc:  # noqa: BLE001 - 回调里任何异常都要变成可读文案
            _LOGGER.warning("OAuth 回调处理异常：%s", type(exc).__name__)
            message = "授权结果写入失败，请重新发起授权。"
            self._finish("failed", message)
            return False, message

        self._finish("succeeded", "授权完成，凭据已保存到本机。", account_name)
        return True, "授权完成，凭据已保存到本机，可以关闭此页。"

    def _finish(self, status: str, message: str, account_name: str = "") -> None:
        with self._lock:
            if not self._session:
                return
            self._session["status"] = status
            self._session["message"] = message
            self._session["account_name"] = account_name
            timer = self._session.get("timer")
        if timer:
            timer.cancel()

    def _expire(self, state: str) -> None:
        with self._lock:
            session = self._session
            if not session or session.get("state") != state or session.get("status") != "pending":
                return
            session["status"] = "failed"
            session["message"] = "授权超时，请回到应用重新发起授权。"
        self.shutdown_server()

    def shutdown_server(self) -> None:
        """幂等关闭临时 server；回调完成后由 Timer 触发。"""
        with self._lock:
            session = self._session
            server = session.get("server") if session else None
            timer = session.get("timer") if session else None
        if timer:
            timer.cancel()
        if server is None:
            return
        try:
            server.shutdown()
            server.server_close()
        except Exception as exc:  # noqa: BLE001 - 关闭失败不应影响授权结果
            _LOGGER.warning("关闭 OAuth loopback server 失败：%s", type(exc).__name__)

    def cancel(self) -> Dict[str, Any]:
        with self._lock:
            if self._session:
                self._session["status"] = "failed"
                self._session["message"] = "授权已取消。"
        # 先置状态再关 server，避免 handle_callback 抢到 pending 继续换 token
        self.shutdown_server()
        return {"ok": True, "status": self.status()}


flow = OAuthFlow()

__all__ = [
    "AUTH_URL",
    "SCOPES",
    "SESSION_TIMEOUT_SECONDS",
    "OAuthFlow",
    "build_auth_url",
    "exchange_code",
    "fetch_account_info",
    "flow",
    "make_pkce",
    "make_state",
]
