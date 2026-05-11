"""HTTP tool adapter — wraps a remote endpoint as a LangChain BaseTool.

v1: not used (all tools are local). Placeholder for future remote tools.
"""

import importlib
import os
from typing import Any, Type

import httpx
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel
from tenacity import retry, stop_after_attempt, wait_exponential


def _import(dotted: str) -> Any:
    module_path, attr = dotted.rsplit(":", 1)
    return getattr(importlib.import_module(module_path), attr)


def _resolve_auth(auth_spec: str | None) -> dict[str, str]:
    if not auth_spec:
        return {}
    kind, env_var = auth_spec.split(":", 1)
    token = os.environ.get(env_var, "")
    if kind == "bearer":
        return {"Authorization": f"Bearer {token}"}
    return {}


def build_http_tool(
    name: str,
    description: str,
    args_schema_ref: str,
    base_url: str,
    method: str = "POST",
    path: str = "/",
    auth: str | None = None,
    timeout_s: float = 10.0,
) -> BaseTool:
    schema_cls: Type[BaseModel] = _import(args_schema_ref)
    headers = _resolve_auth(auth)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=4))
    async def _call(**kwargs: Any) -> Any:
        async with httpx.AsyncClient(base_url=base_url, timeout=timeout_s) as client:
            resp = await client.request(method, path, json=kwargs, headers=headers)
            resp.raise_for_status()
            return resp.json()

    return StructuredTool.from_function(
        coroutine=_call,
        name=name,
        description=description,
        args_schema=schema_cls,
    )
