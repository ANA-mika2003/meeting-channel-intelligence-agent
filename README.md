# Meeting & Channel Intelligence Agent

Turns meeting transcripts and chat exports into traceable records. The agent extracts actions, decisions and risks with
verbatim evidence, holds them for human approval, writes approved actions to a mock tracker, answers questions with
citations and makes a daily digest on a schedule.

**Current status:** M1 to M10 run end to end on the sample data. M5 is Partial, because one risk is still proposed twice. M11 to
M13 are not built.

**The figures below were measured with the real model** in one complete run on 2026-12-23, except for chat (M9), which was measured
on 2026-12-22 and has not changed since. The samples are small, and another run can give other results.

## Capability status

| ID | Capability | Priority | Status | Evidence and limits |
|---|---|---|---|---|
| M1 | Ingest and normalize a source | MUST | Done | Upload or seed command. Text transcripts with JSON metadata only: no audio, VTT or JSON transcripts |
| M2 | Consent gate | MUST | Done | Checked before a transcript is opened, for chat exports also for each channel. Withdrawing consent later is not supported |
| M3 | Extract action items | MUST | Done | 14 of 14 actions, all owners and dates right, both actions without an owner as `UNSPECIFIED`, no invented quote or date. One vague extra action |
| M4 | Extract decisions | MUST | Done | 3 of 3 decisions, and the deferred matter is not recorded. A decision that is repeated in another meeting is proposed twice |
| M5 | Extract risks and blockers | SHOULD | Partial | Both risks found and fully grounded. But one is still proposed a second time with a lower severity and without a hint, and 3 more are not in the labels |
| M6 | Review and approval queue | MUST | Done | In the interface and the API, enforced in the database too. Reviewer names are self-declared |
| M7 | Write approved items to a tracker | MUST | Done | Actions only, each written once, to a local mock |
| M8 | Cross-source question answering | MUST | Done | 5 of 5 questions answered with every required passage cited, across sources too, and the sixth is "not found". Only 6 questions and 3 sources |
| M9 | Classify chat-channel signals | SHOULD | Done | Precision 1.00 on 20 labelled messages, no direct message stored. A small sample |
| M10 | Scheduled end-of-day digest | SHOULD | Done | Made by a scheduler while the application runs. Its rules were measured with simulated approvals |
| M11 | Structured outcome record | SHOULD | Not built | Cut to finish the MUST rows. It needs a versioned schema and an export of approved items |
| M12 | Follow-up message draft | COULD | Not built | Optional, not started |
| M13 | Per-person digest | COULD | Not built | Optional, not started |

What each cut would take is in [docs/decisions.md](docs/decisions.md) (D8).

## Measured quality

