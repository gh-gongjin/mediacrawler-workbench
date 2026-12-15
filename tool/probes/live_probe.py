# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""P0 直播取流探针（docs/10 §9 / §12）。

用法::

    ./.venv/Scripts/python.exe tool/probes/live_probe.py --batch A
    ./.venv/Scripts/python.exe tool/probes/live_probe.py --batch A --duration 1800 --interval 10
    ./.venv/Scripts/python.exe tool/probes/live_probe.py --platform bilibili --room 6 --duration 60

红线：
- 播放地址 / headers / Cookie / 签名 **只在内存**，报告、stdout、日志一律脱敏（B11）。
- 只有真的读到 FLV / HLS / TS 首字节才算 ``media_first_byte``；受阻平台如实标注，不伪造。
- 探针是独立 CLI，运行时主干不得 import 本包（``check_live_deps.py`` 把守）。
- ``--duration`` 采的是**探针进程 + 系统基线**，不是 4 路 ffmpeg 并发负载；
  §2.7 的 4 路估算表需要 P1 真实录制负载才能替换。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "server") not in sys.path:
    sys.path.insert(0, str(ROOT / "server"))

from api.services.live_sites.site_ids import PROBE_BATCH_A, PROBE_BATCH_B  # noqa: E402
from tool.probes.adapters import PROBE_ADAPTERS, redact_report  # noqa: E402
from tool.probes.adapters.base import (  # noqa: E402
    STATUS_NOT_IMPLEMENTED,
    ProbeOutcome,
)
from tool.probes.transport import HttpxTransport  # noqa: E402

DEFAULT_REPORT = ROOT / "tmp" / "live_probe_report.json"


def collect_resources(duration: int, interval: int) -> Dict[str, Any]:
    """psutil 采 CPU / 内存 / 磁盘 / 网络曲线；缺依赖时明确报错，不伪造。"""
    try:
        import psutil
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("psutil 未安装：先执行 uv sync（pyproject 已声明）") from exc

    process = psutil.Process()
    started = time.monotonic()
    samples: List[Dict[str, Any]] = []
    # *_mb_delta 是「本区间增量」：与上一次采样做差，不是自启动累计。
    disk_prev = psutil.disk_io_counters()
    net_prev = psutil.net_io_counters()
    psutil.cpu_percent(interval=None)
    while True:
        elapsed = time.monotonic() - started
        if elapsed >= duration:
            break
        wait = min(interval, max(0.0, duration - elapsed))
        time.sleep(wait)
        disk_now = psutil.disk_io_counters()
        net_now = psutil.net_io_counters()
        try:
            rss_mb = round(process.memory_info().rss / 1024 / 1024, 2)
            proc_cpu = round(process.cpu_percent(interval=None), 2)
        except psutil.Error:
            rss_mb, proc_cpu = 0.0, 0.0
        samples.append(
            {
                "t_sec": round(time.monotonic() - started, 1),
                "cpu_percent": psutil.cpu_percent(interval=None),
                "proc_cpu_percent": proc_cpu,
                "proc_rss_mb": rss_mb,
                "mem_available_mb": round(psutil.virtual_memory().available / 1024 / 1024, 1),
                "disk_read_mb_delta": round(((disk_now.read_bytes - disk_prev.read_bytes) / 1024 / 1024), 2) if disk_now and disk_prev else 0.0,
                "disk_write_mb_delta": round(((disk_now.write_bytes - disk_prev.write_bytes) / 1024 / 1024), 2) if disk_now and disk_prev else 0.0,
                "net_recv_mb_delta": round(((net_now.bytes_recv - net_prev.bytes_recv) / 1024 / 1024), 2) if net_now and net_prev else 0.0,
            }
        )
        disk_prev, net_prev = disk_now, net_now
    return {
        "duration_sec": duration,
        "interval_sec": interval,
        "sample_count": len(samples),
        "samples": samples,
        "load_note": "探针进程 + 系统基线，无 P1 的 4 路 ffmpeg 录制负载；不能代表 4 路并发预算，§2.7 估算表未被替换",
    }


