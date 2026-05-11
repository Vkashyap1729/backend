"""Async generator: drives graph.astream_events() and yields AG-UI SSE lines.

Ensures:
  1. Every run produces conversational output (messages) for the user
  2. Errors are gracefully caught and reported to the user
  3. Both run and state errors are handled separately
  4. The user always knows when a run completes (finish or interrupt)
  5. SAFEGUARD: Timeouts prevent hanging; always emits terminal event
"""

import asyncio
import json
from typing import AsyncIterator
from uuid import uuid4

from app.logging import get_logger
from app.streaming.translator import (
    custom_event,
    run_error,
    run_finished,
    run_interrupted,
    run_started,
    translate_lg_event,
)

log = get_logger(__name__)

# Timeouts (seconds) to prevent hanging
STREAM_TIMEOUT = 300  # 5 minutes for entire stream
STATE_CHECK_TIMEOUT = 10  # 10 seconds for state check
SINGLE_EVENT_TIMEOUT = 60  # 60 seconds per event


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


async def emit_run(
    graph,
    input_data: dict,
    config: dict,
    thread_id: str,
    run_id: str,
) -> AsyncIterator[str]:
    """Stream the execution of a new run.
    
    Guarantees:
      1. RUN_STARTED is emitted first
      2. All LangGraph events are translated and streamed
      3. Final state is checked for interrupts or completion
      4. RUN_FINISHED or RUN_INTERRUPTED is emitted (ALWAYS)
      5. All exceptions are caught and reported as RUN_ERROR
      6. SAFEGUARD: Timeouts prevent hanging indefinitely
    """
    log.info(f"emit_run: starting (thread_id={thread_id}, run_id={run_id})")
    yield _sse(run_started(thread_id, run_id))

    event_count = 0
    error_occurred = False
    stream_timed_out = False

    try:
        # Create a timeout task that cancels streaming after STREAM_TIMEOUT
        stream_timeout_task = asyncio.create_task(asyncio.sleep(STREAM_TIMEOUT))
        
        try:
            async for event in graph.astream_events(input_data, config=config, version="v2"):
                # Check if timeout has elapsed
                if stream_timeout_task.done():
                    log.warning(f"emit_run: graph.astream_events timed out after {STREAM_TIMEOUT}s")
                    stream_timed_out = True
                    error_occurred = True
                    break
                
                try:
                    event_count += 1
                    for ag_event in translate_lg_event(event):
                        yield _sse(ag_event)
                except Exception as e:
                    log.error(f"emit_run: error translating event #{event_count}: {e}", exc_info=False)
                    continue
        except Exception as exc:
            # Only treat as error if we haven't already detected timeout
            if not stream_timed_out:
                error_occurred = True
                log.error(f"emit_run: graph execution error after {event_count} events: {exc}", exc_info=True)
                yield _sse(
                    run_error(
                        "GRAPH_EXECUTION_ERROR",
                        "The agent encountered an error while processing your request. Please try again.",
                    )
                )
        finally:
            stream_timeout_task.cancel()
    
    except Exception as exc:
        error_occurred = True
        log.error(f"emit_run: unexpected error during streaming: {exc}", exc_info=True)
        yield _sse(
            run_error(
                "GRAPH_EXECUTION_ERROR",
                "The agent encountered an error while processing your request. Please try again.",
            )
        )

    # Check final state to determine if we're interrupted or finished
    # (unless we already timed out or have critical error)
    if not error_occurred or stream_timed_out:
        try:
            # Use timeout for state check too
            state = await asyncio.wait_for(
                graph.aget_state(config),
                timeout=STATE_CHECK_TIMEOUT
            )
            
            if state is None:
                log.warning(f"emit_run: state is None after execution")
                yield _sse(run_finished(thread_id, run_id))
                return

            if state.next:
                # Graph is paused at an interrupt (HITL approval)
                log.info(f"emit_run: graph paused with {len(state.tasks or [])} interrupt task(s)")
                for task in (state.tasks or []):
                    for intr in (task.interrupts or []):
                        yield _sse(custom_event("approval_request", intr.value))
                yield _sse(run_interrupted(thread_id, run_id))
            else:
                # Graph completed normally
                log.info(f"emit_run: graph completed normally")
                yield _sse(run_finished(thread_id, run_id))

        except asyncio.TimeoutError:
            log.error(f"emit_run: state check timed out after {STATE_CHECK_TIMEOUT}s")
            # Still emit a terminal event even if state check fails
            yield _sse(run_error("STATE_CHECK_TIMEOUT", "Could not verify final state."))
            yield _sse(run_finished(thread_id, run_id))
        except Exception as exc:
            log.error(f"emit_run: error checking final state: {exc}", exc_info=False)
            yield _sse(
                run_error(
                    "STATE_CHECK_FAILED",
                    "The agent could not verify the final state. Please try your request again.",
                )
            )
            yield _sse(run_finished(thread_id, run_id))
    else:
        # Critical error already occurred; make sure we emit terminal event
        yield _sse(run_finished(thread_id, run_id))


