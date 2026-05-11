# Deccan AI Backend - Context & Flow Fixes

## Overview
Fixed critical issues with context propagation, flow handling, and error management. The system now provides graceful error handling and ensures every user message gets a conversational response.

---

## Critical Issues Fixed

### 1. **Context Propagation** ✅
**Problem:** Context variables (`current_thread_id`, `current_run_id`) were set too late and not properly propagated through async operations.

**Fixes:**
- **[tools/context.py](src/app/tools/context.py)** - Enhanced with:
  - Added `current_run_id` tracking
  - Added `set_context()` helper to set all context vars atomically at API entry point
  - Added `get_context()` helper for debugging

- **[api/routes/chat.py](src/app/api/routes/chat.py)** - Context now set immediately:
  ```python
  set_context(body.thread_id, run_id, user=None)  # Set BEFORE graph execution
  ```

- **[api/routes/resume.py](src/app/api/routes/resume.py)** - Same early context setup

**Result:** Context variables are now available throughout the entire graph execution and all nested async operations.

---

### 2. **Error Handling & Graceful Degradation** ✅
**Problem:** Errors were caught and logged but not communicated to the user; exceptions could crash the stream.

**Fixes in Agent Nodes:**

- **[agents/coordinator.py](src/app/agents/coordinator.py)**
  - Wraps LLM call in try-except
  - Returns `{"route": "unavailable"}` on JSON parse error instead of raising
  - Adds user-facing `_COORDINATOR_ERROR_MSG` to conversation on critical error
  - All paths return a dict (never raises)

- **[agents/skill_agent.py](src/app/agents/skill_agent.py)**
  - Wraps entire node in try-except
  - On error, returns AIMessage with `_SKILL_AGENT_ERROR_MSG`
  - Never breaks the graph; error is reported to user

- **[agents/review.py](src/app/agents/review.py)**
  - Enhanced logging at every decision point
  - Catches exceptions and returns empty dict with `last_error` field
  - Handles edge cases (no AI message, unknown decisions)

**Fixes in Streaming Layer:**

- **[streaming/agui_emitter.py](src/app/streaming/agui_emitter.py)**
  - Event translation errors don't crash the stream; logged and continued
  - Graph execution errors result in user-facing `RUN_ERROR` event
  - State check errors handled separately with user-friendly message
  - Guarantees RUN_FINISHED or RUN_INTERRUPTED is always sent

- **[streaming/translator.py](src/app/streaming/translator.py)**
  - Wrapped `translate_lg_event()` in try-except
  - Returns empty list on error instead of raising
  - Safe handling of malformed LangGraph events

**Fixes in API Routes:**

- **[api/routes/chat.py](src/app/api/routes/chat.py)**
  - Input validation (empty message rejected with INVALID_INPUT error)
  - Interrupt state check catches exceptions without breaking
  - Top-level try-except catches unexpected endpoint errors
  - Helper functions handle error streaming correctly

- **[api/routes/resume.py](src/app/api/routes/resume.py)**
  - Validates `approval_id` before sending to graph
  - Catches exceptions at endpoint level
  - Returns error streams with proper error codes

---

### 3. **Conversational Responses** ✅
**Problem:** Users didn't get feedback for every message; some paths produced no output.

**Fixes:**

Every endpoint now guarantees:
1. **RUN_STARTED** event (always first)
2. **Agent messages/tool events** (from graph execution)
3. **RUN_FINISHED or RUN_INTERRUPTED** (always last)
4. **Error messages** (when something goes wrong) - user sees friendly text

Example flow for "List skills":
```
RUN_STARTED
  → TEXT_MESSAGE_START (coordinator routing)
  → TEXT_MESSAGE_END (routing complete)
  → TEXT_MESSAGE_START (skill_agent response)
  → TEXT_MESSAGE_CONTENT (streaming "Here are the skills...")
  → TEXT_MESSAGE_END
RUN_FINISHED
```

Example flow for error:
```
RUN_STARTED
  → RUN_ERROR "GRAPH_EXECUTION_ERROR" "The agent encountered an error..."
RUN_FINISHED
```

---

### 4. **Graph Flow & Routing** ✅
**Problem:** Routing logic was unclear; unavailable node didn't properly integrate into the flow.

**Fixes in [agents/graph.py](src/app/agents/graph.py):**

- Added comprehensive logging at every graph construction step
- Documented flow clearly:
  ```
  START → coordinator 
    → skill_agent (if route="skill_agent")
    → unavailable (if route="unavailable" or invalid)
    → END
  ```

