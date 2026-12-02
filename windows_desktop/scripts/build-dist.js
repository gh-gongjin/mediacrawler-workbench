// -*- coding: utf-8 -*-
// Copyright (c) 2026 龚进
//
// This file is part of MediaCrawler Workbench project.
// Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

'use strict';

// electron-builder 在 Windows 上要把解压好的 Electron 目录整体重命名，
// 工作区里的 IDE 索引会持有新生成文件的句柄导致 EPERM/EBUSY。
// 因此先构建到系统临时目录，再把安装包复制回 release/。

const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const buildOut = path.join(os.tmpdir(), 'MediaWorkbenchBuild', 'release');
const releaseOut = path.join(root, 'release');

process.env.ELECTRON_BUILDER_BINARIES_MIRROR =
  process.env.ELECTRON_BUILDER_BINARIES_MIRROR ||
  'https://npmmirror.com/mirrors/electron-builder-binaries/';
process.env.ELECTRON_MIRROR =
  process.env.ELECTRON_MIRROR || 'https://npmmirror.com/mirrors/electron/';

const requested = process.argv.slice(2);
const targets = requested.length > 0 ? requested : ['nsis', 'zip'];
const args = ['--win', ...targets, `--config.directories.output=${buildOut}`];

const cli = path.join(root, 'node_modules', 'electron-builder', 'cli.js');
if (!fs.existsSync(cli)) {
  console.error('未找到 electron-builder，请先执行 npm run install:deps');
  process.exit(1);
}

const result = spawnSync(process.execPath, [cli, ...args], {
  cwd: root,
  stdio: 'inherit',
});
if (result.status !== 0) process.exit(result.status ?? 1);

if (targets.includes('--dir') || targets.includes('-d')) {
  console.log(`解包目录：${path.join(buildOut, 'win-unpacked')}`);
  process.exit(0);
}

fs.mkdirSync(releaseOut, { recursive: true });
for (const name of fs.readdirSync(buildOut)) {
  if (!name.endsWith('.exe') && !name.endsWith('.zip')) continue;
  const from = path.join(buildOut, name);
  const to = path.join(releaseOut, name);
  fs.copyFileSync(from, to);
  console.log(`产物已复制：${to}`);
}
