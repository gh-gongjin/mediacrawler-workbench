# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""Webhook 推送渠道：飞书 / 钉钉 / 企业微信（零新增依赖，支持 HMAC-SHA256 加签）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import urllib.parse
from typing import Any, Dict, List

from api.services.net_guard import validate_external_url
from tools.httpx_util import make_async_client

from . import store


def _feishu_sign(secret: str, timestamp: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def _dingtalk_sign(secret: str, timestamp_ms: str) -> str:
    string_to_sign = f"{timestamp_ms}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return urllib.parse.quote_plus(base64.b64encode(hmac_code).decode("utf-8"))


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix = "\n\n...（内容已截断，完整内容请在拾流Pro「AI 简报」查看）"
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    return encoded[:budget].decode("utf-8", errors="ignore") + suffix


def build_feishu_payload(title: str, markdown_body: str, secret: str = "") -> Dict[str, Any]:
    body = _truncate_utf8(markdown_body, 12000)
    payload: Dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": title[:100]},
                "template": "blue",
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {"tag": "lark_md", "content": body},
                }
            ],
        },
    }
    if secret:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = _feishu_sign(secret, ts)
    return payload


def build_dingtalk_request(
    webhook_url: str, title: str, markdown_body: str, secret: str = ""
) -> tuple[str, Dict[str, Any]]:
    url = webhook_url
    if secret:
        ts_ms = str(int(time.time() * 1000))
        sign = _dingtalk_sign(secret, ts_ms)
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}timestamp={ts_ms}&sign={sign}"
    body = _truncate_utf8(markdown_body, 15000)
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": title[:80],
            "text": f"### {title}\n\n{body}",
        },
    }
    return url, payload


def build_wecom_payload(title: str, markdown_body: str) -> Dict[str, Any]:
    # 企业微信 markdown content 上限为 4096 UTF-8 字节
    full = f"## {title}\n\n{markdown_body}"
    return {
        "msgtype": "markdown",
        "markdown": {
            "content": _truncate_utf8(full, 3900),
        },
    }


def _check_response(ctype: str, status_code: int, data: Any) -> tuple[bool, str]:
    if status_code >= 400:
        return False, f"HTTP {status_code}"
    if not isinstance(data, dict):
        return True, "已发送"
    if ctype == "feishu":
        code = data.get("code", data.get("StatusCode", 0))
        if int(code or 0) == 0:
            return True, "飞书推送成功"
        return False, str(data.get("msg") or data.get("StatusMessage") or f"code={code}")
    if ctype == "dingtalk":
        errcode = int(data.get("errcode", 0) or 0)
        if errcode == 0:
            return True, "钉钉推送成功"
        return False, str(data.get("errmsg") or f"errcode={errcode}")
    if ctype == "wecom":
        errcode = int(data.get("errcode", 0) or 0)
        if errcode == 0:
            return True, "企业微信推送成功"
        return False, str(data.get("errmsg") or f"errcode={errcode}")
    return True, "已发送"


async def send_to_channel(channel: Dict[str, Any], title: str, markdown_body: str) -> Dict[str, Any]:
    ctype = str(channel.get("type") or "").strip().lower()
    webhook_url = str(channel.get("webhook_url") or "").strip()
    secret = str(channel.get("secret") or "").strip()
    if not webhook_url:
        return {"ok": False, "status_code": 0, "message": "Webhook 地址为空"}

    try:
        validate_external_url(webhook_url)
    except ValueError as exc:
        msg = f"Webhook URL 安全校验失败：{exc}"
        if channel.get("id"):
            store.update_channel(
                str(channel["id"]),
                {
                    "last_status": "error",
                    "last_error": msg[:200],
                    "last_pushed_at": store.now_iso(),
                },
            )
        return {
            "channel_id": channel.get("id", ""),
            "channel_name": channel.get("name", ""),
            "channel_type": ctype,
            "ok": False,
            "status_code": 0,
            "message": msg,
        }

    try:
        if ctype == "feishu":
            url = webhook_url
            payload = build_feishu_payload(title, markdown_body, secret)
        elif ctype == "dingtalk":
            url, payload = build_dingtalk_request(webhook_url, title, markdown_body, secret)
        elif ctype == "wecom":
            url = webhook_url
            payload = build_wecom_payload(title, markdown_body)
        else:
            return {"ok": False, "status_code": 0, "message": f"不支持的渠道类型：{ctype}"}

        async with make_async_client(timeout=15) as client:
            resp = await client.post(url, json=payload)
            try:
                data = resp.json()
            except ValueError:
                data = None
            ok, message = _check_response(ctype, resp.status_code, data)
    except Exception as exc:  # noqa: BLE001
        ok, message, status_code = False, f"{type(exc).__name__}: {str(exc)[:180]}", 0
    else:
        status_code = resp.status_code

    if channel.get("id"):
        store.update_channel(
            str(channel["id"]),
            {
                "last_status": "ok" if ok else "error",
                "last_error": "" if ok else message[:200],
                "last_pushed_at": store.now_iso(),
            },
        )
    return {
        "channel_id": channel.get("id", ""),
        "channel_name": channel.get("name", ""),
        "channel_type": ctype,
        "ok": ok,
        "status_code": status_code,
        "message": message,
    }


def _briefing_to_webhook_markdown(briefing: Dict[str, Any]) -> str:
    lines: List[str] = []
    overview = str(briefing.get("overview") or "").strip()
    if overview:
        lines.append(f"> {overview}")
        lines.append("")
    for idx, item in enumerate(briefing.get("items") or [], start=1):
        headline = str(item.get("headline") or item.get("title") or "").strip()
        score = item.get("score")
        score_text = f" `[{score}分]`" if score is not None else ""
        url = str(item.get("url") or "").strip()
        title_line = f"**{idx}. [{headline}]({url})**{score_text}" if url else f"**{idx}. {headline}**{score_text}"
        lines.append(title_line)
        summary = str(item.get("summary") or "").strip()
        if summary:
            lines.append(summary)
        merged = item.get("merged_sources") or []
        if len(merged) > 1:
            lines.append(f"多源印证：{' / '.join(str(m) for m in merged)}")
        angle = str(item.get("angle") or "").strip()
        if angle:
            lines.append(f"切入点：{angle}")
        lines.append("")
    return "\n".join(lines).strip()


async def push_briefing(briefing: Dict[str, Any], channel_ids: List[str]) -> List[Dict[str, Any]]:
    if not channel_ids:
        return []
    title = str(briefing.get("title") or "拾流Pro AI 简报")
    body = _briefing_to_webhook_markdown(briefing)
    results: List[Dict[str, Any]] = []
    for cid in channel_ids:
        channel = store.get_channel(cid)
        if not channel:
            results.append({"channel_id": cid, "ok": False, "message": "渠道不存在"})
            continue
        if not channel.get("enabled", True):
            results.append({"channel_id": cid, "channel_name": channel.get("name", ""), "ok": False, "message": "渠道已停用"})
            continue
        res = await send_to_channel(channel, title, body)
        results.append(res)

    existing = list(briefing.get("pushed_channels") or [])
    for res in results:
        existing.append({**res, "pushed_at": store.now_iso()})
    store.update_briefing_pushed(str(briefing["id"]), existing[-30:])
    return results


async def test_channel(channel: Dict[str, Any]) -> Dict[str, Any]:
    title = "拾流Pro · AI 简报推送连通测试"
    body = (
        f"渠道 **{channel.get('name', '')}** 配置成功。\n\n"
        f"后续每次生成简报后，将自动推送精选热点、AI 评分与选题切入点到这里。"
    )
    return await send_to_channel(channel, title, body)