def run_probe(platforms: List[str], room: Optional[str]) -> List[Dict[str, Any]]:
    transport = HttpxTransport()
    outcomes: List[Dict[str, Any]] = []
    try:
        for platform in platforms:
            adapter_cls = PROBE_ADAPTERS.get(platform)
            if adapter_cls is None:
                # 名单里有、适配器还没写（jdlive / looklive）：如实标注，
                # 不能让整批扫描在中间一个 KeyError 上崩掉，否则后面的平台没数据。
                outcome = ProbeOutcome(
                    platform=platform,
                    status=STATUS_NOT_IMPLEMENTED,
                    reason="还没有探针适配器（见 docs/11 的待接清单）",
                )
                outcomes.append(outcome.to_dict())
                print(f"  [FAIL] {platform:<10} {outcome.status:<22} reason: {outcome.reason}")
                continue
            adapter = adapter_cls(transport)
            room_id = room or ""
            if not room_id:
                try:
                    room_id = adapter.discover_room()
                except Exception:  # noqa: BLE001
                    room_id = ""
            outcome = adapter.probe(room_id)
            outcomes.append(outcome.to_dict())
            flag = "PASS" if outcome.passed else "FAIL"
            print(
                f"  [{flag}] {platform:<10} {outcome.status:<22} "
                f"cdn={outcome.cdn_host or '-':<28} bytes={outcome.bytes_read:<5} "
                f"magic={outcome.magic_hex or '-'} ms={outcome.elapsed_ms}"
            )
            if outcome.reason:
                print(f"         reason: {outcome.reason}")
    finally:
        transport.close()
    return outcomes


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="P0 直播取流探针（真实网络，报告脱敏）")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--batch", choices=["A", "B"], help="A 批 5 平台 / B 批国内其余平台")
    group.add_argument("--platform", choices=sorted(PROBE_ADAPTERS), help="单平台")
    parser.add_argument("--room", help="房间号；不传时由适配器自动发现")
    parser.add_argument("--duration", type=int, default=0, help="资源曲线采样秒数，0 表示不采")
    parser.add_argument("--interval", type=int, default=10, help="采样间隔秒数")
    parser.add_argument("--out", default=str(DEFAULT_REPORT), help="脱敏报告输出路径")
    args = parser.parse_args(argv)

    if args.batch == "A":
        platforms = list(PROBE_BATCH_A)
    elif args.batch == "B":
        platforms = list(PROBE_BATCH_B)
    else:
        platforms = [args.platform]
    print(f"P0 探针 batch={args.batch or '-'} platforms={','.join(platforms)} duration={args.duration}s")
    outcomes = run_probe(platforms, args.room)

    curve = None
    if args.duration > 0:
        print(f"采集资源曲线 {args.duration}s / 每 {args.interval}s ...")
        curve = collect_resources(args.duration, args.interval)

    passed = sum(1 for item in outcomes if item["status"] == "media_first_byte")
    report: Dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "batch": args.batch or "single",
        "platforms": platforms,
        "summary": {"total": len(outcomes), "passed": passed, "failed": len(outcomes) - passed},
        "outcomes": outcomes,
        "resource_curve": curve,
        "redaction": {
            "play_url": "removed",
            "headers": "removed",
            "cookies": "removed",
            "room_id": "sha256 short ref",
            "client_ip": "removed",
        },
        "limitations": [
            "只有 media_first_byte 算走到媒体首字节；其余状态均为如实受阻原因",
            "资源曲线是探针/系统基线，不含 P1 的 4 路 ffmpeg 并发负载",
            "单条 CDN 线路失败会按线路游标继续试下一条，不把局部网络拦截当成平台不可用",
        ],
    }
    redact_report(report)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        shown = str(out_path.relative_to(ROOT))
    except ValueError:
        shown = str(out_path)
    print(f"报告: {shown}  passed={passed}/{len(outcomes)}")
    return 0 if passed == len(outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
