# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""本地 MCP Server（零外部冲突的原生 JSON-RPC 2.0 实现）。

说明：
- ``fastmcp>=2.14`` 要求 ``uvicorn>=0.35`` / ``starlette>=1.0``，而 ``fastmcp==2.2.0``
  依赖的 ``mcp==1.12.4`` 与 ``pydantic>=2.13`` 存在 ``eval_type_backport`` 移除冲突。
  因此这里采用零依赖原生实现，完整兼容 MCP ``2024-11-05`` / ``2025-03-26`` 规范的
  ``initialize``、``notifications/initialized``、``ping``、``tools/list``、``tools/call``，
  同时支持 **stdio**（``server/mcp_entrypoint.py``）与 **Streamable HTTP**（``POST /mcp``）。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple, Union, get_type_hints

import paths


def _settings_path():
    return paths.RUNTIME_DIR / "mcp_settings.json"


def get_mcp_settings() -> Dict[str, Any]:
    data: Dict[str, Any] = {"allow_write": False}
    cfg = _settings_path()
    try:
        if cfg.is_file():
            loaded = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data["allow_write"] = bool(loaded.get("allow_write", False))
    except Exception:
        pass
    if os.environ.get("MW_MCP_ALLOW_WRITE", "").strip() == "1":
        data["allow_write"] = True
    return data


def update_mcp_settings(*, allow_write: bool) -> Dict[str, Any]:
    cfg = _settings_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    payload = {"allow_write": bool(allow_write)}
    tmp = cfg.with_name(cfg.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, cfg)
    return get_mcp_settings()


def is_write_enabled() -> bool:
    return bool(get_mcp_settings().get("allow_write", False))

PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
SERVER_NAME = "Media Workbench"
SERVER_VERSION = "1.0.0"

_TYPE_MAP: Dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


def _annotation_to_json_type(annotation: Any) -> str:
    if annotation in _TYPE_MAP:
        return _TYPE_MAP[annotation]
    origin = getattr(annotation, "__origin__", None)
    if origin in (list, tuple):
        return "array"
    if origin is dict:
        return "object"
    return "string"


def _build_input_schema(func: Callable[..., Any]) -> Dict[str, Any]:
    sig = inspect.signature(func)
    try:
        hints = get_type_hints(func)
    except Exception:
        hints = {}
    properties: Dict[str, Any] = {}
    required: List[str] = []
    for name, param in sig.parameters.items():
        if name in ("self", "cls"):
            continue
        ann = hints.get(name, param.annotation)
        prop: Dict[str, Any] = {"type": _annotation_to_json_type(ann)}
        if param.default is inspect.Parameter.empty:
            required.append(name)
        else:
            prop["default"] = param.default
        properties[name] = prop
    schema: Dict[str, Any] = {
        "type": "object",
        "properties": properties,
    }
    if required:
        schema["required"] = required
    return schema


@dataclass
class _RegisteredTool:
    name: str
    description: str
    input_schema: Dict[str, Any]
    handler: Callable[..., Any]

    def to_mcp_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class LocalMCPServer:
    """轻量级 FastMCP 风格工具注册表与 JSON-RPC 2.0 调度器。"""

    def __init__(self, name: str = SERVER_NAME, version: str = SERVER_VERSION) -> None:
        self.name = name
        self.version = version
        self._tools: Dict[str, _RegisteredTool] = {}

    def tool(self, name: Optional[str] = None, description: Optional[str] = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            tool_name = name or func.__name__
            doc = (description or inspect.getdoc(func) or "").strip()
            self._tools[tool_name] = _RegisteredTool(
                name=tool_name,
                description=doc,
                input_schema=_build_input_schema(func),
                handler=func,
            )
            return func

        return decorator

    def list_tools(self) -> List[Dict[str, Any]]:
        return [tool.to_mcp_dict() for tool in self._tools.values()]

    def tool_names(self) -> List[str]:
        return list(self._tools.keys())

    async def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(f"Unknown tool: {name}")
        kwargs = dict(arguments or {})
        result = tool.handler(**kwargs)
        if inspect.isawaitable(result):
            result = await result
        return result

    async def _handle_single(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return {
                "jsonrpc": "2.0",
                "id": request.get("id") if isinstance(request, dict) else None,
                "error": {"code": -32600, "message": "Invalid Request"},
            }
        method = str(request.get("method") or "")
        req_id = request.get("id")
        params = request.get("params") if isinstance(request.get("params"), dict) else {}

        # 通知类消息没有 id，不返回响应体
        if method.startswith("notifications/") or ("id" not in request and method == "initialized"):
            return None

        if method == "initialize":
            client_version = str(params.get("protocolVersion") or PROTOCOL_VERSION)
            negotiated = (
                client_version
                if client_version in SUPPORTED_PROTOCOL_VERSIONS
                else PROTOCOL_VERSION
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": self.name,
                        "version": self.version,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.list_tools()},
            }

        if method == "tools/call":
            tool_name = str(params.get("name") or "").strip()
            arguments = params.get("arguments")
            if arguments is not None and not isinstance(arguments, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "arguments must be an object"},
                }
            if tool_name not in self._tools:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {tool_name}"},
                }
            try:
                output = await self.call_tool(tool_name, arguments or {})
                text = (
                    output
                    if isinstance(output, str)
                    else json.dumps(output, ensure_ascii=False, indent=2, default=str)
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": text}],
                        "isError": False,
                    },
                }
            except Exception as exc:  # noqa: BLE001 - 工具异常按 MCP isError 语义返回
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    async def handle_jsonrpc(
        self, payload: Union[Dict[str, Any], List[Dict[str, Any]]]
    ) -> Optional[Union[Dict[str, Any], List[Dict[str, Any]]]]:
        """处理单个 JSON-RPC 请求或批量请求数组。"""
        if isinstance(payload, list):
            if not payload:
                return {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                }
            responses: List[Dict[str, Any]] = []
            for item in payload:
                resp = await self._handle_single(item)
                if resp is not None:
                    responses.append(resp)
            return responses or None
        return await self._handle_single(payload)


