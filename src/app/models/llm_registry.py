from pathlib import Path
from typing import Any

import yaml
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel


class LLMRegistry:
    def __init__(self, config_path: Path) -> None:
        with open(config_path) as f:
            self._cfg = yaml.safe_load(f)
        self._cache: dict[str, BaseChatModel] = {}

    def get(self, agent_name: str) -> BaseChatModel:
        if agent_name in self._cache:
            return self._cache[agent_name]

        defaults = self._cfg.get("defaults", {})
        agent_cfg = self._cfg.get("agents", {}).get(agent_name, {})
        merged: dict[str, Any] = {**defaults, **agent_cfg}

        provider = merged.pop("provider", "openai")
        model = merged.pop("model", "gpt-4o-mini")
        llm = init_chat_model(f"{provider}:{model}", **merged)
        self._cache[agent_name] = llm
        return llm


_registry: LLMRegistry | None = None


def init_llm_registry(config_path: Path) -> None:
    global _registry
    _registry = LLMRegistry(config_path)


def get_llm(agent_name: str) -> BaseChatModel:
    assert _registry is not None, "LLM registry not initialized"
    return _registry.get(agent_name)
