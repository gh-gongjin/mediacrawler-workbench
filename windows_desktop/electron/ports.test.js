// -*- coding: utf-8 -*-
// Copyright (c) 2026 龚进
//
// This file is part of MediaCrawler Workbench project.
// Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const net = require('node:net');
const { PORT_MIN, PORT_MAX, isPortFree, findFreePorts, pickPort } = require('./ports');

function listen(port) {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(port, '0.0.0.0', () => resolve(server));
  });
}

function close(server) {
  return new Promise((resolve) => server.close(resolve));
}

test('端口池在 17800-17899，避开常见开发端口与系统动态端口段', () => {
  assert.equal(PORT_MIN, 17800);
  assert.equal(PORT_MAX, 17899);
  assert.ok(PORT_MAX < 49152, '不能进入系统动态端口段');
  assert.ok(PORT_MAX - PORT_MIN + 1 >= 30);
  assert.ok(!(PORT_MIN <= 8080 && 8080 <= PORT_MAX), '不能包含 8080');
  assert.ok(!(PORT_MIN <= 8090 && 8090 <= PORT_MAX), '不能包含 8090');
});

test('isPortFree 对被占用的端口返回 false', async () => {
  const server = await listen(0);
  const { port } = server.address();
  try {
    assert.equal(await isPortFree(port), false);
  } finally {
    await close(server);
  }
});

test('isPortFree 对空闲端口返回 true', async () => {
  const server = await listen(0);
  const { port } = server.address();
  await close(server);
  assert.equal(await isPortFree(port), true);
});

test('findFreePorts 按升序返回指定数量且在端口池内', async () => {
  const ports = await findFreePorts(3);
  assert.equal(ports.length, 3);
  assert.deepEqual(ports, [...ports].sort((a, b) => a - b));
  for (const port of ports) {
    assert.ok(port >= PORT_MIN && port <= PORT_MAX);
  }
});

test('findFreePorts 请求 0 个端口时返回空数组', async () => {
  assert.deepEqual(await findFreePorts(0), []);
});

test('findFreePorts 会跳过被抢先占用的候选端口', async () => {
  const [first] = await findFreePorts(1);
  const server = await listen(first);
  try {
    const [next] = await findFreePorts(1);
    assert.notEqual(next, first);
    assert.ok(next > first, '应继续向后探测');
  } finally {
    await close(server);
  }
});

test('pickPort 返回一个可直接使用的空闲端口', async () => {
  const port = await pickPort();
  assert.ok(port >= PORT_MIN && port <= PORT_MAX);
  assert.equal(await isPortFree(port), true);
});
