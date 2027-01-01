# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""MCP 状态接口（``/api/mcp/status``）与 Streamable HTTP 入口（``/mcp``）。"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..services import ai_commander, mcp_server

router = APIRouter(prefix="/mcp", tags=["mcp"])
mcp_http_router = APIRouter(tags=["mcp"])


class McpSettingsRequest(BaseModel):
    allow_write: bool


class McpCommandRequest(BaseModel):
    prompt: str


@router.get("/status")
def get_mcp_status() -> Dict[str, Any]:
    return mcp_server.get_mcp_status()


@router.put("/settings")
def put_mcp_settings(payload: McpSettingsRequest) -> Dict[str, Any]:
    return mcp_server.update_mcp_settings(allow_write=payload.allow_write)


@router.post("/command")
async def run_mcp_command(payload: McpCommandRequest) -> Dict[str, Any]:
    return await ai_commander.run_command(payload.prompt)


@mcp_http_router.get("/mcp")
def mcp_http_info() -> Dict[str, Any]:
    return mcp_server.get_mcp_status()


@mcp_http_router.post("/mcp")
async def mcp_http_rpc(request: Request) -> Response:
    try:
        payload = await request.json()
    except Exception as exc:
        return JSONResponse(
            status_code=400,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            },
        )
    response = await mcp_server.handle_jsonrpc(payload)
    if response is None:
        return Response(status_code=202)
    return JSONResponse(content=response)
