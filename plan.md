# Plan — Greenfield Python Agent Backend (Skill Taxonomy)

## Context

Build a Python backend for a chat-based agent system. A React + Vite frontend lives in a separate workstream and integrates over Server-Sent Events. The user submits free-text requests, a coordinator classifies them, and a `skill_agent` reads/writes the skill taxonomy database via tools — every write pauses for human approval before executing.

V1 scope is intentionally narrow: only skill-taxonomy work is allowed; non-skill requests get a polite rejection. The architecture has to make it cheap to add more agents, tools, and tool transports later — without rewiring the chat plumbing.

**Why this shape:**
- **AG-UI Protocol** is a frontend-agnostic, open spec for agent↔UI streaming with tool-call rendering, state sync, and generative UI hooks. Right pick when the frontend ships separately.
- **LangGraph** has first-class human-in-the-loop (`interrupt()` / `Command(resume=…)`), multi-agent supervision via `langgraph-supervisor`, and Postgres checkpointing — everything the flow needs is already in the framework.
- **Postgres checkpointer** persists paused runs across HTTP requests, so a user can close the tab and come back to an open approval.
- **Pluggable tool transport** (local / HTTP / MCP, all normalized to LangChain `BaseTool`) means individual tools can move between local code and remote services with a YAML edit only.

## Locked decisions

| Concern | Choice |
|---|---|
| Backend | Python 3.12 + FastAPI (async) |
| Agent framework | LangGraph + `langgraph-supervisor` |
| Streaming | AG-UI Protocol over SSE; `ag-ui-protocol` SDK + `ag-ui-langgraph` adapter |
| Persistence | Postgres; `AsyncPostgresSaver` for checkpoints (own `langgraph` schema), Alembic for app tables (own `public` / `app` schema) |
| LLM abstraction | `langchain.chat_models.init_chat_model("provider:model")`, per-agent YAML config |
| Tool transports | Local + HTTP + MCP via `langchain-mcp-adapters`, all as `BaseTool`. v1 = all local. |
| Auth | Out of scope for v1; ContextVar seam in place for token propagation later |
| Frontend | Separate repo (React + Vite); backend exposes SSE only |
| Testing | Out of scope for v1 |

## Database schema (v1 target)

The v1 schema **modifies the existing tables** — the existing schema has constraint and type issues that must be fixed for versioning to work, and embeddings are stored inline so semantic search lives in Postgres (no separate vector store).

### Tables (after v1 migration)

- **skill_category** — unchanged. `id` (uuid pk), `name` (unique), `description`, audit cols.
- **skill_taxonomy** — `id` (uuid pk), `name`, `description`, `category_id` (FK), `previous_version_id` (self-FK), `is_latest`, `version`, `status` (`ACTIVE|INACTIVE|DRAFT`), audit cols, **+ `embedding vector(1536)`**, **+ `search_text tsvector` (generated from `name || ' ' || description`)**.
- **skill_proficiency_level** — `id` (bigserial pk), `skill_id` (FK), `level`, `definitions`, `examples` (jsonb), `version`, `is_latest`, `previous_version_id` (self-FK, **bigint** — type fixed from `int4`), audit cols, **+ `embedding vector(1536)`**, **+ `search_text tsvector` (generated from `level || ' ' || definitions`)**.

### Migrations from current → v1

One alembic migration (`0001_v1_schema.sql`) applies all of:

