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
| LLM adapter | `app/adapters.py` | Provider-independent structured generation | **Implemented** |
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
| LLM provider | Structured generation | Gemini free tier (test double in tests) | **Implemented** |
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
3. The adapter retries temporary failures (rate limits, server errors, timeouts, connection errors) up to
   `LLM_MAX_RETRIES` times. The SDK's own retries are switched off, so there is only one retry loop.
   - Waits grow 1, 2, 4… seconds, or follow the provider's `Retry-After` exactly. No wait exceeds 30 seconds.
   - `LLM_DEADLINE_SECONDS` limits the whole call, attempts and waits together, and cancels an attempt in
     progress.
   - If `Retry-After` is over 30 seconds or longer than the time left, the call fails at once and says why.
4. An unfinished answer is rejected. A finished one is validated by Pydantic in strict mode, because
   Gemini ignores some schema rules, such as minimum text length.
5. The caller gets a typed object, `LLMProviderError` (the call failed) or `LLMResponseError` (the answer
   was unusable). The second keeps the raw text so the extraction service can build a corrective retry.

## Planned persistence

A single SQLite file, with the schema committed in the repository, will hold sources and refusals,
segments, proposals with revisions, approval events, the tracker write log, chat signals and FTS5
indexes. Foreign keys must be switched on for every connection, because SQLite leaves them off by
default.

## Input formats (sample data)

**Meeting:** two files that share the source ID as their name, so consent can be checked before the
transcript is even opened.

- `data/meetings/<source_id>.json` holds `source_id`, `source_type`, `title`, `started_at` (ISO 8601 with UTC
  offset), `timezone`, `duration_seconds`, `channel_id`, `consent` (boolean) and `participants` (name, role,
  organization).
- `data/meetings/<source_id>.txt` holds one segment per line in UTF-8: `[HH:MM:SS] Speaker: text`. The time
  counts from the start of the meeting, increases on every line and identifies the segment. The speaker
  must be a listed participant.

**Chat:** one JSON export under `data/chat/`.

- `channels`: `channel_id`, `name`, `channel_type` (`project` or `direct_message`), `consent` and `members`.
- `messages`: `message_id`, `channel_id`, `author`, `timestamp` (with UTC offset), `text` and `thread_id`, which
  is the ID of the thread's first message, or `null` for a message that is not a reply.

A meeting's `channel_id` links it to a chat channel, which is how digests combine both.

## Retrieval and scheduling

- **Retrieval:** FTS5 with BM25 ranking over segments and approved records, with bounded results
  passed to the model. Answers whose citations do not match retrieved text are rejected.
- **Scheduling:** APScheduler 3.x inside the backend process, firing at `DIGEST_TIME` in
  `APP_TIMEZONE`. A clock override lets the job be demonstrated at any time.

## Roadmap

The ten phases are fixed by the project owner. Only one phase is implemented at a time.

| Phase | Focus | Capabilities |
|---|---|---|
| 1 | Project foundation: configuration, health endpoint, LLM adapter | — |
| 2 | Synthetic datasets and golden evaluation labels | — |
| 3 | Secure ingestion and consent | M1, M2 |
| 4 | Grounded extraction of actions, decisions and risks | M3, M4, M5 |
| 5 | Human approval and mock tracker | M6, M7 |
| 6 | Historical question answering and retrieval | M8 |
| 7 | Chat intelligence | M9 |
| 8 | Scheduled digest | M10 |
| 9 | Streamlit integration and security hardening | All |
| 10 | Final evaluation, packaging, documentation and demo | All |

## Requirement traceability

| ID | Priority | Requirement | Phase | Main acceptance check |
|---|---|---|---|---|
| M1 | MUST | Ingest and normalize | 3 | Malformed file rejected; store intact |
| M2 | MUST | Consent gate | 3 | Refused source yields no model call and no items |
| M3 | MUST | Actions | 4 | Recall ≥ 0.7; owner accuracy ≥ 0.9; 0 fabricated quotes; 0 invented dates |
| M4 | MUST | Decisions | 4 | All 3 golden decisions found; deferred proposal absent |
| M5 | SHOULD | Risks | 4 | Both golden risks found; severity supported by the quote |
| M6 | MUST | Approval queue | 5 | Pending and rejected writes fail at service and API level |
| M7 | MUST | Tracker writes | 5 | 3 approvals and 2 re-runs leave exactly 3 items; all attempts logged |
| M8 | MUST | Cited Q&A | 6 | Correct source in top 3 for 5 questions; the sixth is "not found" |
| M9 | SHOULD | Chat signals | 7 | Precision ≥ 0.7; no direct messages stored |
| M10 | SHOULD | Scheduled digest | 8 | Clock-override run has no unapproved or uncited lines |
| M11–M13 | SHOULD / COULD | Excluded | — | See `docs/decisions.md` |
