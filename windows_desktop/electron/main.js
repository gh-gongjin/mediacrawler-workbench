// -*- coding: utf-8 -*-
// Copyright (c) 2026 龚进
//
// This file is part of MediaCrawler Workbench project.
// Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

'use strict';

const { app, BrowserWindow, Menu, dialog, shell, ipcMain, screen } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const http = require('node:http');
const { spawn, spawnSync } = require('node:child_process');
const { PORT_MIN, PORT_MAX, findFreePorts } = require('./ports');
const { pickPopoutBounds, MIN_SIZE } = require('./popout-bounds');

const PRODUCT_NAME = 'MediaCrawler Workbench';
const LEGACY_PRODUCT_NAME = 'MediaCrawler Workbench Pro';
const ENGINE_HOST = '127.0.0.1';
// 引擎监听 0.0.0.0 才能让 iPhone 伴侣端走局域网直连；主进程健康检查与窗口仍走回环地址
const ENGINE_BIND_HOST = '0.0.0.0';
// 引擎起不来（常见原因是探测后端口被别的进程抢走）时换下一个候选端口重试
const PORT_ATTEMPTS = 3;
const STARTUP_TIMEOUT_MS = 120000;
const HEALTH_INTERVAL_MS = 500;

if (process.platform === 'win32') {
  app.setAppUserModelId('com.mediaworkbench.studio.windows');
}
app.setName(PRODUCT_NAME);

const isDev = !app.isPackaged;
// 开发时可直接加载 vite dev server，改前端即时生效；不设置则用构建产物
const devWebuiUrl = isDev ? process.env.MW_WEBUI_DEV_URL || '' : '';

function migrateLegacyUserData(targetDir, legacyName) {
  const legacyDir = path.join(app.getPath('appData'), legacyName);
  if (!fs.existsSync(legacyDir)) return;
  fs.mkdirSync(targetDir, { recursive: true });
  // Electron 启动时可能已先建好新 userData 根目录，按子目录判断是否真的需要迁移
  for (const sub of ['data', 'logs']) {
    const from = path.join(legacyDir, sub);
    const to = path.join(targetDir, sub);
    if (!fs.existsSync(from) || fs.existsSync(to)) continue;
    try {
      fs.renameSync(from, to);
    } catch {
      // 旧目录被占用时保持原样，下次启动再试
    }
  }
}

// 开发模式与安装版共用同名 userData 会串缓存和日志，这里隔离开
if (isDev && process.platform !== 'darwin') {
  const devUserData = path.join(app.getPath('appData'), `${PRODUCT_NAME} Dev`);
  app.setPath('userData', devUserData);
  migrateLegacyUserData(devUserData, `${LEGACY_PRODUCT_NAME} Dev`);
} else if (!isDev) {
  migrateLegacyUserData(app.getPath('userData'), LEGACY_PRODUCT_NAME);
}

// 与引擎使用同一套数据目录口径：优先 MW_DATA_HOME，否则 userData\data
const dataHomeDir = process.env.MW_DATA_HOME || path.join(app.getPath('userData'), 'data');
const isFirstRun = !isDev && !fs.existsSync(dataHomeDir);


const devRoot = path.resolve(__dirname, '..', '..');
const sidecarDir = path.join(process.resourcesPath, 'sidecar');

let mainWindow = null;
let splashReady = false;
let engineProcess = null;
let enginePort = 0;
let engineReady = false;
let shuttingDown = false;
let logStream = null;
// 主动停掉的子进程（换端口重试时），它的 exit 事件不该当成“引擎意外退出”报警
const stoppingChildren = new WeakSet();

// 独立播放器窗口：只有 OS 级窗口才能拖到另一块显示器上，网页里的 Dialog
// 是 position:fixed 的 DOM，物理上画不出浏览器窗口之外。
let webuiUrl = '';
let popoutWindow = null;

const popoutStateFile = () => path.join(app.getPath('userData'), 'player-window.json');

function readPopoutBounds() {
  try {
    return JSON.parse(fs.readFileSync(popoutStateFile(), 'utf8'));
  } catch {
    return null;
  }
}

function writePopoutBounds(bounds) {
  try {
    fs.writeFileSync(popoutStateFile(), JSON.stringify(bounds), 'utf8');
  } catch (err) {
    logLine(`player window bounds save failed: ${err.message}`);
  }
}

function buildPopoutUrl(payload) {
  const url = new URL(webuiUrl);
  url.searchParams.set('popout', 'player');
  if (payload.src) url.searchParams.set('src', String(payload.src));
  if (payload.title) url.searchParams.set('title', String(payload.title));
  if (payload.poster) url.searchParams.set('poster', String(payload.poster));
  return url.toString();
}