```sql
-- 1. Extensions
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;

-- 2. Replace blocking unique constraint with partial index
ALTER TABLE skill_taxonomy DROP CONSTRAINT uk_skill_taxonomy_name_category;
CREATE UNIQUE INDEX uk_skill_tax_name_cat_latest
  ON skill_taxonomy (name, category_id) WHERE is_latest;

-- 3. Type fix on proficiency-level self-ref
ALTER TABLE skill_proficiency_level
  ALTER COLUMN previous_version_id TYPE bigint USING previous_version_id::bigint;

-- 4. Explicit self-FKs (also add the FK to skill_category if missing)
ALTER TABLE skill_taxonomy
  ADD CONSTRAINT fk_skill_tax_prev_version
    FOREIGN KEY (previous_version_id) REFERENCES skill_taxonomy(id) ON DELETE RESTRICT;
ALTER TABLE skill_proficiency_level
  ADD CONSTRAINT fk_skill_prof_prev_version
    FOREIGN KEY (previous_version_id) REFERENCES skill_proficiency_level(id) ON DELETE RESTRICT;

-- 5. Embedding + tsvector columns (skill_taxonomy)
ALTER TABLE skill_taxonomy
  ADD COLUMN embedding vector(1536),
  ADD COLUMN search_text tsvector
    GENERATED ALWAYS AS (to_tsvector('english', name || ' ' || description)) STORED;

-- 6. Embedding + tsvector columns (skill_proficiency_level)
ALTER TABLE skill_proficiency_level
  ADD COLUMN embedding vector(1536),
  ADD COLUMN search_text tsvector
    GENERATED ALWAYS AS (to_tsvector('english', level || ' ' || definitions)) STORED;

-- 7. Indexes — all partial WHERE is_latest so historical versions don't bloat search
CREATE INDEX idx_skill_tax_embedding ON skill_taxonomy
  USING hnsw (embedding vector_cosine_ops) WHERE is_latest;
CREATE INDEX idx_skill_tax_name_trgm ON skill_taxonomy
  USING gin (name gin_trgm_ops) WHERE is_latest;
CREATE INDEX idx_skill_tax_search ON skill_taxonomy
  USING gin (search_text) WHERE is_latest;

CREATE INDEX idx_skill_prof_embedding ON skill_proficiency_level
  USING hnsw (embedding vector_cosine_ops) WHERE is_latest;
CREATE INDEX idx_skill_prof_search ON skill_proficiency_level
  USING gin (search_text) WHERE is_latest;
```

After this migration:
- `update_skill` versioning works (no constraint violations).
- `search_skills` runs the hybrid query inline — no separate vector DB.
- Proficiency-level definitions are also semantically searchable (query like *"what level fits someone leading a small team?"*).

`skill_category` is left unchanged — its descriptions are short and category lookup is already deterministic via `get_categories(name=...)`. Add an embedding column later if category-level semantic search becomes useful.

## Agent scope (v1)

Skill_agent owns 4 entity classes, expressed as **11 tools**. Read-only tools execute immediately; writes always interrupt for HITL.

| Tool | Kind | Approval | Notes |
|---|---|---|---|
| `get_categories` | local read | no | Filter by name |
| `create_category` | local write | yes | |
| `get_skills` | local read | no | **Deterministic filter** — by category, status, `is_latest`. Use when category/status is known. |
| `search_skills` | local read | no | **NLP retrieval** — fuzzy + semantic. See *NLP / semantic skill retrieval* below. |
| `extract_skills_from_text` | local read | no | **JD-to-skills** — extract phrases from free text and map to taxonomy via `search_skills`. |
| `create_skill` | local write | yes | Inserts v1 with `is_latest=true`, `version=1` |
| `update_skill` | local write | yes | Atomic in one txn: marks old `is_latest=false`, inserts new row with `previous_version_id`, `version+1`, `is_latest=true`. **Versioning is encapsulated** — agent never sees version mechanics. |
| `change_skill_status` | local write | yes | Flips `status` on the latest version, no version bump |
| `get_proficiency_levels` | local read | no | |
| `create_proficiency_level` | local write | yes | |
| `update_proficiency_level` | local write | yes | Same versioning pattern |

All v1 tools are local Python hitting Postgres directly via SQLAlchemy/asyncpg. The plugin abstraction is in place so any tool can become HTTP/MCP later by editing `config/tools.yaml`.

## NLP / semantic skill retrieval

This is the answer to *"user gives a free-text query (or a JD) — how do skills get fetched?"*

