"""Skill agent node — processes user requests using skill taxonomy tools.

Message windowing:
  The full conversation history can grow unbounded (tool calls, tool results,
  multi-turn dialogue). Sending everything to the LLM on every invocation will
  eventually exceed the token window, causing timeouts or silent failures.

  We trim to the last MAX_CONTEXT_MESSAGES messages, taking care to preserve
  tool_call / tool_result pairs (an AIMessage with tool_calls must be followed
  by all its corresponding ToolMessages).
"""

from pathlib import Path

from langchain_core.messages import AIMessage, SystemMessage

from app.agents.state import AgentState
from app.logging import get_logger
from app.models.llm_registry import get_llm

log = get_logger(__name__)

_PROMPT_PATH = Path(__file__).parent / "prompts" / "skill_agent.md"

# Maximum number of conversation messages to send to the LLM (excluding system prompt).
# 20 messages ≈ 10 conversational turns (user + assistant), plus tool call/result pairs.
MAX_CONTEXT_MESSAGES = 20

_SKILL_AGENT_ERROR_MSG = (
    "I encountered an error while processing your skill request. "
    "Please try again or rephrase your request."
)


def _trim_messages(messages: list, max_messages: int = MAX_CONTEXT_MESSAGES) -> list:
    """Trim messages to last N, preserving tool_call / tool_result pair integrity.

    Rules:
      1. Keep the last `max_messages` messages.
      2. If the first message in the trimmed window is a ToolMessage, walk
         backwards to include the AIMessage that generated the tool call.
         This prevents the LLM from seeing orphaned tool results.
      3. Never split a tool_call (AIMessage) from its tool results (ToolMessages).
    """
    if len(messages) <= max_messages:
        return list(messages)

    trimmed = list(messages[-max_messages:])

    # Walk backwards to include the AIMessage that owns any leading ToolMessages
    first_idx = len(messages) - max_messages
    while first_idx > 0 and hasattr(trimmed[0], "type") and trimmed[0].type == "tool":
        first_idx -= 1
        trimmed.insert(0, messages[first_idx])

    return trimmed


async def skill_agent_node(state: AgentState, tools: list) -> dict:
    """Process the user request using available skill tools.

    Always returns a dict with 'messages' (never raises). Errors result in
    a user-facing error message added to the conversation.
    Includes timeout to prevent LLM calls from hanging forever.
    """
    import asyncio

    try:
        llm = get_llm("skill_agent").bind_tools(tools)
        # Read prompt on each call so edits to the .md file take effect without restart.
        system_prompt = _PROMPT_PATH.read_text()

        # Trim messages to prevent unbounded context growth
        trimmed = _trim_messages(state["messages"])

        msgs = [SystemMessage(content=system_prompt)] + trimmed

        log.debug(
            "skill_agent_node: processing",
            total_messages=len(state["messages"]),
            trimmed_to=len(trimmed),
        )

        # Timeout for LLM call to prevent hanging
        try:
            response = await asyncio.wait_for(
                llm.ainvoke(msgs),
                timeout=60,  # 60 second timeout for agent
            )
        except asyncio.TimeoutError:
            log.warning("skill_agent_node: LLM call timed out")
            return {
                "messages": [
                    AIMessage(
                        content="The request is taking too long to process. Please try again."
                    )
                ],
                "last_error": "LLM call timed out",
            }

        log.debug(
            "skill_agent_node: got response",
            tool_calls=len(response.tool_calls or []),
        )

        return {"messages": [response]}

    except asyncio.TimeoutError:
        log.warning("skill_agent_node: operation timed out")
        return {
            "messages": [AIMessage(content="Request timeout. Please try again.")],
            "last_error": "Operation timed out",
        }
    except Exception as e:
        log.error(f"skill_agent_node: unexpected error: {e}", exc_info=True)
        return {
            "messages": [AIMessage(content=_SKILL_AGENT_ERROR_MSG)],
            "last_error": str(e),
        }
