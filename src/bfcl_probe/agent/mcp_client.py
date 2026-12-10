"""Start the bfcl-lab MCP server over stdio and expose its tools to the agent.

We use fastmcp.Client directly (langchain-mcp-adapters currently pins mcp<2,
which conflicts with fastmcp 4). Tools are bound to the LLM as OpenAI-format
function schemas built from each MCP tool's inputSchema.
"""
from __future__ import annotations

import json
import os
import sys

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from bfcl_probe import config

# Tools the model may NOT call directly; the graph calls them after approval.
GRAPH_ONLY_TOOLS = {"file_finding"}


def make_transport() -> StdioTransport:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(config.ROOT / "src"), str(config.VENDOR_BFCL), env.get("PYTHONPATH", "")])
    return StdioTransport(command=sys.executable, args=["-m", "bfcl_probe.mcp_server.server"],
                          env=env, cwd=str(config.ROOT))


class MCPTools:
    """Async context manager holding one MCP session for a run."""

    def __init__(self):
        self.client = Client(make_transport())
        self.schemas: list[dict] = []

    async def __aenter__(self):
        await self.client.__aenter__()
        tools = await self.client.list_tools()
        self.schemas = [
            {"type": "function", "function": {
                "name": t.name, "description": (t.description or "")[:1000],
                "parameters": getattr(t, "input_schema", None) or {"type": "object", "properties": {}}}}
            for t in tools if t.name not in GRAPH_ONLY_TOOLS
        ]
        self.names = {t.name for t in tools}
        return self

    async def __aexit__(self, *exc):
        await self.client.__aexit__(*exc)

    async def call(self, name: str, args: dict) -> dict:
        res = await self.client.call_tool(name, args, raise_on_error=False)
        if getattr(res, "is_error", False):
            text = " ".join(getattr(c, "text", "") for c in (res.content or []))
            return {"status": "tool_error", "error": text[:1000]}
        sc = getattr(res, "structured_content", None)
        if isinstance(sc, dict):
            # fastmcp wraps non-object returns as {"result": ...}
            return sc.get("result", sc) if set(sc) == {"result"} else sc
        text = " ".join(getattr(c, "text", "") for c in (res.content or []))
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"text": text}
