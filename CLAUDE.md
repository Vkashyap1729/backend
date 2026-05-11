# Deccan AI — Skill Agent Backend

Python backend for a chat-based agent system. The React + Vite frontend lives in a separate workstream.

> **Status: scaffolding only.** Folder tree exists but every Python file is empty. No code has been implemented yet.
> Read [`plan.md`](./plan.md) for the full architecture, decisions, schema, and open risks. This file is a fast orientation; `plan.md` is the source of truth.

---

## Stack

| Concern | Choice |
|---|---|
| Backend | Python 3.12 + FastAPI (async) |
| Agent framework | LangGraph + `langgraph-supervisor` |
| Streaming | AG-UI Protocol over SSE; `ag-ui-protocol` SDK + `ag-ui-langgraph` adapter |
| Persistence | Postgres (with `pgvector` + `pg_trgm`); `AsyncPostgresSaver` for LangGraph checkpoints |
| LLM | `langchain.chat_models.init_chat_model("provider:model")`, per-agent YAML config |
| Tool transports | Local + HTTP + MCP via `langchain-mcp-adapters`, all normalized to `BaseTool`. v1 = all local. |
| Auth | Out of scope for v1 (ContextVar seam exists for later) |
| Testing | Out of scope for v1 |
| Frontend | Separate repo (React + Vite); backend exposes SSE only |

## What this system does

User submits free text → coordinator agent classifies → routes to `skill_agent` or politely rejects (non-skill requests are out of scope). Skill_agent uses tools to read/write the skill taxonomy. **Every write tool call interrupts for human approval** before executing.

```
                 ┌─────────────┐
   START ──────► │ coordinator │  classifies user msg via LLM
                 └──────┬──────┘
                        │ route_edge
              ┌─────────┴─────────┐
              ▼                   ▼
         ┌────────┐         ┌────────────────┐
         │ reject │         │  skill_agent   │ ◄──────────────┐
         └───┬────┘         │ (supervisor)   │                │
             ▼              └───────┬────────┘                │
            END                     │ proposes tool_calls     │
                                    ▼                         │
                            ┌────────────────┐                │
                            │ review_tools   │  interrupt()   │
                            │ (writes only)  │  ──── pauses ──┤
                            └───────┬────────┘                │
                                    ▼                         │
                            ┌────────────────┐                │
                            │   ToolNode     │ runs tool      │
                            └───────┬────────┘                │
                                    └─── ToolMessage ─────────┘
                                              eventually ── END
```

`review_tools` is the HITL chokepoint. It calls `interrupt()` only for tools whose registry entry has `requires_approval: true`; read-only tools short-circuit straight to `ToolNode`.

## Tools (v1)

All local. Listed in `config/tools.yaml`, implemented in `src/app/tools/skill_tools/`.

| Tool | File | Approval | Purpose |
|---|---|---|---|
| `get_categories`, `create_category` | `categories.py` | read: no, write: yes | Manage `skill_category` |
| `get_skills` | `skills.py` | no | **Deterministic filter** by category/status |
| `search_skills` | `search.py` ★ | no | **NLP retrieval** (hybrid pg_trgm + pgvector + RRF) |
| `extract_skills_from_text` | `search.py` ★ | no | **JD → skills**: phrase-extract then `search_skills` per phrase |
| `create_skill`, `update_skill`, `change_skill_status` | `skills.py` | yes | Versioned writes (mechanics encapsulated) |
| `get_proficiency_levels`, `create_proficiency_level`, `update_proficiency_level` | `proficiency.py` | yes (writes) | Same versioning pattern |

## NLP retrieval — where & how

Free-text queries like *"what skills are involved in this JD?"* or *"show me JS frameworks"* are answered via **hybrid search inside Postgres** — no separate vector DB.

**Embeddings stored inline** on the existing tables (added by the v1 migration):
- `skill_taxonomy.embedding vector(1536)` + `search_text tsvector`
- `skill_proficiency_level.embedding vector(1536)` + `search_text tsvector`
- HNSW index on `embedding`, GIN indexes on `name` (trgm) and `search_text`, all partial `WHERE is_latest`.

