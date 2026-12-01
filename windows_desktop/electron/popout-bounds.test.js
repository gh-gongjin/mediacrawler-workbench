// -*- coding: utf-8 -*-
// 独立播放器窗口：双屏落点 / 位置记忆 / 越界回退的离线断言 + 变异电池
// 跑法：node --test windows_desktop/electron/popout-bounds.test.js
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SOURCE = path.join(__dirname, 'popout-bounds.js');
const api = require(SOURCE);

const display = (id, x, y, w, h, isPrimary = false, inset = 0) => ({
  id,
  isPrimary,
  bounds: { x, y, width: w, height: h },
  workArea: { x: x + inset, y: y + inset, width: w - inset * 2, height: h - inset * 2 },
});

// 常见双屏：主屏 1920×1080 在左，副屏 1920×1080 在右
const LEFT = display('primary', 0, 0, 1920, 1080, true, 40);
const RIGHT = display('second', 1920, 0, 1920, 1080);

test('双屏左右：主窗口在主屏时，播放器落在另一块屏', () => {
  const b = api.pickPopoutBounds({ displays: [LEFT, RIGHT], currentDisplayId: 'primary' });
  assert.equal(b.displayId, 'second');
  assert.ok(b.x >= 1920, `x 应落在副屏范围内，实测 ${b.x}`);
  assert.ok(b.x + b.width <= 3840, '不越出副屏右边界');
  assert.equal(b.restored, false);
});

test('副屏在左：虚拟桌面负坐标不能丢', () => {
  const left = display('second', -1920, 0, 1920, 1080);
  const b = api.pickPopoutBounds({ displays: [left, display('primary', 0, 0, 1920, 1080, true)], currentDisplayId: 'primary' });
  assert.equal(b.displayId, 'second');
  assert.ok(b.x < 0, `x 应为负，实测 ${b.x}`);
});

test('上下排列：副屏在上方时 y 为负', () => {
  const up = display('second', 0, -1080, 1920, 1080);
  const b = api.pickPopoutBounds({ displays: [display('primary', 0, 0, 1920, 1080, true), up], currentDisplayId: 'primary' });
  assert.equal(b.displayId, 'second');
  assert.ok(b.y < 0, `y 应为负，实测 ${b.y}`);
});

test('单屏：退回当前屏，不产生负坐标', () => {
  const only = display('primary', 0, 0, 1440, 900, true);
  const b = api.pickPopoutBounds({ displays: [only], currentDisplayId: 'primary' });
  assert.equal(b.displayId, 'primary');
  assert.ok(b.x > 0 && b.y > 0);
  assert.ok(b.x + b.width <= 1440 && b.y + b.height <= 900);
});

test('拿不到主窗口所在屏时，也优先用非主屏', () => {
  const b = api.pickPopoutBounds({ displays: [LEFT, RIGHT] });
  assert.equal(b.displayId, 'second');
});

test('三屏：选第一块非当前屏', () => {
  const third = display('third', 3840, 0, 1920, 1080);
  const b = api.pickPopoutBounds({ displays: [LEFT, RIGHT, third], currentDisplayId: 'primary' });
  assert.equal(b.displayId, 'second');
  const b2 = api.pickPopoutBounds({ displays: [LEFT, RIGHT, third], currentDisplayId: 'second' });
  assert.equal(b2.displayId, 'primary');
});

test('工作区比默认窗口小时，窗口不超出工作区', () => {
  const small = display('small', 0, 0, 800, 600, true);
  const b = api.pickPopoutBounds({ displays: [small], currentDisplayId: 'small' });
  assert.ok(b.width <= 800 && b.height <= 600);
});

test('上次位置仍可见：原样恢复，不再强制放副屏', () => {
  const saved = { x: 2300, y: 200, width: 1000, height: 700 };
  const b = api.pickPopoutBounds({ displays: [LEFT, RIGHT], currentDisplayId: 'primary', savedBounds: saved });
  assert.equal(b.restored, true);
  assert.equal(b.x, 2300);
  assert.equal(b.y, 200);
  assert.equal(b.width, 1000);
});

test('拔掉显示器后：旧位置失效，重新落到现存屏而不是桌面外', () => {
  const saved = { x: 2300, y: 200, width: 1000, height: 700 };
  const b = api.pickPopoutBounds({ displays: [LEFT], currentDisplayId: 'primary', savedBounds: saved });
  assert.equal(b.restored, false);
  assert.equal(b.displayId, 'primary');
  assert.ok(b.x + b.width <= 1920, `不能停在已拔掉的副屏，x=${b.x}`);
});

test('异常 savedBounds（尺寸过小 / 字段缺失 / NaN）一律忽略', () => {
  for (const bad of [
    { x: 2300, y: 200, width: 100, height: 100 },
    { x: 2300, y: 200 },
    { x: NaN, y: 200, width: 1000, height: 700 },
  ]) {
    const b = api.pickPopoutBounds({ displays: [LEFT, RIGHT], currentDisplayId: 'primary', savedBounds: bad });
    assert.equal(b.restored, false, `应忽略 ${JSON.stringify(bad)}`);
  }
});

test('拿不到屏幕信息时给一个安全的兜底位置', () => {
  const b = api.pickPopoutBounds({ displays: [] });
  assert.ok(b.x >= 0 && b.y >= 0 && b.width > 0 && b.height > 0);
  assert.equal(b.restored, false);
});

// ---- 变异电池：把关键实现改坏，行为必须跟着变 ----
function loadVariant(text) {
  const sandbox = { module: { exports: {} }, exports: {}, require, __dirname, __filename };
  sandbox.exports = sandbox.module.exports;
  vm.runInNewContext(text, sandbox, { filename: SOURCE });
  return sandbox.module.exports;
}

test('变异电池：三处关键实现被改坏时断言能抓住', () => {
  const original = fs.readFileSync(SOURCE, 'utf8');
  const mutants = [
    ['选屏方向反过来', (s) => s.replace('d.id !== currentDisplayId', 'd.id === currentDisplayId')],
    ['丢掉旧位置越界校验', (s) => s.replace(
      'if (validSaved && list.some((d) => centerInside(d.workArea, savedBounds))) {',
      'if (validSaved) {',
    )],
    ['丢掉 workArea 的绝对 x', (s) => s.replace(
      'x: Math.round(area.x + (area.width - width) / 2),',
      'x: Math.round((area.width - width) / 2),',
    )],
  ];
  for (const [name, mutate] of mutants) {
    const text = mutate(original);
    assert.notEqual(text, original, `${name}：变异确实改动了源码`);
    const broken = loadVariant(text);

    if (name === '选屏方向反过来') {
      const b = broken.pickPopoutBounds({ displays: [LEFT, RIGHT], currentDisplayId: 'primary' });
      assert.equal(b.displayId, 'primary', `${name}：原版应选副屏`);
    } else if (name === '丢掉旧位置越界校验') {
      const b = broken.pickPopoutBounds({
        displays: [LEFT], currentDisplayId: 'primary',
        savedBounds: { x: 2300, y: 200, width: 1000, height: 700 },
      });
      assert.equal(b.restored, true, `${name}：原版应重新落屏`);
    } else {
      const b = broken.pickPopoutBounds({
        displays: [display('second', -1920, 0, 1920, 1080), display('primary', 0, 0, 1920, 1080, true)],
        currentDisplayId: 'primary',
      });
      assert.ok(!(b.x < 0), `${name}：原版 x 应为负`);
    }
  }
});