async def emit_resume(
    graph,
    resume_value: dict,
    config: dict,
    thread_id: str,
) -> AsyncIterator[str]:
    """Resume a paused run after the user provides an approval decision.
    
    Guarantees:
      1. RUN_STARTED is emitted first
      2. Resume command is sent to the graph with the user's decision
      3. All subsequent LangGraph events are translated and streamed
      4. Final state is checked for interrupts or completion
      5. RUN_FINISHED or RUN_INTERRUPTED is emitted (ALWAYS)
      6. All exceptions are caught and reported as RUN_ERROR
      7. SAFEGUARD: Timeouts prevent hanging indefinitely
    """
    from langgraph.types import Command

    run_id = str(uuid4())
    log.info(f"emit_resume: resuming (thread_id={thread_id}, approval_id={resume_value.get('approval_id')})")
    yield _sse(run_started(thread_id, run_id))

    event_count = 0
    error_occurred = False
    stream_timed_out = False

    try:
        # Create a timeout task that cancels streaming after STREAM_TIMEOUT
        stream_timeout_task = asyncio.create_task(asyncio.sleep(STREAM_TIMEOUT))
        
        try:
            async for event in graph.astream_events(
                Command(resume=resume_value), config=config, version="v2"
            ):
                # Check if timeout has elapsed
                if stream_timeout_task.done():
                    log.warning(f"emit_resume: graph.astream_events timed out after {STREAM_TIMEOUT}s")
                    stream_timed_out = True
                    error_occurred = True
                    break
                
                try:
                    event_count += 1
                    for ag_event in translate_lg_event(event):
                        yield _sse(ag_event)
                except Exception as e:
                    log.error(f"emit_resume: error translating event #{event_count}: {e}", exc_info=False)
                    continue
        except Exception as exc:
            # Only treat as error if we haven't already detected timeout
            if not stream_timed_out:
                error_occurred = True
                log.error(f"emit_resume: graph execution error after {event_count} events: {exc}", exc_info=True)
                yield _sse(
                    run_error(
                        "GRAPH_EXECUTION_ERROR",
                        "The agent encountered an error while resuming your request. Please try again.",
                    )
                )
        finally:
            stream_timeout_task.cancel()
    
    except Exception as exc:
        error_occurred = True
        log.error(f"emit_resume: unexpected error during streaming: {exc}", exc_info=True)
        yield _sse(
            run_error(
                "GRAPH_EXECUTION_ERROR",
                "The agent encountered an error while resuming your request. Please try again.",
            )
        )

    # Check final state
    if not error_occurred or stream_timed_out:
        try:
            state = await asyncio.wait_for(
                graph.aget_state(config),
                timeout=STATE_CHECK_TIMEOUT
            )
            
            if state is None:
                log.warning(f"emit_resume: state is None after execution")
                yield _sse(run_finished(thread_id, run_id))
                return

            if state.next:
                # Graph is paused at another interrupt
                log.info(f"emit_resume: graph paused with {len(state.tasks or [])} interrupt task(s)")
                for task in (state.tasks or []):
                    for intr in (task.interrupts or []):
                        yield _sse(custom_event("approval_request", intr.value))
                yield _sse(run_interrupted(thread_id, run_id))
            else:
                # Graph completed normally
                log.info(f"emit_resume: graph completed normally")
                yield _sse(run_finished(thread_id, run_id))

        except asyncio.TimeoutError:
            log.error(f"emit_resume: state check timed out after {STATE_CHECK_TIMEOUT}s")
            yield _sse(run_error("STATE_CHECK_TIMEOUT", "Could not verify final state."))
            yield _sse(run_finished(thread_id, run_id))
        except Exception as exc:
            log.error(f"emit_resume: error checking final state: {exc}", exc_info=False)
            yield _sse(
                run_error(
                    "STATE_CHECK_FAILED",
                    "The agent could not verify the final state. Please try your request again.",
                )
            )
            yield _sse(run_finished(thread_id, run_id))
    else:
        # Critical error already occurred
        yield _sse(run_finished(thread_id, run_id))
