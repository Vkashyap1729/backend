# System Architecture - Flow Diagrams

## 1. Chat Request Flow (Happy Path)

```
User sends message
    ↓
POST /chat
    ↓
set_context(thread_id, run_id) ← Context available everywhere now
    ↓
Check if thread blocked on approval
    ├─ YES → re-emit pending approval
    └─ NO → continue
    ↓
Validate message (not empty)
    ├─ Invalid → stream RUN_ERROR
    └─ Valid → proceed
    ↓
emit_run(graph) → Start LangGraph execution
    ├─ RUN_STARTED event
    ├─ COORDINATOR node
    │   ├─ Reads prompt from coordinator.md
    │   ├─ Calls LLM with last human message
    │   ├─ Parses route (skill_agent | unavailable)
    │   └─ Logs decision with context
    │
    ├─ Route decision
    │   ├─ If route=\"skill_agent\"
    │   │   ├─ SKILL_AGENT node (LLM + tools)
    │   │   ├─ Check for tool_calls
    │   │   │   ├─ YES → SKILL_AGENT_REVIEW
    │   │   │   │   ├─ Separate read-only from write tools
    │   │   │   │   ├─ Read-only → auto-approve
    │   │   │   │   ├─ Write → interrupt() for approval
    │   │   │   │   └─ SKILL_AGENT_TOOLS (execute approved)
    │   │   │   │       └─ Loop back to SKILL_AGENT
    │   │   │   └─ NO → END
    │   │   │
    │   ├─ If route=\"unavailable\"
    │   │   └─ UNAVAILABLE node (static message)
    │   │       └─ END
    │   │
    │   └─ If route invalid
    │       └─ UNAVAILABLE node + error message
    │           └─ END
    │
    ├─ Translate LangGraph events → AG-UI events
    │   ├─ on_chat_model_start → TEXT_MESSAGE_START
    │   ├─ on_chat_model_stream → TEXT_MESSAGE_CONTENT
    │   ├─ on_chat_model_end → TEXT_MESSAGE_END
    │   ├─ on_tool_start → TOOL_CALL_START
    │   └─ on_tool_end → TOOL_CALL_RESULT
    │
    ├─ Stream each event to client (JSON SSE)
    │
    └─ Check final state
        ├─ Has interrupts → RUN_INTERRUPTED + approval_request event
        └─ No interrupts → RUN_FINISHED
```

---

## 2. Error Handling - All Paths to User

```
┌─────────────────────────────────────────────────────┐
│ Every error is caught and results in a user message │
└─────────────────────────────────────────────────────┘

Error Location         → Handling                    → User sees
─────────────────────────────────────────────────────────────────
chat() endpoint        → try-except wrapper          RUN_ERROR "ENDPOINT_ERROR"
  ├─ input validation  → check message empty        RUN_ERROR "INVALID_INPUT"
  └─ interrupt check   → catch exceptions silently  (no effect; continues)

coordinator_node()     → try-except wrapper          Message: \"I encountered an error...\"
  ├─ LLM call         → catches exceptions          Routes to \"unavailable\"
  └─ JSON parse       → returns unavailable         User sees fallback message

skill_agent_node()     → try-except wrapper          Message: \"I encountered an error...\"
  ├─ LLM call         → catches exceptions          Added to conversation
  └─ tool binding     → returns error message       Stream continues

review_tools_node()    → try-except wrapper          Silent; returns empty dict
  ├─ registry lookup  → logs error                  Graph continues
  └─ approval interrupt → catches exceptions        (Error details in logs)

emit_run()            → Two-stage error handling
  ├─ Graph execution  → RUN_ERROR + return         User sees \"GRAPH_EXECUTION_ERROR\"
  └─ State check      → RUN_ERROR + return         User sees \"STATE_CHECK_FAILED\"

translate_lg_event()  → Try-except per event        (Silent; skips bad event)
  └─ Bad event        → Logged; returns []         (Stream continues)

Guarantee: Client ALWAYS receives RUN_FINISHED or RUN_INTERRUPTED
```

---

## 3. Context Propagation

```
API Entry Point (chat endpoint)
    ↓
set_context(thread_id, run_id, user=None)
    ├─ current_thread_id.set(thread_id)
    ├─ current_run_id.set(run_id)
    └─ current_user.set(None)  [for future auth]
    ↓
All nested async calls have access:
    ├─ Coordinator can log: \"routing for thread={thread_id}\"
    ├─ Skill agent can log: \"processing for thread={thread_id}\"
    ├─ Tool execution can access thread_id via context.get()
    ├─ Error handlers include context in error messages
    └─ Logging automatically includes context (structlog.contextvars)

Context lifetime: Set at /chat → Available until RUN_FINISHED
Resume flow:
    /chat/{thread_id}/resume
    ↓
    set_context(thread_id, run_id)  ← New run_id, same thread_id
    ↓
    Resume with user's decision
```

---

## 4. Approval Flow (HITL)