User chat is free-text: *"Here's a JD — what skills does this need?"* or *"Show me JS frameworks."* The deterministic `get_skills(category, status)` filter isn't enough. We need:

1. **Fuzzy name match** — "JS" → "JavaScript", "ReactJS"
2. **Semantic match** — "frontend" → "React", "Vue", "HTML/CSS"
3. **Phrase extraction** from JD-style paragraphs

**Approach: hybrid search inside Postgres** (no separate vector DB needed for v1). Combines `pg_trgm` (fuzzy lexical) with `pgvector` (semantic), fused via Reciprocal Rank Fusion in Python. Schema-side support (extensions, columns, indexes) is in the canonical schema section above. The retrieval logic lives in **`src/app/tools/skill_tools/search.py`** — that's the file the agent's tool calls land in.

### Tool boundaries

- `get_skills` — deterministic filter listing ("all ACTIVE skills under Programming"). Used when the agent already knows the category.
- `search_skills(query, k, category_id?, status?)` — NLP retrieval over `skill_taxonomy`. Returns ranked skills + scores.
- `extract_skills_from_text(text, k_per_phrase)` — high-level. Internally extracts candidate phrases (LLM or noun-chunker), calls `search_skills` for each, dedups, returns grouped results. Used for JDs.

The `skill_agent` system prompt (`prompts/skill_agent.md`) instructs which tool to pick: filter intent → `get_skills`, ambiguous/natural-language intent → `search_skills`, free-text paragraph → `extract_skills_from_text`.

`search_proficiency_levels(query, skill_id?)` is a natural follow-on once skill-level search is live; the same hybrid query pattern applies because `skill_proficiency_level` already has `embedding` + `search_text` from the v1 migration. Out of scope for v1 cut but the storage is ready.

### Embedding pipeline (write side)

`db/repositories/skills_repo.py` computes `embedding = embed(name + ' ' + description)` *inside the same transaction* as every `create_skill` / `update_skill` write. If the embedding call fails (rate limit, network), we write `NULL` and a small reconciliation job re-embeds rows with `embedding IS NULL` — the write does not fail.

### Embedding model registry

Symmetric to LLM registry. `config/agents.yaml` adds an `embeddings:` block:

```yaml
embeddings:
  default:
    provider: openai
    model: text-embedding-3-small
```

Loaded via `langchain.embeddings.init_embeddings("openai:text-embedding-3-small")` in `models/embedding_registry.py`. Swap providers (Voyage, Cohere, local) by editing config.

### Hybrid query (read side, called from `search.py`)

```sql
-- inside search_skills(query, qvec, k)
WITH trgm AS (
  SELECT id, similarity(name, :query) AS score
  FROM skill_taxonomy
  WHERE is_latest AND name % :query
  ORDER BY score DESC LIMIT 50
),
vec AS (
  SELECT id, 1 - (embedding <=> :qvec) AS score
  FROM skill_taxonomy
  WHERE is_latest AND embedding IS NOT NULL
  ORDER BY embedding <=> :qvec LIMIT 50
)
SELECT * FROM trgm UNION ALL SELECT * FROM vec;
```

Python-side: Reciprocal Rank Fusion across the two ranked lists, return top-k. RRF is a well-understood baseline; a learned reranker can be added later without changing the tool's external contract.

### Flow: "what skills are in this JD?"

1. User pastes JD in chat.
2. Coordinator routes to `skill_agent` (`route="skill"`).
3. `skill_agent` calls `extract_skills_from_text(text=<JD>)` (no approval — read-only).
4. Inside the tool: an LLM extracts candidate phrases (`["React", "Node.js", "PostgreSQL", "team leadership"]`); for each phrase the tool embeds it, then runs the hybrid query above; RRF-fuses and dedupes results across phrases.
5. `TOOL_CALL_RESULT` streams matched skills with scores.
6. `skill_agent` summarizes: *"Matched: ReactJS (0.95), Node.js (0.92), PostgreSQL (0.88). 'team leadership' had no match — want to create it?"*
7. If yes → `create_skill` proposed → standard HITL approval gate.

