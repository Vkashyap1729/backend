"""Coordinator — classifies user intent and routes to the right agent.

Route values are agent node names registered in graph.py (e.g. "skill_agent").
For anything not handled by a registered agent, returns "unavailable" which
triggers a static response with NO extra LLM call — no tokens wasted.

Adding a new agent:
  1. Register the agent node in graph.py AGENT_REGISTRY
  2. Add its name and capability description to the coordinator prompt
  3. Add its model config to config/agents.yaml
  4. Add its tools to config/tools.yaml
"""

import json
from pathlib import Path

from langchain_core.messages import AIMessage, SystemMessage

from app.agents.state import AgentState
from app.logging import get_logger
from app.models.llm_registry import get_llm

log = get_logger(__name__)

_PROMPT_PATH = Path(__file__).parent / "prompts" / "coordinator.md"

_UNAVAILABLE_MSG = (
    "I'm sorry, but the service you're looking for is not available yet. "
    "Currently I can help you with skill taxonomy management — listing, searching, "
    "creating, and updating skills, categories, and proficiency levels. "
    "Is there anything in that area I can help you with?"
)

_COORDINATOR_ERROR_MSG = (
    "I encountered an error while understanding your request. "
    "Please try rephrasing your message. "
    "I can help with skill taxonomy management — listing, searching, "
    "creating, and updating skills, categories, and proficiency levels."
)


async def coordinator_node(state: AgentState) -> dict:
    """Route the user message to the appropriate agent.
    
    Always returns a dict with 'route' key (never raises). Errors gracefully
    fall back to 'unavailable' with a user-facing message.
    Includes timeout to prevent LLM calls from hanging forever.
    """
    import asyncio
    
    try:
        llm = get_llm("coordinator")
        # Only pass the most recent human message for routing — avoids sending
        # dangling tool_calls (from a prior interrupted run) to the LLM.
        last_human = next((m for m in reversed(state["messages"]) if m.type == "human"), None)
        routing_messages = [last_human] if last_human else state["messages"]
        
        if not routing_messages:
            log.warning("coordinator_node: no messages to route")
            return {"route": "unavailable", "last_error": "No messages found"}
        
        system_prompt = _PROMPT_PATH.read_text()

        # Timeout for LLM call to prevent hanging
        try:
            response = await asyncio.wait_for(
                llm.ainvoke([SystemMessage(content=system_prompt)] + routing_messages),
                timeout=30  # 30 second timeout for coordinator
            )
        except asyncio.TimeoutError:
            log.warning(f"coordinator_node: LLM call timed out")
            return {"route": "unavailable", "last_error": "Routing timeout"}

        try:
            data = json.loads(response.content)
            route = str(data.get("route", "unavailable"))
            log.info(f"coordinator_node: routed to '{route}'")
            return {"route": route}
        except (json.JSONDecodeError, AttributeError, TypeError) as e:
            log.warning(f"coordinator_node: failed to parse LLM response: {e}")
            return {"route": "unavailable", "last_error": f"Routing parse error: {str(e)}"}
            
    except Exception as e:
        log.error(f"coordinator_node: unexpected error: {e}", exc_info=True)
        # Add an error message to the conversation so the user sees it
        return {
            "route": "unavailable",
            "last_error": str(e),
            "messages": [AIMessage(content=_COORDINATOR_ERROR_MSG)],
        }


async def unavailable_node(state: AgentState) -> dict:
    """Static response — zero LLM tokens consumed.
    
    This is called when the coordinator routes to 'unavailable' (either because
    the user's request is out of scope or an error occurred).
    """
    try:
        # Check if we already added an error message in coordinator
        has_error_message = any(
            isinstance(m, AIMessage) and m.content == _COORDINATOR_ERROR_MSG
            for m in state.get("messages", [])
        )
        
        if has_error_message:
            # Already have an error message; don't duplicate
            return {}
        
        return {"messages": [AIMessage(content=_UNAVAILABLE_MSG)]}
    except Exception as e:
        log.error(f"unavailable_node: unexpected error: {e}", exc_info=True)
        return {"messages": [AIMessage(content=_UNAVAILABLE_MSG)]}


def route_edge(state: AgentState, registered_agents: set[str]) -> str:
    """Determine which node to route to based on the coordinator's decision.
    
    Falls back to 'unavailable' if the route is not registered.
    ALWAYS returns a valid node name (never None or invalid).
    """
    try:
        route = state.get("route") or "unavailable"
        final_route = route if route in registered_agents else "unavailable"
        log.debug(f"route_edge: {route} -> {final_route}")
        return final_route
    except Exception as e:
        log.error(f"route_edge: error in edge function: {e}", exc_info=True)
        return "unavailable"  # Fallback: always return valid destination
