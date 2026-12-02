# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AGENTS.md §4 机械守卫：发布侧浏览器必须有头 + 屏外，参数只写一份。

上传通道在 M2 落地，这套守卫从 M1 第一行代码起就生效，避免以后补浏览器代码时
有人顺手写成 headless 或复制一份窗口位置字面量。检查全部基于 AST，注释里的
反例说明不会误伤，也不会被当成"已有调用"。
"""

from __future__ import annotations

import ast
from pathlib import Path

from api.services.publish import browser_args

PUBLISH_DIR = (
    Path(__file__).resolve().parents[1] / "server" / "api" / "services" / "publish"
)


def _publish_sources():
    return sorted(PUBLISH_DIR.rglob("*.py"))


def _trees():
    result = []
    for path in _publish_sources():
        result.append((path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))))
    return result


def test_publish_headful_args_have_offscreen_position():
    args = browser_args.PUBLISH_HEADFUL_ARGS

    assert "--window-position=-32000,-32000" in args
    assert any(item.startswith("--window-size=") for item in args)
    assert browser_args.PUBLISH_HEADFUL is False


def test_window_position_literal_is_defined_exactly_once():
    hits = [
        f"{path.name}:{number}"
        for path in _publish_sources()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "--window-position" in line
    ]
    assert len(hits) == 1, hits
    assert hits[0].startswith("browser_args.py:"), hits


def test_no_headless_true_in_publish_modules():
    offenders = [
        f"{path.name}:{node.lineno}"
        for path, tree in _trees()
        for node in ast.walk(tree)
        if isinstance(node, ast.keyword)
        and node.arg == "headless"
        and isinstance(node.value, ast.Constant)
        and node.value.value is True
    ]
    assert offenders == [], offenders


def test_publish_modules_never_call_browser_launcher():
    offenders = [
        f"{path.name}:{node.lineno}"
        for path, tree in _trees()
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "launch_browser"
    ]
    assert offenders == [], offenders


def test_publish_args_are_not_the_douyin_args_object():
    from api.services import douyin_resolver

    assert browser_args.PUBLISH_HEADFUL_ARGS is not douyin_resolver._DOUYIN_HEADFUL_ARGS
    assert list(browser_args.PUBLISH_HEADFUL_ARGS) != list(douyin_resolver._DOUYIN_HEADFUL_ARGS)


def _is_named(node, name: str) -> bool:
    """表达式是否引用了给定名字（模块属性或裸名字都算）。"""
    if isinstance(node, ast.Name):
        return node.id == name
    if isinstance(node, ast.Attribute):
        return node.attr == name
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "list":
        return bool(node.args) and _is_named(node.args[0], name)
    return False


def test_studio_and_bilibili_share_the_same_constant_object():
    """docs/14 §10：所有需要起浏览器的路径必须引用同一常量对象。"""
    from api.services.publish.channels import bilibili_studio, douyin_creator, youtube_studio

    assert youtube_studio.browser_args.PUBLISH_HEADFUL_ARGS is browser_args.PUBLISH_HEADFUL_ARGS
    assert bilibili_studio.browser_args.PUBLISH_HEADFUL_ARGS is browser_args.PUBLISH_HEADFUL_ARGS
    assert douyin_creator.browser_args.PUBLISH_HEADFUL_ARGS is browser_args.PUBLISH_HEADFUL_ARGS

    sources = {path.name: path.read_text(encoding="utf-8") for path in _publish_sources()}
    for module in ("youtube_studio.py", "bilibili_studio.py", "douyin_creator.py"):
        assert "PUBLISH_HEADFUL_ARGS" in sources[module], module


def test_every_browser_launch_uses_the_shared_args():
    """新增浏览器路径时，漏传 args 就会在这里变红。"""
    launches = []
    offenders = []
    for path, tree in _trees():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("launch", "launch_persistent_context")
            ):
                launches.append(f"{path.name}:{node.lineno}")
                args_kw = next((kw for kw in node.keywords if kw.arg == "args"), None)
                if args_kw is None or not _is_named(args_kw.value, "PUBLISH_HEADFUL_ARGS"):
                    offenders.append(f"{path.name}:{node.lineno}")
    assert len(launches) == 3, launches  # Studio 上传 + B站扫码 + 抖音创作中心
    assert offenders == [], offenders


def test_all_headless_keywords_use_the_publish_headful_constant():
    """既不许 headless=True，也不许各写一份 False 字面量。"""
    keywords = []
    offenders = []
    for path, tree in _trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "headless":
                keywords.append(f"{path.name}:{node.lineno}")
                if not _is_named(node.value, "PUBLISH_HEADFUL"):
                    offenders.append(f"{path.name}:{node.lineno}")
    assert len(keywords) == 3, keywords
    assert offenders == [], offenders


def test_browser_launches_prefer_system_chrome():
    """发布侧必须显式指定系统浏览器，不让 Playwright 回落自带 Chromium。

    自带 Chromium 的版本号跟 ``playwright`` 包走，包一升级就得重新
    ``playwright install``（本机 1.64 要 chromium-1248，实际只有 1243），
    发布功能会莫名其妙卡在「启动发布浏览器失败」。项目采集链路早就统一走
    系统 Chrome，发布侧沿用同一条路径。
    """
    offenders = []
    for path, tree in _trees():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("launch", "launch_persistent_context")
            ):
                if not any(kw.arg == "executable_path" for kw in node.keywords):
                    offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == [], offenders


def test_chrome_executable_returns_installed_browser_or_empty():
    """探测不到浏览器时返回空串回落，不抛异常、也不返回不存在的路径。"""
    resolved = browser_args.chrome_executable()

    assert isinstance(resolved, str)
    if resolved:
        assert Path(resolved).is_file(), resolved
