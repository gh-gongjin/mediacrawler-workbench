// -*- coding: utf-8 -*-
// 主进程 IPC 的离线冒烟测试：不启动 Electron / 不拉起本地引擎，
// 用 mock 的 electron 模块加载真实 main.js，验证独立播放器窗口的接线。
// 跑法：node --test windows_desktop/electron/popout-ipc.test.js
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');

const MAIN = path.join(__dirname, 'main.js');

const LEFT = {
  id: 'primary', isPrimary: true,
  bounds: { x: 0, y: 0, width: 1920, height: 1080 },
  workArea: { x: 0, y: 0, width: 1920, height: 1040 },
};
const RIGHT = {
  id: 'second', isPrimary: false,
  bounds: { x: 1920, y: 0, width: 1920, height: 1080 },
  workArea: { x: 1920, y: 0, width: 1920, height: 1040 },
};

function loadMain(userDataDir, options = {}) {
  const withMainWindow = options.withMainWindow !== false;
  const handlers = new Map();
  const windows = [];

  class FakeWindow {
    constructor(options) {
      this.options = options;
      this.bounds = {
        x: options.x, y: options.y, width: options.width, height: options.height,
      };
      this.listeners = new Map();
      this.loadedUrls = [];
      this.destroyed = false;
      this.webContents = { setWindowOpenHandler: () => {} };
      windows.push(this);
    }
    on(event, cb) { this.listeners.set(event, cb); return this; }
    once(event, cb) { this.listeners.set(event, cb); return this; }
    emit(event) { const cb = this.listeners.get(event); if (cb) cb(); }
    isDestroyed() { return this.destroyed; }
    getBounds() { return { ...this.bounds }; }
    async loadURL(url) { this.loadedUrls.push(url); }
    focus() { this.focused = true; }
    show() { this.shown = true; }
    close() { this.emit('close'); this.destroyed = true; }
    destroy() { this.destroyed = true; }
  }

  const app = {
    isPackaged: true,
    setAppUserModelId: () => {},
    setName: () => {},
    setPath: () => {},
    getPath: () => userDataDir,
    requestSingleInstanceLock: () => false, // 不跑 boot，只保留顶层注册的 IPC
    quit: () => {},
    whenReady: () => Promise.resolve(),
    on: () => {},
  };
  const electronMock = {
    app,
    BrowserWindow: FakeWindow,
    ipcMain: { handle: (name, fn) => handlers.set(name, fn) },
    screen: {
      getAllDisplays: () => [LEFT, RIGHT],
      getDisplayMatching: () => LEFT,
    },
    safeStorage: { isEncryptionAvailable: () => false },
    Menu: {}, dialog: {}, shell: { openExternal: () => {} },
  };

  const requireFromMain = (id) => {
    if (id === 'electron') return electronMock;
    if (id.startsWith('./')) return require(path.join(__dirname, id));
    return require(id);
  };
  const sandbox = {
    module: { exports: {} },
    exports: {},
    require: requireFromMain,
    __dirname,
    __filename: MAIN,
    // node 直接跑时没有 process.resourcesPath，主进程顶层 path.join 会抛
    process: (() => {
      const fake = Object.create(process);
      fake.resourcesPath = path.join(__dirname, '..');
      return fake;
    })(),
    console: { log: () => {} },
    URL,
    URLSearchParams,
    setTimeout,
    clearTimeout,
    Buffer,
  };
  sandbox.exports = sandbox.module.exports;
  const context = vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(MAIN, 'utf8'), context, { filename: MAIN });
  if (withMainWindow) {
    // 真实场景里 IPC 由主窗口的渲染进程发来，主窗口必定存在
    vm.runInContext(
      'mainWindow = { isDestroyed: () => false, getBounds: () => ({ x: 100, y: 100, width: 1440, height: 900 }) };',
      context,
    );
  }
  return {
    handlers, windows, context,
    setWebuiUrl: (url) => vm.runInContext(`webuiUrl = ${JSON.stringify(url)}`, context),
  };
}

function tempDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'media-popout-'));
}

test('注册了独立播放器与既有鉴权的 IPC 通道', () => {
  const { handlers } = loadMain(tempDir());
  assert.ok(handlers.has('media:player:open'));
  assert.ok(handlers.has('media:player:close'));
});

test('引擎还没起来时明确报错，不开空窗口', async () => {
  const { handlers, windows } = loadMain(tempDir());
  const result = await handlers.get('media:player:open')(null, { src: '/api/a.mp4' });
  assert.equal(result.ok, false);
  assert.equal(result.error, 'engine-not-ready');
  assert.equal(windows.length, 0);
});

test('主窗口在主屏时，播放器开在另一块屏，URL 带上片源与标题', async () => {
  const dir = tempDir();
  const { handlers, windows, setWebuiUrl } = loadMain(dir);
  setWebuiUrl('http://127.0.0.1:8080/');
  const result = await handlers.get('media:player:open')(null, {
    src: '/api/download/jobs/j1/media',
    title: '23 分钟长视频',
    poster: '/api/cover.jpg',
  });
  assert.equal(result.ok, true);
  assert.equal(result.displayId, 'second');
  assert.ok(windows[0].options.x >= 1920, `窗口 x 应落在副屏，实测 ${windows[0].options.x}`);

  const url = new URL(windows[0].loadedUrls[0]);
  assert.equal(url.searchParams.get('popout'), 'player');
  assert.equal(url.searchParams.get('src'), '/api/download/jobs/j1/media');
  assert.equal(url.searchParams.get('title'), '23 分钟长视频');
  assert.equal(url.searchParams.get('poster'), '/api/cover.jpg');
  assert.equal(url.origin, 'http://127.0.0.1:8080', '必须同源，媒体相对路径才取得');
});

test('拿不到主窗口时也不把播放器塞回主屏', async () => {
  const { handlers, setWebuiUrl } = loadMain(tempDir(), { withMainWindow: false });
  setWebuiUrl('http://127.0.0.1:8080/');
  const result = await handlers.get('media:player:open')(null, { src: '/api/a.mp4' });
  assert.equal(result.displayId, 'second');
});

test('重复点「弹出播放」复用同一个窗口，只换片源', async () => {
  const { handlers, windows, setWebuiUrl } = loadMain(tempDir());
  setWebuiUrl('http://127.0.0.1:8080/');
  await handlers.get('media:player:open')(null, { src: '/api/a.mp4' });
  const again = await handlers.get('media:player:open')(null, { src: '/api/b.mp4' });
  assert.equal(again.reused, true);
  assert.equal(windows.length, 1, '不应该叠出一堆窗口');
  assert.equal(windows[0].loadedUrls.length, 2);
  assert.equal(windows[0].focused, true);
  assert.ok(windows[0].loadedUrls[1].includes(encodeURIComponent('/api/b.mp4')));
});

test('关窗会记住位置，下次打开原样恢复（含副屏坐标）', async () => {
  const dir = tempDir();
  const first = loadMain(dir);
  first.setWebuiUrl('http://127.0.0.1:8080/');
  await first.handlers.get('media:player:open')(null, { src: '/api/a.mp4' });
  const win = first.windows[0];
  // 模拟用户把窗口拖到副屏右下角
  win.bounds = { x: 2600, y: 300, width: 1000, height: 700 };
  await first.handlers.get('media:player:close')();

  const saved = JSON.parse(fs.readFileSync(path.join(dir, 'player-window.json'), 'utf8'));
  assert.equal(saved.x, 2600);

  // 重启应用：新的模块实例读取同一份 userData
  const second = loadMain(dir);
  second.setWebuiUrl('http://127.0.0.1:8080/');
  const result = await second.handlers.get('media:player:open')(null, { src: '/api/a.mp4' });
  assert.equal(result.restored, true);
  assert.equal(result.x, 2600, '不该又把窗口塞回副屏居中');
});
