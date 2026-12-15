# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""虎牙直播间实时弹幕（实现 DanmakuProvider）。

为什么走浏览器 DOM 而不是接口
==============================

2026-12-04 把虎牙的弹幕链路摸了一遍，结论是**没有可用的纯 HTTP 接口**：

========================================  ====================================
探测到的东西                               结论
========================================  ====================================
``cdnws.api.huya.com`` 的 25 次 POST        全是 launch/pingSignal/wsLaunch、
                                           猜你喜欢、广告；**没有一条是弹幕**
``wss://wsapi.huya.com/``                   WUP 配置与表情包，没有聊天载荷
``GET .../chat-{uid}_48_0_66.slice``        弹幕真在这里，但 query 带
                                           ``wsSecret``/``wsTime`` 签名，
                                           且该域名直连被本机网络挡死
页面 ``.chat-room__list``                    渲染完整、匿名可见、增量可观测
========================================  ====================================

所以这里复用抖音那套「离屏浏览器 + 观察者」的结构，只是把消息源从
WebSocket 帧换成聊天列表的 DOM 增量。好处是零签名、零风控对抗；
代价是依赖页面结构，因此把**选择器集中在一处**，并且解析写成纯函数
``decode_huya_row`` 以便离线断言。

行结构（2026-12-04 实测，房间 10188）
=====================================

老结构::

    <div data-cmid="2"><div class="msg-normal">
      <span class="name J_userMenu">也知无人识</span>
      <span class="colon">:</span>
      <span class="msg J_msg">？？？？？</span>
    </div></div>

新结构（class 带构建哈希，只能按前缀匹配）::

    <div data-cmid="41"><div class="msg--Zvl2...">
      <p class="msg-cont--XP3Y...">
        <span class="name--sl4E...">曲奇百万798</span>
        <span class="msg-text--SC70..."> 驾临直播间</span>
    </p></div></div>

送礼::

    <div class="tit-h-send">
      <span class="cont-item name J_userMenu">4uoik…</span>
      <span class="cont-item">送</span>
      <span class="cont-item send-gift"><img alt="虎粮"></span>
      <span class="cont-item">1</span>
      <span class="cont-item send-comb">19连击</span>
    </div>

``data-cmid`` 是平台自增的消息号，正好当去重键与事件 id 用。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator, Dict, List, Optional

from playwright.async_api import async_playwright

from tools.browser_launcher import BrowserLauncher

# 聊天列表容器：**不带构建哈希**，是页面里最稳的一个锚点。
CHAT_LIST_SELECTOR = ".chat-room__list"
# 进房即被「驾临直播间」这类系统文案刷屏，单独归到 member 类型。
# 只收平台自己的进房文案：像「来了」这种观众也会打的短句不能收，
# 否则真实聊天会被错判成进场。
MEMBER_TEXTS = frozenset({"驾临直播间", "进入直播间"})
# 去重窗口：隐藏重排会让同一条消息以不同行再出现一次。
_SEEN_LIMIT = 800
_POLL_SECONDS = 0.6


_DRAIN_JS = r"""
() => {
  // 抽一行的语义字段。选择器集中在这里，页面改版只改这一处。
  const pick = (row) => {
    if (!row || row.nodeType !== 1) return null;
    const host = row.matches('[data-cmid]') ? row : row.querySelector('[data-cmid]');
    const cmid = (host && host.getAttribute('data-cmid')) || '';
    const nickEl = row.querySelector('.name, [class^="name--"], .cont-item.name');
    const nick = nickEl ? (nickEl.textContent || '').trim() : '';
    const giftImg = row.querySelector('.send-gift img');
    if (giftImg) {
      const items = [...row.querySelectorAll('.cont-item')];
      const holder = giftImg.closest('.cont-item');
      const at = holder ? items.indexOf(holder) : -1;
      const qtyEl = at >= 0 ? items[at + 1] : null;
      const combEl = row.querySelector('.send-comb');
      return {
        cmid,
        nick,
        kind: 'gift',
        text: giftImg.getAttribute('alt') || '',
        count: qtyEl ? (parseInt(qtyEl.textContent, 10) || 1) : 1,
        combo: combEl ? (parseInt(combEl.textContent, 10) || 0) : 0,
      };
    }
    const textEl = row.querySelector('[class^="msg-text--"]');
    if (textEl) {
      const text = (textEl.textContent || '').replace(/\u00a0/g, ' ').trim();
      return { cmid, nick, kind: 'chat', text, count: 1, combo: 0 };
    }
    const msgEl = row.querySelector('.msg-normal .msg, .msg.J_msg');
    if (msgEl) {
      const text = (msgEl.textContent || '').trim();
      return { cmid, nick, kind: 'chat', text, count: 1, combo: 0 };
    }
    return { cmid, nick, kind: 'other', text: '', count: 1, combo: 0 };
  };
  const list = document.querySelector('.chat-room__list');
  if (!list) return { ok: false, rows: [] };
  // 聊天区会被整体重挂，观察器要跟着换宿主，否则静默失效。
  if (window.__mwHuyaHost !== list) {
    if (window.__mwHuyaObs) window.__mwHuyaObs.disconnect();
    window.__mwHuyaRows = [];
    window.__mwHuyaHost = list;
    window.__mwHuyaObs = new MutationObserver((muts) => {
      for (const m of muts) {
        for (const node of m.addedNodes) {
          const row = pick(node);
          if (row) window.__mwHuyaRows.push(row);
        }
      }
      if (window.__mwHuyaRows.length > 600) {
        window.__mwHuyaRows.splice(0, window.__mwHuyaRows.length - 600);
      }
    });
    window.__mwHuyaObs.observe(list, { childList: true });
  }
  const rows = window.__mwHuyaRows || [];
  window.__mwHuyaRows = [];
  return { ok: true, rows };
}
"""


