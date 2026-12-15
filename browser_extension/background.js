/* MediaCrawler Workbench 取流：抓页面媒体，投递给本机下载通道。
 *
 * 只做三件事：
 *   1. 用 webRequest 记录每个标签页里出现的媒体文件（URL / 大小 / MIME / 文件名）
 *   2. 在用户点「送到MediaCrawler Workbench」时，把选中的媒体连同页面 UA、cookie 一起 POST 到本机
 *   3. 本机端口可能不止一个，探测 8080/8091/8081/18080，命中后缓存
 *
 * 不注入页面脚本、不改页面行为；HLS/DASH 清单与分片直接跳过（本机下载器不收清单）。
 */

const MEDIA_TYPES = ["media", "xmlhttprequest", "object", "other"];
const MEDIA_EXT = /\.(mp4|m4v|webm|mkv|mov|avi|flv|m4a|mp3|aac|wav|ogg|opus)$/i;
const MANIFEST_EXT = /\.(m3u8|mpd|m4s)$/i;
const SEGMENT_EXT = /\.(ts|m4s|m4v?seg)$/i;
const PORTS = [8080, 8091, 8081, 18080];
const MAX_ITEMS = 80;
const MIN_SIZE = 100 * 1024;

/** tabId -> Map(url -> item)；内存为权威，storage.session 用于 SW 重启后恢复 */
const tabs = new Map();
const loaded = new Set();
const persistTimers = new Map();
let apiBase = "";

function tabKey(tabId) {
  return `tab:${tabId}`;
}

function pathOf(url) {
  try {
    return new URL(url).pathname || "";
  } catch {
    return "";
  }
}

function nameOf(url) {
  const path = pathOf(url);
  const raw = path.split("/").pop() || "";
  try {
    const name = decodeURIComponent(raw);
    return name.length > 120 ? name.slice(0, 120) : name;
  } catch {
    return raw;
  }
}

function parseTotal(headers) {
  const range = headers["content-range"] || "";
  const match = /bytes\s+\d+-\d+\/(\d+)/i.exec(range);
  if (match) return Number(match[1]) || null;
  const length = Number(headers["content-length"] || 0);
  return length > 0 ? length : null;
}

function fileNameFromDisposition(value) {
  const text = String(value || "");
  if (!text) return "";
  const encoded = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(text);
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1].trim());
    } catch {
      return encoded[1].trim();
    }
  }
  const plain = /filename="?([^";]+)"?/.exec(text);
  return plain ? plain[1].trim() : "";
}

async function loadTab(tabId) {
  if (!tabs.has(tabId)) tabs.set(tabId, new Map());
  const map = tabs.get(tabId);
  if (!loaded.has(tabId)) {
    loaded.add(tabId);
    const data = await chrome.storage.session.get(tabKey(tabId));
    for (const item of data[tabKey(tabId)] || []) {
      if (item && item.url && !map.has(item.url)) map.set(item.url, item);
    }
  }
  return map;
}

function schedulePersist(tabId) {
  if (persistTimers.has(tabId)) return;
  persistTimers.set(
    tabId,
    setTimeout(async () => {
      persistTimers.delete(tabId);
      const map = tabs.get(tabId);
      if (!map) return;
      const items = [...map.values()]
        .sort((a, b) => (b.size || 0) - (a.size || 0))
        .slice(0, MAX_ITEMS);
      try {
        await chrome.storage.session.set({ [tabKey(tabId)]: items });
      } catch {
        /* 会话存储不可用时只保留内存态 */
      }
    }, 400)
  );
}

async function clearTab(tabId) {
  tabs.delete(tabId);
  loaded.delete(tabId);
  try {
    await chrome.storage.session.remove(tabKey(tabId));
  } catch {
    /* 同上 */
  }
}

