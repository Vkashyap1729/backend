from typing import Any

from langchain_core.tools import BaseTool

from app.tools.adapters.http import build_http_tool
from app.tools.adapters.local import build_local_tool


def build_tool(spec: dict[str, Any]) -> BaseTool:
    kind = spec.get("kind", "local")

    if kind == "local":
        return build_local_tool(
            name=spec["name"],
            description=spec["description"],
            impl=spec["impl"],
            args_schema_ref=spec["args_schema_ref"],
        )

    if kind == "http":
        return build_http_tool(
            name=spec["name"],
            description=spec["description"],
            args_schema_ref=spec["args_schema_ref"],
            base_url=spec["base_url"],
            method=spec.get("method", "POST"),
            path=spec.get("path", "/"),
            auth=spec.get("auth"),
            timeout_s=spec.get("timeout_s", 10.0),
        )

    if kind == "mcp":
        raise NotImplementedError(
            f"Tool '{spec['name']}' uses kind=mcp. "
            "MCP tools must be loaded asynchronously via adapters/mcp.py. "
            "Add them to the registry manually after app startup."
        )

    raise ValueError(f"Unknown tool kind: {kind!r}. Supported: local, http, mcp")
