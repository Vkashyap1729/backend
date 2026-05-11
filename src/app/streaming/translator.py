"""Pure mapping: LangGraph astream_events → AG-UI event dicts.

All functions here are stateless and have no FastAPI / asyncpg dependency.
Ensures every event is safely translated with graceful error handling.
"""

import json
from typing import Any
from uuid import uuid4

from app.logging import get_logger

log = get_logger(__name__)


def run_started(thread_id: str, run_id: str) -> dict:
    return {"type": "RUN_STARTED", "threadId": thread_id, "runId": run_id}


def run_finished(thread_id: str, run_id: str) -> dict:
    return {"type": "RUN_FINISHED", "threadId": thread_id, "runId": run_id}


def run_interrupted(thread_id: str, run_id: str) -> dict:
    return {"type": "RUN_INTERRUPTED", "threadId": thread_id, "runId": run_id}


def run_error(code: str, message: str) -> dict:
    """Return an error event. Always includes a user-facing message."""
    return {
        "type": "RUN_ERROR",
        "code": code,
        "message": message,
    }


def text_message_start(message_id: str, role: str = "assistant") -> dict:
    return {"type": "TEXT_MESSAGE_START", "messageId": message_id, "role": role}


def text_message_content(message_id: str, delta: str) -> dict:
    return {"type": "TEXT_MESSAGE_CONTENT", "messageId": message_id, "delta": delta}


def text_message_end(message_id: str) -> dict:
    return {"type": "TEXT_MESSAGE_END", "messageId": message_id}


def tool_call_start(tool_call_id: str, tool_name: str) -> dict:
    return {"type": "TOOL_CALL_START", "toolCallId": tool_call_id, "toolName": tool_name}


def tool_call_args(tool_call_id: str, delta: str) -> dict:
    return {"type": "TOOL_CALL_ARGS", "toolCallId": tool_call_id, "delta": delta}


def tool_call_end(tool_call_id: str) -> dict:
    return {"type": "TOOL_CALL_END", "toolCallId": tool_call_id}


def tool_call_result(tool_call_id: str, content: Any) -> dict:
    return {
        "type": "TOOL_CALL_RESULT",
        "toolCallId": tool_call_id,
        "content": content if isinstance(content, str) else str(content),
    }


def custom_event(name: str, value: Any) -> dict:
    return {"type": "CUSTOM", "name": name, "value": value}


def state_delta(patch: list[dict]) -> dict:
    return {"type": "STATE_DELTA", "patch": patch}


# ---------------------------------------------------------------------------
# LangGraph event → AG-UI translation
# ---------------------------------------------------------------------------


# Nodes whose LLM output must NOT be streamed to the client (internal routing).
_INTERNAL_NODES = {"coordinator"}


def translate_lg_event(event: dict[str, Any]) -> list[dict]:
    """Translate one LangGraph streaming event into zero or more AG-UI events.
    
    Returns a list (possibly empty) of AG-UI events.
    Catches and logs translation errors to prevent a single bad event from
    breaking the entire stream.
    """
    try:
        kind = event.get("event", "")
        data = event.get("data", {})
        name = event.get("name", "")
        node = event.get("metadata", {}).get("langgraph_node", "")

        # Skip LLM events from internal routing nodes — their output is not user-facing.
        if node in _INTERNAL_NODES and kind in (
            "on_chat_model_start", "on_chat_model_stream", "on_chat_model_end"
        ):
            return []

        if kind == "on_chat_model_stream":
            chunk = data.get("chunk")
            if chunk is None:
                return []
            content = chunk.content
            if not content:
                return []
            msg_id = event.get("run_id", str(uuid4()))
            if isinstance(content, str):
                return [text_message_content(msg_id, content)]
            out = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    out.append(text_message_content(msg_id, block["text"]))
            return out

        if kind == "on_chat_model_start":
            msg_id = event.get("run_id", str(uuid4()))
            return [text_message_start(msg_id)]

        if kind == "on_chat_model_end":
            msg_id = event.get("run_id", str(uuid4()))
            return [text_message_end(msg_id)]

        if kind == "on_tool_start":
            tc_id = event.get("run_id", str(uuid4()))
            args = data.get("input", {})
            return [
                tool_call_start(tc_id, name),
                tool_call_args(tc_id, json.dumps(args)),
                tool_call_end(tc_id),
            ]

        if kind == "on_tool_end":
            tc_id = event.get("run_id", str(uuid4()))
            output = data.get("output")
            result_str = output.content if hasattr(output, "content") else str(output)
            return [tool_call_result(tc_id, result_str)]

        # Unknown event type; silently skip (don't spam logs)
        return []

    except Exception as e:
        log.error(f"translate_lg_event: error translating event: {e}", exc_info=False)
        # Return empty list to skip the problematic event; the stream continues
        return []