/** 合并一条候选；headersSeen=true 表示这条是响应头确认过的，信息更可信 */
function record(tabId, item, headersSeen) {
  if (tabId < 0 || !item.url) return;
  if (!tabs.has(tabId)) tabs.set(tabId, new Map());
  const map = tabs.get(tabId);
  const existing = map.get(item.url) || {};
  const size = Math.max(existing.size || 0, item.size || 0) || null;
  const merged = {
    ...existing,
    ...item,
    size,
    mime: item.mime || existing.mime || "",
    name: item.name || existing.name || "",
    headers_seen: Boolean(existing.headers_seen || headersSeen),
  };
  if (merged.size && merged.size < MIN_SIZE) {
    map.delete(item.url);
  } else {
    map.set(item.url, merged);
  }
  if (map.size > MAX_ITEMS) {
    const oldest = [...map.entries()].sort(
      (a, b) => (a[1].seen_at || 0) - (b[1].seen_at || 0)
    );
    for (const [url] of oldest.slice(0, map.size - MAX_ITEMS)) map.delete(url);
  }
  schedulePersist(tabId);
}

chrome.tabs.onRemoved.addListener((tabId) => {
  void clearTab(tabId);
});

chrome.tabs.onUpdated.addListener((tabId, change) => {
  if (change.status === "loading") void clearTab(tabId);
});

chrome.webRequest.onBeforeRequest.addListener(
  (details) => {
    if (details.tabId < 0) return;
    if (details.type === "main_frame") {
      void clearTab(details.tabId);
      return;
    }
    if (!MEDIA_TYPES.includes(details.type)) return;
    const url = details.url;
    if (!/^https?:/i.test(url)) return;
    const path = pathOf(url);
    if (MANIFEST_EXT.test(path) || SEGMENT_EXT.test(path)) return;
    if (details.type !== "media" && !MEDIA_EXT.test(path)) return;
    record(
      details.tabId,
      { url, name: nameOf(url), kind: "direct", size: null, mime: "", seen_at: Date.now() },
      false
    );
  },
  { urls: ["http://*/*", "https://*/*"], types: ["main_frame", ...MEDIA_TYPES] }
);

chrome.webRequest.onHeadersReceived.addListener(
  (details) => {
    if (details.tabId < 0) return;
    if (!MEDIA_TYPES.includes(details.type)) return;
    const url = details.url;
    if (!/^https?:/i.test(url)) return;
    const path = pathOf(url);
    if (MANIFEST_EXT.test(path) || SEGMENT_EXT.test(path)) return;

    const headers = {};
    for (const header of details.responseHeaders || []) {
      headers[String(header.name || "").toLowerCase()] = String(header.value || "");
    }
    const mime = (headers["content-type"] || "").split(";")[0].trim().toLowerCase();
    const looksMedia =
      mime.startsWith("video/") || mime.startsWith("audio/") || MEDIA_EXT.test(path);
    if (!looksMedia) return;

    record(
      details.tabId,
      {
        url,
        name: fileNameFromDisposition(headers["content-disposition"]) || nameOf(url),
        kind: "direct",
        size: parseTotal(headers),
        mime,
        seen_at: Date.now(),
      },
      true
    );
  },
  { urls: ["http://*/*", "https://*/*"], types: MEDIA_TYPES },
  // 跨域响应里 content-disposition 不在默认可见集合内，extraHeaders 才拿得到真实文件名
  ["responseHeaders", "extraHeaders"]
);

async function probeBase(force) {
  if (!force && apiBase) return apiBase;
  if (!force) {
    const stored = await chrome.storage.local.get("apiBase");
    if (stored.apiBase) {
      apiBase = stored.apiBase;
      return apiBase;
    }
  }
  for (const port of PORTS) {
    const base = `http://127.0.0.1:${port}`;
    try {
      const response = await fetch(`${base}/api/extension/ping`, {
        method: "GET",
        cache: "no-store",
        signal: AbortSignal.timeout(1200),
      });
      if (!response.ok) continue;
      const data = await response.json();
      if (data && data.ok) {
        apiBase = base;
        await chrome.storage.local.set({ apiBase: base });
        return base;
      }
    } catch {
      /* 这个端口没有服务，继续试下一个 */
    }
  }
  apiBase = "";
  await chrome.storage.local.remove("apiBase");
  return "";
}

async function collectItems(tabId) {
  const map = await loadTab(tabId);
  return [...map.values()]
    .filter((item) => item.headers_seen || item.mime || item.size)
    .sort((a, b) => (b.size || 0) - (a.size || 0));
}

