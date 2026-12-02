# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""从仓库根启动 API 服务。

开发用 ``uv run server/run.py --reload`` 可自动重载；生产与桌面端 sidecar 直接
``uv run server/run.py``。``MW_HOST``/``MW_PORT`` 指定监听地址，``MW_DATA_HOME``
指定数据目录。
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import uvicorn
from uvicorn._subprocess import get_subprocess

from engine_boot import HOST, PORT, BootGate
from paths import ensure_dirs
from publish_gate import gate_enabled


class _WindowsReloader(uvicorn.supervisors.ChangeReload):
    """Windows 重启子进程改用 terminate。

    uvicorn 0.29 在 win32 上用 ``CTRL_C_EVENT`` 通知子进程退出，子进程不是进程组
    组长时该信号发不出去，``join()`` 会一直阻塞、重载卡死，这里直接终止子进程。
    """

    def restart(self) -> None:
        self.mtimes = {}
        self.process.terminate()
        self.process.join()
        self.process = get_subprocess(self.config, self.target, self.sockets)
        self.process.start()


def _listen_host(host: str) -> str | None:
    """通配监听交给 asyncio 同时绑 IPv4 与 IPv6。

    Windows 把 ``localhost`` 解析成 ``::1`` 优先，只绑 ``0.0.0.0`` 时浏览器每条新
    连接都要先等约 2 秒的 IPv6 拒绝再回落 IPv4（实测 2167ms vs 1ms），素材库首屏
    因此白等。``host=None`` 让 ``loop.create_server`` 同时建 ``0.0.0.0`` 与 ``::``
    两个监听，两边都秒连；显式 ``MW_HOST``（桌面壳的 127.0.0.1 等）原样保留。
    """
    return None if host in ("", "0.0.0.0") else host


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 MediaCrawler Workbench API 服务")
    parser.add_argument("--reload", action="store_true", help="代码变更后自动重载（开发用）")
    parser.add_argument(
        "--publish",
        action="store_true",
        help="兼容旧命令：发布功能现已默认开启，此参数不再必需",
    )
    parser.add_argument(
        "--no-publish",
        action="store_true",
        help="本次启动关闭发布功能（避免误发时用，等价于 MW_PUBLISH_ENABLED=0）",
    )
    return parser.parse_args()


def _apply_publish_gate(args: argparse.Namespace) -> bool:
    """把启动参数落成环境变量，并回报总闸状态。

    默认开启：用户配好授权、重启服务就能发布，不需要记参数。``--no-publish``
    或 ``MW_PUBLISH_ENABLED=0`` 才关闭。

    必须在导入 ``api.main`` 之前调用：``channels.PUBLISH_ENABLED`` 是模块级常量，
    导入那一刻就把值定死了。
    """
    if getattr(args, "no_publish", False):
        os.environ["MW_PUBLISH_ENABLED"] = "0"
    elif getattr(args, "publish", False):
        os.environ["MW_PUBLISH_ENABLED"] = "1"
    enabled = gate_enabled()
    if enabled:
        print("[publish] 发布功能：可用（发布时会真的落到平台账号）", flush=True)
    else:
        print(
            "[publish] 发布功能：本次已关闭（MW_PUBLISH_ENABLED=0 / --no-publish）；"
            "去掉该设置重启即可恢复",
            flush=True,
        )
    return enabled


def _run_with_reload(host: str, port: int) -> None:
    # 只盯服务端代码：默认会盯整个仓库，改测试/临时脚本也会重启，
    # 而解析一条链接要十几秒，重启就会把正在跑的解析请求掐断。
    reload_dirs = [str(SERVER_DIR)]
    if sys.platform != "win32":
        uvicorn.run(
            "api.main:app",
            host=_listen_host(host),
            port=port,
            reload=True,
            reload_dirs=reload_dirs,
        )
        return

    # reload/workers 在 Windows 上会把事件循环切成 SelectorEventLoop，它不支持
    # asyncio.create_subprocess_exec，Playwright 起不了浏览器；loop="none" 跳过
    # 该策略设置，保留默认的 ProactorEventLoop。
    config = uvicorn.Config(
        "api.main:app",
        host=_listen_host(host),
        port=port,
        reload=True,
        reload_dirs=reload_dirs,
        loop="none",
    )
    server = uvicorn.Server(config)
    # 不预绑定套接字：预绑定的套接字在子进程里注册过 IOCP，重启后的新子进程无法再
    # 注册（WinError 87），因此让每个子进程自己绑定端口。
    _WindowsReloader(config, target=server.run, sockets=None).run()