**Two files own retrieval:**
- `src/app/tools/skill_tools/search.py` — LangChain `BaseTool` entry-points, RRF fusion, phrase extraction
- `src/app/db/repositories/search_repo.py` — hybrid SQL with `pg_trgm` CTE + `pgvector` CTE

**Write side:** `src/app/db/repositories/skills_repo.py` embeds `name + description` inside the same transaction as every `create_skill`/`update_skill`. Embed failure → `NULL` and a reconciliation job re-embeds; the write does not fail.

**JD flow:** `extract_skills_from_text(text)` → LLM extracts phrases → embed each → hybrid SQL per phrase → RRF → dedupe → return ranked skills.

## AG-UI streaming over SSE

Backend exposes:
- `POST /chat` — open SSE, stream AG-UI events for a new turn
- `POST /chat/{thread_id}/resume` — resume an interrupted run with the user's approval decision
- `GET /healthz`, `GET /readyz`

**Event types** (subset; full mapping in plan.md): `RUN_STARTED`, `TEXT_MESSAGE_START/CONTENT/END`, `TOOL_CALL_START/ARGS/END/RESULT`, `STATE_DELTA` (RFC 6902 JSON Patch), `RUN_INTERRUPTED`, `RUN_FINISHED`, `RUN_ERROR`.

**HITL contract** (no native AG-UI interrupt event yet, so we conventionalize on `CUSTOM`):

```jsonc
// Server → Client (inside CUSTOM event)
{
  "name": "approval_request",
  "value": {
    "approval_id": "ap_…",
    "tool_call_id": "call_…",
    "tool_name": "create_skill",
    "proposed_args": { /* … */ },
    "json_schema": { /* Pydantic .model_json_schema() */ },
    "ui_hints": { "title": "…", "submit_label": "…" }
  }
}

// Client → Server (body of POST /chat/{thread_id}/resume)
{
  "approval_id": "ap_…",
  "decision": "approve" | "edit" | "reject",
  "edited_args": { /* only when decision=edit */ },
  "reason": "optional; surfaces in ToolMessage on reject"
}
```

**Invariants:** `thread_id` is stable for the conversation's lifetime (durable state key for LangGraph checkpointer); `run_id` rotates per POST.

## v1 schema migration

The existing schema has issues that block versioning + lacks embedding storage. **One** alembic migration (`alembic/versions/0001_v1_schema.sql`) does everything:

1. Enable `pg_trgm` + `vector` extensions
2. Drop `uk_skill_taxonomy_name_category`, replace with partial unique index `WHERE is_latest`
3. `skill_proficiency_level.previous_version_id`: `int4 → bigint`
4. Add explicit self-FKs on both versioned tables (`ON DELETE RESTRICT`)
5. Add `embedding vector(1536)` + `search_text tsvector` (generated) on `skill_taxonomy` and `skill_proficiency_level`
6. HNSW + GIN indexes (all partial `WHERE is_latest`)

**Full DDL is in [`plan.md`](./plan.md) → "Database schema (v1 target)".**

## Multi-LLM (per-agent)

`config/agents.yaml`:
```yaml
defaults:
  provider: openai
  model: gpt-4o-mini
  temperature: 0.2
agents:
  coordinator:
    provider: openai
    model: gpt-4o-mini
    temperature: 0.0
  skill_agent:
    provider: anthropic
    model: claude-sonnet-4-6
    temperature: 0.2
embeddings:
  default:
    provider: openai
    model: text-embedding-3-small
```

Resolved by `models/llm_registry.py` (LLMs) and `models/embedding_registry.py` (embeddings) via `init_chat_model` / `init_embeddings`. Adding/swapping a model = config edit, no code change.

## Tool plugin abstraction

Every tool — local Python, HTTP endpoint, MCP server — is normalized to LangChain `BaseTool` via `tools/factory.py`. `config/tools.yaml` declares each tool's `kind` (`local | http | mcp`), `requires_approval`, and `args_schema_ref` (dotted path into `schemas/taxonomy.py`).

