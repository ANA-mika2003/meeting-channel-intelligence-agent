# Meeting & Channel Intelligence Agent

Turns meeting transcripts and chat exports into traceable records. The agent is designed to extract
actions, decisions and risks with verbatim evidence, hold them for human approval, write approved
actions to a mock tracker, answer questions with citations and produce scheduled digests.

**Current status: Phase 7 implemented. Meetings and chat exports can be ingested (M1, M2), and proposals can be reviewed
and written to a mock tracker through the API (M6, M7). Extraction (M3 to M5), question answering (M8) and chat
classification (M9) are implemented, but the quality of the model's answers has not been measured yet.** The adapter
passed a [live connection check](evaluation/results/llm_smoke_2026-12-22.md) on 2026-12-22, after an earlier attempt
timed out while the model was overloaded.

## Capability status

| ID | Capability | Priority | Status | Note |
|---|---|---|---|---|
| M1 | Ingest and normalize a source | MUST | Done | Upload or seed command; text transcripts with JSON metadata only (no audio, VTT or JSON transcripts) |
| M2 | Consent gate | MUST | Done | For meetings and chat exports, there also for each channel |
| M3 | Extract action items | MUST | In progress | Implemented, quality not measured yet |
| M4 | Extract decisions | MUST | In progress | Implemented, quality not measured yet |
| M5 | Extract risks and blockers | SHOULD | In progress | Implemented, quality not measured yet |
| M6 | Review and approval queue | MUST | Done | API only, the interface follows in Phase 9. Reviewer names are self-declared |
| M7 | Write approved items to a tracker | MUST | Done | Actions only, to a local mock |
| M8 | Cross-source question answering | MUST | Partial | Search measured on meetings and chat: correct source in the top three for 4 of 5 questions, target 5. Live answers not measured |
| M9 | Classify chat-channel signals | SHOULD | Partial | Implemented through API and command. Precision not measured yet |
| M10 | Scheduled end-of-day digest | SHOULD | Not built | Planned |
| M11 | Structured outcome record | SHOULD | Not built | Excluded from scope |
| M12 | Follow-up message draft | COULD | Not built | Excluded from scope |
| M13 | Per-person digest | COULD | Not built | Excluded from scope |

The reasons for the exclusions are in [docs/decisions.md](docs/decisions.md).

## Technology

Python 3.12, uv, FastAPI, Uvicorn, Pydantic v2, the Google Gen AI SDK, python-dotenv, pytest and Ruff
are installed. SQLite comes with Python, and `tzdata` supplies the time zone database that
Windows lacks. Streamlit, APScheduler and HTTPX are planned and will be added when first used.

## Setup

Prerequisites: Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv provides
Python 3.12 if it is missing.

```bash
uv sync --locked
```

The backend and the tests need no API key. To change a setting, copy `.env.example` to `.env` (ignored by
Git) and edit it. Real environment variables take precedence over the file, and blank values use the
defaults.

## Load the sample data

```bash
uv run python seed.py
```

This stores the two valid sample meetings (108 and 90 segments), refuses the one without consent and rejects
the malformed one. All four outcomes are expected. Running it again changes nothing except the list of
attempts. It also puts four untidy items from "other people" into the mock tracker. The database is created at
`DATABASE_PATH` (default `var/app.db`); to start over, delete that file.

## Run the backend

```bash
uv run python -m app.main
```

Then open <http://127.0.0.1:8000/health> or the API documentation at <http://127.0.0.1:8000/docs>. The
health endpoint reports only that the API process is running.

## Model configuration

The model is `gemini-3.8-flash` through the Gemini API's free tier. Create a key at
<https://aistudio.google.com/apikey> in a project **without billing enabled** and set `GEMINI_API_KEY` in
`.env`. Google may use free-tier content to improve its products, so send synthetic data only.

This command makes one real request to check the connection. It does not measure quality.

```bash
uv run python -m evaluation.smoke_llm
```

## Extract actions, decisions and risks

Start the backend, then ask for a stored source to be processed:

```bash
curl -X POST http://127.0.0.1:8000/sources/mtg-2026-12-07-sprint-planning/extraction
curl http://127.0.0.1:8000/proposals
```

- **Seeding never calls the model**, so seeded meetings need this command. A newly uploaded meeting is extracted
  within the upload request, if an API key is configured. Its transcript is then **sent to Google**.
