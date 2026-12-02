// -*- coding: utf-8 -*-
// Copyright (c) 2026 龚进
//
// This file is part of MediaCrawler Workbench project.
// Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

'use strict';

const net = require('node:net');

// 本地引擎的端口候选池。避开 8080/8090 这类常被其他开发服务占用的段，
// 也避开 Windows 可能保留的动态端口段（被保留的端口在 bind 时会直接失败，
// 探测结果为“已占用”，不需要额外查询系统配置）。
const PORT_MIN = 17800;
const PORT_MAX = 17899;
const PROBE_BATCH = 8;

/**
 * 端口是否可以被我们独占。
 * 必须绑 0.0.0.0：别的程序占着 0.0.0.0:port 时，只绑 127.0.0.1 仍会成功，
 * 结果引擎和它抢同一个端口，窗口连到谁全看运气。
 * @param {number} port
 * @returns {Promise<boolean>}
 */
function isPortFree(port) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.once('listening', () => server.close(() => resolve(true)));
    server.listen(port, '0.0.0.0');
  });
}

/**
 * 并行探测出一批空闲端口，按端口号升序返回。
 * @param {number} count 需要的端口数量
 * @returns {Promise<number[]>}
 */
async function findFreePorts(count) {
  const found = [];
  let next = PORT_MIN;
  while (found.length < count && next <= PORT_MAX) {
    const batch = [];
    while (batch.length < PROBE_BATCH && next <= PORT_MAX) {
      batch.push(next);
      next += 1;
    }
    const results = await Promise.all(batch.map((port) => isPortFree(port)));
    for (let i = 0; i < results.length; i += 1) {
      if (results[i]) found.push(batch[i]);
    }
  }
  return found.slice(0, count);
}

/**
 * 取一个空闲端口。
 * @returns {Promise<number>}
 */
async function pickPort() {
  const [port] = await findFreePorts(1);
  if (!port) {
    throw new Error(`端口 ${PORT_MIN}-${PORT_MAX} 都被占用，无法启动本地引擎`);
  }
  return port;
}

module.exports = { PORT_MIN, PORT_MAX, isPortFree, findFreePorts, pickPort };