function currentDisplayId() {
  try {
    if (mainWindow && !mainWindow.isDestroyed()) {
      return screen.getDisplayMatching(mainWindow.getBounds()).id;
    }
  } catch (err) {
    logLine(`player window display lookup failed: ${err.message}`);
  }
  return null;
}

ipcMain.handle('media:player:open', async (_event, payload = {}) => {
  if (!webuiUrl) return { ok: false, error: 'engine-not-ready' };
  const data = payload || {};
  const url = buildPopoutUrl(data);
  try {
    // 已经开着就只换片源并聚焦，不叠一堆窗口
    if (popoutWindow && !popoutWindow.isDestroyed()) {
      await popoutWindow.loadURL(url);
      popoutWindow.focus();
      return { ok: true, reused: true };
    }

    const displays = screen.getAllDisplays().map((d) => ({
      id: d.id,
      isPrimary: d.isPrimary,
      bounds: d.bounds,
      workArea: d.workArea,
    }));
    const bounds = pickPopoutBounds({
      displays,
      currentDisplayId: currentDisplayId(),
      savedBounds: readPopoutBounds(),
    });
    const { displayId, restored, ...windowBounds } = bounds;

    popoutWindow = new BrowserWindow({
      ...windowBounds,
      minWidth: Math.min(MIN_SIZE.width, windowBounds.width),
      minHeight: Math.min(MIN_SIZE.height, windowBounds.height),
      title: data.title || `${PRODUCT_NAME} · 播放器`,
      backgroundColor: '#0B0C10',
      autoHideMenuBar: true,
      show: false,
      webPreferences: {
        preload: path.join(__dirname, 'preload.js'),
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
      },
    });
    popoutWindow.once('ready-to-show', () => {
      if (popoutWindow && !popoutWindow.isDestroyed()) popoutWindow.show();
    });
    popoutWindow.on('close', () => {
      if (popoutWindow && !popoutWindow.isDestroyed()) {
        writePopoutBounds(popoutWindow.getBounds());
      }
    });
    popoutWindow.on('closed', () => {
      popoutWindow = null;
    });
    popoutWindow.webContents.setWindowOpenHandler(({ url: target }) => {
      if (target.startsWith('https://') || target.startsWith('http://')) shell.openExternal(target);
      return { action: 'deny' };
    });
    await popoutWindow.loadURL(url);
    logLine(`player window opened on display ${displayId} (restored=${restored})`);
    return { ok: true, displayId, restored, ...windowBounds };
  } catch (err) {
    logLine(`player window open failed: ${err && err.message ? err.message : String(err)}`);
    if (popoutWindow && !popoutWindow.isDestroyed()) popoutWindow.destroy();
    popoutWindow = null;
    return { ok: false, error: String(err && err.message ? err.message : err) };
  }
});

ipcMain.handle('media:player:close', () => {
  if (popoutWindow && !popoutWindow.isDestroyed()) popoutWindow.close();
  return { ok: true };
});

function engineLayout() {
  if (isDev) {
    return {
      python: path.join(devRoot, '.venv', 'Scripts', 'python.exe'),
      entry: path.join(devRoot, 'server', 'run.py'),
      cwd: devRoot,
      webui: path.join(devRoot, 'server', 'api', 'webui'),
      serverBin: path.join(devRoot, 'server', 'bin'),
      sitePackages: path.join(devRoot, '.venv', 'Lib', 'site-packages'),
    };
  }
  return {
    python: path.join(sidecarDir, 'python', 'python.exe'),
    entry: path.join(sidecarDir, 'server', 'run.py'),
    cwd: sidecarDir,
    webui: path.join(sidecarDir, 'webui_dist'),
    serverBin: path.join(sidecarDir, 'server', 'bin'),
    sitePackages: path.join(sidecarDir, 'python', 'Lib', 'site-packages'),
  };
}

function logPath() {
  return path.join(app.getPath('userData'), 'logs', 'engine.log');
}

function openLogStream() {
  const file = logPath();
  fs.mkdirSync(path.dirname(file), { recursive: true });
  try {
    if (fs.statSync(file).size > 5 * 1024 * 1024) {
      fs.renameSync(file, `${file}.1`);
    }
  } catch {
    // 首次启动没有日志文件
  }
  logStream = fs.createWriteStream(file, { flags: 'a' });
  logStream.write(`\n[${new Date().toISOString()}] desktop shell start (dev=${isDev})\n`);
}

function logLine(line) {
  const text = `[${new Date().toISOString()}] ${line}`;
  if (logStream) logStream.write(text + '\n');
  if (isDev) process.stdout.write(text + '\n');
}

