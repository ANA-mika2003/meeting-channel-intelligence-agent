# Decision and assumption log

## Decisions

**D1. Native Python orchestration, no agent framework.** The workflow is a fixed sequence with one
human checkpoint. Plain functions make the control flow readable and testable, and guarantee that the
model never decides what runs next. *Trade-off:* retries and state handling are ours to write.

**D2. SQLite with direct SQL, no ORM.** One local user needs transactions, constraints and zero setup.
Direct SQL keeps the schema and the approval constraints visible. *Trade-off:* one writer at a time,
which is acceptable for a local application.

**D3. FTS5 with BM25, no vector database.** The corpus is small, questions share vocabulary with the
source, and keyword ranking is explainable and offline. *Trade-off:* it misses paraphrases that share
no words. The golden retrieval questions will measure whether that matters.

**D4. Streamlit for the interface.** The review queue matters and visual polish does not. It stays an
HTTP client of the API, so it can be replaced without touching the backend.

**D5. Text-only batch ingestion.** The brief states that transcription is not assessed and allows
starting from transcripts. *To add audio:* a local speech-to-text step in front of the same ingestion
service.

**D6. No real external integrations.** The brief awards nothing for them and full marks for a clean,
swappable mock. *To add one:* a new adapter class and one changed line in the factory.

**D7. Approval is enforced in the backend.** A check in the interface can be bypassed by calling the
API directly. The state, revision and hash checks therefore belong in the service and the database.

**D8. M11–M13 are cut.** The brief prefers fewer capabilities done properly.
- *M11, outcome record (SHOULD):* the most significant cut, because the brief's description of the
  agent mentions it. It needs a versioned schema and an exporter over approved items.
- *M12, follow-up draft (COULD):* needs one prompt and a check that every sentence maps to an approved
  record.
- *M13, per-person digest (COULD):* needs the digest grouped by owner, which first needs reliable
  matching of names across sources.

**D9. Settings use Pydantic and python-dotenv, loaded explicitly.** `load_settings()` is called at startup,
never on import, so importing a module has no side effects. The API key is a `SecretStr`, and validation
errors name the setting without echoing its value.

**D10. `tzdata` added for Windows only.** Python on Windows has no time zone database, so
`Asia/Kolkata` could not be loaded. APScheduler would install the same package. Approved by the owner.

## Interpretations of ambiguous requirements

| # | Ambiguity | Interpretation |
|---|---|---|
| A1 | Chat signals only need approval when they lead to a write (M9), but digests may not contain unapproved items (M10) | Stricter reading: only approved signals appear in digests |
| A2 | Noise must not be stored, yet precision and recall are required for every class | Evaluation scores the classifier's in-memory output; noise never reaches storage |
| A3 | Sample data is called "supplied", but candidates must create it | Synthetic data will be written to the stated shape and disclosed as AI-generated |
| A4 | Three golden decisions and two golden risks are expected but missing from the sample-data description | They will be planted and labelled in the synthetic transcripts |
| A5 | Two direct-message *records* in one place, a direct-message *thread* in another | One direct-message channel containing at least two messages; all are excluded |
| A6 | Approver identity is required, but authentication is out of scope | A self-declared approver name is recorded for audit |
| A7 | A source can lack consent and also be malformed | Consent is checked first, so nothing is parsed without it |

## Assumptions

- All sample data is synthetic. No real meeting or chat content is used.
- The application has one local user and listens on localhost only.

## Limitations

- Gitleaks is not installed on the development machine. Commits are scanned with `detect-secrets`
  (run on demand through `uvx`, not a project dependency) and reviewed by hand.

## Unresolved

- The split of phases 2–10 in `docs/architecture.md` is proposed, not confirmed.
- The rule for resolving relative dates ("by end of next week") must be documented with M3.
- Chunk size and overlap will be chosen and documented with M3.