### Flow: "show me JS frameworks"

1. Coordinator routes to `skill_agent`.
2. `skill_agent` recognizes "JS frameworks" is fuzzy/semantic, calls `search_skills(query="JS frameworks", k=20)`.
3. `search.py` embeds the query, runs hybrid SQL, RRF-fuses → top-20 (ReactJS, Vue, Svelte, Angular, Next.js, …).
4. `TOOL_CALL_RESULT` streams.
5. `skill_agent` formats the list back to the user.

## Folder structure

```
backend/
├── pyproject.toml
├── docker-compose.yml         # postgres-16 (with pgvector) + backend
├── .env.example               # DATABASE_URL, OPENAI_API_KEY, ANTHROPIC_API_KEY, LOG_LEVEL
├── alembic/                   # migrations for app tables (skill_*); checkpoint tables auto-managed
│   └── versions/
├── config/
│   ├── agents.yaml            # agent_name -> {provider, model, ...} + embeddings: block
│   └── tools.yaml             # tool registry: name, kind (local|http|mcp), requires_approval, ...
│
├── src/app/
│   ├── main.py                # FastAPI factory; lifespan opens AsyncPostgresSaver + asyncpg pool
│   ├── settings.py            # pydantic-settings (env + yaml paths)
│   ├── logging.py             # structlog
│   │
│   ├── api/
│   │   ├── deps.py            # DI: get_graph(), get_checkpointer(), get_db_pool()
│   │   ├── sse.py             # StreamingResponse helper (text/event-stream, no-cache headers)
│   │   └── routes/
│   │       ├── chat.py        # POST /chat -> SSE of AG-UI events
│   │       ├── resume.py      # POST /chat/{thread_id}/resume -> resumes interrupted run
│   │       └── health.py      # /healthz, /readyz
│   │
│   ├── agents/
│   │   ├── graph.py           # build_graph(): assembles StateGraph, wires checkpointer
│   │   ├── state.py           # AgentState TypedDict
│   │   ├── coordinator.py     # classify_node + route_edge (Literal["skill","reject"])
│   │   ├── skill_agent.py     # supervisor sub-agent via langgraph-supervisor
│   │   ├── review.py          # review_tools_node — where interrupt() fires for write tools
│   │   └── prompts/
│   │       ├── coordinator.md
│   │       └── skill_agent.md   # tool-selection guidance: get_ vs search_ vs extract_
│   │
│   ├── tools/
│   │   ├── registry.py        # ToolRegistry: load YAML -> dict[str, BaseTool]
│   │   ├── factory.py         # build_tool(spec) dispatcher by kind
│   │   ├── context.py         # contextvars: current_thread_id, current_user (auth seam)
│   │   ├── adapters/
│   │   │   ├── local.py       # wraps callable as StructuredTool
│   │   │   ├── http.py        # httpx.AsyncClient -> StructuredTool, with timeout + tenacity
│   │   │   └── mcp.py         # langchain_mcp_adapters.MultiServerMCPClient
│   │   └── skill_tools/       # local implementations for v1
│   │       ├── categories.py     # get/create_category
│   │       ├── skills.py         # get/create/update_skill, change_skill_status
│   │       ├── proficiency.py    # get/create/update_proficiency_level
│   │       └── search.py         # ★ NLP retrieval: search_skills (hybrid trgm+vector) + extract_skills_from_text
│   │
│   ├── models/
│   │   ├── llm_registry.py        # get_llm(agent_name) -> BaseChatModel via init_chat_model
│   │   └── embedding_registry.py  # get_embeddings(name) -> Embeddings via init_embeddings
│   │
│   ├── schemas/
│   │   ├── taxonomy.py        # SINGLE source of truth — Pydantic models for Skill/Category/ProficiencyLevel + tool args schemas (incl. SearchSkillsArgs, ExtractSkillsArgs)
│   │   ├── agui_custom.py     # ApprovalRequest / ApprovalResponse / FormRequest payloads
│   │   └── api.py             # ChatRequest, ResumeRequest
│   │
│   ├── checkpoint/
│   │   └── postgres.py        # AsyncPostgresSaver lifecycle (one-time .setup() on app start)
│   │
│   ├── db/
│   │   ├── pool.py            # asyncpg pool lifecycle
│   │   └── repositories/
│   │       ├── categories_repo.py
│   │       ├── skills_repo.py        # atomic versioning SQL + write-side embedding pipeline (skill_taxonomy)
│   │       ├── search_repo.py        # ★ hybrid SQL over skill_taxonomy.embedding/name (pgvector + pg_trgm CTEs); returns ranked rows for RRF
│   │       └── proficiency_repo.py   # versioning + write-side embedding pipeline (skill_proficiency_level); search_repo can later query this table the same way
│   │
│   └── streaming/
│       ├── agui_emitter.py    # async generator: graph.astream_events() -> AG-UI events over SSE
│       └── translator.py      # pure mapping LG event -> ag_ui.core event
```

