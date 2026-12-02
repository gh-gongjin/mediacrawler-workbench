# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""红果播放接口签名（x-argus / x-ladon）的黄金向量测试。

服务端自 2026-11-10 起校验这两个头，占位头只回 200 + 空 body。向量取自
公开协议的两份独立实现（zfdang/hongguo-open-player、aston314/hongguo-tv），
只固化输入与期望输出，不依赖网络与设备档案。
"""

from __future__ import annotations

from api.services import hongguo_sign as sign

_LONG_ARGUS_TWO = (
    "8oGzD48Lx0I+DCXDwk+l2r54SBRLSexXn2DlWQdGZE1UFZXj1GWup1ztpbF3eGeKcJAItaddhQwgYm7odM2by"
    "EYHtJ0pNvNUAoumWtQPqducerNIGe0Hs3z5V7oJDVgEySh6Kqc69jI8T+zU13SblzavSSZGSegC030jul66J"
    "PvjsBGzZoerKy88GDYDbumRNPCtqnfztLNNlGwmnA+0Tv+dnBC1xJ9rIEBThybfhq8wL5YqxxstLwuLGffOIl"
    "bxoQdheycfZBDpJG5kiK4eX7b3gr+PVkmCZBkJleZIYDl22UQS7nQGJKyu/a0U2MC7oWo="
)


def test_ladon_golden_vectors():
    nonce = 0x04030201
    assert (
        sign.ladon_header(1_700_000_000, nonce, "1967")
        == "AQIDBKM7Y7bWnOIUXmTybD6/MpGbuge4sBwUJsyHVivhtMsH"
    )
    assert (
        sign.ladon_header(1_800_000_000, nonce, "8662")
        == "AQIDBPhgjvKhYEWp2lodHDSBnITF8APHUjBLe2ja98bNrRn+"
    )


def test_argus_golden_vector_two():
    assert (
        sign.argus_header(
            "aid=8662&device_id=7000000000000000001&iid=7000000000000000002"
            "&version_name=7.1.3.32&_rticket=1800000000999&ts=1800000000",
            sign.md5_raw(b'{"video_id":"123","biz_param":{"video_platform":3}}'),
            1_800_000_000,
            4294967295,
            "8662",
            "7000000000000000001",
            "7000000000000000002",
        )
        == _LONG_ARGUS_TWO
    )


def test_argus_golden_vector_empty_query():
    assert (
        sign.argus_header(
            "", bytes(16), 1_700_000_000, 0, "1967", "", ""
        )
        == (
            "8oHyrVYEy1xDCDlx64ko40qC6JC9VYY/ZkjJzEl50iSFDw8Yfph1hupLxfKrA9GswSEz0Yi4goA7OQ4u+H8"
            "ECdOaHRbHCQV+QFNgNz4TTRpioctLgrN97GbIKIQgZJjNRNiwbGqa+jIbLonncbTbsGIMv2WphwNMhXazKSe"
            "wxik7/ecf0/SUOIiVd/3LhLMGeCIy+/ngOQr9VXnvmCb8HyzUbr01+pgwc1OKSfU29+FP4vYSq2WdmLCpvopU"
            "NQZhB8U="
        )
    )


def test_argus_golden_vector_zfdang():
    assert (
        sign.argus_header(
            "aid=1967&device_id=dev_aaaaaaaa&iid=111",
            bytes(16),
            1_700_000_000,
            659662259,
            "1967",
            "dev_aaaaaaaa",
            "",
        )
        == (
            "8oHyrVYEy1xDCDlx64ko40qC6JC9VYY/ZkjJzEl50iSFDw8Yfph1hupLxfKrA9GswSEz0Yi4goA7OQ4u+H8"
            "ECdOaQDL4GduQ3LULSq9Q4iSEGbS3L6G24GXChtnmPr6n46M2PLlKpXvF7uE0lhH4yD+X69FpdM41gQwx5Y5U"
            "3NdwXFaxlqYFszyp7dlUE6BEBWqwDsiAH8Jk9TGKr/jfHt4fVmMc9zRyNRdGeV0x6aP//x7aV+8Po8a/9KK3U"
            "NG5KEpmIgzRT6NUttkBP9gRNUh3"
        )
    )


def test_sign_playback_replaces_stub_headers_and_keeps_medusa():
    entropy = {
        "now_secs": 1_700_000_000,
        "gorgon_random": 0x1234,
        "helios_random": 1,
        "message_random": 1,
        "random": 1,
        "packed_random": 1,
        "env_launch": 100,
        "env_pid": 10001,
    }
    pairs = [
        ("aid", "8662"),
        ("device_id", "7000000000000000001"),
        ("iid", "7000000000000000002"),
        ("version_name", "7.3.9.32"),
    ]
    query, headers = sign.sign_playback(
        "/novel/player/video_model/v1/",
        pairs,
        1_700_000_000_123,
        "7000000000000000001",
        "7.3.9.32",
        b'{"req_type":1}',
        entropy,
    )
    # 2026-11-23 起服务端要求播放请求带 v04.10.03 布局的 x-medusa，
    # 只带 551 信封会回 200 + 空 body。
    assert "ts=" in query and "_rticket=" in query
    assert headers["x-medusa"]
    assert headers["x-argus"].startswith("8o")
    assert len(headers["x-argus"]) > 64
    assert headers["x-ladon"]
    assert headers["x-ss-stub"]
    assert headers["x-helios"]
    assert headers["x-gorgon"]
