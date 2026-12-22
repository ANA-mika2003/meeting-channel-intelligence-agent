# Meeting & Channel Intelligence Agent

Turns meeting transcripts and chat exports into traceable records. The agent is designed to extract
actions, decisions and risks with verbatim evidence, hold them for human approval, write approved
actions to a mock tracker, answer questions with citations and produce scheduled digests.

**Current status: Phase 4 in progress. Meetings can be ingested (M1, M2), and extraction (M3 to M5) is implemented,
but its quality has not been measured yet.** The adapter passed a
[live connection check](evaluation/results/llm_smoke_2026-12-22.md) on 2026-12-22, after an earlier attempt
timed out while the model was overloaded.

## Capability status

| ID | Capability | Priority | Status | Note |
|---|---|---|---|---|
| M1 | Ingest and normalize a source | MUST | Done | Upload or seed command; text transcripts with JSON metadata only (no audio, VTT or JSON transcripts) |
| M2 | Consent gate | MUST | Done | For meetings; chat exports follow with M9 |
| M3 | Extract action items | MUST | In progress | Implemented, quality not measured yet |
| M4 | Extract decisions | MUST | In progress | Implemented, quality not measured yet |
| M5 | Extract risks and blockers | SHOULD | In progress | Implemented, quality not measured yet |
| M6 | Review and approval queue | MUST | Not built | Planned |
| M7 | Write approved items to a tracker | MUST | Not built | Planned, against a local mock |
| M8 | Cross-source question answering | MUST | Not built | Planned |
| M9 | Classify chat-channel signals | SHOULD | Not built | Planned |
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
attempts. The database is created at `DATABASE_PATH` (default `var/app.db`); to start over, delete that file.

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
- Results are stored as `pending` proposals. Nothing can approve or export them yet.

How chunking, evidence checks and merging work is described in
[docs/architecture.md](docs/architecture.md#how-extraction-works-implemented).

## API

| Method and path | Purpose |
|---|---|
| `POST /sources/meetings` | Upload a meeting as two files: `metadata` (JSON) and `transcript` (text) |
| `GET /sources` | List stored sources |
| `GET /sources/{source_id}/segments` | Read the normalized segments of one source |
| `GET /ingestion-attempts` | See every attempt, including refusals and rejections |
| `POST /sources/{source_id}/extraction` | Extract from a stored source, or finish an incomplete extraction |
| `GET /sources/{source_id}/extraction` | See the latest outcome, including failures and findings that were not proposed |
| `GET /proposals` | List pending proposals with their evidence, optionally for one `source_id` |
| `GET /proposals/{proposal_id}` | See one proposal with the model's original output |

```bash
curl -F "metadata=@meeting.json" -F "transcript=@meeting.txt" http://127.0.0.1:8000/sources/meetings
```

In Windows PowerShell, type `curl.exe` instead of `curl`. Listings return `next_cursor`: pass it as `after` (or
`before` for attempts) to get the next page. The file format, outcomes and status codes are in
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

## Evaluate extraction quality

```bash
uv run python -m evaluation.run_eval --name my-run
```

This processes both valid sample meetings with the real model in a separate database, compares the stored proposals
with the golden labels and writes a report to `evaluation/results/`. If the model is unavailable for some parts, the
command prints how to continue without repeating the finished ones. `uv run pytest` never calls the model.

## Test and lint

```bash
uv run pytest -q
uv run ruff format --check .
uv run ruff check .
```

## Planned final packaging

The finished project will need three commands: `uv sync --locked` to install, `uv run python seed.py`
to load sample data and `uv run python run.py` to start the backend and interface together.
**`seed.py` loads meetings only so far, and `run.py` does not exist yet.** No paid service will be required.

## Documentation

- [docs/architecture.md](docs/architecture.md): target design, roadmap and requirement traceability
- [docs/decisions.md](docs/decisions.md): decisions, assumptions, limitations and open questions
- [CLAUDE.md](CLAUDE.md): engineering rules given to the AI assistant

## AI-assisted development

This project is developed with Claude Code (Anthropic), which writes code, tests and documentation from
the project owner's specifications. The owner sets the scope and architecture and reviews the result.
