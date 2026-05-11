"""Context variables for thread, user, and run tracking across async boundaries.

These variables are set at the entry point (API route) and propagated through
all async calls in the graph via LangGraph's context handling.
"""

from contextvars import ContextVar
from typing import Any

current_thread_id: ContextVar[str] = ContextVar("current_thread_id", default="")
current_user: ContextVar[dict[str, Any] | None] = ContextVar("current_user", default=None)
current_run_id: ContextVar[str] = ContextVar("current_run_id", default="")


def set_context(thread_id: str, run_id: str, user: dict[str, Any] | None = None) -> None:
    """Set all context variables at once (call at API entry point)."""
    current_thread_id.set(thread_id)
    current_run_id.set(run_id)
    if user is not None:
        current_user.set(user)


def get_context() -> dict[str, Any]:
    """Get current context as a dict for logging and debugging."""
    return {
        "thread_id": current_thread_id.get(""),
        "run_id": current_run_id.get(""),
        "user": current_user.get(None),
    }
