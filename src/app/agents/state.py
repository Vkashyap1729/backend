from typing import Annotated, Any

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    # Route is the target agent name (e.g. "skill_agent") or "unavailable".
    # Adding a new agent = register it in graph.py AGENT_REGISTRY; no other change needed.
    route: str | None
    approval: dict[str, Any] | None
    # Track if this is the initial message (used to gate certain validations)
    is_initial: bool
    # Track any errors that occurred during processing
    last_error: str | None