def _create_default_server() -> LocalMCPServer:
    server = LocalMCPServer(name=SERVER_NAME, version=SERVER_VERSION)

    @server.tool()
    def search_library(
        query: str,
        source: str = "",
        platform: str = "",
        semantic: bool = True,
        limit: int = 20,
    ) -> Dict[str, Any]:
        """搜索本地素材库与知识库（默认启用 sqlite-vec 混合语义检索）。"""
        limit = max(1, min(int(limit or 20), 100))
        if semantic:
            from . import semantic_index

            results = semantic_index.search(
                query,
                source=source,
                platform=platform,
                limit=limit,
                auto_sync=True,
            )
            return {"mode": "semantic", "query": query, "count": len(results), "results": results}

        from ..routers.library import collect_materials

        raw = collect_materials()
        items = raw.get("items") if isinstance(raw, dict) else raw
        q = (query or "").strip().lower()
        src = (source or "").strip().lower()
        plat = (platform or "").strip().lower()
        hits: List[Dict[str, Any]] = []
        if isinstance(items, list):
            for row in items:
                if not isinstance(row, dict):
                    continue
                if src and src != "all" and str(row.get("source") or "").lower() != src:
                    continue
                if plat and plat != "all" and str(row.get("platform") or "").lower() != plat:
                    continue
                haystack = f"{row.get('title', '')} {row.get('author', '')} {row.get('desc', '')}".lower()
                if not q or q in haystack:
                    hits.append(row)
                    if len(hits) >= limit:
                        break
        return {"mode": "keyword", "query": query, "count": len(hits), "results": hits}

    @server.tool()
    def list_library_stats() -> Dict[str, Any]:
        """统计本地素材库各来源（source）与各平台（platform）的数量分布。"""
        from ..routers.library import collect_materials

        raw = collect_materials()
        items = raw.get("items") if isinstance(raw, dict) else raw
        by_source: Counter[str] = Counter()
        by_platform: Counter[str] = Counter()
        total = 0
        if isinstance(items, list):
            for row in items:
                if not isinstance(row, dict):
                    continue
                total += 1
                by_source[str(row.get("source") or "unknown")] += 1
                by_platform[str(row.get("platform") or "unknown")] += 1
        return {
            "total": total,
            "by_source": dict(by_source),
            "by_platform": dict(by_platform),
        }

    @server.tool()
    async def parse_link(url: str) -> Dict[str, Any]:
        """解析任意视频/网页链接并返回可下载的格式选项（不自动下载）。"""
        from .link_download import link_download_manager

        result = await link_download_manager.parse(url)
        if hasattr(result, "model_dump"):
            return result.model_dump()
        if hasattr(result, "dict"):
            return result.dict()
        return dict(result) if isinstance(result, dict) else {"result": result}

    @server.tool()
    def export_file_markdown(file_path: str) -> str:
        """将 DATA_DIR 或 RUNTIME_DIR 内的文件转换为干净的 Markdown 文本（MarkItDown）。"""
        from . import markdown_export

        return markdown_export.convert_file_to_markdown(
            file_path,
            allowed_roots=(paths.DATA_DIR, paths.RUNTIME_DIR),
        )

    @server.tool()
    def list_crawler_runs(limit: int = 10) -> List[Dict[str, Any]]:
        """获取最近的采集任务运行记录。"""
        from . import run_history

        limit = max(1, min(int(limit or 10), 100))
        if hasattr(run_history, "list_runs"):
            rows = run_history.list_runs()
        elif hasattr(run_history, "load_runs"):
            rows = run_history.load_runs()
        else:
            rows = []
        if isinstance(rows, list):
            return rows[:limit]
        return []

    @server.tool()
    def list_kb_creators() -> List[Dict[str, Any]]:
        """获取知识库中已订阅的博主列表。"""
        from . import knowledge_store

        return knowledge_store.list_creators()

    @server.tool()
    def ocr_image(file_path: str) -> Dict[str, Any]:
        """识别 DATA_DIR 或 RUNTIME_DIR 内图片中的文字（RapidOCR 纯 ONNX）。"""
        from . import image_ocr

        return image_ocr.extract_image_text(
            file_path,
            allowed_roots=(paths.DATA_DIR, paths.RUNTIME_DIR),
        )

    @server.tool()
    async def submit_link_download(url: str, option_index: int = 0) -> Dict[str, Any]:
        """解析并投递链接下载任务（需要开启 MCP 写入权限）。"""
        if not is_write_enabled():
            raise PermissionError("MCP 写入权限未开启，请在「MCP 接入」设置中开启允许写入动作")
        from .link_download import link_download_manager

        parsed = await link_download_manager.parse(url)
        data = (
            parsed.model_dump()
            if hasattr(parsed, "model_dump")
            else (parsed.dict() if hasattr(parsed, "dict") else dict(parsed))
        )
        options = data.get("options") or []
        if not options:
            raise ValueError("未解析到可下载的格式选项")
        idx = max(0, min(int(option_index or 0), len(options) - 1))
        chosen = options[idx]
        job = await link_download_manager.start(data["parse_id"], chosen["id"])
        if hasattr(job, "model_dump"):
            return job.model_dump()
        if hasattr(job, "dict"):
            return job.dict()
        return dict(job) if isinstance(job, dict) else {"job": job}

    @server.tool()
    def reindex_semantic_library(force: bool = False, include_ocr: bool = False) -> Dict[str, Any]:
        """重建本地语义向量索引，可选开启图文 OCR（需要开启 MCP 写入权限）。"""
        if not is_write_enabled():
            raise PermissionError("MCP 写入权限未开启，请在「MCP 接入」设置中开启允许写入动作")
        from . import semantic_index

        return semantic_index.sync_index(force=force, include_ocr=include_ocr)

    return server