Gemini 3.5 Flash Lite, all parts processed, against labels that the project owner reviewed. The baseline is the first complete run,
before the [fixes](#what-the-evaluation-changed). Reports: [this run](evaluation/results/flash_lite_run_4_2026-12-23.md),
[baseline](evaluation/results/flash_lite_run_2026-12-22.md), [chat](evaluation/results/chat_flash_lite.md),
[digest](evaluation/results/digest_baseline.md).

| Metric | Target | Baseline | Measured | Met |
|---|---|---|---|---|
| M3 action recall | at least 0.70 | 0.93 (13 of 14) | 1.00 (14 of 14) | yes |
| M3 action false positives | reported | 4 of 17 | 1 of 15 | – |
| M3 named owners right | at least 0.90 | 1.00 (12 of 12) | 1.00 (12 of 12) | yes |
| M3 actions without an owner as `UNSPECIFIED` | 2 of 2 | 1 of 2 | 2 of 2 | yes |
| M3 invented dates | 0 | 0 of 12 | 0 of 10 | yes |
| M3 to M5 fabricated quotes | 0 | 0 of 77 | 0 of 95 | yes |
| M4 decisions | 3 of 3 | 3 of 3 | 3 of 3 | yes |
| M4 deferred matter recorded | 0 | 0 | 0 | yes |
| M5 risks with a severity that the quote supports | 2 of 2 | 2 of 2 | 2 of 2, one also repeated with a lower severity | yes |
| M5 risk false positives | reported | 3 of 5 | 4 of 6, of which 1 repeat | – |
| M8 right source in the top three | 5 of 5 | 5 of 5 | 5 of 5, with only 3 sources | yes |
| M8 unanswerable question is "not found" | 1 of 1 | 1 of 1 | 1 of 1 | yes |
| M8 required passages cited | 8 of 8 (own target) | 6 of 8 | 8 of 8 | yes |
| M9 precision, mean of 5 classes | at least 0.70 | 1.00 (20 messages) | not repeated | yes |
| M9 direct messages stored | 0 | 0 | not repeated | yes |
| [Control cases](evaluation/results/control_flash_lite_4.md) outside the sample data | 7 of 7 checks (own target) | – | 7 of 7 | yes |

These do not depend on a model:

| Check | Target | Result | Where |
|---|---|---|---|
| M6 tracker writes for pending or rejected proposals | 0 | 0, in the service, the API and the database | `tests/test_tracker.py`, `tests/test_approval.py` |
| M7 items after 3 approvals and 2 repeated runs | 3 | 3 (9 attempts logged) | `tests/test_tracker.py` |
| M10 digest for the golden day, sparse day, no unapproved item | 3/2/1, 0/0/1, 0 | 3/2/1, 0/0/1, 0, with **simulated** approvals | [report](evaluation/results/digest_baseline.md) |

### What the evaluation changed

The baseline showed the first three weaknesses, and an audit found the last one:

| Weakness | Fix | Seen in the live run |
|---|---|---|
| Work that nobody took on was treated as a mere idea | The prompt asks for it, and the backend proposes it if the quote calls it necessary (D68) | Yes. The backend rule saved one of the two actions |
| 6 of 28 proposals repeated another one | A later similar proposal asks the reviewer about it (D69) | **Not solved for risks.** 2 of 26 repeat another one, both without a hint, because it is only added if the model's comparison fails |
| Answers cited one source where two were needed | Each part of a claim needs a source, or the answer is withheld (D70) | Yes. All answers were complete at the first attempt |
| An answer could name a wrong date next to a genuine quote | Every day in a claim has to come from the quoted words (D72) | Only that right dates pass. The model named no wrong one; refusals are tested offline |

The fixes were made after the mistakes on these same meetings were known, so better figures there prove less than the control cases, which use
invented meetings about another subject. A part of the fall in repeats has another cause: in the baseline, the provider had refused one
of the two calls that compare findings.

**Weakest part:** risks. Of 6 proposed risks, only 2 are in the labels, and the most important one appears twice, as `high` and as
`medium`. The reviewer has to notice that.

## Known limitations

- **Small evidence.** One model run of the current version on synthetic data: two meetings, 20 labelled messages, 6 questions. Data and labels were written
  with the same AI assistant.
- **Review stays necessary.** A genuine quote does not prove that a statement follows from it. A reversed meaning, or a wrong number
  that is not a date, is not noticed.
- **Search compares words,** not meaning, and the word rules are made for English.
- **The free model is often overloaded.** Extraction, chat and answers then fail with a clear message and can be repeated.
- **Local use only.** There is no login, reviewer names are not verified, and whoever can change the database file can bypass every
  check.
- **The tracker is a mock.** It is called while the database is locked for writing. A slow real tracker would make other
  reviews fail during that time, so it needs one more job state (D36).
- **Consent cannot be withdrawn** after a source was stored.

The full list is in [docs/decisions.md](docs/decisions.md#limitations).

## Technology

| Choice | Why |
|---|---|
| Python 3.12, uv | One command installs the exact locked versions |
| Gemini API, free tier (Google Gen AI SDK) | Free, and it returns JSON for a given schema. The model is behind an interface |
| FastAPI, Uvicorn, Pydantic v2 | Every input and every model answer is validated by a schema |
| SQLite with FTS5 | No setup, transactions, and constraints that enforce the approval. Its word search is explainable and enough for this amount of text |
| Streamlit, HTTPX | A review queue with little code, which talks to the API only |
| APScheduler 3.x | A real scheduler without another service |
| pytest, Ruff, python-dotenv, `tzdata` | Tests, lint, local settings, and the time zones that Windows lacks |

There is no agent framework: the steps are fixed, so plain functions are easier to read and test. The reasons are in
[docs/decisions.md](docs/decisions.md) (D1 to D4), and the design is one diagram at the top of
[docs/architecture.md](docs/architecture.md#system-overview).

## Install, seed, run

Prerequisites: Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv provides
Python 3.12 if it is missing. These commands were tested from a clean clone on Windows 11. macOS and Linux were not tested.

```bash
uv sync --locked
uv run python seed.py
uv run python run.py
```

Then open <http://127.0.0.1:8501>. **Everything starts without an API key.** Uploading meetings, review, tracker and
digest work without one. Extraction, chat classification and questions say that they are not available until
[a model is configured](#model-configuration).

To change a setting, copy `.env.example` to `.env` (ignored by Git) and edit it. Real environment variables take
precedence over the file, and blank values use the defaults.

`seed.py` stores the two valid sample meetings (108 and 90 segments), refuses the one without consent and rejects
the malformed one. All four outcomes are expected. Running it again changes nothing except the list of
attempts. It also puts four untidy items from "other people" into the mock tracker. The database is created at
`DATABASE_PATH` (default `var/app.db`); to start over, delete that file.

**Seeding never calls the model and never invents its results.** So the meetings are stored without proposals, and the
sample chat is not stored at all, because each message has to be classified first. Both are done on the page Sources.

## The application

`run.py` starts the backend with its scheduler on port 8000 and the interface on port 8501, both on this computer only.
It waits until both answer, and stops both with Ctrl+C. If a port is in use or a setting is invalid, it says so and
starts nothing.

| Page | What it is for |
|---|---|
| Overview | What is stored, what is waiting, and what is available |
| Sources | Upload meetings and chats, start an extraction, read stored text, see refusals |
| Review Queue | Compare a proposal with its quotes, then edit, approve or reject it |
| Tracker | Items in the mock tracker, and the log of every write attempt |
| Ask Intelligence | Questions, with a quote for every statement |
| Daily Digest | Stored digests with evidence and download, previews, run log |

- **The interface uses only the HTTP API.** It has no access to the database, the model or the API key.
- **A button sends its request once,** also on a double click. If a proposal was changed by somebody else meanwhile, the
  decision is refused and the page shows the current revision.
- **There is no login.** Keep `API_HOST` at `127.0.0.1`.

`uv run python -m app.main` starts only the backend. The API documentation is at <http://127.0.0.1:8000/docs>.

## Model configuration

The default model is `gemini-3.5-flash-lite` through the Gemini API's free tier. Create a key at
<https://aistudio.google.com/apikey> in a project **without billing enabled** and set `GEMINI_API_KEY` in
`.env`. Google may use free-tier content to improve its products, so send synthetic data only.
[The connection was checked live](evaluation/results/llm_smoke_2026-12-22.md) on 2026-12-22, with the earlier default model.

**Another model** can be set with `GEMINI_MODEL`. A name in an existing `.env` file wins over the default. Only Gemini 3.5 Flash
Lite has a complete evaluation, which is why it is the default (D73).

**Free-tier limits.** The project owner's dashboard showed 500 requests a day and 15 a minute for the default model. Gemini 3.8 Flash, the
earlier default, allowed only 20 a day. The bigger problem was overload: many requests were answered with HTTP 503. The
application works around this as follows:

- up to 60 chat messages share one request, and the search, the digest and the tests need none;
- temporary errors are repeated at most twice, within a time limit;
- finished parts are stored and never sent again, so an interrupted extraction or chat classification can be continued;
- evaluations were run with a fixed number of requests and stopped after two failures in a row.

Billing is switched off in the project behind the key, so the Gemini API cost nothing.

This command makes one real request to check the connection. It does not measure quality.

```bash
uv run python -m evaluation.smoke_llm
```

## Extract actions, decisions and risks

Choose a meeting on the page Sources, or use the API:

```bash
curl -X POST http://127.0.0.1:8000/sources/mtg-2026-12-07-sprint-planning/extraction
curl http://127.0.0.1:8000/proposals
```

- Seeded meetings need this step. A newly uploaded meeting is extracted within the upload request, if an API key is
  configured. Its transcript is then **sent to Google**.
- One request can take several minutes, because the free tier often answers slowly. Clients need a long timeout.
- Both sample meetings together need at least nine model requests. See the [free-tier limits](#model-configuration).
- Repeating the command after success returns the earlier result without calling the model. After a partial or failed
  run it processes only what is missing.
- Results are stored as `pending` proposals and stay pending until a person decides.

How chunking, evidence checks and merging work is described in
[docs/architecture.md](docs/architecture.md#how-extraction-works-implemented).

## Review proposals and write to the tracker

The page Review Queue shows each proposal next to its evidence. Each decision names the revision and the payload hash
that the reviewer saw. In the API, take both from `GET /proposals/{proposal_id}`:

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

Without the application, `uv run python -m app.chat data/chat/harbor-workspace-export.json` does the same.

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

## Daily digest

While the application runs, it makes one digest per channel every day at `DIGEST_TIME` in `APP_TIMEZONE` (default 18:00,
Asia/Kolkata). A preview can be made by hand, also for a time in the past:

```bash
curl -X POST http://127.0.0.1:8000/digests -H "Content-Type: application/json" \
  -d '{"channel_id": "meridian-rollout", "run_at": "2026-12-09T18:00:00+05:30"}'

curl http://127.0.0.1:8000/digests/1/markdown
```

- A digest shows at most **3 things that moved, 2 that need attention and 1 to decide**, all from approved records and
  each with its sources. If there are fewer, it says so. Nothing is made up, and no model is involved.
- It covers one local day up to `run_at`: what was said **and approved** by then. **Approvals given today do not appear in
  a digest for 9 December.** With the sample data, the command above therefore gives an empty digest. Use the
  [demo-day files](#demonstrate-a-digest-of-today) instead.
- The same channel, day and time always give the stored digest (status 200 instead of 201). Later approvals do not change
  it. Use a later time for a newer digest.
- **A preview never replaces the scheduled digest,** not even for the same minute.
- A digest that was due while the backend was not running is not made up for automatically.
- Nothing is posted anywhere.

The rules are in [docs/architecture.md](docs/architecture.md#how-digests-are-made-implemented).

### Demonstrate a digest of today

```bash
uv run python seed.py --demo-day
```

This only writes three files into `var/demo-day/`: a short synthetic meeting and chat, dated within the last hour. They
contain no results. Upload them on the page Sources, review and approve the proposals, and then make a preview or wait
for `DIGEST_TIME`. Extraction and classification use the real model, about 3 requests.

The digest measured in the [evaluation](#evaluate-quality) uses simulated approvals instead. It runs in a database of its
own, and the evaluation refuses to use the one of the application.

## API

A browser may send requests only from the API's own pages: other websites get status 403.

| Method and path | Purpose |
|---|---|
| `GET /health` | Tells only that the backend process is running |
| `GET /status` | See what is configured and stored, and when the next digest is due |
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
| `POST /digests` | Make the digest of a channel now or as of `run_at`, or get the one that exists |
| `GET /digests` | List digests, optionally of one `channel_id` |
| `GET /digests/{digest_id}` | See a digest with the evidence of every item |
| `GET /digests/{digest_id}/markdown` | Download a digest as a Markdown file |
| `GET /digest-runs` | See every scheduled and manual run, including duplicates and failures |

```bash
curl -F "metadata=@meeting.json" -F "transcript=@meeting.txt" http://127.0.0.1:8000/sources/meetings
```

In Windows PowerShell, type `curl.exe` instead of `curl`. Listings return `next_cursor`: pass it as `after` (or
`before` for attempts, digests and digest runs) to get the next page. The file format, outcomes and status codes are in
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
negative cases and one digest. The labels were written with the same AI assistant. The project owner **reviewed and accepted
them by hand** on 2026-12-22 ([docs/decisions.md](docs/decisions.md), D65). Only tests and evaluation may read them. Metrics and matching rules are in the
[evaluation contract](docs/architecture.md#evaluation-contract), and date rules are in
[docs/decisions.md](docs/decisions.md) (D17).

## Evaluate quality

```bash
uv run python -m evaluation.run_eval --name my-run
```

This processes both valid sample meetings with the real model in a separate database, compares the stored proposals
with the golden labels and writes a report to `evaluation/results/`. If the model is unavailable for some parts, the
command prints how to continue without repeating the finished ones. `uv run pytest` never calls the model.

The search and the digest can be measured without a key or quota:

```bash
uv run python -m evaluation.run_eval --name my-run --suite retrieval
uv run python -m evaluation.run_eval --name my-run --suite digest
```

If the scoring rules change, saved extraction reports can be scored again without a model. The originals stay as they are:

```bash
uv run python -m evaluation.rescore extraction_baseline extraction_helium
```

Three more suites use the real model:

| Command option | Measures | Model calls |
|---|---|---|
| `--suite chat` | Classification of the chat export against 20 labels | 2, at most 6 |
| `--suite qa` | Answers to the 6 questions, over meetings and classified chat | 6, at most 12, plus those for the chat |
| `--suite control` | A few invented cases outside the sample data, to detect overcorrection | 3, at most 7 |

Provider errors can add up to two repeated requests per call. Give `qa` the `--database` of a finished chat run, and
the chat is not classified again. Every other run gets a new database. One that holds control cases or simulated records is
refused for suites that measure the sample data with a real model.

Results so far:

| Report | Outcome |
|---|---|
| [Extraction with Gemini 3.8 Flash](evaluation/results/extraction_baseline.md) | **Incomplete:** 2 of 7 transcript parts were processed, 3 of 14 actions found. The report marks single figures as reached, but with this coverage no target counts as met |
| [Extraction with Gemini Helium](evaluation/results/helium_run_2026-12-22.md) | **Incomplete:** 4 of 7 parts with another model. The meeting that was processed completely gave 7 of 7 actions, 2 of 2 decisions and its risk; the other one was not answered. No target counts as met |
| [Fourth run with Gemini 3.5 Flash Lite](evaluation/results/flash_lite_run_4_2026-12-23.md) | **Complete, with the current version:** all 7 transcript parts, 6 questions and the control cases. All targets of the workbook met, but one risk is proposed twice. Chat was not repeated |
| [First run with Gemini 3.5 Flash Lite](evaluation/results/flash_lite_run_2026-12-22.md) | **Complete, in two sessions, before the fixes:** all 20 labelled messages right; all 6 questions with the expected outcome, but 6 of 8 required passages cited; 13 of 14 actions, 3 of 3 decisions and 2 of 2 risks, but 1 of 2 actions without an owner, and 9 of 28 proposals are repeats or not in the labels |
| [Second run with Gemini 3.5 Flash Lite](evaluation/results/flash_lite_run_2_2026-12-22.md) | **Incomplete:** meant to check the fixes made after the first run. 1 of 7 transcript parts, then the model was overloaded. Chat, answers and control cases were not executed |
| [Third run with Gemini 3.5 Flash Lite](evaluation/results/flash_lite_run_3_2026-12-22.md) | **Not executed:** both requests were refused as overloaded. Nothing was measured |
| [Extraction, rescored](evaluation/results/extraction_rescored.md) | The saved proposals of all three models under the stricter rules, without a new model call. The only risk found with Gemini 3.8 Flash is not fully grounded |
| [Chat and answers with Gemini 4 Hydrogen](evaluation/results/hydrogen_run_2026-12-22.md) | **Not executed:** two attempts, and all four requests were refused as overloaded (HTTP 503). Nothing was measured |
| [Chat classification with Gemini 3.8 Flash](evaluation/results/chat_baseline.md) | **Incomplete:** 1 of 2 batches, because 3 of 4 requests failed. The 10 labelled messages in it have the right class, the other 10 have none. No target counts as met |
| [Search with chat](evaluation/results/retrieval_with_chat.md) | Correct source ID in the top three for 5 of 5 questions, which is easy with only three sources. Counting single messages it is 4 of 5. All 8 required passages are among the best 20. Every message was kept, noise included |
| [Search in meetings only](evaluation/results/retrieval_baseline.md) | Measured before chat existed |
| [Digest](evaluation/results/digest_baseline.md) | All targets met in both golden cases, with **simulated** proposals and approvals. It shows that the digest rules work, not that the models find the records |

## Test and lint

```bash
uv run pytest -q
uv run ruff format --check .
uv run ruff check .
```

## Documentation

- [docs/architecture.md](docs/architecture.md): target design, roadmap and requirement traceability
- [docs/decisions.md](docs/decisions.md): decisions, assumptions, limitations and open questions
- [CLAUDE.md](CLAUDE.md): engineering rules given to the AI assistant

## AI-assisted development

Two AI assistants were used:

- **Claude Code** (Anthropic) wrote the code, tests, documentation, sample data and golden labels from the project owner's
  specifications. Its commits name it as co-author.
- **ChatGPT** (OpenAI) helped with the design and with prompting.

The owner set the scope and architecture, reviewed the labels by hand and is responsible for the result. The work was done in a
short time, on 22 December 2026 and the night after it, instead of the suggested seven days (D74).
