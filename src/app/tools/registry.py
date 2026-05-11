from pathlib import Path
from typing import Any

import yaml
from langchain_core.tools import BaseTool

from app.tools.factory import build_tool


class ToolRegistry:
    def __init__(self, config_path: Path) -> None:
        with open(config_path) as f:
            raw: dict[str, Any] = yaml.safe_load(f)

        self._specs: dict[str, dict] = raw.get("tools", {})
        self._tools: dict[str, BaseTool] = {}
        self._approval: dict[str, bool] = {}

        for name, spec in self._specs.items():
            spec["name"] = name
            tool = build_tool(spec)
            self._tools[name] = tool
            self._approval[name] = spec.get("requires_approval", False)

    def get(self, name: str) -> BaseTool:
        return self._tools[name]

    def for_agent(self, agent_name: str) -> list[BaseTool]:
        return [
            tool
            for name, tool in self._tools.items()
            if agent_name in self._specs[name].get("agents", [])
        ]

    def requires_approval(self, tool_name: str) -> bool:
        return self._approval.get(tool_name, False)


_registry: ToolRegistry | None = None


def init_tool_registry(config_path: Path) -> None:
    global _registry
    _registry = ToolRegistry(config_path)


def get_tool_registry() -> ToolRegistry:
    assert _registry is not None, "Tool registry not initialized"
    return _registry