**Why these splits:**
- `streaming/` separate from `api/` so LG → AG-UI translation stays a pure function — no FastAPI dependency.
- `schemas/taxonomy.py` is the *only* place skill field names live. Schema changes touch one file; tool args, repo writes, and AG-UI form payloads all import from here.
- `tools/adapters/` (transport concern) is split from `tools/skill_tools/` (domain concern) so the same domain function can be re-exposed over HTTP later by changing one YAML entry, no domain rewrites.
- `db/repositories/` isolates SQL — agents and tools depend on the repo interface, not on raw queries.
- `tools/skill_tools/search.py` + `db/repositories/search_repo.py` are the **two files where NLP retrieval lives**: the tool entry-points (LangChain `BaseTool` wrappers, RRF, phrase extraction) sit in `search.py`; the SQL with pgvector/pg_trgm sits in `search_repo.py`.

## Agent graph

```
                 ┌─────────────┐
   START ──────► │ coordinator │  classifies user msg via LLM
                 └──────┬──────┘
                        │ route_edge (conditional)
              ┌─────────┴─────────┐
              ▼                   ▼
         ┌────────┐         ┌────────────────┐
         │ reject │         │  skill_agent   │ ◄────────────┐
         └───┬────┘         │ (supervisor    │              │
             ▼              │  subgraph)     │              │
            END             └───────┬────────┘              │
                                    │ proposes tool_calls   │
                                    ▼                       │
                            ┌────────────────┐              │
                            │ review_tools   │  interrupt() │
                            │ (writes only)  │  ─pauses run─┤
                            └───────┬────────┘              │
                                    │ resumed w/ Command    │
                                    ▼                       │
                            ┌────────────────┐              │
                            │ ToolNode       │ runs tool    │
                            └───────┬────────┘              │
                                    └── ToolMessage ────────┘
                                              eventually ── END
```

`AgentState(TypedDict)`:
- `messages: Annotated[list[AnyMessage], add_messages]`
- `route: Literal["skill", "reject"] | None`
- `pending_tool_calls: list[ToolCall] | None`
- `approval: dict | None` — populated on resume

`review_tools` short-circuits read-only tools (including `search_skills` and `extract_skills_from_text`) straight through to `ToolNode` (no interrupt) and only pauses on tools whose registry entry has `requires_approval=true`. This gives **per-tool granularity** rather than the coarser node-level `compile(interrupt_before=["tools"])`.

## Tool plugin contract

