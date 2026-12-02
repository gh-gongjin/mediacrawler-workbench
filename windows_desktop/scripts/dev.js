// -*- coding: utf-8 -*-
// Copyright (c) 2026 龚进
//
// This file is part of MediaCrawler Workbench project.
// Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

'use strict';

// 开发模式：vite dev server（前端热更新）+ Electron 壳（固定端口起本地引擎）
// 改 webui/src 即时生效，不用重新打包；改主进程代码需重启 npm run dev

const { spawn, spawnSync } = require('node:child_process');
const path = require('node:path');

const WEBUI_PORT = process.env.WEBUI_PORT || '5174';
const ENGINE_PORT = process.env.MW_PORT || '17890';
const DEV_WEBUI_URL = `http://127.0.0.1:${WEBUI_PORT}`;
const PROJECT_ROOT = path.resolve(__dirname, '..', '..');
const DESKTOP_DIR = path.resolve(__dirname, '..');

const children = [];
let shuttingDown = false;

function start(name, command, args, options) {
  const child = spawn(command, args, { stdio: 'inherit', ...options });
  children.push({ name, child });
  child.on('error', (err) => {
    console.error(`[dev] ${name} 启动失败：${err.message}`);
    shutdown(1);
  });
  child.on('exit', (code) => {
    if (shuttingDown) return;
    console.log(`[dev] ${name} 已退出（code=${code}）`);
    shutdown(code === null ? 1 : code);
  });
  return child;
}

function stop(child) {
  if (!child || child.exitCode !== null) return;
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
      windowsHide: true,
      stdio: 'ignore',
    });
    return;
  }
  child.kill('SIGTERM');
}

function shutdown(code) {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const { child } of children) stop(child);
  process.exit(code);
}

process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));

console.log(`[dev] 前端 ${DEV_WEBUI_URL} → 引擎 http://127.0.0.1:${ENGINE_PORT}`);

// vite dev server：API 代理指向固定端口的本地引擎
const viteBin = path.join(PROJECT_ROOT, 'webui', 'node_modules', 'vite', 'bin', 'vite.js');
start('vite', process.execPath, [viteBin, '--port', WEBUI_PORT, '--strictPort'], {
  cwd: path.join(PROJECT_ROOT, 'webui'),
  env: {
    ...process.env,
    WEBUI_PORT,
    API_PROXY_TARGET: `http://127.0.0.1:${ENGINE_PORT}`,
  },
});

const electronEnv = { ...process.env, MW_PORT: ENGINE_PORT, MW_WEBUI_DEV_URL: DEV_WEBUI_URL };
// 本机会话可能带有 ELECTRON_RUN_AS_NODE，会让 Electron 退化成纯 Node 秒退
delete electronEnv.ELECTRON_RUN_AS_NODE;

start('electron', require('electron'), ['.'], {
  cwd: DESKTOP_DIR,
  env: electronEnv,
});
