# Architecture

> **Status:** all parts in the component table exist in code. Whether a capability works well enough is a different
> question: the README status table is the authority on that.
> The [system overview](#system-overview) is the short version of this note. The rest is reference.

## Governing principle

The LLM proposes and reasons. The backend validates and enforces. Humans authorize. The execution
service acts.

## System overview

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
    DIG -->|digests, run log| DB
    API --> DIG
```

Everything runs on one machine as a modular monolith: one backend process (including the
scheduler) and one UI process.

## Components

| Component | Module | Responsibility | Status |
|---|---|---|---|
| Configuration | `app/config.py` | Load and validate settings; protect the API key | **Implemented** |
| API | `app/main.py` | Routing and request validation only | **Implemented** |
| LLM adapter | `app/adapters.py` | Provider-independent structured generation | **Implemented** |
| File adapters | `app/adapters.py` | Bounded reads of local files and uploads | **Implemented** |
| Persistence | `app/db.py` | Schema, connections, transactions | **Implemented**, including the search index |
| Domain schemas | `app/schemas.py` | Pydantic models for records and API payloads | **Implemented** |
| Ingestion | `app/ingestion.py` | Consent gate, parsing, normalization, storage, listings | **Implemented** |
| Chunking | `app/chunking.py` | Overlapping chunks along speaker turns | **Implemented** |
| Extraction | `app/extraction.py` | Prompts, model calls, corrective retries, time limits | **Implemented** |
| Grounding | `app/grounding.py` | Check evidence, owners and topics; merge repeated findings | **Implemented** |
| Dates | `app/dates.py` | Turn quoted wording into a date by fixed rules; check days in answers | **Implemented** |
| Proposals | `app/proposals.py` | Runs, consent recheck, storing and reading proposals | **Implemented** |
| Approval | `app/approval.py` | Edit, approve and reject; audit trail | **Implemented** |
| Tracker | `app/tracker.py` | Execute approved actions once; log every attempt | **Implemented** |
| Retrieval | `app/retrieval.py` | Read-only full-text search over eligible records | **Implemented** |
| Questions | `app/qa.py` | Ask the model, verify every citation | **Implemented**, two complete live runs |
| Chat | `app/chat.py` | Consent per channel, exclude DMs, store signals only | **Implemented** |
| Signals | `app/signals.py` | Batches, model calls, complete and valid classes | **Implemented**, one complete live run |
| Prompt files | `app/prompts.py` | Load a prompt with its version | **Implemented** |
| Digest rules | `app/digest.py` | Select, rank and word approved records | **Implemented** |
| Digest service | `app/digest_runs.py` | Make a digest once, store, list and render it | **Implemented** |
| Scheduler | `app/scheduler.py` | Daily job for every channel | **Implemented** |
| Status | `app/status.py` | Counts and configuration for the overview | **Implemented** |
| Interface | `ui/` | Pages, one-time requests, safe text. HTTP only | **Implemented** |
| Startup | `run.py` | Start, check and stop backend and interface | **Implemented** |

## End-to-end flow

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
8. **Digest.** The scheduler makes one digest per channel from approved items only. It can be downloaded as a file.

## Backend approval boundary (implemented)

Approval is a property of the data, not of the interface. It is enforced at three levels:

- **API:** there is no endpoint that writes to the tracker without naming a proposal.
- **Service:** only an `approved` proposal whose current revision and payload hash match the approval
  can be executed. This is rechecked immediately before the write.
- **Persistence:** triggers refuse a status without a matching review and a job without a matching
  approval. The write key is unique, so repeated execution cannot create a duplicate.

The safe default is inaction: a proposal nobody reviews stays `pending`. Without authentication (out
of scope), the approver identity is a self-declared name recorded for audit.

### How review and tracker writes work (implemented)

A proposal's **review status** and its **execution status** are separate. A failed write does not undo an approval.

```mermaid
stateDiagram-v2
    direction LR
    pending --> pending: edit (new revision)
    pending --> approved: approve
    pending --> rejected: reject
    approved --> pending: edit (job cancelled)
    approved --> rejected: reject (job cancelled)
```

Once the tracker item exists, no transition is allowed any more. `rejected` is final.

**Review** (`app/approval.py`). Each operation is one write transaction. It checks consent, the expected revision and
the status, and only then changes anything. So if two reviewers act on the same revision, the second gets a conflict.

- **Edit.** Only these fields can change: description, owner and date of an action; description, rationale and
  alternatives of a decision; description, area, severity, its reason and owner of a risk. Each correction is
  stored with the old value, the new value, the author and the reason. The API lists such fields in
  `human_corrected_fields`, so they are never mistaken for something the source says.
- **Approve.** The request names the revision and the SHA-256 hash of its payload. Before storing, every quote is
  compared with the source again. For an action, an execution job is stored in the same transaction.
- **Reject.** Needs a reason and cancels a job that has not succeeded.

**Execution** (`app/tracker.py`). `execute()` takes a proposal ID and nothing else. In one write transaction it:

1. loads the stored state and checks: kind is action, status is approved, consent, hash of the payload, quotes, and
   a valid job whose approval has the current revision and hash;
2. returns `deduplicated` if the job has already succeeded;
3. otherwise calls the tracker with a key that never changes for a proposal, marks the job as succeeded and logs it.

| Outcome | HTTP | Meaning |
|---|---|---|
| `created` | 200 | Item written |
| `deduplicated` | 200 | The item existed already; nothing written |
| `blocked` | 409 | A check refused the write. The tracker was not called |
| `failed` | 502 | The tracker did not accept the item. Nothing is lost, repeating is safe |

`POST /approve` answers 200 whenever the approval was stored; its `execution` field holds the outcome of the write.

**Failures.** If a check or the tracker refuses, the transaction is rolled back and the attempt is logged in a new one.
If the process dies, the job is still queued, and `POST /tracker/recover` executes it. The attempt is not lost either: its
start is stored first in `open_write_attempts`, and an entry older than one minute is moved to the write log as
interrupted, at the next start or the next write. The mock writes in the same
transaction as the job status, so there is no moment at which only one of them is stored. A real tracker cannot do
that: there, the key must prevent the duplicate after a lost answer.

**Complexity**, for *N* proposals, *r* revisions of one and *q* quotes: finding a proposal, its job or an item by key
is one index lookup, O(log N). Review and execution read the proposal's own history and cited segments, O(r + q).
Recovery handles at most `limit` jobs per request. A write holds the database's single write lock, so other writes
wait for it.

## External adapter boundaries

| External system | Interface | Local implementation | Status |
|---|---|---|---|
| LLM provider | Structured generation | Gemini free tier (test double in tests) | **Implemented** |
| Document store | Read one file, up to a size limit | Local files and uploads | **Implemented** |
| Work tracker | Create an item, list items | Mock over a local table, messy seed data | **Implemented** |
| Chat workspace | Read one export file (same interface as documents) | Local files and uploads | **Implemented** |

Each interface lists only operations the agent uses, and one factory selects the implementation from
configuration. A real integration needs one new class, its name in the settings and one line in the factory. Agent logic,
prompts and schema stay as they are.

**One limit applies to the tracker.** The mock lives in the application database, so `execute()` calls it inside the write
transaction. A remote tracker works there too, and the key prevents a duplicate after a lost answer. But while it answers, no other
write is possible. In a test with a stand-in that took 8 seconds, another approval failed after about 5 seconds with "database is
locked". Before a slow tracker is connected, the call has to move out of the transaction, which needs one more job state, "in
progress", with an expiry time (D36). That changes `app/tracker.py` and the schema, but not the interface.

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

### How meeting ingestion works (implemented)

`ingest_meeting()` is the only way for a meeting into source storage. The API, the seed script and the tests all use it.

1. **Metadata.** Read at most 64 KB of JSON. Duplicate keys are rejected, because a second `consent` key would
   silently override the first.
2. **Consent gate.** Anything but the boolean `true` is refused before the other fields are judged and before
   the transcript is opened.
3. **Transcript.** Read at most 2 MB of strict UTF-8 and parse it in one pass. The first problem rejects the
   whole file. Nothing is repaired, and the text is kept exactly as written.
4. **Store.** Source, segments and audit row are written in one transaction, or not at all.

| Outcome | HTTP | Meaning |
|---|---|---|
| `accepted` | 201 | Stored |
| `duplicate` | 200 | Identical metadata and content already stored; nothing changed |
| `refused_without_consent` | 403 | Transcript never opened |
| `rejected_conflict` | 409 | Same ID with different content or metadata, or same transcript under another ID |
| `rejected_too_large` | 413 | A file is over its limit |
| `rejected_invalid_metadata` | 422 | Metadata breaks the format |
| `rejected_as_malformed` | 422 | Transcript breaks the format |

Every attempt is recorded with its time, outcome, reason and source ID (only if well formed). Reasons name a field
or line number, never the content.

**Where consent is enforced:** in the service (the gate above), in the metadata schema (`consent` can only be
`true`) and in the database (`CHECK (consent = 1)`).

**Complexity**, for a transcript of *n* bytes and *s* segments: parsing takes O(n) time and memory, storing takes
O(s log N) for the index updates in a table of N rows, and duplicate checks are two index lookups. Listings use
indexed cursors, so a page of *k* rows costs O(log N + k) wherever it is.

## Persistence

A single SQLite file holds sources, segments and ingestion attempts. The schema is in `app/db.py`. Foreign keys
are switched on for every connection, because SQLite leaves them off by default. Triggers block any change
to stored evidence.

For extraction it also holds runs, model calls, proposals, revisions and evidence; for review and execution, reviews,
execution jobs, write attempts and the mock tracker's items; for questions, the search index; for chat, the consented
channels and the messages that are signals; for digests, the digests, their items and a log of all runs.

**Migrations.** `PRAGMA user_version` holds the schema version, now 8. `MIGRATIONS` in `app/db.py` lists one script per
version. A new database runs all of them and an older one only those it lacks, so both end up the same. All
steps share one transaction: after an error, the file is as it was before.

What the database itself guarantees for proposals:

- A quote must be a literal part of the cited segment, and the segment must belong to the proposal's source.
- A new proposal is `pending`. Another status needs a review of the current revision with the same payload hash.
- A job needs an approved action. A proposal has at most one job that is not cancelled.
- A proposal with such a job cannot change its status or revision.
- Reviews and write attempts cannot be changed or deleted.
- Original model output, evidence, revisions and finished runs cannot be changed or deleted.
- The same finding cannot be stored twice, and a source can have only one running extraction.
- A channel has one scheduled digest per local day and slot, and at most one preview. Every item in it needs evidence, a source with consent and an
  approval of its current revision by the cutoff. Digests and their log cannot be changed or deleted.

### How extraction works (implemented)

`process_source()` in `app/proposals.py` runs one source from claim to stored result. `POST /sources/{id}/extraction`
calls it, and so does an upload of a new meeting. **Seeding never does**, so `seed.py` makes no model calls.

1. **Claim.** One write transaction checks consent, refuses if another extraction of the source is running, and
   finds the parts that earlier runs already processed. If none are left, the earlier run is returned.
2. **Chunk.** Turns are added in order up to `CHUNK_TARGET_TOKENS` (1500). The next chunk repeats the last turns, up to
   `CHUNK_OVERLAP_PERCENT` (18%). A turn longer than the overlap is cut at spaces; its parts keep their ID, time and
   speaker. Tokens are estimated as one per three bytes, which matched Gemini's own count within 2% for both sample
   transcripts.
3. **Ask.** Before every call, consent is read from the database again and the prompt length and remaining time are
   checked. The prompt combines the rules, actions, decisions and risks files. The transcript comes last, as data.
4. **Check.** Every quote must be in the segment it cites. Speaker and time come from that segment. An owner must be
   named in the quote or commit themselves in it. Deadlines are quoted by the model and resolved by `app/dates.py`.
5. **Correct.** Rejected items go back to the model with the reason, up to `EXTRACTION_MAX_ATTEMPTS`. After that, an
   unsupported owner, deadline, reason or severity becomes `UNSPECIFIED` with an open question. An item without
   valid evidence of its own is dropped and reported.
6. **Combine.** Findings from the same words in two chunks are merged by rule. If several chunks had findings, one more
   call asks which items repeat or overturn each other. Its answers are suggestions: a merge is refused if the
   owners differ, and only a verified later deferral can overturn a decision. A decision whose own words put the
   matter off is held back, whatever standing the model gave it. If only a later statement suggests that, the decision
   gets a question for the reviewer. If the comparison fails, possible repeats get one too.
7. **Store.** Model answers, pending proposals and the outcome are written in one transaction. Ideas, deferrals and
   withdrawals are not proposed, but stay in the run with their quotes.

| Outcome | HTTP | Meaning |
|---|---|---|
| `succeeded` | 201 | Every chunk processed, proposals stored |
| `empty` | 201 | Every chunk processed, nothing to propose |
| `partial` | 201 | Valid proposals stored, but a chunk, an item or the comparison failed. Repeating processes only failed chunks |
| `failed` | 502 | No chunk could be processed. Repeating starts again |
| Earlier run | 200 | Already processed; the model was not used |

**Complexity**, for *n* characters, *s* segments, *c* chunks and *k* findings: chunking takes O(n). Checking a finding
is a dictionary lookup plus a search in one segment; only a wrong segment number triggers a search of the chunk, to
give a helpful correction. Merging compares only findings that cite the same segment, so it is close to O(k log k)
for the final sort. There are at most *c* × attempts extraction calls and one comparison, which may itself be
repeated. The time limit ends a run in `EXTRACTION_DEADLINE_SECONDS`, whatever the length of the meeting.

### How chat is classified (implemented)

`ingest_chat()` in `app/chat.py` is the only way in. The API and the command `python -m app.chat` both use it. A chat
message is stored as a segment, so evidence, review and search treat it like a spoken turn.

1. **Consent of the export.** The file is one JSON document, so it must be read to find its `consent`. Anything but the
   boolean `true` stops here.
2. **Channels.** Only a `project` channel whose own `consent` is `true` is kept. Direct messages are excluded even with
   consent. An unknown type rejects the file, because it could be another kind of private conversation.
3. **Messages.** Those of excluded channels are skipped after reading only their `channel_id`. The others are
   validated: unique ID, time with offset and not after the export, author among the members, and a `thread_id` that is
   the first message of a thread in the same channel. One problem rejects the file, without partial repair.
4. **Register.** The source and its channels are stored, but **no message**. An unclassified message may be noise, so
   it exists only in memory.
5. **Batches.** Up to `CHAT_BATCH_MESSAGES` (60) consecutive messages of one channel, and at most half of the allowed
   prompt. A batch also shows up to 6 messages before it and 12 thread starts as context.
6. **Ask.** Each message gets a number. The model returns a class and a confidence for each number, and nothing else.
   IDs, authors and texts are never taken from its answer.
7. **Check.** Every message needs exactly one valid answer, and there may be no other number. Otherwise the whole batch
   is asked again, up to `EXTRACTION_MAX_ATTEMPTS`. After that it is **failed**, which is not the same as noise.
8. **Store.** Signals, their pending proposals, the index entries and the outcome are written in one transaction, after
   one more consent check. Noise is dropped.

The answer reports the ingestion outcome with the codes of a meeting upload, plus `classification`, which has the form
and the statuses of an extraction run. A finished upload that is repeated makes no call. An incomplete one is finished
by uploading the file again: finished batches are skipped.

**Signals and approval.** A signal is a proposal of the kind `signal`, whatever its class. It goes through the same
queue as an action, and a reviewer can correct its class and wording. The approval service, the tracker service and the
database create tracker writes only for the kind `action`, so a request in a chat can never become a ticket by itself.

**No duplicates.** The hash of an export covers only eligible messages. A message is identified by channel and message
ID across all exports. If a later export contains it again, it is not classified, stored or proposed again; if its text
has changed, the export is a conflict. Messages that were noise are unknown, so a later export asks about them again.

**What is kept from the model.** A valid answer holds only numbers, classes and confidences and is stored for audit. An
answer in the wrong form is not stored, because it could repeat the text of a noise message.

**For the digest.** An approved signal has its class, channel and sent time in indexed tables, so a day's
approved signals of a channel can be selected without reading the export again.

**Complexity**, for *n* messages in *b* batches: validation uses dictionaries and takes O(n), sorting O(n log n), and
batching one pass. Checking an answer is O(size of the batch). Storing takes a fixed number of index operations per
signal. There are at most *b* × attempts model calls, and two provider failures in a row end the run.

## Input formats (sample data)

**Meeting:** two files that share the source ID as their name, so consent can be checked before the
transcript is even opened.

- `data/meetings/<source_id>.json` holds `source_id`, `source_type`, `title`, `started_at` (ISO 8601 with UTC
  offset), `timezone`, `duration_seconds`, `channel_id`, `consent` (boolean) and `participants` (name, role,
  organization).
- `data/meetings/<source_id>.txt` holds one segment per line in UTF-8: `[HH:MM:SS] Speaker: text`. The time
  counts from the start of the meeting and never goes backwards. Several turns may start in the same second, so
  the segment ID, which contains the line order, identifies a segment, not the time. The speaker
  must be a listed participant.

**Chat:** one JSON export under `data/chat/`.

- `consent` (boolean) covers the whole export. A channel is processed only if the export **and** the channel
  both have `consent: true`. Direct messages are excluded by channel type, whatever the consent.
- `channels`: `channel_id`, `name`, `channel_type` (`project` or `direct_message`), `consent` and `members`.
- `messages`: `message_id`, `channel_id`, `author`, `timestamp` (with UTC offset), `text` and `thread_id`, which
  is the ID of the thread's first message, or `null` for a message that is not a reply.

A meeting's `channel_id` links it to a chat channel, which is how digests combine both.

## How questions are answered (implemented)

### The index

`search_documents` has one row per searchable record: every segment, and every proposal in its **approved** revision.
The FTS5 table `search_index` is built on it and stores no text of its own. Ingestion and review update it in the
same transaction as the record itself. An edit or rejection removes the proposal's row at once. Schema version 5
fills the index for records that already existed, with the same SQL statements. A stored chat message is a segment, and
its context is the first message of its thread instead of its neighbours, which often belong to other conversations.
A `record_type` that the search does not know is ignored.

Each row has three columns that count differently: the text (1.0), the speaker's name (0.5) and the turns directly
before and after (0.2). People say "Let's not do that today" without repeating the topic, and the neighbours name it.
Neighbouring text only helps to find a turn. It is not shown as part of it and cannot be quoted for it.

### Search (`app/retrieval.py`)

1. The question is split into words. Punctuation, common words and single letters are dropped, at most 32 terms stay,
   and each is quoted. So nothing in a question can act as search syntax.
2. A record matches if it shares any term, in any word form (Porter stemming). **BM25** ranks it: rare words count
   more, and so do short texts.
3. Every hit is checked again: the source and its channels have consent, the proposal is approved, and the revision is
   the current one. Text, speaker and time are read from the stored source, not from the index.
4. The best 20 passages are returned, cut to 1000 characters. If they come from fewer than three meetings or exports, the
   best passages of the next ones are added, so one long meeting cannot hide the others.
5. Sources are ranked separately: each distinct source ID, which is a meeting or a chat export, appears once, at the
   position of its best passage. The third source can therefore come from the sixth passage.

A chat message that nobody has reviewed can be cited, but only as `discussion`.

The connection is opened in SQLite's `query_only` mode, so a search cannot write.

### Answer (`app/qa.py`)

1. If the search finds nothing, the answer is `not_found` and the model is not asked.
2. The model gets the rules from `prompts/qa.md`, the question and the numbered passages in order of time. It has no
   tools. Its answer format allows only claims, passage numbers and quotes.
3. Before every call and once more at the end, all passages are checked for eligibility. If consent or an approval was
   withdrawn meanwhile, the request ends with a conflict.
4. Each citation must point to a passage that was shown, and its quote must be literally in it. It must share a topic
   word with the claim. Source, segment, time and speaker are added from storage.
5. If a quote says that something was put off, the claim must say so too. A claim that something was agreed is also
   refused if a passage of the same age or newer says that it was put off.
6. If a claim needs a second source for one of its parts and another passage has it, that one must be cited too (D70). Every day that
   a claim names must come from the quoted words, directly or by the rules for relative dates (D72).
7. Problems go back to the model, up to `QA_MAX_ATTEMPTS` (2). If any claim is still unverified, the whole answer is
   dropped, because a missing claim could turn the meaning around.

| Status | HTTP | Meaning |
|---|---|---|
| `answered` | 200 | Every claim has verified citations |
| `not_found` | 200 | The available sources do not contain the answer |
| `failed` | 502 | The model could not be reached, or its answer could not be verified. Says nothing about the sources |
| Conflict | 409 | The evidence changed while the question was being answered |
| No model | 503 | There are passages, but no API key is configured |

Every citation has a **basis**: `discussion` (somebody said it), `approved_record` (a reviewer approved it) or
`human_correction` (a reviewer set this value, and the source does not say it). For a correction, `quote` still shows
what was really said, `record_excerpt` shows the reviewed value, and the answer text is marked.

**Complexity.** For a question with *t* terms and *m* matching records, the search reads the index entries of the *t*
terms and sorts the matches: O(m log m). This is not constant: *m* grows with the amount of stored text, and a common
word can match a large part of it. Loading the at most 22 results and checking the citations is bounded. The model
call takes by far the longest.

## How digests are made (implemented)

A digest covers one channel and one local day, up to a cutoff. `app/digest.py` decides what is in it, `app/digest_runs.py`
stores it, and `app/scheduler.py` decides when it is made. No model is involved.

### What is eligible

All conditions are part of one SQL query, so no later code can forget one:

1. The source has consent, and so has every stored channel of a chat export.
2. The **current** revision is approved, and the review has the hash of exactly this payload.
3. The message was sent in this channel, or the meeting's metadata name this channel.
4. The approval was given at the cutoff or before.
5. The message was sent, or the meeting **ended**, between local midnight and the cutoff. Both limits are included.

"Local" means `APP_TIMEZONE`. Times are compared as instants, so the UTC offset in which a time was written does not
matter. A meeting past midnight belongs to the day it ends, and a meeting that is still going on is in no digest yet.

### Sections and order

| Section | Most | Records, in this order |
|---|---|---|
| Things that moved | 3 | Decisions from meetings and chat; then agreed actions, nearest due date first |
| Needs attention | 2 | Blockers and high risks; medium risks; other risks; requests from chat |
| To decide | 1 | Open questions from chat |

Within a rank, what was said first comes first, and the ID breaks ties, so the same records always give the same digest.

- **One quote, one item.** If two records rest on overlapping words, only one is shown. The sections choose in the order
  attention, decide, moved.
- **No padding.** A short digest says that it is short, and records that did not fit are counted.
- **No claim that work is done.** Lines start with "Decided" or "Agreed", because no source proves completion.
- **Citations.** Each item is checked against its stored source again and shows all its quotes. If a record was changed
  outside the application, no digest is made at all, because an incomplete one would look complete.

### Schedule and idempotency

APScheduler's `BackgroundScheduler` runs in the API process. FastAPI's lifespan starts and stops it. Its one job fires at
`DIGEST_TIME` in `APP_TIMEZONE` and makes the digest of every known channel. A failing channel is logged and does not
stop the others. A job that starts late, for example after the computer slept, still uses the time at which it was due.

`POST /digests` calls the same function with the current time or with `run_at`, the clock override. A time in the future
or without an offset is refused.

A digest is identified by channel, local date and slot. The slot is the local time with its UTC offset, such as
`18:00:00+05:30`, so it is one instant even when the clocks change. Looking for an existing digest, selecting and
storing happen in one write transaction, and the key is unique. Of two processes that run at the same moment, one makes
the digest and the other returns it. A digest made by hand is a preview with a key of its own, so it never takes the place
of the scheduled one. If the scheduled one exists, a manual request returns that. `digest_runs` records every attempt as `created`, `duplicate` or `failed`.

| Request | Result |
|---|---|
| `POST /digests` with `channel_id` and optional `run_at` | 201 new, 200 existing, 404 unknown channel, 422 unusable time, 409 a record was changed, 403 no consent |
| `GET /digests`, `GET /digest-runs` | Pages, newest first |
| `GET /digests/{digest_id}`, `.../markdown` | 200, 404, or 403 if a cited source has no consent any more |

In the Markdown file, special characters of source text are escaped and line breaks removed, so a message cannot add a
heading, a link or an item.

**Complexity**, for *a* approved records and *k* eligible ones: the query looks at every approved record once with indexed
lookups, and sorting takes O(k log k). At most six items are loaded in full, each compared with at most five others.
With *c* channels, the daily job takes O(c × a), which is fine for one team's records. An index over event times would be
the next step for more.

## The interface and startup (implemented)

`run.py` loads the settings, checks that both ports are free, and runs the backend in a thread. When `/health` answers, it
starts Streamlit as a child process, and waits for that as well. If either ends, both are stopped. At a stop, the
interface goes first. The backend then finishes its running requests, for at most ten seconds, and the scheduler waits for
a running job. The child process gets the address of the backend, but its environment holds no API key.

**One request per click** (`ui/components.py`). Streamlit runs a page again at every interaction, and a click during a
request starts a second thread for the same tab. Three rules follow from that:

- A click only *accepts* a request. The number of the turn is part of the button's key and is used up by it, so a second
  click on the same button is refused.
- A lock is held while the request is sent. A second thread waits and shows the outcome.
- The backend is the real protection: it recognizes repeated uploads, decisions, writes and digests by itself. Only a
  question has no key, so there the interface alone prevents a second model call.

**Text from sources** is shown with `st.text` or in tables, which interpret nothing. In captions and labels it is
escaped. No page uses raw HTML, and the browser loads nothing from other servers.

**Requests from other websites.** There is no login, so being on this computer is the only protection. The API refuses a
request whose `Origin` is another site, or whose `Host` is not its own name. The second check stops a website that points
its own name at 127.0.0.1. There is no CORS permission.

## Evaluation contract

> The rules were fixed here before any extraction existed. `evaluation/run_eval.py` measures extraction, chat, retrieval
> and answers and digests (`--suite`).

The reference is `data/golden.json`: 14 actions, 3 decisions, 2 risks, 6 questions, 20 chat labels, negative
cases and one digest. Only tests and evaluation may read it. Seeding, ingestion, extraction and retrieval never
load it, and a test fails if application code mentions it.

### Matching predictions to labels

Actions, decisions and risks are matched separately, one to one:

1. A prediction and a label may match if the prediction cites the same source and the same segment as one of
   the label's evidence entries (`evidence` or `also_accepted`), and their quotes share at least half of the
   words of the shorter quote.
   **Shared segments.** A closing recap names several actions in one segment, so the segment and quote alone
   cannot tell them apart. There, the predicted description must also contain one of the label's
   `identity_terms`, which describe the subject, such as "staging". Owner and date are never used for this.
2. Possible pairs are sorted by shared-word ratio, then by ID, and accepted from the top. Each prediction and
   each label is used once.
3. Owner, date and severity play no part in matching. Otherwise wrong values would drop out of the accuracy
   figures instead of lowering them.
4. A prediction left over is a **false positive**. If it could have matched a label that is already taken, it is
   also counted as a **duplicate**. Duplicates therefore never raise recall.
5. A prediction that matches only a `borderline` label is left out of recall and false positives and listed
   separately.

For P predictions and G labels in one source, matching takes O(P·G) comparisons plus sorting, and O(P·G)
memory. Both numbers are small. Evidence lookups use dictionaries, so each takes constant time.

### Metrics

| Metric | Definition | Target |
|---|---|---|
| Action recall | Matched action labels / 14 | ≥ 0.70 |
| Action false positives | Unmatched action predictions, with duplicates shown separately | Reported |
| Named-owner accuracy | Correct owners / matched actions whose label names an owner | ≥ 0.90 |
| Unspecified owners | Labels without an owner that are matched and returned as `UNSPECIFIED` | 2 of 2 |
| Fabricated quotes | Predictions of any type whose quote is not a literal substring of the cited segment | 0 |
| Invented dates | Predictions with a concrete date where the label says `UNSPECIFIED`, or with no matching label | 0 |
| Date accuracy | Correct dates / matched actions whose label has a concrete date | Reported |
| Decision recall | Matched decision labels / 3 | 3 of 3 |
| Deferred items recorded | Predicted actions or decisions that cite the discussion of the reporting module, in any wording | 0 |
| Risk identification recall | Matched risk labels / 2; a partial quote is enough | 2 of 2 |
| Fully grounded risk recall | Matched risk labels with the expected severity and quotes for both the risk and its severity / 2 | 2 of 2 |
| Risk severity | Matched risks with the expected severity | Reported |
| Retrieval | Answerable questions with an expected source ID among the first three *distinct* source IDs / 5 | 5 of 5 |
| Exact retrieval | The same, but each chat message counts as a source of its own | Reported |
| Evidence retrieval | Required passages in the top three results / all required passages, per question | Reported |
| Evidence citation | Required passages cited in the answer / all required passages, per question | Reported |
| Cross-source coverage | Cross-source questions with every required source retrieved, and with every one cited / 3 | Reported |
| Not found | The unanswerable question returns the explicit not-found answer | 1 of 1 |
| Chat precision | Mean of the five per-class precisions over the 20 labels | ≥ 0.70 |
| Chat per class | Precision and recall for each class | Reported |
| Chat evidence retention | Messages that questions depend on and that are not classified as noise / 3 | 3 of 3 |
| Direct-message leakage | Direct-message IDs or leak phrases found in storage, indexes or model prompts | 0 |
| Approval (Phase 5) | Tracker writes that succeed for pending or rejected records | 0 |
| Idempotency (Phase 5) | Tracker items after 3 approvals and 2 re-runs | Exactly 3 |

- **Owners** must equal the label's full name after trimming spaces and ignoring case. "Priya" alone is wrong,
  because Priya Nair and Priyanka Rao are easy to confuse.
- **Fabricated quotes** are counted on stored records, which must be zero, and on raw model output, which shows
  how often the check was needed. Comparison is exact: no trimming, case folding or fuzzy matching.
- **Invented dates** are deliberately strict: a dated false positive counts, but a duplicate is compared with the
  label it duplicates.
- **Retrieval:** a source is what has a source ID: a meeting or a chat export. Source IDs are ranked without repeats and
  independently of the ranks of the passages. The sample data has only three sources, so this target is easy to meet
  and shows little. The runner therefore also reports two stricter figures: with each chat message as a source of its
  own, and for the exact segment or message. *Changed on 2026-12-22 by the project owner's decision, after the first
  measurement:* until then, the target itself used single chat messages, and 4 of 5 questions met it. One hit is not enough to answer a cross-source question, so coverage of *all*
  its required sources and passages is reported too, for retrieval and for the citations in the answer.
- **Deferred items** may not be recorded as an action or a decision, not even as "postponed". Every prediction that cites a
  segment from the first proposal to the deferral counts, whatever its wording. Predictions that only sound like the
  matter and cite something else are listed for a person to check. The transcript itself stays searchable, so
  questions about the deferral can still be answered. *Changed on 2026-12-22 by the project owner's decision, after the
  first measurements:* until then, a description with a word such as "parked" was accepted, which let a false approval
  with that word pass. No saved result depended on it.
- **Risks** are counted twice. *Identified* follows the matching rules above, where a partial quote is enough. *Fully
  grounded* follows the brief, which wants a severity "defensible from the quote alone": the severity must be the expected one,
  and the quotes must contain at least half of the words of the labelled evidence and of the labelled severity evidence.
  *Added on 2026-12-22, after the first measurements.*
- **Hashes:** a report names the hash of the whole labels file and a second one of the labels without their review status.
  The second one shows that two reports used the same labels.
- **Chat evidence retention:** approvals, sign-offs and confirmations belong to the class `decision`. If the
  classifier called them noise, they would be discarded and the questions could no longer be answered.
- **Chat:** a missing or invalid class counts as a miss for the true class, and the precision target is not met while a
  labelled message has no class. Noise is never stored, so the runner derives it: a message of a completed batch that is
  not a signal was classified as noise.

**Empty denominators.** A ratio with nothing to divide by is printed as `n/a (0 cases)`, never as 0 or 1, and
does not meet its target. In the chat average, a class that was never predicted counts as precision 0. Counts
such as fabricated quotes are printed with the number of predictions checked, because "0 of 0" proves nothing.

### What each suite measures

| Suite | Model | What it says |
|---|---|---|
| `extraction` | Real | Quality of actions, decisions and risks |
| `chat` | Real | Quality of the classes, evidence kept, direct-message leakage |
| `retrieval` | None | What the search finds if every eligible message is kept, noise included. Not a measurement of M9 |
| `qa` | Real | Chat classification and answers together. Evidence lost as noise counts as a failure |
| `control` | Real | Whether the fixes for ownerless work, repeats and citations also work on invented cases outside the sample data |
| `digest` | None | Whether the digest rules hold for given records. The golden labels stand in for what the models would find |

With Gemini 3.5 Flash Lite, extraction and answers have two complete results: [before](../evaluation/results/flash_lite_run_2026-12-22.md) and
[after](../evaluation/results/flash_lite_run_4_2026-12-23.md) the fixes D68 to D72. Chat has one, from before; its code has not changed. `control`
has one, from after.

**One database, one kind of record.** Every run gets a new database unless `--database` names one to continue. Before
anything is stored or sent, the command refuses a database that holds the sources of the other data set (sample data or control
cases), and one with simulated records if the suite measures a real model (`evaluation/databases.py`). Suites on the same sample
data may share a database, for example `chat` and then `qa`. The digest suite always needs a new one.

### Digest check

This is a **historical replay**: the clock is set to 9 December 2026 at 18:00 for `meridian-rollout`. Two
cutoffs apply, both at the run time:

- **Source events:** only messages and meetings from that local day up to the cutoff.
- **Approvals:** only items approved by the cutoff. The approvals are simulated and listed in
  `simulated_approvals`, because real approvals will carry the date of the demonstration.

Every line must cite eligible, approved evidence, with three items moved, two needing attention and one to
decide. Risks and blockers need attention, and open questions are to decide. "Moved" covers confirmed decisions
and approved actions. Neither means the work is finished, so a line must say "decided" or "agreed", not "done".

`sparse_case` replays the quieter `harbor-delivery` channel with one approved item and one that is still
pending. The digest must be shorter, leave out the pending item and invent nothing.

A third replay approves **only the ineligible records**: another channel, another day or after the cutoff. The digest must
then be empty and count nothing as left out. Noise and direct messages have no stored record that could be approved.

### Reserved regression cases

These are not in the sample data and will be small inline test inputs:

- **Empty transcript** (Phase 3): handled with a clear message and no model call.
- **Transcript with no commitments** (Phase 4): yields zero actions, not an error or an invented item. Covered
  by deterministic tests with scripted answers.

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
| M5 | SHOULD | Risks | 4 | Both golden risks found and fully grounded |
| M6 | MUST | Approval queue | 5 | Pending and rejected writes fail at service and API level |
| M7 | MUST | Tracker writes | 5 | 3 approvals and 2 re-runs leave exactly 3 items; all attempts logged |
| M8 | MUST | Cited Q&A | 6 | Correct source in top 3 for 5 questions; the sixth is "not found" |
| M9 | SHOULD | Chat signals | 7 | Precision ≥ 0.7; no direct messages stored |
| M10 | SHOULD | Scheduled digest | 8 | Clock-override run has no unapproved or uncited lines |
| M11–M13 | SHOULD / COULD | Excluded | — | See `docs/decisions.md` |
