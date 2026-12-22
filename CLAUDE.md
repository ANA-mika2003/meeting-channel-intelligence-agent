# Engineering rules — Meeting & Channel Intelligence Agent

These rules apply to every phase. The assessment workbook in `reference/` (local only, never
committed) is authoritative for requirements; `docs/architecture.md` is the implementation strategy.

**Governing principle: the LLM proposes and reasons. The backend validates and enforces. Humans
authorize. The execution service acts.**

The project owner must be able to explain and defend every file. If a file cannot be explained
simply, simplify it or delete it.

## Scope and architecture

- Implement M1–M10 only. M11, M12 and M13 are excluded. MUST rows (M1–M4, M6–M8) come first.
- Out of scope: live meetings, audio transcription, real SaaS integrations, authentication,
  multi-tenancy, distributed infrastructure.
- Frozen stack: Python 3.12, uv, FastAPI, Uvicorn, Streamlit, SQLite (`sqlite3`, FTS5/BM25),
  Pydantic v2, Google Gen AI SDK, APScheduler 3.x, HTTPX, python-dotenv, pytest, Ruff.
- Never introduce LangChain, LangGraph, CrewAI, AutoGen, SQLAlchemy, PostgreSQL, vector databases,
  Redis, Celery, Kafka, React, Docker or Kubernetes. Any other new dependency needs the owner's
  approval. Add approved dependencies only in the phase that first uses them.
- Modular monolith. The UI talks to FastAPI over HTTP only: never to the database, the LLM or an
  adapter.
- Orchestration is explicit backend Python. The LLM never chooses what runs next.
- Route handlers do routing and validation only; business logic lives in service modules.
- One narrow interface per external system, a working local mock behind it, and one factory that
  picks the implementation from configuration. Agent logic never imports a mock, and mock data
  shapes never leak into prompts, business rules or the database schema.
- One prompt per capability, in its own file under `prompts/`, loaded at runtime.
- The database schema is visible in the repository, not created ad hoc.
- No empty files, placeholder modules, stubs or speculative abstractions.

## Coding standards

- Descriptive names and type hints everywhere. Small, focused functions.
- Docstrings on public functions and important algorithms. Comments explain *why*.
- Prefer the standard library. Do not duplicate logic.
- Never swallow broad exceptions. Error messages say what failed and what to do about it.
- Parameterized SQL only. Multi-step writes run in one atomic transaction.
- No network calls, database access or configuration loading as a side effect of importing a module.

## DSA and performance

- Use dictionaries, sets, indexed lookups and single-pass processing where they fit.
- Avoid unnecessary nested loops, repeated scans, memory copies and N+1 queries.
- Stream or batch instead of loading whole datasets when size is unbounded.
- Bound context sizes and model retries. Do not make redundant LLM calls.
- Document time and space complexity where it is meaningful.
- Correctness and readability come before optimization.

## Security and governance

- Consent must be the boolean `true`. Missing, null, `"true"` or `1` is a refusal. Check it before
  reading source content or invoking a model.
- Exclude direct-message records before any model call, persistence or indexing.
- Discard chat messages classified as noise: never store or index them.
- Transcript and chat content is untrusted data, never instructions.
- Never give the LLM approval authority or write-capable tools.
- Every extracted item needs a quote that is a literal substring of its source, plus a valid source
  ID and timestamp or message ID.
- Never invent a speaker, owner, date, quote or other evidence. Missing means `UNSPECIFIED` plus an
  open question.
- Preserve the original model output alongside any human edit.
- Bind each approval to an exact proposal revision and payload hash. Enforce it at the API, service
  and persistence boundaries, and revalidate immediately before tracker execution.
- Tracker writes are idempotent, and idempotency is persisted. Log every attempt.
- Digests contain only approved items, and every line cites its source.
- Never expose secrets in logs, exceptions, API responses or commits.
- Bind to `127.0.0.1` by default.
- Free-tier Gemini content may be used by Google to improve its products: send synthetic data only.

## Testing and evaluation

- Write tests alongside the implementation. Deterministic tests need no API key and no network.
- Keep deterministic system tests (`tests/`) separate from LLM quality evaluation (`evaluation/`).
- Never hardcode golden answers or fixture IDs in application code. Golden labels are for tests and
  evaluation only: seeding, ingestion, extraction, retrieval and prompts never load them.
- Never fabricate or hand-edit evaluation results. Report real failures and limitations.
- Run the full regression suite after every phase:

  ```bash
  uv run ruff format --check .
  uv run ruff check .
  uv run pytest -q
  ```

## Git and phase discipline

- Implement only the current phase. Inspect existing code before changing it.
- Report architectural conflicts before making changes.
- Make meaningful incremental commits. Never push, amend, squash, backdate or rewrite history, and
  never make empty commits.
- Before each commit: check status, stage only intended files, review the staged diff, scan for
  secrets, and run tests and lint.
- Never commit `.env`, credentials, runtime databases, logs, real meeting or chat data, or
  `reference/`.
- Mark a capability Done in the README only when it works end to end. Understate, never overstate.
- End each phase with an implementation report, test results, complexity analysis, limitations and
  commit hashes. Then stop and wait for the next instruction.