async function collectCookies(urls) {
  const origins = new Set();
  for (const url of urls) {
    try {
      origins.add(new URL(url).origin);
    } catch {
      /* 非法 URL 已在候选阶段筛掉 */
    }
  }
  const seen = new Map();
  for (const origin of origins) {
    try {
      const list = await chrome.cookies.getAll({ url: `${origin}/` });
      for (const cookie of list) {
        const key = `${cookie.name}@${cookie.domain}@${cookie.path}`;
        seen.set(key, {
          name: cookie.name,
          value: cookie.value || "",
          domain: cookie.domain || "",
          path: cookie.path || "/",
        });
      }
    } catch {
      /* 拿不到 cookie 的站点就像未登录一样下载 */
    }
  }
  return [...seen.values()];
}

async function postExtension(path, payload, fallbackError) {
  const base = await probeBase(false);
  if (!base) {
    return {
      ok: false,
      error: "没找到本机MediaCrawler Workbench服务（8080/8091/8081/18080 均无响应）",
    };
  }
  try {
    const response = await fetch(`${base}/api/extension/${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const message =
        (data && data.detail && data.detail.message) ||
        `${fallbackError}（HTTP ${response.status}）`;
      return { ok: false, error: message };
    }
    return { ok: true, data, base };
  } catch (error) {
    apiBase = "";
    await chrome.storage.local.remove("apiBase");
    return { ok: false, error: `连不上本机服务：${error}` };
  }
}

async function submit(tabId, urls) {
  const items = await collectItems(tabId);
  const picked = items.filter((item) => urls.includes(item.url));
  if (!picked.length) return { ok: false, error: "没有选中可下载的媒体" };

  let tab = null;
  try {
    tab = await chrome.tabs.get(tabId);
  } catch {
    tab = null;
  }
  const pageUrl = (tab && tab.url) || "";
  const cookieUrls = picked.map((item) => item.url).concat(pageUrl ? [pageUrl] : []);
  const body = {
    items: picked.map((item) => ({
      url: item.url,
      name: item.name || "",
      size: item.size || null,
      mime: item.mime || "",
      kind: item.kind || "direct",
      audio_url: item.audio_url || "",
    })),
    page_url: pageUrl,
    title: (tab && tab.title) || "",
    user_agent: navigator.userAgent,
    cookies: await collectCookies(cookieUrls),
  };

  const result = await postExtension("submit", body, "提交失败");
  if (!result.ok) return result;
  return { ok: true, jobs: result.data.jobs || [], base: result.base };
}

async function parsePage(tabId) {
  let tab = null;
  try {
    tab = await chrome.tabs.get(tabId);
  } catch {
    tab = null;
  }
  const pageUrl = (tab && tab.url) || "";
  if (!/^https?:/i.test(pageUrl)) {
    return { ok: false, error: "当前标签页不是可解析的网页链接" };
  }
  const result = await postExtension(
    "parse",
    { page_url: pageUrl, title: (tab && tab.title) || "" },
    "解析失败"
  );
  if (!result.ok) return result;
  return { ok: true, parsed: result.data, base: result.base };
}

async function startParsed(parseId, optionId) {
  if (!parseId || !optionId) {
    return { ok: false, error: "缺少解析任务或清晰度选项" };
  }
  const result = await postExtension(
    "start",
    { parse_id: parseId, option_id: optionId },
    "启动下载失败"
  );
  if (!result.ok) return result;
  return { ok: true, jobs: result.data.jobs || [], base: result.base };
}

async function openFolder() {
  const result = await postExtension("open-folder", {}, "打开失败");
  return result.ok ? { ok: true } : result;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const type = message && message.type;
  const job = (async () => {
    if (type === "list") {
      const base = await probeBase(false);
      return { ok: true, items: await collectItems(message.tabId), apiBase: base };
    }
    if (type === "submit") {
      return submit(message.tabId, Array.isArray(message.urls) ? message.urls : []);
    }
    if (type === "parse-page") {
      return parsePage(message.tabId);
    }
    if (type === "start-parsed") {
      return startParsed(message.parseId, message.optionId);
    }
    if (type === "open-folder") return openFolder();
    return { ok: false, error: "未知操作" };
  })();
  job.then(sendResponse, (error) => sendResponse({ ok: false, error: String(error) }));
  return true;
});