```
User asks to \"Create ReactJS skill\"
    ↓
skill_agent_node() generates:
    AIMessage(tool_calls=[{name: \"create_skill\", args: {...}}])
    ↓
_should_continue → \"skill_agent_review\"
    ↓
review_tools_node() checks:
    Is \"create_skill\" in registry.requires_approval()?
    └─ YES → interrupt()
    ↓
interrupt() pauses graph + emits:
    CUSTOM event {
      name: \"approval_request\",
      value: {
        approval_id: \"ap_xyz...\",
        tool_call_id: \"call_123\",
        tool_name: \"create_skill\",
        proposed_args: {...},
        json_schema: {...},  ← Auto-generates React form
        ui_hints: {...}
      }
    }
    ↓
Client receives approval_request event
    User views form + clicks \"Approve\", \"Edit\", or \"Reject\"
    ↓
Client sends: POST /chat/{thread_id}/resume
    {
      approval_id: \"ap_xyz...\",
      decision: \"approve\",  or \"edit\" or \"reject\"
      edited_args: {...},      (only if decision=edit)
      reason: \"...\"           (only if decision=reject)
    }
    ↓
resume() endpoint sets context + calls emit_resume()
    ↓
Graph resumes with Command(resume=user_decision)
    ↓
review_tools_node processes decision:
    - approve → AIMessage(tool_calls=[{...}]) same args
    - edit   → AIMessage(tool_calls=[{..., args: edited_args}])
    - reject → ToolMessage(content=\"Rejected: {reason}\")
    ↓
If approved: SKILL_AGENT_TOOLS executes → loops back to SKILL_AGENT
If rejected: SKILL_AGENT re-invokes → generates response message
    ↓
Continues streaming until RUN_FINISHED
```

---

## 5. Conversational Guarantees

```
EVERY request produces:

1️⃣  RUN_STARTED
    └─ threadId, runId

2️⃣  Conversation Events (0 or more)
    ├─ TEXT_MESSAGE_*  (LLM thinking/response)
    ├─ TOOL_CALL_*     (tool invocations)
    ├─ CUSTOM          (approval requests)
    └─ RUN_ERROR       (if something fails)

3️⃣  RUN_FINISHED or RUN_INTERRUPTED
    └─ Always present; client knows when to stop listening

Examples:

User: \"List programming skills\"
─────────────────────────────────
RUN_STARTED
  TEXT_MESSAGE_START (coordinator routing)
  TEXT_MESSAGE_END
  TEXT_MESSAGE_START (skill_agent)
  TEXT_MESSAGE_CONTENT (\"Here are the programming skills...\")
  TEXT_MESSAGE_CONTENT (\"1. Python\\n2. JavaScript...\")
  TEXT_MESSAGE_END
RUN_FINISHED

User: \"Add Rust skill\" (requires approval)
────────────────────────────────────────────
RUN_STARTED
  TEXT_MESSAGE_START (coordinator)
  TEXT_MESSAGE_END
  TEXT_MESSAGE_START (skill_agent)
  TEXT_MESSAGE_CONTENT (\"I'll create the Rust skill...\")
  TEXT_MESSAGE_END
  TOOL_CALL_START (create_skill)
  TOOL_CALL_ARGS ({name: \"Rust\", ...})
  TOOL_CALL_END
  CUSTOM approval_request ← Client shows form
RUN_INTERRUPTED

[User approves via POST /resume]

RUN_STARTED
  TOOL_CALL_RESULT ({status: \"created\"})
  TEXT_MESSAGE_START (skill_agent)
  TEXT_MESSAGE_CONTENT (\"Successfully created Rust skill!\")
  TEXT_MESSAGE_END
RUN_FINISHED

Empty message
──────────────
RUN_STARTED
  RUN_ERROR (\"INVALID_INPUT\", \"Message cannot be empty\")
RUN_FINISHED

LLM timeout
───────────
RUN_STARTED
  [streaming events...]
  RUN_ERROR (\"GRAPH_EXECUTION_ERROR\", \"The agent encountered an error...\")
RUN_FINISHED
```

---

## 6. State Transitions

```
AgentState {
  messages: [HumanMessage | AIMessage | ToolMessage | ...],
  route: str | None,          ← Set by coordinator
  approval: dict | None,      ← Reserved for future use
  is_initial: bool,           ← NEW: True on first message
  last_error: str | None      ← NEW: Error string if node failed
}

Node updates state:
────────────────────

coordinator_node()
  ├─ Returns: {route: \"skill_agent\" | \"unavailable\"}
  └─ Optional: {messages: [error_msg]} if LLM error

skill_agent_node()
  ├─ Returns: {messages: [AIMessage with response]}
  └─ Optional: {last_error: str} if LLM error

review_tools_node()
  ├─ Returns: {messages: [updated_AIMessage, ...ToolMessage for rejects]}
  └─ Optional: {last_error: str} if critical error

unavailable_node()
  └─ Returns: {messages: [unavailable_msg]} or {} if already has msg
```

---

## 7. Logging Points (for Debugging)

```
Flow                          Log Message
──────────────────────────────────────────────────────────
/chat entry                   chat: starting new run
Context set                   set_context(thread_id, run_id)
Interrupt check               _thread_interrupt_state: thread is blocked
Input validation              chat: empty message received
Graph exec start              emit_run: starting
Coordinator routing           coordinator_node: routed to 'skill_agent'
Route validation              route_edge: X -> Y
Skill agent invoked           skill_agent_node: processing with N messages
Tool review start             review_tools_node: reviewing N tool call(s)
Tool approval                 review_tools_node: interrupting for approval on create_skill
Graph state check             emit_run: graph paused with N interrupt task(s)
Error caught                  [ERROR] skill_agent_node: unexpected error: {exc}
Final state                   emit_run: graph completed normally

All errors logged with:
  - exc_info=True          (stack trace included)
  - current_thread_id      (via structlog.contextvars)
  - current_run_id         (via structlog.contextvars)
  - function name + context (\"[skill_agent_node]: ...\")
```

---

## Summary

### Before
❌ Context not propagated correctly
❌ Errors crashed endpoints
❌ Some code paths produced no user output
❌ Unclear control flow
❌ Limited logging

### After
✅ Context set early, available everywhere
✅ All errors caught and reported as RUN_ERROR
✅ Every request produces RUN_STARTED + [events] + RUN_FINISHED/RUN_INTERRUPTED
✅ Clear flow with documented routing
✅ Comprehensive logging at each stage

The system is now resilient, conversational, and debuggable.
