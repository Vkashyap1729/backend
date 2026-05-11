"""Assemble the LangGraph StateGraph.

Multi-agent design:
  - AGENT_REGISTRY maps agent node name → builder function.
  - Adding a new agent = add one entry to AGENT_REGISTRY + update coordinator prompt.
  - Unknown routes → "unavailable" node (static message, zero LLM tokens).

Each agent gets its own ToolNode and review_tools cycle. The naming convention is:
  <agent_name>              → agent LLM node
  <agent_name>_review       → HITL interrupt node
  <agent_name>_tools        → ToolNode

Error handling:
  - All agent nodes catch exceptions and add error messages to the conversation
  - All conditional edges have default fallbacks
  - The coordinator provides a user-facing error message if routing fails
"""

import functools
from typing import Callable

from langchain_core.messages import AIMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode

from app.agents.coordinator import coordinator_node, route_edge, unavailable_node
from app.agents.review import review_tools_node
from app.agents.skill_agent import skill_agent_node
from app.agents.state import AgentState
from app.logging import get_logger
from app.tools.registry import get_tool_registry

log = get_logger(__name__)


def _build_skill_agent(builder: StateGraph, registry) -> None:
    """Wire skill_agent + review + tools cycle into the graph.
    
    Flow:
      skill_agent → _should_continue → (skill_agent_review | END)
      skill_agent_review → _after_review → (skill_agent_tools | skill_agent | END)
      skill_agent_tools → skill_agent
    
    If review rejects or errors, the tool is not executed. If the agent produces
    no tool calls, we go directly to END.
    """
    tools = registry.for_agent("skill_agent")
    tool_node = ToolNode(tools)
    agent_node = functools.partial(skill_agent_node, tools=tools)

    builder.add_node("skill_agent", agent_node)
    builder.add_node("skill_agent_review", review_tools_node)
    builder.add_node("skill_agent_tools", tool_node)

    def _should_continue(state: AgentState) -> str:
        """After skill_agent, check if there are tool calls.
        
        ALWAYS returns a valid destination (never None or invalid value).
        """
        try:
            for m in reversed(state["messages"]):
                if isinstance(m, AIMessage):
                    if m.tool_calls:
                        log.debug("_should_continue: found tool calls, routing to review")
                        return "skill_agent_review"
                    else:
                        log.debug("_should_continue: no tool calls, ending")
                        return END
            log.debug("_should_continue: no AI message found, ending")
            return END
        except Exception as e:
            log.error(f"_should_continue: error in edge function: {e}", exc_info=True)
            return END  # Fallback: always return valid destination

    def _after_review(state: AgentState) -> str:
        """After review, check what we should do next.
        
        ALWAYS returns a valid destination (never None or invalid value).
        """
        try:
            for m in reversed(state["messages"]):
                if isinstance(m, AIMessage):
                    if m.tool_calls:
                        log.debug("_after_review: approved tool calls, routing to tools")
                        return "skill_agent_tools"
                    else:
                        # No tool calls after review (user rejected or edited)
                        # Let the agent process again to generate a response
                        log.debug("_after_review: no remaining tool calls, re-invoking agent")
                        return "skill_agent"
            log.debug("_after_review: no AI message found, re-invoking agent")
            return "skill_agent"
        except Exception as e:
            log.error(f"_after_review: error in edge function: {e}", exc_info=True)
            return "skill_agent"  # Fallback: always return valid destination
        log.debug("_after_review: no AI message found, re-invoking agent")
        return "skill_agent"

    builder.add_conditional_edges("skill_agent", _should_continue)
    builder.add_conditional_edges("skill_agent_review", _after_review)
    builder.add_edge("skill_agent_tools", "skill_agent")


# ---------------------------------------------------------------------------
# Registry: agent_name → builder function
# To add a new agent: add one entry here and update coordinator.md
# ---------------------------------------------------------------------------
AGENT_REGISTRY: dict[str, Callable] = {
    "skill_agent": _build_skill_agent,
    # "hr_agent": _build_hr_agent,
    # "finance_agent": _build_finance_agent,
}


def build_graph(checkpointer: BaseCheckpointSaver):
    """Build the full state graph.
    
    Structure:
      START → coordinator → (skill_agent | unavailable) → END
    
    Each agent's sub-graph is self-contained with internal routing.
    """
    registry = get_tool_registry()
    registered = set(AGENT_REGISTRY.keys())

    builder = StateGraph(AgentState)
    builder.add_node("coordinator", coordinator_node)
    builder.add_node("unavailable", unavailable_node)
    builder.add_edge("unavailable", END)

    log.info(f"build_graph: building with registered agents: {registered}")

    # Wire each registered agent subgraph.
    # Each builder wires its own internal edges including the END transitions.
    for agent_name, agent_builder in AGENT_REGISTRY.items():
        log.debug(f"build_graph: wiring agent '{agent_name}'")
        agent_builder(builder, registry)

    # Coordinator routes to agent nodes or "unavailable"
    route_map = {name: name for name in registered}
    route_map["unavailable"] = "unavailable"

    log.debug(f"build_graph: route_map = {route_map}")

    builder.add_edge(START, "coordinator")
    builder.add_conditional_edges(
        "coordinator",
        functools.partial(route_edge, registered_agents=registered),
        route_map,
    )

    log.info("build_graph: graph compilation starting")
    compiled = builder.compile(checkpointer=checkpointer)
    log.info("build_graph: graph compiled successfully")

    return compiled