function showSplashStatus(text) {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (!splashReady) return;
  mainWindow.webContents
    .executeJavaScript(`window.setSplashStatus(${JSON.stringify(text)})`)
    .catch(() => {});
}

function showSplashError(message) {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const payload = JSON.stringify({ message, log: logPath() });
  mainWindow.webContents
    .executeJavaScript(`window.showEngineError(${payload})`)
    .catch(() => {});
}

function probeHealth(port) {
  return new Promise((resolve) => {
    const req = http.get(
      { host: ENGINE_HOST, port, path: '/api/health', timeout: 1500 },
      (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      },
    );
    req.on('timeout', () => req.destroy());
    req.on('error', () => resolve(false));
  });
}

async function waitForEngine(child, port, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      const err = new Error(`本地引擎启动失败（退出码 ${child.exitCode}）`);
      err.code = 'ENGINE_EXIT';
      throw err;
    }
    if (await probeHealth(port)) return;
    await new Promise((resolve) => setTimeout(resolve, HEALTH_INTERVAL_MS));
  }
  const err = new Error(`本地引擎在 ${Math.round(timeoutMs / 1000)} 秒内没有就绪`);
  err.code = 'ENGINE_TIMEOUT';
  throw err;
}

function waitForDevServer(url, timeoutMs) {
  const target = new URL(url);
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const attempt = () => {
      const req = http.get(
        { host: target.hostname, port: target.port, path: '/', timeout: 1500 },
        (res) => {
          res.resume();
          if (res.statusCode && res.statusCode < 500) {
            resolve();
          } else {
            retry();
          }
        },
      );
      req.on('timeout', () => req.destroy());
      req.on('error', () => retry());
    };
    const retry = () => {
      if (Date.now() >= deadline) {
        reject(new Error(`前端开发服务器没有就绪：${url}`));
        return;
      }
      setTimeout(attempt, HEALTH_INTERVAL_MS);
    };
    attempt();
  });
}

function checkPreflight() {
  const layout = engineLayout();
  if (!fs.existsSync(layout.python)) {
    throw new Error(
      isDev
        ? `找不到项目 Python 环境：${layout.python}`
        : `安装包缺少内置引擎：${layout.python}`,
    );
  }
  if (!fs.existsSync(layout.entry)) {
    throw new Error(`找不到引擎入口：${layout.entry}`);
  }
  // 开发模式直连 vite 时不依赖构建产物
  if (!devWebuiUrl && !fs.existsSync(path.join(layout.webui, 'index.html'))) {
    throw new Error(
      isDev
        ? `前端构建产物不存在：${layout.webui}，请先执行 npm run webui:build`
        : `安装包缺少前端资源：${layout.webui}`,
    );
  }
}

