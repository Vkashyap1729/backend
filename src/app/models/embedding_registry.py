from pathlib import Path

import yaml
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings


class EmbeddingRegistry:
    def __init__(self, config_path: Path) -> None:
        with open(config_path) as f:
            self._cfg = yaml.safe_load(f)
        self._cache: dict[str, Embeddings] = {}

    def get(self, name: str = "default") -> Embeddings:
        if name in self._cache:
            return self._cache[name]

        emb_cfg = self._cfg.get("embeddings", {}).get(name, {})
        provider = emb_cfg.get("provider", "openai")
        model = emb_cfg.get("model", "text-embedding-3-small")
        emb = init_embeddings(f"{provider}:{model}")
        self._cache[name] = emb
        return emb


_registry: EmbeddingRegistry | None = None


def init_embedding_registry(config_path: Path) -> None:
    global _registry
    _registry = EmbeddingRegistry(config_path)


def get_embeddings(name: str = "default") -> Embeddings:
    assert _registry is not None, "Embedding registry not initialized"
    return _registry.get(name)
