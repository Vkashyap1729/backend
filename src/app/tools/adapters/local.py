import asyncio
import importlib
from typing import Any, Type

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel


def _import(dotted: str) -> Any:
    module_path, attr = dotted.rsplit(":", 1)
    mod = importlib.import_module(module_path)
    return getattr(mod, attr)


def build_local_tool(
    name: str,
    description: str,
    impl: str,
    args_schema_ref: str,
) -> BaseTool:
    func = _import(impl)
    schema_cls: Type[BaseModel] = _import(args_schema_ref)

    is_async = asyncio.iscoroutinefunction(func)

    return StructuredTool.from_function(
        func=None if is_async else func,
        coroutine=func if is_async else None,
        name=name,
        description=description,
        args_schema=schema_cls,
    )
