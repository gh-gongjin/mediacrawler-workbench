# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""MCP stdio 入口：供 Claude Desktop / Cursor / OpenClaw 等客户端直接拉起。

用法::

    python server/mcp_entrypoint.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

_SERVER_DIR = str(Path(__file__).resolve().parent)
if _SERVER_DIR not in sys.path:
    sys.path.insert(0, _SERVER_DIR)

from runtime import bootstrap_runtime_env  # noqa: E402

bootstrap_runtime_env()

from api.services.mcp_server import run_stdio  # noqa: E402


if __name__ == "__main__":
    asyncio.run(run_stdio())