def decode_huya_row(row: Any, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """把 DOM 抽出的行字典翻成标准弹幕事件；认不出就返回 ``None``。

    ``id`` 用平台的 ``data-cmid``：同一行被隐藏重排两次也只算一条。
    缺 ``data-cmid`` 时用昵称+内容拼一个，宁可偶尔漏也不要重复刷屏。
    """
    if not isinstance(row, dict):
        return None
    kind = str(row.get("kind") or "").strip()
    user = str(row.get("nick") or "").strip()
    text = str(row.get("text") or "").strip()
    if not user and not text:
        return None

    ts = float(now if now is not None else time.time())
    if text in MEMBER_TEXTS and kind == "chat":
        kind = "member"

    if kind == "chat":
        if not text:
            return None
        content = text
    elif kind == "member":
        content = text or "进入直播间"
    elif kind == "gift":
        name = text or "礼物"
        # 不变量只写一处：数量恒 >= 1。页面偶尔给 0 或负数（连击折叠时的占位），
        # 印出「× 0」比丢一条消息更难看。
        count = max(1, int(row.get("count") or 0))
        combo = int(row.get("combo") or 0)
        content = f"送出 {name} × {count}"
        if combo > 1:
            content += f" · {combo}连击"
    else:
        return None

    msg_id = str(row.get("cmid") or "").strip() or f"{user}:{content}"
    return {
        "id": msg_id,
        "type": kind,
        "user_id": "",
        "user": user or "匿名观众",
        "content": content,
        "ts": ts,
    }


class _Seen:
    """定长去重集合：只记最近 ``_SEEN_LIMIT`` 个 id。"""

    def __init__(self, limit: int = _SEEN_LIMIT) -> None:
        self._limit = limit
        self._order: List[str] = []
        self._set: set = set()

    def add(self, key: str) -> bool:
        """首次见到返回 ``True``；重复返回 ``False``。"""
        if key in self._set:
            return False
        self._set.add(key)
        self._order.append(key)
        if len(self._order) > self._limit:
            self._set.discard(self._order.pop(0))
        return True


async def stream_huya_danmaku(
    room_id: str,
    stop_event: Optional[asyncio.Event] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """打开离线浏览器观察 ``www.huya.com/<room_id>`` 的聊天区，产出弹幕事件。"""
    launcher = BrowserLauncher()
    browser_paths = launcher.detect_browser_paths()
    launch_kwargs: Dict[str, Any] = {
        "headless": True,
        "args": ["--mute-audio", "--window-size=1600,900"],
    }
    if browser_paths:
        launch_kwargs["executable_path"] = browser_paths[0]

    seen = _Seen()
    async with async_playwright() as p:
        browser = await p.chromium.launch(**launch_kwargs)
        context = await browser.new_context(no_viewport=True)
        try:
            page = await context.new_page()

            async def _abort_media(route) -> None:  # noqa: ANN001
                # 只掐 <video>/<audio> 的媒体请求：虎牙的视频与**弹幕分片**
                # 都叫 *.slice，按扩展名掐会把弹幕一起掐掉，只能按资源类型分。
                if route.request.resource_type == "media":
                    await route.abort()
                else:
                    await route.continue_()

            await page.route("**/*", _abort_media)
            await page.goto(
                f"https://www.huya.com/{room_id}",
                wait_until="domcontentloaded",
                timeout=30000,
            )

            while stop_event is None or not stop_event.is_set():
                try:
                    payload = await page.evaluate(_DRAIN_JS)
                except Exception:  # noqa: BLE001 页面被关或崩了，交给上层收尾
                    return
                rows = (payload or {}).get("rows") or []
                for row in rows:
                    item = decode_huya_row(row)
                    if item is None or not seen.add(item["id"]):
                        continue
                    yield item
                if stop_event is None:
                    await asyncio.sleep(_POLL_SECONDS)
                else:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=_POLL_SECONDS)
                    except asyncio.TimeoutError:
                        pass
        finally:
            try:
                await context.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                await browser.close()
            except Exception:  # noqa: BLE001
                pass
