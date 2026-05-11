from pathlib import Path

from langchain_core.messages import AIMessage, SystemMessage

from app.agents.state import AgentState
from app.logging import get_logger
from app.models.llm_registry import get_llm

log = get_logger(__name__)

_PROMPT_PATH = Path(__file__).parent / "prompts" / "skill_agent.md"

_SKILL_AGENT_ERROR_MSG = (
    "I encountered an error while processing your skill request. "
    "Please try again or rephrase your request."
)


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
        msgs = [SystemMessage(content=system_prompt)] + state["messages"]
        
        log.debug(f"skill_agent_node: processing with {len(msgs)} messages")
        
        # Timeout for LLM call to prevent hanging
        try:
            response = await asyncio.wait_for(
                llm.ainvoke(msgs),
                timeout=60  # 60 second timeout for agent
            )
        except asyncio.TimeoutError:
            log.warning(f"skill_agent_node: LLM call timed out")
            return {
                "messages": [AIMessage(content="The agent is taking too long to process your request. Please try again.")],
                "last_error": "LLM call timed out",
            }
        
        log.debug(f"skill_agent_node: got response with {len(response.tool_calls or [])} tool calls")
        
        return {"messages": [response]}
    except asyncio.TimeoutError:
        log.warning(f"skill_agent_node: operation timed out")
        return {
            "messages": [AIMessage(content="Request timeout. Please try again.")],
            "last_error": "Operation timed out",
        }
    except Exception as e:
        log.error(f"skill_agent_node: unexpected error: {e}", exc_info=True)
        # Add an error message to the conversation so the user sees it
        return {
            "messages": [AIMessage(content=_SKILL_AGENT_ERROR_MSG)],
            "last_error": str(e),
        }