- Fixed conditional edges with proper fallback handling:
  - `_should_continue`: Routes to review if tool_calls exist, else END
  - `_after_review`: Routes to tool execution or re-invokes agent, else END
  - Default returns ensure no hanging states

**Fixes in [agents/coordinator.py](src/app/agents/coordinator.py):**

- `unavailable_node` now properly checks if error message already added (avoids duplication)
- `route_edge` validates route against registered agents
- All paths lead to valid destinations

---

### 5. **State Management** ✅
**Problem:** State was missing fields to track errors and initialization.

**Fixes in [agents/state.py](src/app/agents/state.py):**

Added to AgentState:
```python
is_initial: bool          # Track if this is the initial message
last_error: str | None    # Track errors during processing
```

These fields support:
- Conditional logic in routing (can check if first message)
- Error context propagation
- Better debugging/logging

---

### 6. **Logging Throughout** ✅
**Problem:** Limited visibility into what was happening at each stage.

**Fixes:**

Added logging at critical points:
- **Context setup:** `set_context(thread_id, run_id)`
- **Request entry:** `chat: starting new run`
- **Routing decisions:** `route_edge: X -> Y`
- **Tool review:** `review_tools_node: {n} approved, {m} rejected`
- **Errors:** All exceptions logged with `exc_info=True`
- **State transitions:** `skill_agent_node: got response with {n} tool calls`

Logs use structured logging (via structlog) for easy parsing/aggregation.

---

## File-by-File Summary

| File | Changes |
|------|---------|
| [tools/context.py](src/app/tools/context.py) | ✅ Enhanced context vars + helpers |
| [agents/state.py](src/app/agents/state.py) | ✅ Added `is_initial`, `last_error` fields |
| [agents/coordinator.py](src/app/agents/coordinator.py) | ✅ Error handling, logging, graceful routing |
| [agents/skill_agent.py](src/app/agents/skill_agent.py) | ✅ Try-except wrapper, error messages |
| [agents/review.py](src/app/agents/review.py) | ✅ Enhanced logging, error handling |
| [agents/graph.py](src/app/agents/graph.py) | ✅ Logging, clear documentation |
| [api/routes/chat.py](src/app/api/routes/chat.py) | ✅ Early context, validation, error streams |
| [api/routes/resume.py](src/app/api/routes/resume.py) | ✅ Context setup, validation, error handling |
| [streaming/agui_emitter.py](src/app/streaming/agui_emitter.py) | ✅ Robust error handling, guaranteed terminal events |
| [streaming/translator.py](src/app/streaming/translator.py) | ✅ Safe event translation, error resilience |

---

## Testing Checklist

### Happy Path
- [ ] User sends skill search message
  - Should see: routing message → skill list response
- [ ] User requests to create skill with approval
  - Should see: routing → approval request → tool execution
- [ ] User approves tool
  - Should see: continuation → success response
- [ ] User rejects tool
  - Should see: rejection message → agent re-prompts

### Error Cases
- [ ] Send empty message
  - Should see: `RUN_ERROR` with code `INVALID_INPUT`
- [ ] Ask for unsupported service
  - Should see: unavailable message (no extra LLM call)
- [ ] LLM times out
  - Should see: `RUN_ERROR` with user-friendly message
- [ ] Try to resume with invalid approval_id
  - Should see: `RUN_ERROR` with code `INVALID_INPUT`
- [ ] Thread blocked on approval, send new message
  - Should see: re-emission of pending approval (not new run)

### Context/Logging
- [ ] Check logs show thread_id and run_id throughout execution
- [ ] Verify context vars available in nested tool calls
- [ ] Confirm error messages logged with stack traces

---

## Key Improvements

1. **Robustness:** No unhandled exceptions escape to the client
2. **UX:** Every message gets a response (success or error)
3. **Debuggability:** Comprehensive logging at each stage
4. **Clarity:** Flow is documented and follows consistent patterns
5. **Resilience:** Single event translation failure doesn't crash stream
6. **Compliance:** Always sends RUN_FINISHED/RUN_INTERRUPTED per AG-UI spec

---

## Next Steps

1. **Integration Testing:** Run manual smoke tests (see CLAUDE.md for examples)
2. **Frontend Validation:** Verify React client handles error events correctly
3. **Load Testing:** Test behavior under concurrent requests to same thread
4. **Monitoring:** Set up log aggregation to track error patterns
5. **Documentation:** Update API docs with error codes and response formats