function startEngine(port) {
  const layout = engineLayout();
  const env = {
    ...process.env,
    MW_HOST: ENGINE_BIND_HOST,
    MW_PORT: String(port),
    MW_DESKTOP_SIDECAR: '1',
    // 明确声明 Windows 桌面端身份，避免服务端按缺失环境回退成 macOS/Web 模式
    MW_RUNTIME_MODE: 'windows_sidecar',
    MWB_WEBUI_DIST_DIR: layout.webui,
    PYTHONUNBUFFERED: '1',
    PYTHONIOENCODING: 'utf-8',
    // pyexecjs 调 node 执行站点签名脚本，用 playwright 自带的 node
    PATH: [
      layout.serverBin,
      path.dirname(layout.python),
      path.join(layout.sitePackages, 'playwright', 'driver'),
      process.env.PATH || '',
    ].join(path.delimiter),
  };
  // 安装版把可变数据放到用户目录，避免 Program Files 无写权限
  if (!isDev && !process.env.MW_DATA_HOME) {
    env.MW_DATA_HOME = path.join(app.getPath('userData'), 'data');
  }

  logLine(`engine: ${layout.python} ${layout.entry} (port ${port})`);
  const child = spawn(layout.python, [layout.entry], {
    cwd: layout.cwd,
    env,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  engineProcess = child;

  const forward = (chunk) => {
    const text = chunk.toString();
    logLine(text.trimEnd());
  };
  child.stdout.on('data', forward);
  child.stderr.on('data', forward);
  child.on('error', (err) => {
    logLine(`engine process error: ${err.message}`);
  });
  child.on('exit', (code, signal) => {
    logLine(`engine exited: code=${code} signal=${signal}`);
    if (engineProcess === child) engineProcess = null;
    if (stoppingChildren.has(child) || shuttingDown) return;
    // 启动阶段的意外退出由 boot() 的重试与报错逻辑统一处理
    if (engineReady) {
      dialog.showErrorBox(PRODUCT_NAME, `本地引擎已退出（code=${code}），请重启应用。`);
      app.quit();
    }
  });
  return child;
}

function stopEngine() {
  const child = engineProcess;
  engineProcess = null;
  if (!child || child.exitCode !== null) return;
  stoppingChildren.add(child);
  if (process.platform === 'win32') {
    // python 下面还挂着 playwright 等子进程，按进程树一起结束
    spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
      windowsHide: true,
      stdio: 'ignore',
    });
    return;
  }
  child.kill('SIGTERM');
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1220,
    minHeight: 760,
    title: PRODUCT_NAME,
    backgroundColor: '#0B0C10',
    show: false,
    autoHideMenuBar: true,
    icon: path.join(__dirname, '..', 'build', 'icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWindow.loadFile(path.join(__dirname, 'splash.html'));
  mainWindow.webContents.once('did-finish-load', () => {
    splashReady = true;
    if (isFirstRun) {
      mainWindow.webContents.executeJavaScript('window.showSplashHint()').catch(() => {});
    }
    mainWindow.show();
  });
  mainWindow.on('closed', () => {
    mainWindow = null;
    // 独立播放器窗口不设 parent（设了会限制跨屏拖动），所以主窗口关掉时要自己收
    if (popoutWindow && !popoutWindow.isDestroyed()) popoutWindow.close();
    if (process.platform !== 'darwin') app.quit();
  });

  // 站内跳转留在窗口里，外链交给系统浏览器
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (enginePort && url.startsWith(`http://${ENGINE_HOST}:${enginePort}`)) return;
    if (devWebuiUrl && url.startsWith(devWebuiUrl)) return;
    event.preventDefault();
    if (url.startsWith('https://') || url.startsWith('http://')) shell.openExternal(url);
  });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://') || url.startsWith('http://')) shell.openExternal(url);
    return { action: 'deny' };
  });

  if (isDev) {
    mainWindow.webContents.on('before-input-event', (event, input) => {
      const isDevTools =
        input.key === 'F12' ||
        (input.control && input.shift && input.key.toLowerCase() === 'i');
      if (isDevTools && input.type === 'keyDown') {
        mainWindow.webContents.toggleDevTools();
        event.preventDefault();
      }
    });
  }
}

async function boot() {
  Menu.setApplicationMenu(null);
  openLogStream();
  createWindow();

  try {
    checkPreflight();
    showSplashStatus('正在分配本地端口…');
    // 开发时端口固定，避免 vite 代理配置每轮变化
    const fixedPort = isDev && process.env.MW_PORT ? Number(process.env.MW_PORT) : 0;
    const candidates = fixedPort
      ? [fixedPort]
      : await findFreePorts(PORT_ATTEMPTS);
    if (candidates.length === 0) {
      throw new Error(`端口 ${PORT_MIN}-${PORT_MAX} 都被占用，无法启动本地引擎`);
    }

    let startupError = null;
    for (const port of candidates) {
      engineReady = false;
      enginePort = port;
      showSplashStatus(`正在启动本地引擎（端口 ${port}）…`);
      const child = startEngine(port);
      try {
        await waitForEngine(child, port, STARTUP_TIMEOUT_MS);
        startupError = null;
        break;
      } catch (err) {
        startupError = err;
        logLine(`engine start failed on port ${port}: ${err.message}`);
        stopEngine();
        // 只有子进程自己退出（多半是端口被抢）才换下一个；
        // 超时说明冷启动本身有问题，换端口也一样
        if (err.code !== 'ENGINE_EXIT') break;
      }
    }
    if (startupError) throw startupError;

    engineReady = true;
    const engineUrl = `http://${ENGINE_HOST}:${enginePort}/`;
    webuiUrl = engineUrl;
    if (devWebuiUrl) {
      showSplashStatus('正在连接前端开发服务器…');
      await waitForDevServer(devWebuiUrl, STARTUP_TIMEOUT_MS);
      webuiUrl = devWebuiUrl;
    }
    showSplashStatus('正在打开工作台…');
    await mainWindow.loadURL(webuiUrl);
    // 首屏静态资源加载完再补一点点时间，避免闪过空白
    await new Promise((resolve) => setTimeout(resolve, 300));
    logLine(`window ready: ${webuiUrl} (engine ${engineUrl})`);
  } catch (err) {
    const message = err && err.message ? err.message : String(err);
    logLine(`startup failed: ${message}`);
    showSplashError(message);
    stopEngine();
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (!mainWindow) return;
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  });

  app.whenReady().then(boot);

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit();
  });

  app.on('before-quit', () => {
    shuttingDown = true;
    stopEngine();
  });
}
