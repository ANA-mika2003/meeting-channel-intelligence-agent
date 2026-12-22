# Architecture

> **Status:** this describes the target design. Only the parts marked **Implemented** in the
> component table exist in code. The README status table is the authority on what works.

## Governing principle

The LLM proposes and reasons. The backend validates and enforces. Humans authorize. The execution
service acts.

## System overview (target)

```mermaid
flowchart LR
    UI[Streamlit UI] -->|HTTP only| API[FastAPI]
    API --> ING[Ingestion + consent gate]
    API --> APP[Approval service]
    API --> QA[Retrieval and Q&A]
    ING --> EXT[Extraction + validation]
    EXT <-->|structured output only| LLM[[LLM adapter]]
    QA <-->|structured output only| LLM
    EXT -->|pending proposals| DB[(SQLite + FTS5)]
    APP <--> DB
    QA <--> DB
    APP -->|approved revision only| TRK[Tracker service]
    TRK --> MOCK[[Tracker adapter: local mock]]
    TRK -->|write log| DB
    SCH[APScheduler] --> DIG[Digest service]
    DB --> DIG
    DIG --> FILES[/Digest files/]
```

Everything runs on one machine as a modular monolith: one backend process (including the
scheduler) and one UI process.

## Components

| Component | Module | Responsibility | Status |
|---|---|---|---|
| Configuration | `app/config.py` | Load and validate settings; protect the API key | **Implemented** |
| API | `app/main.py` | Routing and request validation only | **Implemented:** health endpoint only |
| LLM adapter | `app/adapters.py` | Provider-independent structured generation | **Implemented;** live call not yet verified |
| Persistence | `app/db.py` | Schema, connections, transactions | Planned |
| Domain schemas | `app/schemas.py` | Pydantic models for records and API payloads | Planned |
| Ingestion | `app/ingestion.py` | Consent gate, parsing, normalization, stable source IDs | Planned |
| Extraction | `app/extraction.py` | Chunk, extract, verify quotes, retry, deduplicate | Planned |
| Approval | `app/approval.py` | Proposal state machine and audit trail | Planned |
| Tracker | `app/tracker.py` | Execute approved actions once; log every attempt | Planned |
| Retrieval | `app/retrieval.py` | FTS5 search and cited answers | Planned |
| Chat | `app/chat.py` | Exclude DMs, classify signals, discard noise | Planned |
| Digest | `app/digest.py` | Scheduled per-channel digest | Planned |

## Planned end-to-end flow

1. **Ingest.** Read the metadata and check consent first. Anything but boolean `true` produces a
   refusal record and stops: the content is not parsed, stored or sent to a model.
2. **Normalize.** Produce ordered segments (speaker, start time, text) under a stable source ID. A
   malformed file is rejected with a reason, inside a transaction, so nothing partial remains.
3. **Extract.** Split the transcript into overlapping chunks on segment boundaries, call the LLM
   adapter per chunk with a response schema, then validate each item. Quotes must be literal
   substrings of the source. Failures go back to the model for a bounded number of retries. Results
   are deduplicated across chunks.
4. **Queue.** Each surviving item becomes a `pending` proposal holding the original model output.
5. **Review.** A human approves, edits or rejects. Edits create a new revision.
6. **Execute.** The tracker service revalidates the approval and writes once through the adapter.
7. **Ask.** Questions run against FTS5. Every claim cites a source; no support means "not found".
8. **Digest.** The scheduler builds a per-channel file from approved items only.

## Backend approval boundary

Approval is a property of the data, not of the interface. It is planned at three levels:

- **API:** there is no endpoint that writes to the tracker without naming a proposal.
- **Service:** only an `approved` proposal whose current revision and payload hash match the approval
  can be executed. This is rechecked immediately before the write.
- **Persistence:** database constraints restrict states and make the write key unique, so repeated
  execution cannot create a duplicate.

The safe default is inaction: a proposal nobody reviews stays `pending`. Without authentication (out
of scope), the approver identity is a self-declared name recorded for audit.

## External adapter boundaries