```python
class ToolSpec(BaseModel):
    name: str
    kind: Literal["local", "http", "mcp"]
    description: str
    args_schema_ref: str          # dotted path to Pydantic model in schemas/
    requires_approval: bool = False
    # local
    impl: str | None = None       # "app.tools.skill_tools.skills:create_skill"
    # http
    base_url: str | None = None
    method: str | None = None
    path: str | None = None
    auth: str | None = None       # e.g. "bearer:${TOKEN_ENV_VAR}"
    timeout_s: float = 10.0
    # mcp
    server: str | None = None     # key into config/mcp_servers.yaml

def build_tool(spec: ToolSpec) -> BaseTool: ...

class ToolRegistry:
    def for_agent(self, agent_name: str) -> list[BaseTool]: ...
    def requires_approval(self, tool_name: str) -> bool: ...
```

**Args-schema convention**: every tool's input is a Pydantic v2 model in `schemas/taxonomy.py`. The factory wires it into `StructuredTool.from_function(args_schema=...)`. The same model is `model_json_schema()`'d into `approval_request.json_schema` so the React form is auto-generated from the same source of truth.

**Auth seam**: `tools/context.py` exposes `current_user: ContextVar[User|None]` and `current_thread_id: ContextVar[str]`. The FastAPI route sets them before invoking the graph; HTTP/MCP adapters read them to forward bearer tokens. v1 leaves `current_user=None` but the plumbing exists.

## AG-UI event mapping

| LangGraph event | AG-UI emitted |
|---|---|
| run start (synthesized) | `RUN_STARTED { thread_id, run_id }` |
| `on_chat_model_start` | `TEXT_MESSAGE_START { message_id, role: assistant }` |
| `on_chat_model_stream` | `TEXT_MESSAGE_CONTENT { message_id, delta }` |
| `on_chat_model_end` | `TEXT_MESSAGE_END { message_id }` |
| `on_tool_start` | `TOOL_CALL_START { tool_call_id, tool_name }` + `TOOL_CALL_ARGS` (delta is *string fragment*, concat before parse) |
| `on_tool_end` | `TOOL_CALL_END` + `TOOL_CALL_RESULT { content }` |
| interrupt in `review_tools` | `CUSTOM { name: "approval_request", value: ApprovalRequest }` then `RUN_INTERRUPTED` |
| state delta on resume | `STATE_DELTA` (RFC 6902 JSON Patch — apply with `fast-json-patch` on client) |
| run end | `RUN_FINISHED { thread_id, run_id }` |
| exception | `RUN_ERROR { code, message }` |

**Custom HITL contract** (locked here so the React side can stub against it).

`approval_request` (server → client, inside `CUSTOM`):
```json
{
  "name": "approval_request",
  "value": {
    "approval_id": "ap_01HXYZ...",
    "tool_call_id": "call_abc",
    "tool_name": "create_skill",
    "proposed_args": {
      "name": "ReactJS",
      "category_id": "…",
      "description": "JS UI library"
    },
    "json_schema": { "…Pydantic .model_json_schema()…" },
    "ui_hints": { "title": "Approve skill creation", "submit_label": "Create" }
  }
}
```

`approval_response` (client → server, body of POST `/chat/{thread_id}/resume`):
```json
{
  "approval_id": "ap_01HXYZ...",
  "decision": "approve" | "edit" | "reject",
  "edited_args": { "…only when decision=edit…" },
  "reason": "optional free text; surfaces in ToolMessage on reject"
}
```

`form_request` is the same shape minus `tool_call_id`/`proposed_args`, plus `purpose` — used when the agent itself needs structured input not tied to a specific tool call.

## Multi-LLM config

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
    max_tokens: 2048
embeddings:
  default:
    provider: openai
    model: text-embedding-3-small