_SERVER_INSTANCE: Optional[LocalMCPServer] = None


def get_mcp_server() -> LocalMCPServer:
    global _SERVER_INSTANCE
    if _SERVER_INSTANCE is None:
        _SERVER_INSTANCE = _create_default_server()
    return _SERVER_INSTANCE


async def handle_jsonrpc(
    payload: Union[Dict[str, Any], List[Dict[str, Any]]]
) -> Optional[Union[Dict[str, Any], List[Dict[str, Any]]]]:
    return await get_mcp_server().handle_jsonrpc(payload)


def get_mcp_status() -> Dict[str, Any]:
    server = get_mcp_server()
    entrypoint = str(paths.SERVER_DIR / "mcp_entrypoint.py")
    stdio_command = [sys.executable, entrypoint]
    return {
        "available": True,
        "engine": "native-mcp-jsonrpc",
        "protocol_version": PROTOCOL_VERSION,
        "server_name": server.name,
        "server_version": server.version,
        "allow_write": is_write_enabled(),
        "tools": server.list_tools(),
        "tool_names": server.tool_names(),
        "http_endpoint": "/mcp",
        "stdio_command": stdio_command,
        "mcpServers": {
            "media-workbench": {
                "command": sys.executable,
                "args": [entrypoint],
            }
        },
    }


async def run_stdio() -> None:
    """以 newline-delimited JSON-RPC 2.0 模式运行 MCP stdio 服务。"""
    loop = asyncio.get_running_loop()
    server = get_mcp_server()

    def _read_line() -> str:
        return sys.stdin.readline()

    while True:
        line = await loop.run_in_executor(None, _read_line)
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        response = await server.handle_jsonrpc(payload)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