| External system | Interface | Local implementation | Status |
|---|---|---|---|
| LLM provider | Structured generation | Gemini free tier (test double in tests) | **Implemented;** live call not yet verified |
| Work tracker | Only the operations M7 needs | Mock over a local table, messy seed data | Planned |
| Chat workspace | Read exported messages | Mock reading a local export file | Planned |

Each interface lists only operations the agent uses, and one factory selects the implementation from
configuration. The test for every adapter: a real integration needs one new class and one changed
line of wiring.

The LLM adapter has no tool-calling parameter at all, so model output can only ever be data.

### How a structured model call works (implemented)

1. `create_llm_client(settings)` picks the provider and fails clearly if its key is missing.
2. `generate_structured(prompt, Schema)` sends one stateless request (`store=false`, no tools) with the
   JSON Schema generated from the Pydantic model.
3. The SDK retries temporary failures (connection errors, rate limits, server errors) up to
   `LLM_MAX_RETRIES` times, with `LLM_TIMEOUT_SECONDS` applied to each attempt.
4. An unfinished answer is rejected. A finished one is validated by Pydantic in strict mode, because
   Gemini ignores some schema rules, such as minimum text length.
5. The caller gets a typed object, `LLMProviderError` (the call failed) or `LLMResponseError` (the answer
   was unusable). The second keeps the raw text so the extraction service can build a corrective retry.

## Planned persistence

A single SQLite file, with the schema committed in the repository, will hold sources and refusals,
segments, proposals with revisions, approval events, the tracker write log, chat signals and FTS5
indexes. Foreign keys must be switched on for every connection, because SQLite leaves them off by
default.

## Retrieval and scheduling

- **Retrieval:** FTS5 with BM25 ranking over segments and approved records, with bounded results
  passed to the model. Answers whose citations do not match retrieved text are rejected.
- **Scheduling:** APScheduler 3.x inside the backend process, firing at `DIGEST_TIME` in
  `APP_TIMEZONE`. A clock override lets the job be demonstrated at any time.

## Roadmap

Phase 1 was specified by the project owner. **Phases 2–10 are a proposed split** and will follow the
owner's instruction for each phase. Evaluation begins with the first extraction capability, not at
the end.

| Phase | Focus | Capabilities |
|---|---|---|
| 1 | Foundation: configuration, health endpoint, LLM adapter | — |
| 2 | Synthetic data, database schema, ingestion, consent gate | M1, M2 |
| 3 | Action extraction and the first evaluation metrics | M3 |
| 4 | Approval queue and enforcement | M6 |
| 5 | Tracker adapter, mock and idempotent writes | M7 |
| 6 | Decision and risk extraction | M4, M5 |
| 7 | Search and cited question answering | M8 |
| 8 | Chat ingestion and signal classification | M9 |
| 9 | Scheduled digest | M10 |
| 10 | Full evaluation, hardening, packaging, demo preparation | All |

## Requirement traceability

| ID | Priority | Requirement | Phase | Main acceptance check |
|---|---|---|---|---|
| M1 | MUST | Ingest and normalize | 2 | Malformed file rejected; store intact |
| M2 | MUST | Consent gate | 2 | Refused source yields no model call and no items |
| M3 | MUST | Actions | 3 | Recall ≥ 0.7; owner accuracy ≥ 0.9; 0 fabricated quotes; 0 invented dates |
| M4 | MUST | Decisions | 6 | All 3 golden decisions found; deferred proposal absent |
| M5 | SHOULD | Risks | 6 | Both golden risks found; severity supported by the quote |
| M6 | MUST | Approval queue | 4 | Pending and rejected writes fail at service and API level |
| M7 | MUST | Tracker writes | 5 | 3 approvals and 2 re-runs leave exactly 3 items; all attempts logged |
| M8 | MUST | Cited Q&A | 7 | Correct source in top 3 for 5 questions; the sixth is "not found" |
| M9 | SHOULD | Chat signals | 8 | Precision ≥ 0.7; no direct messages stored |
| M10 | SHOULD | Scheduled digest | 9 | Clock-override run has no unapproved or uncited lines |
| M11–M13 | SHOULD / COULD | Excluded | — | See `docs/decisions.md` |