```

`models/llm_registry.py` loads the YAML at startup and exposes `get_llm(agent_name) -> BaseChatModel` via `init_chat_model(f"{provider}:{model}", **kwargs)`. Each node closure captures its own model. `models/embedding_registry.py` is the symmetric path for embeddings — same YAML file, `embeddings:` block. Provider keys come from env (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, …). Add a model = config edit; no code change.

Cross-provider tool-calling gotchas (handle in tool factory if they bite): Gemini rejects `additionalProperties` in JSON schemas — sanitize Pydantic schemas; `parallel_tool_calls` is OpenAI/Anthropic-only.

## HITL flow — `create_skill` walkthrough

1. Client POST `/chat` with `{thread_id: "t_123", message: "Add ReactJS skill under Programming"}`. Server mints `run_id = "r_456"`.
2. FastAPI route sets `current_thread_id` ContextVar, opens SSE, calls `graph.astream_events(..., config={"configurable":{"thread_id":"t_123"}, "run_id":"r_456"})`.
3. Coordinator classifies → `route="skill"`; emits a `STATE_DELTA`.
4. Skill_agent supervisor runs; LLM emits a `create_skill(name="ReactJS", category_id=…, description=…)` tool call. Emitter sends `TOOL_CALL_START` + `TOOL_CALL_ARGS`.
5. `review_tools` sees `requires_approval=true`, calls `interrupt({approval_id, tool_call_id, tool_name, proposed_args, json_schema})`.
6. Emitter translates the interrupt into `CUSTOM(approval_request)` + `RUN_INTERRUPTED`. SSE closes. Postgres checkpointer persists paused state under `thread_id=t_123`.
7. React renders the form from `json_schema`, prefilled with `proposed_args`. User edits or approves.
8. Client POST `/chat/t_123/resume` with `approval_response` body.
9. Resume route opens new SSE, calls `graph.astream_events(Command(resume={...}), config=...)`.
10. `review_tools` resumes with the value, replaces tool args if `edit`, or short-circuits to `ToolMessage("rejected by user: <reason>")` if `reject`.
11. ToolNode runs `create_skill` — atomic INSERT inside `skills_repo.py` that also embeds `name + description` into the new row's `embedding` column (write-side embedding pipeline). Result streams via `TOOL_CALL_RESULT`.
12. Skill_agent emits final assistant message; `RUN_FINISHED` closes the stream.

**Invariants:** `thread_id` is stable for the conversation's life (durable state key); `run_id` rotates per POST. LangGraph keys checkpoints by `thread_id`; AG-UI uses both for UI session correlation.

## Manual smoke (curl)

Used during development to drive the loop end-to-end without the React frontend:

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

Useful smoke prompts to drive every code path: *"List all skills under Programming"* (filter → `get_skills`), *"What JS frameworks do you have?"* (NLP → `search_skills`), paste a JD (NLP → `extract_skills_from_text`), *"Add Rust skill at intermediate level"* (`create_skill` HITL), *"Update Python description to ..."* (`update_skill` HITL → versioning), *"What's the weather?"* (coordinator rejection).

## Critical files to write first

Build in two waves. Get the non-HITL "rejection" loop green before adding interrupts and the skill_agent.

**Wave 1 — happy path, no HITL, no skill_agent:**
1. `src/app/settings.py`, `src/app/main.py` — app boot, lifespan, DB pool
2. `src/app/checkpoint/postgres.py` — `AsyncPostgresSaver` lifecycle (one-time `.setup()` in lifespan)
3. `src/app/agents/state.py` — `AgentState` TypedDict
4. `src/app/agents/coordinator.py` + `prompts/coordinator.md` — classify + reject branch
5. `src/app/agents/graph.py` — minimal StateGraph: `coordinator → {reject, END}`
6. `src/app/streaming/translator.py` + `streaming/agui_emitter.py`
7. `src/app/api/sse.py` + `api/routes/chat.py`

**Wave 2 — HITL + skill_agent (skills first; categories/proficiency reuse the same plumbing):**
8. `alembic/versions/0001_v1_schema.sql` — single migration: extensions, partial unique index, type fix, self-FKs, `embedding`/`search_text` columns + HNSW/GIN indexes (DDL is in *Database schema (v1 target)* above)
9. `src/app/schemas/taxonomy.py` — Pydantic models from the SQL schema (incl. `SearchSkillsArgs`, `ExtractSkillsArgs`)
10. `src/app/models/embedding_registry.py` + `embeddings:` block in `config/agents.yaml`
11. `src/app/db/repositories/skills_repo.py` — atomic versioning SQL **+ write-side embedding pipeline inside the txn**
12. `src/app/db/repositories/search_repo.py` — hybrid trgm + pgvector SQL (returns ranked rows for RRF)
13. `src/app/tools/skill_tools/skills.py` — `get/create/update_skill`, `change_skill_status`
14. `src/app/tools/skill_tools/search.py` — `search_skills` (RRF over trgm+vector) + `extract_skills_from_text`
15. `src/app/tools/factory.py` + `tools/registry.py` + `config/tools.yaml`
16. `src/app/agents/review.py` — interrupt node
17. `src/app/agents/skill_agent.py` — supervisor sub-agent + `prompts/skill_agent.md` (tool-selection guidance: filter → `get_skills`, NLP → `search_skills`, JD → `extract_skills_from_text`)
18. `src/app/api/routes/resume.py`

After v1 ships: add categories (`categories_repo`, `categories.py`, registry entries), proficiency_levels, and the `change_skill_status` flow. Each one is config + a couple of files; no agent or graph changes.

## Open risks / decisions to revisit

1. **Schema migration is part of v1 setup.** The `0001_v1_schema.sql` migration changes existing tables (drop blocking unique constraint, fix `int4 → int8`, add self-FKs, add `embedding`/`search_text` columns + indexes). If this DB is shared with another live consumer, coordinate the deploy — `pg_trgm`/`pgvector` extensions need superuser to install, and the partial-unique-index swap requires no concurrent writes mid-migration. Solo-owned DB: just run it.
2. **Tool-call-level vs node-level interrupt.** Chose tool-call-level via dedicated `review_tools` node. More flexible (per-tool approval policy) than `compile(interrupt_before=["tools"])`. Worth a second opinion before locking.
3. **Supervisor vs hand-rolled router.** `langgraph-supervisor` is convenient and forward-compat for future agents; if v1 had only the skill_agent forever, a plain conditional edge would be simpler. Keeping supervisor for extensibility.
4. **AG-UI `CUSTOM` for approvals.** AG-UI does not yet have a first-class `INTERRUPT`/`APPROVAL` event — we're conventionalizing on `CUSTOM(name="approval_request")`. If the spec adds a native event later, swap one line in the translator.
5. **Checkpointer schema namespacing.** `AsyncPostgresSaver.setup()` should write to a dedicated `langgraph` schema, not `public`, so app migrations stay clean. Configure at first migration.
6. **SSE close-on-interrupt vs long-lived SSE.** Chose close-on-interrupt; resume is a fresh POST. Simpler, plays nice with proxies/timeouts. Revisit if product wants real-time form interaction without a reconnect.
7. **`thread_id` is client-generated and unauthenticated in v1.** Trivially spoofable. Resume endpoint is effectively "write to any thread." Fine for local dev — gate the resume endpoint behind auth before any non-local deploy. Document loudly in README.
8. **MCP-UI not adopted in v1.** You asked about MCP-UI options; for v1 the chat shell renders forms from `json_schema` (driven by Pydantic models), which is simpler and decoupled from any MCP server. Worth revisiting later if specific tools want to ship their own UI fragments — `mcp-ui` resources can be embedded as a `CUSTOM` event payload without disrupting the rest of the protocol.
9. **Embedding cost on every write.** Every `create_skill` / `update_skill` synchronously calls the embedding API. Latency budget for an approval response should account for this (~100–300 ms typical for OpenAI). If it becomes a bottleneck, move embedding to an `asyncio.create_task(...)` background write with an `embedding IS NULL` reconciliation job — but then `search_skills` will briefly miss new rows. Acceptable trade-off either way; default is sync.
10. **Phrase extractor for `extract_skills_from_text`.** Two options: (a) call an LLM to extract candidate phrases (high quality, costs an LLM call per JD); (b) spaCy noun-chunk extraction (free, lower precision). Default (a) using the same `skill_agent` model; expose a config knob to switch.
