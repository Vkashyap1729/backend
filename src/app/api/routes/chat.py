import json
from uuid import uuid4

from fastapi import APIRouter, Request
from langchain_core.messages import HumanMessage

from app.api.sse import sse_response
from app.logging import get_logger
from app.schemas.api import ChatRequest
from app.streaming.agui_emitter import emit_run
from app.streaming.translator import custom_event, run_error, run_interrupted, run_started
from app.tools.context import set_context

log = get_logger(__name__)
router = APIRouter()


async def _thread_interrupt_state(graph, config: dict):
    """Returns interrupt tasks if thread is paused at an approval, else None."""
    try:
        state = await graph.aget_state(config)
        if state and state.next:
            log.info("_thread_interrupt_state: thread is blocked with pending interrupts")
            return state
    except Exception as e:
        log.error(f"_thread_interrupt_state: error checking interrupt state: {e}")
    return None


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


async def _blocked_stream(thread_id: str, run_id: str, interrupt_state):
    """Stream that tells the client the thread is waiting for approval."""
    yield _sse(run_started(thread_id, run_id))
    for task in interrupt_state.tasks:
        for intr in task.interrupts:
            yield _sse(custom_event("approval_request", intr.value))
    yield _sse(run_interrupted(thread_id, run_id))


@router.post("/chat")
async def chat(body: ChatRequest, request: Request):
    """Start a new run of the agent graph with the user's message.
    
    Context (thread_id, run_id) is set immediately so it propagates through
    all async operations. If the thread is already blocked waiting for approval,
    this endpoint rejects new messages and re-emits the pending approval.
    """
    try:
        graph = request.app.state.graph
        run_id = str(uuid4())
        config = {"configurable": {"thread_id": body.thread_id}}

        log.info(f"chat: starting new run (thread_id={body.thread_id}, run_id={run_id})")

        # Set context early so it's available throughout the entire run
        set_context(body.thread_id, run_id, user=None)

        # If the thread is paused at an approval, reject new messages and re-emit
        # the pending approval_request so the client knows what to resume.
        interrupt_state = await _thread_interrupt_state(graph, config)
        if interrupt_state:
            log.warning(f"chat: thread {body.thread_id} is blocked; rejecting new message")
            return sse_response(_blocked_stream(body.thread_id, run_id, interrupt_state))

        # Validate input
        if not body.message or not body.message.strip():
            log.warning(f"chat: empty message received")
            return sse_response(_error_stream(body.thread_id, run_id, "INVALID_INPUT", "Message cannot be empty"))

        log.debug(f"chat: processing message: {body.message[:100]}...")

        return sse_response(
            emit_run(
                graph=graph,
                input_data={"messages": [HumanMessage(content=body.message)], "is_initial": True, "last_error": None},
                config=config,
                thread_id=body.thread_id,
                run_id=run_id,
            )
        )
    except Exception as e:
        log.error(f"chat: unexpected error: {e}", exc_info=True)
        return sse_response(
            _error_stream(
                body.thread_id if hasattr(body, "thread_id") else "unknown",
                str(uuid4()),
                "ENDPOINT_ERROR",
                str(e),
            )
        )


async def _error_stream(thread_id: str, run_id: str, error_code: str, error_msg: str):
    """Helper to stream error responses. Always emits RUN_FINISHED so the client doesn't hang."""
    from app.streaming.translator import run_finished

    yield _sse(run_started(thread_id, run_id))
    yield _sse(run_error(error_code, error_msg))
    yield _sse(run_finished(thread_id, run_id))