def _port_taken(bind_host: str, port: int) -> bool:
    # 不能只靠 bind+SO_REUSEADDR 探测：Windows 上该选项允许绑到已监听端口，
    # 探测会永远成功。先连一次回环确认没人监听，再用裸 bind 兜住绑在别的地址上的进程。
    target = "127.0.0.1" if bind_host in ("0.0.0.0", "::") else bind_host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(0.25)
        if client.connect_ex((target, port)) == 0:
            return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        if os.name != "nt":
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind((bind_host, port))
        except OSError:
            return True
    return False


def _resolve_available_port(host: str, preferred: int) -> int:
    bind_host = "0.0.0.0" if host in ("", "0.0.0.0", "::") else host
    candidates = [preferred] + [p for p in range(8080, 8100) if p != preferred]
    chosen = preferred
    for p in candidates:
        if not _port_taken(bind_host, p):
            chosen = p
            break
    else:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((bind_host, 0))
            chosen = int(s.getsockname()[1])
    os.environ["MW_PORT"] = str(chosen)
    try:
        Path("/tmp/mwb_active_port.txt").write_text(str(chosen), encoding="utf-8")
    except OSError:
        pass
    return chosen


ENABLE_QUICK_EDIT_MODE = 0x0040
ENABLE_EXTENDED_FLAGS = 0x0080
STD_INPUT_HANDLE = -10


def _disable_console_quick_edit() -> bool:
    """关掉 Windows 控制台的「快速编辑」，避免服务被误点窗口冻死。

    控制台一旦进入选择态（在窗口里单击/框选文本，标题栏变成「选择」），
    所有输出写入都会阻塞。uvicorn 的日志是同步写 stderr 的，于是整条事件循环
    卡在 ``logging.StreamHandler.emit`` 里：端口还 LISTEN、TCP 也能连上，但
    任何请求都拿不到响应——表现为「服务启动了却打不开页面」，极难排查。

    关掉快速编辑后，鼠标点窗口、拖选都不会再暂停输出；要复制日志请用右键
    「标记」手动进入选择态，或直接把输出重定向到文件。
    """
    if os.name != "nt":
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(STD_INPUT_HANDLE)
        mode = ctypes.c_uint(0)
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        target = (mode.value | ENABLE_EXTENDED_FLAGS) & ~ENABLE_QUICK_EDIT_MODE
        return bool(kernel32.SetConsoleMode(handle, target))
    except Exception:  # noqa: BLE001 - 没有控制台（sidecar / 服务模式）时静默跳过
        return False


def main() -> None:
    args = parse_args()
    # 必须在任何 api.* 导入之前：发布总闸是模块级常量，导入即固化。
    _apply_publish_gate(args)
    if _disable_console_quick_edit():
        print("[console] 已关闭控制台「快速编辑」：点击窗口不会再卡住服务", flush=True)
    ensure_dirs()
    from tools.httpx_util import sanitize_no_proxy_env

    sanitize_no_proxy_env()

    effective_port = _resolve_available_port(HOST, PORT)

    if args.reload:
        _run_with_reload(HOST, effective_port)
        return

    # 先监听端口、再后台导入 api.main（导入要 4~5 秒）：桌面壳与浏览器立刻能拿到
    # 页面和 /api/boot-status，前端显示「依赖载入中」而不是白屏干等
    gate = BootGate()

    sockets: list[socket.socket] = []
    if HOST in ("", "0.0.0.0", "::"):
        try:
            s4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s4.bind(("0.0.0.0", effective_port))
            s4.set_inheritable(True)
            sockets.append(s4)
        except OSError:
            pass
        try:
            s6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            s6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s6.bind(("::", effective_port))
            s6.set_inheritable(True)
            sockets.append(s6)
        except OSError:
            pass

    if sockets:
        cfg = uvicorn.Config(gate, host="0.0.0.0", port=effective_port)
        uvicorn.Server(cfg).run(sockets=sockets)
    else:
        uvicorn.run(gate, host=_listen_host(HOST), port=effective_port)


if __name__ == "__main__":
    main()
