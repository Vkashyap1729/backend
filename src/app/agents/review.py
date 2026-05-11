"""HITL interrupt node.

Processes pending tool calls: read-only tools pass through; write tools
interrupt for user approval. Only one write tool call is processed per
invocation (LLM prompt enforces this).

CRITICAL: The `interrupt()` function works by raising a `GraphInterrupt`
exception that LangGraph catches to pause the graph. Our error handling
MUST NOT catch this exception — it must propagate to the framework.
"""

from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.errors import GraphInterrupt
from langgraph.types import interrupt

from app.agents.state import AgentState
from app.logging import get_logger
from app.tools.registry import get_tool_registry

log = get_logger(__name__)


async def review_tools_node(state: AgentState) -> dict:
    """Review pending tool calls and interrupt for human approval on writes.

    Read-only tools pass through immediately. Write tools trigger an interrupt
    that pauses the graph until the client resumes with an approval decision.

    IMPORTANT: GraphInterrupt exceptions are re-raised so LangGraph can
    properly pause the graph. Only non-interrupt exceptions are caught.
    """
    try:
        registry = get_tool_registry()

        last_ai: AIMessage | None = None
        for m in reversed(state["messages"]):
            if isinstance(m, AIMessage) and m.tool_calls:
                last_ai = m
                break

        if last_ai is None:
            log.debug("review_tools_node: no tool calls to review")
            return {}

        log.info(f"review_tools_node: reviewing {len(last_ai.tool_calls)} tool call(s)")

        approved_calls = []
        extra_messages: list[ToolMessage] = []

        for tc in last_ai.tool_calls:
            tool_name = tc.get("name", "unknown")
            requires_approval = registry.requires_approval(tool_name)

            log.debug(f"review_tools_node: {tool_name} (requires_approval={requires_approval})")

            if not requires_approval:
                # Read-only tools skip the interrupt
                approved_calls.append(tc)
                continue

            # Write tools: interrupt for user approval
            tool = registry.get(tool_name)
            schema = tool.args_schema.model_json_schema() if tool.args_schema else {}

            approval_id = f"ap_{uuid4().hex[:12]}"
            log.info(f"review_tools_node: interrupting for approval on {tool_name} (approval_id={approval_id})")

            decision: dict = interrupt(
                {
                    "approval_id": approval_id,
                    "tool_call_id": tc["id"],
                    "tool_name": tool_name,
                    "proposed_args": tc["args"],
                    "json_schema": schema,
                    "ui_hints": {
                        "title": f"Approve: {tool_name.replace('_', ' ').title()}",
                        "submit_label": "Approve",
                    },
                }
            )

            match decision.get("decision"):
                case "approve":
                    log.info(f"review_tools_node: user approved {tool_name}")
                    approved_calls.append(tc)
                case "edit":
                    log.info(f"review_tools_node: user edited args for {tool_name}")
                    approved_calls.append({**tc, "args": decision.get("edited_args", tc["args"])})
                case "reject":
                    log.info(f"review_tools_node: user rejected {tool_name}")
                    reason = decision.get("reason", "user rejected this action")
                    extra_messages.append(
                        ToolMessage(
                            content=f"Rejected: {reason}",
                            tool_call_id=tc["id"],
                            name=tool_name,
                        )
                    )
                case _:
                    log.warning(f"review_tools_node: unknown decision {decision.get('decision')}")
                    reason = "invalid decision"
                    extra_messages.append(
                        ToolMessage(
                            content=f"Rejected: {reason}",
                            tool_call_id=tc["id"],
                            name=tool_name,
                        )
                    )

        # Same ID → add_messages reducer replaces the existing AIMessage in state
        new_ai = AIMessage(
            content=last_ai.content,
            tool_calls=approved_calls,
            id=last_ai.id,
        )
        log.debug(f"review_tools_node: returning with {len(approved_calls)} approved calls")
        return {"messages": [new_ai, *extra_messages]}

    except GraphInterrupt:
        # CRITICAL: Let LangGraph handle the interrupt — do NOT catch this.
        # This is how the graph pauses for human approval.
        raise
    except Exception as e:
        log.error(f"review_tools_node: unexpected error: {e}", exc_info=True)
        return {"last_error": str(e)}
