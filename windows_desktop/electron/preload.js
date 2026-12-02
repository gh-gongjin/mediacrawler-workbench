// -*- coding: utf-8 -*-
// Copyright (c) 2026 龚进
//
// This file is part of MediaCrawler Workbench project.
// Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// 独立播放器窗口：只在桌面壳里存在，浏览器访问时前端据此隐藏「弹出播放」入口。
// 只传片源地址等普通字符串，不把 fs / screen / BrowserWindow 暴露给页面。
contextBridge.exposeInMainWorld('mediaPlayer', {
  open: (payload) => ipcRenderer.invoke('media:player:open', payload),
  close: () => ipcRenderer.invoke('media:player:close'),
});
