/* MediaCrawler 取流 - 弹窗：列出当前标签页捕获的媒体，勾选后送到本机。 */

const listEl = document.getElementById("list");
const emptyEl = document.getElementById("empty");
const statusEl = document.getElementById("status");
const serviceEl = document.getElementById("service");
const submitBtn = document.getElementById("submit");
const selectAllEl = document.getElementById("select-all");

let tabId = -1;
let items = [];
const selected = new Set();

const SIZE_UNITS = ["B", "KB", "MB", "GB"];

function formatSize(size) {
  if (!size || size <= 0) return "未知大小";
  let value = size;
  let unit = 0;
  while (value >= 1024 && unit < SIZE_UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${SIZE_UNITS[unit]}`;
}

function hostOf(url) {
  try {
    return new URL(url).host;
  } catch {
    return "";
  }
}

function setStatus(text, tone) {
  statusEl.textContent = text || "";
  statusEl.dataset.tone = tone || "";
}

function syncButtons() {
  submitBtn.disabled = selected.size === 0;
  submitBtn.textContent = selected.size
    ? `送到MediaCrawler Workbench（${selected.size}）`
    : "送到MediaCrawler Workbench";
  const all = items.length > 0 && selected.size === items.length;
  selectAllEl.checked = all;
  selectAllEl.indeterminate = selected.size > 0 && !all;
}

function render() {
  listEl.textContent = "";
  items.forEach((item) => {
    const li = document.createElement("li");
    li.className = "item";

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = selected.has(item.url);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selected.add(item.url);
      else selected.delete(item.url);
      syncButtons();
    });

    const main = document.createElement("div");
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = item.name || decodeSafe(item.url);
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = [item.mime, formatSize(item.size), hostOf(item.url)]
      .filter(Boolean)
      .join(" · ");

    main.append(name, meta);
    li.append(checkbox, main);
    li.addEventListener("click", (event) => {
      if (event.target === checkbox) return;
      checkbox.checked = !checkbox.checked;
      checkbox.dispatchEvent(new Event("change"));
    });
    listEl.appendChild(li);
  });

  emptyEl.hidden = items.length > 0;
  listEl.hidden = items.length === 0;
  syncButtons();
}

function decodeSafe(url) {
  try {
    return decodeURIComponent(new URL(url).pathname.split("/").pop() || url);
  } catch {
    return url;
  }
}

function send(message) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(message, (response) => {
      if (chrome.runtime.lastError) {
        resolve({ ok: false, error: chrome.runtime.lastError.message });
        return;
      }
      resolve(response || { ok: false, error: "没有响应" });
    });
  });
}

async function load() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  tabId = tab ? tab.id : -1;
  const result = await send({ type: "list", tabId });
  if (!result.ok) {
    setStatus(result.error, "error");
    return;
  }
  items = result.items || [];
  selected.clear();
  for (const item of items) selected.add(item.url);
  serviceEl.textContent = result.apiBase
    ? `本机服务：${result.apiBase.replace("http://127.0.0.1:", "端口 ")}`
    : "本机服务未启动";
  serviceEl.dataset.tone = result.apiBase ? "ok" : "warn";
  render();
}

selectAllEl.addEventListener("change", () => {
  selected.clear();
  if (selectAllEl.checked) for (const item of items) selected.add(item.url);
  render();
});

document.getElementById("refresh").addEventListener("click", () => {
  setStatus("");
  void load();
});

submitBtn.addEventListener("click", async () => {
  if (!selected.size) return;
  submitBtn.disabled = true;
  setStatus("正在送到MediaCrawler Workbench…");
  const result = await send({ type: "submit", tabId, urls: [...selected] });
  if (result.ok) {
    const count = (result.jobs || []).length;
    setStatus(`已交给MediaCrawler Workbench：${count} 个任务，可在下载页查看进度。`, "ok");
    if (result.base) {
      serviceEl.textContent = `本机服务：${result.base.replace("http://127.0.0.1:", "端口 ")}`;
      serviceEl.dataset.tone = "ok";
    }
  } else {
    setStatus(result.error || "提交失败", "error");
  }
  syncButtons();
});

document.getElementById("open-folder").addEventListener("click", async () => {
  const result = await send({ type: "open-folder" });
  setStatus(result.ok ? "已打开下载目录" : result.error || "打开失败", result.ok ? "ok" : "error");
});

void load();
