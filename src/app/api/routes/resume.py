from fastapi import APIRouter, Request
from uuid import uuid4

from app.api.sse import sse_response
from app.logging import get_logger
from app.schemas.api import ResumeRequest
from app.streaming.agui_emitter import emit_resume
from app.tools.context import set_context

log = get_logger(__name__)
router = APIRouter()


@router.post("/chat/{thread_id}/resume")
async def resume(thread_id: str, body: ResumeRequest, request: Request):
    """Resume a paused run after the user approves/rejects/edits a tool call.
    
    Context (thread_id, run_id) is set immediately so it propagates through
    all async operations.
    """
    try:
        graph = request.app.state.graph
        run_id = str(uuid4())
        config = {"configurable": {"thread_id": thread_id}}

        log.info(f"resume: resuming thread {thread_id} (run_id={run_id}, approval_id={body.approval_id})")

        # Set context early so it's available throughout the entire run
        set_context(thread_id, run_id, user=None)

        # Validate approval_id
        if not body.approval_id or not body.approval_id.strip():
            log.error(f"resume: missing or empty approval_id")
            return sse_response(
                _error_stream(thread_id, run_id, "INVALID_INPUT", "approval_id is required")
            )

        resume_value = {
            "approval_id": body.approval_id,
            "decision": body.decision,
            "edited_args": body.edited_args,
            "reason": body.reason,
        }

        log.debug(f"resume: decision={body.decision}, has_edited_args={body.edited_args is not None}")

        return sse_response(
            emit_resume(
                graph=graph,
                resume_value=resume_value,
                config=config,
                thread_id=thread_id,
            )
        )
    except Exception as e:
        log.error(f"resume: unexpected error: {e}", exc_info=True)
        return sse_response(
            _error_stream(thread_id, str(uuid4()), "ENDPOINT_ERROR", str(e))
        )


async def _error_stream(thread_id: str, run_id: str, error_code: str, error_msg: str):
    """Helper to stream error responses. Always emits RUN_FINISHED so the client doesn't hang."""
    import json

    def _sse(data: dict) -> str:
        return f"data: {json.dumps(data)}\n\n"

    from app.streaming.translator import run_error, run_finished, run_started

    yield _sse(run_started(thread_id, run_id))
    yield _sse(run_error(error_code, error_msg))
    yield _sse(run_finished(thread_id, run_id))