- One request can take several minutes, because the free tier often answers slowly. Clients need a long timeout.
- The free tier allows 20 model requests per day. Both sample meetings together need at least nine.
- Repeating the command after success returns the earlier result without calling the model. After a partial or failed
  run it processes only what is missing.
- Results are stored as `pending` proposals and stay pending until a person decides.

How chunking, evidence checks and merging work is described in
[docs/architecture.md](docs/architecture.md#how-extraction-works-implemented).

## Review proposals and write to the tracker

Each decision names the revision and the payload hash that the reviewer saw. Take both from
`GET /proposals/{proposal_id}`:

```bash
curl -X PATCH http://127.0.0.1:8000/proposals/1 -H "Content-Type: application/json" \
  -d '{"expected_revision": 1, "reviewer": "Rae", "reason": "Confirmed by phone", "changes": {"owner": "Dan Hill"}}'

curl -X POST http://127.0.0.1:8000/proposals/1/approve -H "Content-Type: application/json" \
  -d '{"expected_revision": 2, "payload_sha256": "<hash from the answer above>", "reviewer": "Rae"}'
```

- **Editing** creates a new revision that needs its own approval. The model's original output and the evidence stay.
- **Approving an action** writes it to the tracker at once. If that fails, the approval stays and
  `POST /proposals/{proposal_id}/execute` tries again. Approved decisions and risks are never written.
- **Rejecting** is final and needs a `reason`.
- **After the write,** a proposal can no longer be changed here.

The rules are in [docs/architecture.md](docs/architecture.md#how-review-and-tracker-writes-work-implemented).

## Classify a chat export

```bash
curl -F "export=@data/chat/harbor-workspace-export.json" http://127.0.0.1:8000/sources/chats
```

Without the backend, `uv run python -m app.chat data/chat/harbor-workspace-export.json` does the same.

- **Direct messages and channels without consent are left out first.** Their messages are not validated, counted,
  stored or sent. A channel type that the application does not know rejects the whole file.
- The other messages are **sent to Google** in batches, one call for up to 60 messages of a channel. The sample export
  takes 2 calls.
- Every decision, blocker, question and request becomes a `pending` proposal of the kind `signal`, with a link to its
  message. **Noise is not stored.**
- An approved signal never becomes a tracker item, not even a request.
- If the model fails for a batch, its messages are reported as not classified, never treated as noise. They are not
  stored either, so upload the same file again to finish. What is done is not sent again.

How this works is described in [docs/architecture.md](docs/architecture.md#how-chat-is-classified-implemented).

## Ask questions

```bash
curl -X POST http://127.0.0.1:8000/qa/query -H "Content-Type: application/json" \
  -d '{"question": "Which depots are in the first launch?"}'
```

- `status` is `answered`, `not_found` or `failed`. A model or quota problem is always `failed`, never `not_found`.
- Every claim has citations with source, segment or message ID, time, speaker and a literal quote. `basis` tells
  whether something was only discussed, is an approved record or was set by a reviewer.
- `sources` and `passages` show what the search found. They are **sent to Google**, so use synthetic data only.
- A question takes one model call, or two if the first answer cannot be verified. Temporary provider errors can add
  repeated requests. If the search finds nothing, the
  model is not asked.
- A verified quote proves that the words were said. It does not prove that the claim follows from them.

How this works is described in [docs/architecture.md](docs/architecture.md#how-questions-are-answered-implemented).

## API

| Method and path | Purpose |
|---|---|
| `POST /sources/meetings` | Upload a meeting as two files: `metadata` (JSON) and `transcript` (text) |
| `POST /sources/chats` | Upload a chat export as one file, `export` (JSON), and classify its messages |
| `GET /sources` | List stored sources |
| `GET /sources/{source_id}/segments` | Read the segments of a meeting, or the stored messages of a chat |
| `GET /ingestion-attempts` | See every attempt, including refusals and rejections |
| `POST /sources/{source_id}/extraction` | Extract from a stored source, or finish an incomplete extraction |
| `GET /sources/{source_id}/extraction` | See the latest outcome, including failures and findings that were not proposed |
| `GET /proposals` | List proposals with their evidence, optionally for one `source_id` or `status` |
| `GET /proposals/{proposal_id}` | See one proposal with the model's original output, all revisions and reviews |
| `PATCH /proposals/{proposal_id}` | Correct values, which creates a new pending revision |
| `POST /proposals/{proposal_id}/approve` | Approve one exact revision; an action is then written to the tracker |
| `POST /proposals/{proposal_id}/reject` | Reject one exact revision for good |
| `POST /proposals/{proposal_id}/execute` | Write an approved action, or try again. Safe to repeat |
| `POST /tracker/recover` | Execute everything approved but not yet written, for example after a crash |
| `GET /tracker/items` | See the items in the tracker |
| `GET /tracker/write-attempts` | See every write attempt, including refused, failed and repeated ones |
| `POST /qa/query` | Ask a question and get an answer with verified citations |

```bash
curl -F "metadata=@meeting.json" -F "transcript=@meeting.txt" http://127.0.0.1:8000/sources/meetings
```

In Windows PowerShell, type `curl.exe` instead of `curl`. Listings return `next_cursor`: pass it as `after` (or
`before` for the two attempt lists) to get the next page. The file format, outcomes and status codes are in
[docs/architecture.md](docs/architecture.md#how-meeting-ingestion-works-implemented).

## Sample data

All sample data is **synthetic**, written with an AI assistant (Claude Code). The people, companies and
conversations are invented. It covers one week, 7 to 11 December 2026, on a fictional project named Harbor.

| Source | Content | Purpose |
|---|---|---|
| `mtg-2026-12-07-sprint-planning` | 14 min, 108 segments | Valid |
| `mtg-2026-12-09-client-status` | 11 min, 90 segments | Valid |
| `mtg-2026-12-10-team-retrospective` | 11 min, 71 segments | `consent: false`, must be refused |
| `mtg-2026-12-11-depot-training` | 10 of 22 min, 74 lines | Malformed: missing speakers, an impossible timestamp, cut off mid-sentence |
| `chat/harbor-workspace-export.json` | 94 messages: 92 in two project channels, 2 direct messages | Direct messages must be excluded |

Timestamps were calculated from the length of each line at about 130 words per minute. The formats are
described in [docs/architecture.md](docs/architecture.md#input-formats-sample-data).

### Golden labels

`data/golden.json` holds the expected results: 14 actions, 3 decisions, 2 risks, 6 questions, 20 chat labels,
negative cases and one digest. The labels were written with the same AI assistant and are **still waiting for
review by the project owner**. Only tests and evaluation may read them. Metrics and matching rules are in the
[evaluation contract](docs/architecture.md#evaluation-contract), and date rules are in
[docs/decisions.md](docs/decisions.md) (D17).

## Evaluate quality

```bash
uv run python -m evaluation.run_eval --name my-run
```

This processes both valid sample meetings with the real model in a separate database, compares the stored proposals
with the golden labels and writes a report to `evaluation/results/`. If the model is unavailable for some parts, the
command prints how to continue without repeating the finished ones. `uv run pytest` never calls the model.

The search can be measured without a key or quota:

```bash
uv run python -m evaluation.run_eval --name my-run --suite retrieval
```

Two more suites use the real model. **They have not been run yet.**

| Command option | Measures | Model calls |
|---|---|---|
| `--suite chat` | Classification of the chat export against 20 labels | 2, at most 6 |
| `--suite qa` | Answers to the 6 questions, over meetings and classified chat | 6, at most 12, plus those for the chat |

Provider errors can add up to two repeated requests per call. Give `qa` the `--database` of a finished chat run, and
the chat is not classified again.

Results so far, for the search only:

- [With chat](evaluation/results/retrieval_with_chat.md): all 8 required passages are among the best 20, also for the
  three questions that need several sources. The correct source is in the top three for **4 of 5 questions, so the
  target of 5 is missed**. In the fifth, two chat messages about the same matter rank before the expected meeting. No
  classifier was involved: every message was kept, noise included.
- [Meetings only](evaluation/results/retrieval_baseline.md), measured before chat existed.

## Test and lint

```bash
uv run pytest -q
uv run ruff format --check .
uv run ruff check .
```

## Planned final packaging

The finished project will need three commands: `uv sync --locked` to install, `uv run python seed.py`
to load sample data and `uv run python run.py` to start the backend and interface together.
**`seed.py` loads meetings and tracker items but no chat, because that needs the model, and `run.py` does not exist
yet.** No paid service will be required.

## Documentation

- [docs/architecture.md](docs/architecture.md): target design, roadmap and requirement traceability
- [docs/decisions.md](docs/decisions.md): decisions, assumptions, limitations and open questions
- [CLAUDE.md](CLAUDE.md): engineering rules given to the AI assistant

## AI-assisted development

This project is developed with Claude Code (Anthropic), which writes code, tests and documentation from
the project owner's specifications. The owner sets the scope and architecture and reviews the result.
