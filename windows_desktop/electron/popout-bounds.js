// -*- coding: utf-8 -*-
// Copyright (c) 2026 龚进
//
// This file is part of MediaCrawler Workbench project.
// Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

'use strict';

/**
 * 独立播放器窗口的落屏与位置计算。
 *
 * 抽成不依赖 Electron 的纯函数，是为了能离线跑双屏布局的断言：
 * Electron 的 screen / BrowserWindow 只有启动桌面端才能拿到，而桌面端会拉起
 * 用户的本地引擎，验证时不能随便启动。
 *
 * 坐标系是 Electron 的「虚拟桌面」坐标：副屏在主屏左边时 x 为负，
 * 上下排列时 y 为负 —— 所有计算都必须用 workArea 的绝对坐标，不能假设从 0 开始。
 */

const DEFAULT_SIZE = { width: 960, height: 620 };
const MIN_SIZE = { width: 480, height: 320 };
const FALLBACK_ORIGIN = { x: 100, y: 100 };

function normalizeDisplays(displays) {
  return (Array.isArray(displays) ? displays : [])
    .map((d) => ({
      id: d && d.id,
      isPrimary: Boolean(d && d.isPrimary),
      bounds: d && d.bounds,
      workArea: (d && d.workArea) || (d && d.bounds),
    }))
    .filter((d) => d.bounds && d.workArea && Number.isFinite(d.workArea.x));
}

/** 中心点落在某块屏的工作区里，就算这个窗口还看得见、能用 */
function centerInside(area, bounds) {
  const cx = bounds.x + bounds.width / 2;
  const cy = bounds.y + bounds.height / 2;
  return (
    cx >= area.x && cx <= area.x + area.width &&
    cy >= area.y && cy <= area.y + area.height
  );
}

/**
 * 选一块「不是主窗口所在屏」的屏，好让播放器一打开就出现在另一块显示器上。
 * 只有一块屏、或者主窗口所在屏找不到时，退回第一块屏。
 */
function pickTargetDisplay(displays, currentDisplayId) {
  const list = normalizeDisplays(displays);
  if (list.length === 0) return null;
  // 拿不到主窗口所在屏时（比如窗口还没建好），也别默认落到主屏
  if (currentDisplayId == null) {
    return list.find((d) => !d.isPrimary) || list[0];
  }
  return list.find((d) => d.id !== currentDisplayId) || list[0];
}

/**
 * 算出新窗口的 bounds。
 *
 * 优先级：① 上次记住的位置（且中心点仍在某块现存屏幕内 —— 拔掉显示器后
 * 不能让窗口跑到桌面外）；② 另一块屏的工作区居中；③ 当前屏居中；④ 兜底。
 */
function pickPopoutBounds(options = {}) {
  const {
    displays = [],
    currentDisplayId = null,
    savedBounds = null,
    size = DEFAULT_SIZE,
  } = options;
  const list = normalizeDisplays(displays);

  const validSaved =
    savedBounds &&
    ['x', 'y', 'width', 'height'].every((k) => Number.isFinite(savedBounds[k])) &&
    savedBounds.width >= MIN_SIZE.width &&
    savedBounds.height >= MIN_SIZE.height;
  if (validSaved && list.some((d) => centerInside(d.workArea, savedBounds))) {
    return { ...savedBounds, displayId: null, restored: true };
  }

  if (list.length === 0) {
    return {
      x: FALLBACK_ORIGIN.x,
      y: FALLBACK_ORIGIN.y,
      width: size.width,
      height: size.height,
      displayId: null,
      restored: false,
    };
  }

  const target = pickTargetDisplay(list, currentDisplayId) || list[0];
  const area = target.workArea;
  const width = Math.min(Math.max(size.width, MIN_SIZE.width), area.width);
  const height = Math.min(Math.max(size.height, MIN_SIZE.height), area.height);
  return {
    x: Math.round(area.x + (area.width - width) / 2),
    y: Math.round(area.y + (area.height - height) / 2),
    width,
    height,
    displayId: target.id,
    restored: false,
  };
}

module.exports = {
  DEFAULT_SIZE,
  MIN_SIZE,
  normalizeDisplays,
  centerInside,
  pickTargetDisplay,
  pickPopoutBounds,
};
