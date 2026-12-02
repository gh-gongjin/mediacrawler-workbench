# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Stopping a crawl must terminate the whole process tree, not just uv."""

import asyncio
import os
import subprocess
import sys
import time

import pytest

from api.services.crawler_manager import CrawlerManager


def _pid_running(pid: int) -> bool:
    result = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        errors="replace",
    )
    return str(pid) in (result.stdout or "")


@pytest.mark.skipif(os.name != "nt", reason="Windows uv -> python -> browser process tree")
def test_stop_terminates_descendant_processes(tmp_path):
    pid_file = tmp_path / "child.pid"
    child_code = (
        "import os, time\n"
        f"open(r'{pid_file}', 'w', encoding='ascii').write(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    parent_code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        "time.sleep(60)\n"
    )
    parent = subprocess.Popen([sys.executable, "-c", parent_code])
    try:
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text(encoding="ascii").strip():
                break
            time.sleep(0.1)
        assert pid_file.exists(), "helper child process did not start"
        child_pid = int(pid_file.read_text(encoding="ascii"))
        assert _pid_running(child_pid)

        manager = CrawlerManager()
        manager.process = parent
        manager.status = "running"
        asyncio.run(manager.stop())

        assert parent.poll() is not None
        for _ in range(50):
            if not _pid_running(child_pid):
                break
            time.sleep(0.1)
        assert not _pid_running(child_pid)
    finally:
        if parent.poll() is None:
            parent.kill()
        parent.wait(timeout=10)
