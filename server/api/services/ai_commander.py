# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""内置 ``Cmd+K`` AI 指挥官：直连本地 MCP 工具集。

- 已配置大模型时优先走 **LLM 工具规划模式**（自动选择工具并生成中文摘要）。
- 未配置大模型或调用失败时自动降级为 **零延迟本地意图路由**（离线可用）：
  - 含 URL → ``parse_link``
  - 含统计/数量词 → ``list_library_stats``
  - 含博主/知识库词 → ``list_kb_creators``
  - 含任务/采集记录词 → ``list_crawler_runs``
  - 其它 → ``search_library(semantic=True)``
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from . import mcp_server

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_STATS_RE = re.compile(r"统计|多少|数量|分布|stats|count|summary", re.IGNORECASE)
_KB_RE = re.compile(r"博主|知识库|订阅|creator|knowledge", re.IGNORECASE)
_RUNS_RE = re.compile(r"任务|采集记录|历史|运行|runs?|history", re.IGNORECASE)
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _route_local_intent(prompt: str) -> tuple[str, Dict[str, Any]]:
    text = (prompt or "").strip()
    url_match = _URL_RE.search(text)
    if url_match:
        return "parse_link", {"url": url_match.group(0)}
    if _STATS_RE.search(text):
        return "list_library_stats", {}
    if _KB_RE.search(text):
        return "list_kb_creators", {}
    if _RUNS_RE.search(text):
        return "list_crawler_runs", {"limit": 10}
    return "search_library", {"query": text, "semantic": True, "limit": 12}


def _extract_hits(tool_name: str, result: Any) -> List[Dict[str, Any]]:
    if tool_name == "search_library" and isinstance(result, dict):
        rows = result.get("results") or []
        return [r for r in rows if isinstance(r, dict)]
    return []


def _format_local_answer(tool_name: str, result: Any, prompt: str) -> str:
    if tool_name == "list_library_stats" and isinstance(result, dict):
        total = int(result.get("total") or 0)
        by_src = result.get("by_source") or {}
        src_parts = [f"{k}: {v}" for k, v in by_src.items()]
        detail = f"（{', '.join(src_parts)}）" if src_parts else ""
        return f"当前本地素材库共有 **{total}** 条内容{detail}。"
    if tool_name == "list_kb_creators" and isinstance(result, list):
        if not result:
            return "知识库目前还没有订阅博主。"
        names = [str(c.get("nickname") or c.get("name") or c.get("creator_id") or "") for c in result[:8]]
        return f"知识库已订阅 **{len(result)}** 位博主：{', '.join(names)}。"
    if tool_name == "list_crawler_runs" and isinstance(result, list):
        if not result:
            return "暂无最近的采集任务记录。"
        return f"已查询到最近 **{len(result)}** 条采集任务记录。"
    if tool_name == "parse_link" and isinstance(result, dict):
        title = str(result.get("title") or "未命名链接")
        opts = result.get("options") or []
        return f"已解析链接：**{title}**，共找到 **{len(opts)}** 个可下载格式选项。"
    if tool_name == "search_library" and isinstance(result, dict):
        hits = result.get("results") or []
        if not hits:
            return f"未找到与「{prompt}」相关的素材，试试换个描述或在素材库中点击「重建索引」。"
        return f"已通过本地语义检索找到 **{len(hits)}** 条与「{prompt}」相关的内容。"
    return f"已执行工具 `{tool_name}`。"


def _try_plan_with_llm(prompt: str, tools: List[Dict[str, Any]]) -> Optional[tuple[str, Dict[str, Any]]]:
    try:
        from . import model_settings

        cfg = model_settings.resolve_settings()
        brief = [
            {
                "name": t["name"],
                "description": t["description"],
                "params": list((t.get("inputSchema", {}).get("properties") or {}).keys()),
            }
            for t in tools
            if t["name"] not in ("submit_link_download", "reindex_semantic_library")
        ]
        system_prompt = (
            "你是拾流Pro 本地 AI 指挥官。根据用户指令，从下列工具中挑选最合适的一个并返回 JSON："
            '{"tool":"工具名","arguments":{...}}。不要输出任何解释。\n'
            f"可用工具：{json.dumps(brief, ensure_ascii=False)}"
        )
        raw = model_settings.chat_complete(
            cfg,
            [{"role": "system", "content": system_prompt}, {"role": "user", "content": prompt}],
        )
        if not raw:
            return None
        cleaned = _FENCE_RE.sub("", str(raw).strip()).strip()
        if "{" in cleaned and "}" in cleaned:
            cleaned = cleaned[cleaned.find("{") : cleaned.rfind("}") + 1]
        parsed = json.loads(cleaned)
        tool_name = str(parsed.get("tool") or "").strip()
        args = parsed.get("arguments")
        if tool_name and isinstance(args, dict):
            return tool_name, args
    except Exception:
        return None
    return None


async def run_command(prompt: str) -> Dict[str, Any]:
    text = (prompt or "").strip()
    if not text:
        return {"answer": "请输入你想执行的指令或问题。", "mode": "local_intent", "tool_calls": [], "hits": []}

    server = mcp_server.get_mcp_server()
    planned = _try_plan_with_llm(text, server.list_tools())
    if planned and planned[0] in server.tool_names():
        tool_name, args = planned
        mode = "llm"
    else:
        tool_name, args = _route_local_intent(text)
        mode = "local_intent"

    try:
        result = await server.call_tool(tool_name, args)
        answer = _format_local_answer(tool_name, result, text)
        hits = _extract_hits(tool_name, result)
        return {
            "answer": answer,
            "mode": mode,
            "tool_calls": [{"tool": tool_name, "arguments": args, "ok": True}],
            "hits": hits,
            "raw": result if tool_name != "search_library" else None,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "answer": f"执行 `{tool_name}` 失败：{exc}",
            "mode": mode,
            "tool_calls": [{"tool": tool_name, "arguments": args, "ok": False, "error": str(exc)}],
            "hits": [],
        }
