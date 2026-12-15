# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""P0 机械守卫一：探针样本与运行报告脱敏（docs/10 §5.1 / §10）。

客户端地址、Cookie、签名、完整 URL、真实房间号一律不得入库。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "server") not in sys.path:
    sys.path.insert(0, str(ROOT / "server"))

from api.services.live_sites.site_ids import P0_MEDIA_FIRST_BYTE, PROBE_BATCH_A  # noqa: E402

SAMPLES = ROOT / "tool" / "probes" / "samples"
# 报告是过程产物（.gitignore 忽略），按 glob 收，避免新增曲线文件绕过脱敏扫描。
REPORTS = sorted((ROOT / "tmp").glob("live_probe*.json"))

FORBIDDEN = (
    "http://",
    "https://",
    "set-cookie",
    "authorization:",
    "cookie=",
    "wsecret=",
    "wstime=",
    "mstoken=",
    "verifyfp=",
    "&sign=",
    "?sign=",
    "&sk=",
    "?sk=",
)
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
VALID_STATUSES = frozenset(
    {
        "media_first_byte",
        "blocked_by_policy",
        "anonymous_no_stream",
        "auth_required",
        # 真发请求的链路才会出现的状态：网络层 / HTTP 层 / 解析失败。
        # 这些状态允许 media_request_attempted=True，不能与「主动不发请求」混为一谈。
        "network_error",
        "http_error",
        "parse_failed",
    }
)
NO_MEDIA_STATUSES = frozenset(
    {"blocked_by_policy", "anonymous_no_stream", "auth_required"}
)
REQUIRED_REDACTION = {"play_url", "query_string", "signature", "cookie", "client_ip", "room_id"}

passed = 0
failed: list[str] = []


def ok(condition: bool, label: str) -> None:
    global passed
    if condition:
        passed += 1
    else:
        failed.append(label)


def assert_clean(text: str, label: str) -> None:
    lowered = text.lower()
    for marker in FORBIDDEN:
        ok(marker not in lowered, f"{label}: 含未脱敏 {marker!r}")
    ok(not IPV4_RE.search(text), f"{label}: 含 IPv4 地址")
    ok("<REDACTED_ROOM_ID>" in text, f"{label}: 房间号未占位")


def main() -> int:
    sample_files = sorted(SAMPLES.glob("*.json"))
    # 样本集合 = A 批 ∪ 已跑到媒体首字节的平台：有首字节证据就必须有样本，
    # 反向也不许多出没有证据的样本。
    expected_samples = set(PROBE_BATCH_A) | set(P0_MEDIA_FIRST_BYTE)
    ok(len(sample_files) == len(expected_samples), "样本数量应与有证据的平台数一致")
    ok(
        {p.stem for p in sample_files} == expected_samples,
        "样本文件名应与 A 批 ∪ 首字节平台完全一致",
    )
    for path in sample_files:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        label = f"样本 {path.name}"
        assert_clean(raw, label)
        ok(data.get("platform") == path.stem, f"{label}: platform 不匹配")
        ok(data.get("room_id") == "<REDACTED_ROOM_ID>", f"{label}: room_id 未占位")
        ok(data.get("probe_status") in VALID_STATUSES, f"{label}: 状态非法")
        ok(REQUIRED_REDACTION.issubset(set(data.get("redaction") or [])), f"{label}: 脱敏声明不全")
        ok(bool(data.get("verified_at")), f"{label}: 缺验证日期")
        if data.get("probe_status") == "media_first_byte":
            ok(data.get("expected_media_magic") == "464c560105000000", f"{label}: FLV magic 应为实测值")
            ok(bool(data.get("cdn_host_pattern")), f"{label}: 缺 CDN host 形态")
        else:
            ok(data.get("expected_media_magic") is None, f"{label}: 受阻平台不得写 magic")
            if data.get("probe_status") in NO_MEDIA_STATUSES:
                ok(
                    (data.get("evidence") or {}).get("media_request_attempted") is False,
                    f"{label}: 主动不请求媒体的状态不得声称请求过媒体",
                )

    for path in REPORTS:
        if not path.exists():
            continue
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        label = f"报告 {path.name}"
        # 报告里没有样本占位符，改查 room_ref 短摘要而不是真实房间号
        lowered = raw.lower()
        for marker in FORBIDDEN:
            ok(marker not in lowered, f"{label}: 含未脱敏 {marker!r}")
        ok(not IPV4_RE.search(raw), f"{label}: 含 IPv4 地址")
        for outcome in data.get("outcomes") or []:
            ok(
                str(outcome.get("room_ref", "")).startswith(outcome.get("platform", "") + ":"),
                f"{label}: room_ref 未脱敏",
            )
            ok("url" not in outcome and "headers" not in outcome, f"{label}: 结果含 url/headers")
        ok(
            data.get("summary", {}).get("passed") == sum(
                1 for item in data.get("outcomes") or [] if item.get("status") == "media_first_byte"
            ),
            f"{label}: passed 计数与实际状态不一致",
        )

    for item in failed:
        print(f"FAIL  {item}")
    print(f"live-fixtures asserts: {passed}/{passed + len(failed)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
