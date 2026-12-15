# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Chromium profile 体积治理的离线断言：禁用特性合并 + 缓存清理只碰白名单。"""

from pathlib import Path

from tools.browser_launcher import (
    DISABLED_CHROMIUM_FEATURES,
    merge_disabled_features,
    purge_profile_cache,
)


def _touch(path: Path, size: int = 8) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_merge_disabled_features_keeps_caller_flags():
    """调用方自己写的特性不能被顶掉：Chromium 只认最后一条 --disable-features。"""
    args = merge_disabled_features(
        ["--no-first-run", "--disable-features=SomeCallerFeature,TranslateUI"]
    )
    joined = " ".join(args)
    assert joined.count("--disable-features=") == 1
    assert "--no-first-run" in args
    feature_arg = next(a for a in args if a.startswith("--disable-features="))
    features = feature_arg.split("=", 1)[1].split(",")
    assert "SomeCallerFeature" in features
    for feature in DISABLED_CHROMIUM_FEATURES:
        assert feature in features
    # 去重：TranslateUI 调用方写过一次，合并后仍只应出现一次
    assert features.count("TranslateUI") == 1


def test_merge_disabled_features_without_existing_flag():
    """没有旧参数时也要补上一条完整的禁用列表。"""
    args = merge_disabled_features(["--no-first-run"])
    feature_args = [a for a in args if a.startswith("--disable-features=")]
    assert len(feature_args) == 1
    assert "OptimizationGuideModelDownloading" in feature_args[0]


def test_purge_removes_always_targets_and_keeps_login_state(tmp_path):
    """OptGuideManifestModel / component_crx_cache / BrowserMetrics 每次必删，
    登录态文件（Cookies / Local Storage / IndexedDB）必须原样保留。"""
    profile = tmp_path / "cdp_dy_user_data_dir"
    _touch(profile / "OptGuideManifestModel" / "hash" / "weights.bin", 2048)
    # 扫码/发布 profile 用的是另一个目录名，两个都要清
    _touch(profile / "OptimizationGuideModelsManifest" / "manifest.bin", 1024)
    _touch(profile / "component_crx_cache" / "abc" / "component.bin", 1024)
    _touch(profile / "BrowserMetrics" / "BrowserMetrics-1.pma", 512)
    _touch(profile / "Default" / "Network" / "Cookies", 64)
    _touch(profile / "Default" / "Local Storage" / "leveldb" / "000003.log", 64)
    _touch(profile / "Default" / "IndexedDB" / "site" / "data.ldb", 64)

    removed = purge_profile_cache(str(profile))

    assert "OptGuideManifestModel" in removed
    assert "OptimizationGuideModelsManifest" in removed
    assert "component_crx_cache" in removed
    assert "BrowserMetrics" in removed
    assert not (profile / "OptGuideManifestModel").exists()
    assert not (profile / "OptimizationGuideModelsManifest").exists()
    assert not (profile / "component_crx_cache").exists()
    assert (profile / "Default" / "Network" / "Cookies").is_file()
    assert (profile / "Default" / "Local Storage" / "leveldb" / "000003.log").is_file()
    assert (profile / "Default" / "IndexedDB" / "site" / "data.ldb").is_file()


def test_periodic_targets_wait_for_interval(tmp_path):
    """Cache / Code Cache 这类删了要重下资源，7 天内只清一次。"""
    profile = tmp_path / "profile"
    cache_file = profile / "Default" / "Cache" / "f_000001"
    _touch(cache_file, 4096)

    first = purge_profile_cache(str(profile))
    assert "Cache" in first
    assert not cache_file.exists()

    _touch(cache_file, 4096)
    second = purge_profile_cache(str(profile))
    assert "Cache" not in second, "同一间隔内不该重复清 Cache"
    assert cache_file.is_file(), "未到间隔的 Cache 必须保留"


def test_periodic_purge_resumes_after_interval(tmp_path):
    """跨过 7 天阈值后，周期性缓存重新可清。"""
    profile = tmp_path / "profile"
    _touch(profile / "Default" / "Code Cache" / "js" / "index", 4096)
    base = 1_700_000_000.0
    purge_profile_cache(str(profile), now=base)

    _touch(profile / "Default" / "Code Cache" / "js" / "index", 4096)
    again = purge_profile_cache(str(profile), now=base + 60)
    assert "Code Cache" not in again

    resumed = purge_profile_cache(str(profile), now=base + 8 * 24 * 3600)
    assert "Code Cache" in resumed


def test_purge_is_noop_for_missing_dir(tmp_path):
    """profile 还没建出来时不能抛异常（首次启动路径）。"""
    assert purge_profile_cache(str(tmp_path / "not-yet")) == []
    assert purge_profile_cache(None) == []
