# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""线路健康度：打分 / 熔断的纯函数断言（docs/10 §34）。

§32.8 留的欠账是「游标只轮转，某条线长期坏仍会被轮到一次」。这里把选线
从「+1 取模」升级成「按连续失败打分 + 短期熔断」，但**不变量一个都不能破**：

- 空线路不判死（调用方仍按 REASON_NO_LINE 处理，但选线函数自己不许抛）；
- 只有一条线 / 越界下标一律回绕到 0；
- 全部线路都被熔断时自动解封，不把会话判成「没有线路」；
- 4xx 签名类失败留在原线（重取签名就能好，换线反而丢能用的线）；
- 播放地址与签名参数绝不进指纹（指纹会留在内存统计里，也可能进报告）。

全程离线，不联网、不起 ffmpeg。
"""

from __future__ import annotations

from api.services.live_session import (
    LINE_FUSE_FAILURES,
    LineHealth,
    choose_line_index,
    line_fingerprint,
    note_line_outcome,
)
from api.services.live_sites.base import PROTOCOL_FLV, PROTOCOL_HLS, LiveLine


def _line(host: str, protocol: str = PROTOCOL_FLV, quality_id: str = "") -> LiveLine:
    # 故意带上签名参数：指纹必须只认 host / 协议，不认 URL 里的凭据
    return LiveLine(
        url=f"https://{host}/live/room.flv?wsSecret=SECRET&wsTime=1234&sign=XX",
        protocol=protocol,
        quality_id=quality_id,
    )


def test_fingerprint_ignores_signed_query_and_is_stable():
    a = _line("al.hls.huya.com")
    b = _line("al.hls.huya.com")
    # 换签名参数不能换身份，否则每次重连重新解析线路都会丢掉健康度统计
    b.url = b.url.replace("wsSecret=SECRET", "wsSecret=OTHER")
    assert line_fingerprint(a) == line_fingerprint(b)
    assert "SECRET" not in line_fingerprint(a)
    assert "wsTime" not in line_fingerprint(a)
    assert "huya.com" not in line_fingerprint(a), "指纹不落 host 明文"
    # 协议 / 档位 / 主机各算不同的线
    assert line_fingerprint(_line("al.hls.huya.com", PROTOCOL_HLS)) != line_fingerprint(a)
    assert line_fingerprint(_line("tx.hls.huya.com")) != line_fingerprint(a)
    assert line_fingerprint(_line("al.hls.huya.com", quality_id="2000")) != line_fingerprint(a)
    # 地址畸形也不许把选线炸掉
    assert line_fingerprint(LiveLine(url="not-a-url"))


def test_choose_line_index_never_invents_a_failure_for_empty_or_single_lists():
    assert choose_line_index([], {}, 0) == 0
    only = [_line("a.example.com")]
    assert choose_line_index(only, {}, 0) == 0
    assert choose_line_index(only, {}, 7) == 0, "越界下标回绕，不判无线路"


def test_choose_line_index_is_plain_rotation_when_no_health_is_known():
    lines = [_line(f"cdn{i}.example.com") for i in range(3)]
    # 与旧实现 (current + 1) % total 完全一致：健康度为空时行为不退化
    assert choose_line_index(lines, {}, 0) == 1
    assert choose_line_index(lines, {}, 1) == 2
    assert choose_line_index(lines, {}, 2) == 0
    assert choose_line_index(lines, {}, 99) == 1, "越界先回绕到 0 再轮转"


def test_choose_line_index_skips_a_fused_line():
    lines = [_line(f"cdn{i}.example.com") for i in range(3)]
    bad = line_fingerprint(lines[1])
    health = {bad: LineHealth(failures=LINE_FUSE_FAILURES)}
    # 第 1 条连续断了阈值次，从 0 重连应直接去第 2 条
    assert choose_line_index(lines, health, 0) == 2
    # 从第 2 条重连时也不会绕回去踩那条坏线
    assert choose_line_index(lines, health, 2) == 0


def test_choose_line_index_prefers_the_least_failing_line():
    lines = [_line(f"cdn{i}.example.com") for i in range(3)]
    health = {
        line_fingerprint(lines[1]): LineHealth(failures=1),
        line_fingerprint(lines[2]): LineHealth(failures=0),
    }
    # 都没到熔断线，按失败次数打分：宁可绕到 2，也别去刚断过的 1
    assert choose_line_index(lines, health, 0) == 2


def test_choose_line_index_prefers_a_proven_line_when_failures_tie():
    lines = [_line(f"cdn{i}.example.com") for i in range(3)]
    health = {
        line_fingerprint(lines[1]): LineHealth(failures=0, successes=0),
        line_fingerprint(lines[2]): LineHealth(failures=0, successes=5),
    }
    # 都没断过，就选「跑满过更多段」的那条，而不是机械地走下一格
    assert choose_line_index(lines, health, 0) == 2


def test_fuse_blocks_a_formerly_healthy_line_that_now_keeps_failing():
    lines = [_line(f"cdn{i}.example.com") for i in range(3)]
    health = {
        line_fingerprint(lines[1]): LineHealth(failures=LINE_FUSE_FAILURES, successes=9),
        line_fingerprint(lines[2]): LineHealth(failures=0, successes=0),
    }
    # 只看打分，曾经很稳的 cdn1 会靠 successes 排到前面；熔断必须把它挡掉。
    # 没有这条断言，M35（删掉 fused 过滤）会毫无察觉地溜过去。
    assert choose_line_index(lines, health, 0) == 2


def test_all_lines_fused_unfuses_instead_of_declaring_no_line():
    lines = [_line(f"cdn{i}.example.com") for i in range(2)]
    health = {
        line_fingerprint(lines[0]): LineHealth(failures=LINE_FUSE_FAILURES),
        line_fingerprint(lines[1]): LineHealth(failures=LINE_FUSE_FAILURES),
    }
    # 全熔断说明是「整场网络不好」而不是「某条线坏了」，此时回退成普通轮转
    assert choose_line_index(lines, health, 0) == 1
    assert choose_line_index(lines, health, 1) == 0


def test_signature_failures_stay_on_the_current_line():
    lines = [_line(f"cdn{i}.example.com") for i in range(3)]
    health = {line_fingerprint(lines[1]): LineHealth(failures=LINE_FUSE_FAILURES)}
    # refresh_lease（4xx）由调用方传 avoid_current=False，选线函数必须照办
    assert choose_line_index(lines, health, 1, avoid_current=False) == 1
    assert choose_line_index(lines, health, 2, avoid_current=False) == 2


def test_line_health_fused_flag_needs_consecutive_failures():
    assert not LineHealth().fused
    assert not LineHealth(failures=LINE_FUSE_FAILURES - 1).fused
    assert LineHealth(failures=LINE_FUSE_FAILURES).fused
    # 跑满一段即清零：安稳录了 60 秒再被掐，不算「这条线坏了」
    assert not LineHealth(failures=LINE_FUSE_FAILURES, successes=9).reset_failures().fused


def test_choose_line_index_rejects_bad_health_entries():
    lines = [_line(f"cdn{i}.example.com") for i in range(2)]
    # 状态字典被写坏（None / 非 LineHealth）时按「未知」处理，不能抛异常
    assert choose_line_index(lines, {line_fingerprint(lines[1]): None}, 0) == 1


def test_note_line_outcome_only_counts_line_level_failures():
    lines = [_line(f"cdn{i}.example.com") for i in range(3)]
    health: dict = {}
    # 用户停止 / 真下播：不可重连，不是线路问题
    note_line_outcome(health, lines[0], retryable=False, productive=False, signature_expired=False)
    # 4xx：凭据问题，重签就能好
    note_line_outcome(health, lines[0], retryable=True, productive=False, signature_expired=True)
    assert health == {}

    # 刚连上就断：记一次线路级失败
    note_line_outcome(health, lines[1], retryable=True, productive=False, signature_expired=False)
    assert health[line_fingerprint(lines[1])] == LineHealth(failures=1)
    # 再断一次就到熔断线，从线 0 重连要跳过它
    note_line_outcome(health, lines[1], retryable=True, productive=False, signature_expired=False)
    assert _health(health, lines[1]).fused
    assert choose_line_index(lines, health, 0) == 2


def test_note_line_outcome_resets_after_a_productive_stretch():
    lines = [_line(f"cdn{i}.example.com") for i in range(2)]
    health: dict = {}
    note_line_outcome(health, lines[0], retryable=True, productive=False, signature_expired=False)
    # 安稳跑满 60 秒再被掐：线路能用，「连续失败」不能累计到熔断
    note_line_outcome(health, lines[0], retryable=True, productive=True, signature_expired=False)
    assert health[line_fingerprint(lines[0])] == LineHealth(failures=0, successes=1)
    assert not _health(health, lines[0]).fused


def _health(health, line) -> LineHealth:
    value = health.get(line_fingerprint(line))
    return value if isinstance(value, LineHealth) else LineHealth()