The same Pydantic args model serves three purposes: (1) LLM tool spec, (2) validation, (3) `model_json_schema()` payload for the AG-UI `approval_request.json_schema` so the React form is auto-generated.

**Auth seam:** `tools/context.py` exposes `current_user: ContextVar[User|None]` and `current_thread_id: ContextVar[str]`. v1 leaves `current_user=None`; HTTP/MCP adapters read these to forward bearer tokens later.

## Build order (when implementation starts)

Per `plan.md` → "Critical files to write first":

**Wave 1 — happy path, no HITL, no skill_agent**
Coordinator + reject loop, AG-UI translator, SSE chat endpoint. Goal: `curl POST /chat` with a non-skill prompt streams a polite rejection.

**Wave 2 — HITL + skill_agent**
Schema migration, skill repos with embedding pipeline, search repo + tool, tool registry/factory, supervisor sub-agent + `review_tools` interrupt node, resume endpoint.

After v1 ships: categories, proficiency_levels, status changes — each is config + a couple of files; no agent or graph changes.

## Manual smoke (when implementation lands)

```bash
# Start a run
curl -N -X POST localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"thread_id":"t_1","message":"Add ReactJS skill under Programming"}'

# Capture approval_id from the CUSTOM event in the stream, then resume:
curl -N -X POST localhost:8000/chat/t_1/resume \
  -H 'Content-Type: application/json' \
  -d '{"approval_id":"ap_…","decision":"approve"}'
```

Smoke prompts to drive every code path:
- *"List all skills under Programming"* → filter (`get_skills`)
- *"What JS frameworks do you have?"* → NLP (`search_skills`)
- Paste a JD → NLP (`extract_skills_from_text`)
- *"Add Rust skill at intermediate level"* → `create_skill` HITL
- *"Update Python description to ..."* → `update_skill` HITL → versioning
- *"What's the weather?"* → coordinator rejection

## Out of scope (v1)

- Auth / multi-tenancy
- Tests
- Frontend (separate repo)
- HTTP/MCP tool implementations (plugin abstraction supports them; v1 ships only local)
- Agents beyond `skill_agent`
- `search_proficiency_levels` (storage is ready; tool not built yet)
- MCP-UI fragments (v1 renders forms from `json_schema` instead)

## Where to look

| Concern | File |
|---|---|
| Full architecture & decisions | [`plan.md`](./plan.md) |
| Agent → model mapping | `config/agents.yaml` |
| Tool registry | `config/tools.yaml` |
| Skill Pydantic models (single source of truth) | `src/app/schemas/taxonomy.py` |
| AG-UI custom event payloads | `src/app/schemas/agui_custom.py` |
| LangGraph StateGraph build | `src/app/agents/graph.py` |
| LangGraph → AG-UI translator (pure) | `src/app/streaming/translator.py` |
| SSE response generator | `src/app/streaming/agui_emitter.py` |
| HITL interrupt node | `src/app/agents/review.py` |
| **NLP retrieval (tool layer)** | `src/app/tools/skill_tools/search.py` |
| **NLP retrieval (SQL layer)** | `src/app/db/repositories/search_repo.py` |
| Skill writes + embedding pipeline | `src/app/db/repositories/skills_repo.py` |
| Tool factory (local/http/mcp dispatch) | `src/app/tools/factory.py` |
| Schema migration | `alembic/versions/0001_v1_schema.sql` |

## Open risks (see plan.md for full list)

1. Schema migration rewrites a unique constraint and changes a column type — coordinate the deploy if the DB is shared with another live consumer.
2. AG-UI `CUSTOM(name="approval_request")` is our convention; the spec may add a native `INTERRUPT` event later — swap one line in the translator if so.
3. Embedding cost on every write (~100–300 ms typical). If it becomes a bottleneck, move to background embed with reconciliation job.
4. `thread_id` is client-generated and unauth'd in v1 — gate `/chat/{thread_id}/resume` behind auth before any non-local deploy.
