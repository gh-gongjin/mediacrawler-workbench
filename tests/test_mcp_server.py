# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""原生 MCP Server（stdio / Streamable HTTP JSON-RPC 2.0）单元测试。"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.services import knowledge_store, mcp_server, semantic_index


def test_mcp_status_and_http_protocol(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic_index.paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(knowledge_store.paths, "RUNTIME_DIR", tmp_path)

    client = TestClient(app)

    status_resp = client.get("/api/mcp/status")
    assert status_resp.status_code == 200
    status = status_resp.json()
    assert status["available"] is True
    assert status["http_endpoint"] == "/mcp"
    for expected in (
        "search_library",
        "list_library_stats",
        "parse_link",
        "export_file_markdown",
        "list_crawler_runs",
        "list_kb_creators",
    ):
        assert expected in status["tool_names"]

    # initialize 握手
    init_resp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        },
    )
    assert init_resp.status_code == 200
    init_body = init_resp.json()
    assert init_body["result"]["protocolVersion"] == "2025-03-26"
    assert init_body["result"]["serverInfo"]["name"] == "Media Workbench"

    # notifications/initialized 返回 202
    notif_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif_resp.status_code == 202

    # tools/list
    list_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    assert list_resp.status_code == 200
    tools = list_resp.json()["result"]["tools"]
    assert len(tools) >= 6

    # tools/call 调用 list_kb_creators
    call_resp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_kb_creators", "arguments": {}},
        },
    )
    assert call_resp.status_code == 200
    call_result = call_resp.json()["result"]
    assert call_result["isError"] is False
    assert json.loads(call_result["content"][0]["text"]) == []


@pytest.mark.asyncio
async def test_mcp_search_library_tool_direct(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic_index.paths, "RUNTIME_DIR", tmp_path)
    semantic_index.sync_index(
        items=[
            {
                "id": "v1",
                "source": "video",
                "platform": "bili",
                "title": "FastAPI 实战",
                "desc": "构建本地 MCP 服务",
            }
        ],
        force=True,
    )
    server = mcp_server.get_mcp_server()
    result = await server.call_tool("search_library", {"query": "MCP", "semantic": True})
    assert result["mode"] == "semantic"
    assert result["count"] == 1
    assert result["results"][0]["doc_id"] == "video:bili:v1"
