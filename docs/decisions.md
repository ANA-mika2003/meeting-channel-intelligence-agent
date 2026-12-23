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
no words. On the golden questions it did not matter: all eight required passages are among the best 20. New questions may be harder.

**D4. Streamlit for the interface.** The review queue matters and visual polish does not. It stays an
HTTP client of the API, so it can be replaced without touching the backend.

**D5. Text-only batch ingestion.** The brief states that transcription is not assessed and allows
starting from transcripts. *To add audio:* a local speech-to-text step in front of the same ingestion
service.

**D6. No real external integrations.** The brief awards nothing for them and full marks for a clean,
swappable mock. *To add one:* a new adapter class, its name in the settings and one line in the factory. A slow tracker also needs
the change described in D36.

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

**D11. Gemini through the Interactions API.** The first default model was `gemini-3.8-flash`; D73 replaced it. Checked on 2026-12-22 in Google's
documentation: the model is listed as stable, free of charge for input and output on the free tier, and
without a shutdown date. Google recommends the Interactions API for new projects and calls
`generateContent` legacy. *Trade-offs:* it stores requests by default, so the adapter always sends
`store=false`. The SDK also has no public name for this API's error class, so one import comes from a
private module, covered by offline tests that run the real SDK.
Sources: [models](https://aistudio.google.com/docs/models),
[pricing](https://aistudio.google.com/docs/pricing),
[deprecations](https://aistudio.google.com/docs/deprecations),
[Interactions API](https://aistudio.google.com/docs/interactions-overview).

**D12. Two kinds of retry, kept apart.** The adapter retries temporary provider failures. The
extraction service retries wrong *content*, because only it can explain the mistake to the
model.

**D13. The adapter owns one bounded retry loop.** The SDK obeyed any `Retry-After`, so one call could block
for hours, and it did not retry timeouts. SDK retries are now off. The adapter caps each wait at 30 seconds
and each call at `LLM_DEADLINE_SECONDS` (default 240). A longer `Retry-After` fails at once, because retrying
early would only be refused again. The deadline uses `asyncio`, since HTTP timeouts restart with every byte
received: in a local test, a 1.5-second timeout let a slow response run for 7.4 seconds. *Trade-offs:* the
adapter must be called from ordinary code or a worker thread, not from inside a running event loop, and a new
client is built for each call (about 0.3 seconds).

**D14. Transcript and metadata are separate files.** Consent is read from the metadata file, so a refused
transcript is never opened. With a single file, the content would have to be parsed to find the consent flag.

**D15. Golden labels are written from the sources, before any extraction exists.** They were produced with an AI
assistant. An independent AI review accepted them, which is not human verification; the project owner's own review followed
later (D65). The same assistant wrote the conversations and the
labels, so both may share blind spots, and scores could look better than on real meetings. The labels
live in `data/golden.json`, which only tests and evaluation may read.

**D16. Matching ignores owner, date and severity, and is one to one.** See the
[evaluation contract](architecture.md#evaluation-contract). Matching on those fields would hide errors, and
allowing repeats would let duplicates raise recall. Actions named together in one recap are told apart by
subject, never by owner or date.

**D17. Relative dates.** They are resolved against the meeting's local date, never today's date:

| Wording | Resolves to |
|---|---|
| "today", "tomorrow (morning)" | The meeting date, or the day after |
| "by Thursday" | The next such weekday strictly after the meeting date |
| "end of next week" | Friday of the following week, because business weeks run Monday to Friday |
| "by the eighteenth" | The next such day of the month, on or after the meeting date |
| "sometime next week" | `UNSPECIFIED`: too vague |
| "before we touch production" | `UNSPECIFIED`: depends on an event |
| "next Friday", "this Monday" said on a Wednesday | `UNSPECIFIED`: people disagree on the meaning |
| A calendar date such as "18 March" | That day, unless it is past or contradicts a stated weekday |
| "probably", "before", "or" or "if" right next to the words | `UNSPECIFIED`: not an exact date |
| No deadline | `UNSPECIFIED` |

Every `UNSPECIFIED` owner or date also raises an open question. The original wording is kept.

**D18. Risk severity.** *High:* stops a milestone, with no workaround mentioned. *Medium:* real harm, but the
speaker mentions a workaround. *Low:* inconvenience only. The label must be justified by the quote alone.

**D19. Consent is enforced three times.** The service refuses before opening the transcript, the schema accepts
only `true`, and the database rejects any source without consent. A mistake in one place is caught by the next.

**D20. Evidence is never repaired and never changed.** One bad line rejects the whole transcript, because guessing
a missing speaker would invent evidence. Database triggers block updates and deletes. *Trade-off:* a
correction needs a new source ID.

**D21. Two hashes per source.** One covers the content and catches the same transcript uploaded under another
ID, which would double every citation. The other also covers the metadata, so "identical" means that nothing
changed at all.

**D22. One database connection per operation.** FastAPI can run parts of one request on different threads, and a
SQLite connection must stay on its own. Opening a local file is cheap, and nothing is shared.

**D23. `python-multipart` added.** FastAPI needs it to accept file uploads. Approved by the owner. Oversized or
undeclared request sizes are refused before the upload is saved to a temporary file.

**D24. Chunks of 1500 estimated tokens with 18% overlap.** This is within the requested 1000 to 1500 tokens and 15 to
20%. Both sample meetings need seven calls in total. Larger chunks would mean fewer calls but longer answers and
more to overlook. *Trade-off:* the estimate is about a third too high for plain prose, so such chunks are smaller.

**D25. One combined request, three prompt files.** Actions, decisions and risks are defined in separate versioned
files and sent together. That costs a third of the calls, and the model sees that a promise is not a decision.
*Trade-off:* a change to one file can affect the other two, so every change needs a full evaluation.

**D26. The model never states a speaker, a time or a date.** Its answer format has no field for them. A wrong date
can then only come from wrong wording or a wrong rule, and both can be inspected.

**D27. An unsupported value is removed, not the whole item.** An action with a guessed owner is still a real action.
The owner becomes `UNSPECIFIED` with an open question, after the model had a chance to find a better quote.

**D28. The model labels proposals, deferrals and withdrawals instead of leaving them out.** The backend then
excludes them by rule. A deferral keeps its quote, so that later questions can be answered from it.

**D29. A source is processed once.** Extracting again with a new prompt would produce the same items in other words, and
a reviewer could approve both. *Trade-off:* to use a better prompt on an old source, start with a new database.

**D30. Uploads are extracted within the request.** The brief asks for extraction on ingestion, and synchronous code is
easy to follow. *Trade-off:* an upload can take minutes. The source is stored first, so nothing is lost if the
model fails.

**D31. Low reasoning effort and longer time limits.** In a single comparison on a short invented transcript, both
levels gave valid answers; low took 51 seconds and the default 76. Most of that was waiting, so the limits are now
110 seconds per attempt and 240 per call.

**D32. Approvals are records, not flags.** A review row names the revision and the payload hash. An edit creates a
higher revision, so an old approval stops applying without being changed or deleted, and the history stays complete.

**D33. A migration step, not a new database.** The old status column allowed only `pending`. It is dropped and added
again with three values, which leaves every other column alone. *Trade-off:* for the length of the migration the
protection against updates is off, but nothing else can write during that transaction.

**D34. Only listed fields can be edited.** Speaker, quoted deadline, confidence and evidence describe the source, so a
reviewer cannot change them. An edited owner may be somebody the source never names; it is marked as a correction.

**D35. Approving an action executes it at once.** The approval is the authorization, so a second step would add nothing.
The approval is committed first, together with a queued job. A failed or interrupted write needs no new approval.

**D36. The mock tracker shares the database and the transaction.** This rules out a race between edit and
execution and leaves nothing to repair after a crash. *Trade-off:* a real tracker would be called while the
write lock is held. The audit tried this with a stand-in that took 8 seconds: nothing was written twice, but another approval failed
with "database is locked". A slow tracker needs a separate "in progress" job state with an expiry time, as extraction runs have.
It is not built, because the mock answers at once.

**D37. A tracker item is final.** Changing or closing tickets from here is out of scope, so editing stops once the item
exists. Otherwise the reviewed proposal and the ticket would silently differ.

**D38. Recovery is a request, not a startup task.** A restart should not write to another system unnoticed.

**D39. Full-text search instead of embeddings.** It needs no further service, its ranking can be explained word by word,
and it is part of SQLite. *Trade-off:* it finds words, not meanings. "Cost" does not find "price".

**D40. Any shared word is a match.** Requiring all words would miss most answers, because people do not repeat the
question. *Trade-off:* unrelated passages are found as well, so the search alone cannot tell that an answer is
missing. The model decides that, and its empty answer means "not found".

**D41. Neighbouring turns help to find a turn.** On the golden questions this moved the passage for the first launch
from place 12 to 5. Two neighbours on each side scored slightly better still, but five questions are too few to justify
such tuning. The number of passages was raised from 8 to 12 for the same reason: one needed passage was at place 11.

**D42. The model never writes the origin of a quote.** It gives a passage number and copied words. Source, time and
speaker come from storage, so they cannot be invented.

**D43. All claims or none.** An answer with one unverifiable claim is not shown in part. *Trade-off:* a mostly correct
answer can be lost to one bad quote.

**D44. Questions leave no trace.** They are neither stored nor logged, and the search connection cannot write.
*Trade-off:* there is no history of what was asked.

**D45. A chat message is stored as a segment.** Evidence, approval, search and citations then work without a second
implementation. A small table adds what only a message has. *Trade-off:* the schema change had to replace three columns,
because SQLite cannot change their allowed values.

**D46. Unclassified messages are not stored.** They could be noise, and noise must not be stored. *Trade-off:* after a
failure, the same file has to be uploaded again.

**D47. All or nothing for a batch.** One missing, repeated or invented number rejects the answer. Accepting the rest
would need a rule for the gaps, and the obvious one, "noise", would silently delete messages. *Trade-off:* one bad entry
costs a repeated call.

**D48. An unknown channel type rejects the file.** Skipping the channel would also be safe, but nobody would notice that
the format has changed.

**D49. A signal is a kind of its own.** A chat request could have become an `action` proposal, but then approving it as
"seen" would create a ticket. *Trade-off:* a real task from a chat has to be entered in the tracker by hand.

**D50. The description of a signal is the message itself.** The model writes no text, so there is nothing to verify and a
batch needs one short answer per message.

**D51. When in doubt, not noise.** The prompt asks for the other class with low confidence, because a wrong signal costs
a reviewer a moment and wrong noise is lost. *Trade-off:* this can lower the precision of the other classes.

**D52. 20 passages instead of 12.** With chat, one needed passage was at place 17, behind bot messages such as "Build
#1482 passed" for a question with the word "build". This was again chosen while looking at the golden questions. The
ranking weights were left alone, although one question misses the stricter source figure: fitting them to six
questions would prove nothing.

**D53. Source rank and passage rank are separate.** The workbook asks for the correct *source* in the top three, and it
distinguishes source IDs from message IDs. So distinct source IDs are ranked. *Trade-off:* with three sources in the
sample data the target is nearly always met, which is why the stricter figures are reported next to it.

**D54. The digest uses fixed rules, not a model.** Every line can be explained and repeated, and nothing can be invented.
*Trade-off:* lines repeat the wording of the record, and chat messages can sound abrupt.

**D55. Approval must come before the cutoff.** A digest shows what was known and approved at its time. *Trade-off:*
replaying a past day shows nothing that was approved later, not even in a demonstration with old sample data.

**D56. One digest per channel, day and slot, and it never changes.** Repeating a run is safe, also in two processes at
once. *Trade-off:* a late approval appears only in a digest with a later time.

**D57. The scheduler runs inside the API process.** No second service has to be started, and the unique key in the
database prevents duplicates even if two processes run. *Trade-off:* without a running backend there is no digest.

**D58. The digest file is made on request from the stored digest.** The database is the only copy that counts, so a file
cannot be out of step with it. *Alternative:* writing files into a folder, which adds paths and cleaning up.

**D59. The same matter from a meeting and from chat stays two items.** Only overlapping quotes count as the same.
Recognizing the same matter in other words would need a model or guessing.

**D60. A preview has a key of its own.** Before, a digest made by hand for 18:00 took the place of the scheduled one, which
then never appeared. *Trade-off:* the same slot can have two digests; the page says which one was made by hand.

**D61. The demonstration uses new sources, not a moved cutoff.** `seed.py --demo-day` writes a synthetic meeting and chat
with today's times. Model, review and approvals are real, so D55 stays as it is. *Trade-off:* it needs about 3 model
requests. The replay with simulated approvals stays in the evaluation, which refuses the application's database.

**D62. The backend runs in a thread of `run.py`, the interface in a child process.** On Windows a child process cannot be
asked to end politely, but the backend has a scheduler and running requests. The interface holds no data, so it can
simply be ended. *Alternative:* a process manager, which is one more dependency.

**D63. The API refuses other websites by `Origin` and `Host`.** A website open in the same browser could otherwise approve a
proposal. *Alternative:* a login, which is out of scope. A program on this computer is not stopped by this.

**D64. The start of a tracker write is stored before the write.** This closes the gap that an attempt of a killed process
left no log entry. *Trade-off:* one more small transaction per write, and the entry appears only after a minute.

**D65. The project owner reviewed the labels by hand on 2026-12-22.** They read the four meeting metadata and transcript
pairs, the chat export and `golden.json`, and accepted the labels without a change. All model runs up to that day were
measured against the same labels but name the old review status, and those reports stay as they were. The file holds
the hash of the reviewed labels, and a test fails if a label changes without a new review:

| Hash | Before the review was recorded | After |
|---|---|---|
| Whole file (`golden_sha256`) | `8eb93999…` | differs, because the review status is part of the file |
| Labels only (`golden_annotations_sha256`) | `3871b645…` | the same |

**D66. The quoted words can overrule the model about what was put off.** The brief wants a matter that was proposed and then
put off kept out of the decision log. Before, this depended on the model calling it `deferred`. Now the backend also holds
a decision back if its own quote puts the matter off without a new date, or if the same words support a finding that was
put off. The finding stays in the run with its quote, and the transcript stays searchable. If only a later statement hints at
it, the decision is kept with a question for the reviewer. *Trade-off:* these are English word rules. They miss "let's
leave it until autumn", and only the model and the reviewer can catch that.

**D67. Scoring was made stricter after the first measurements.** Made-up predictions showed that a false approval passed if it
contained the word "parked", and that one partial quote counted as a found risk. Deferred items now fail in any
wording, and risks are counted as identified and as fully grounded. Changing rules after seeing results is a danger, so
the old reports are kept, and the saved proposals were [scored again](../evaluation/results/extraction_rescored.md)
without a model. The rules became stricter, never easier.

**D68. Work that has to be done is proposed even if nobody takes it on.** In the first complete run the model called
"somebody needs to" a mere idea, so a required action never reached the reviewer. The prompt now says that a missing owner is no
reason for that. As a second line, the backend proposes such an item itself if its quoted sentence calls the work necessary
and contains nothing tentative ("maybe", "could", "if", a question). The owner and date stay `UNSPECIFIED`, and the reviewer is
asked whether it is wanted. *Trade-off:* an English word rule, and it may bring up work that the group did not agree on. A
person can reject that, but cannot see what is never proposed.

**D69. Possible repeats are pointed out, never merged by rule.** If the call that compares findings fails, repeats used to
reach the reviewer without a hint. Now a later finding with a similar description and no other owner carries the question
whether it is the same as the earlier one. Rules cannot tell "send the report" from "send the test report", so nothing is merged
without the model's link. When two findings about one risk are merged, the more serious severity counts and the reviewer is
asked about the difference. Before, the first one counted, although a part of a meeting can end before the consequence is
mentioned.

**D70. An answer has to cite a source for every part of a claim.** "The rule was approved before X left" needs one source for the
approval and one for the leave, but one verified citation used to be enough. The backend now looks for topic words of a claim
that no cited passage contains. If another supplied passage has at least three of them, and at least half, the model gets the
answer back once. If it is still half supported, no answer is shown, only the passages found. The prompt also asks to cite a
later confirmation from another source, but no passage that is merely about the same subject. *Trade-off:* the rule compares
words, so it misses other wording, and in rare cases it can withhold a right answer.

**D71. Fixes are also checked on invented cases outside the sample data.** The mistakes behind D68 to D70 were found with the golden
labels, so a better score there proves little. The suite `control` uses two short meetings about another subject, with the
same kinds of difficulty and with traps for overcorrection: suggestions, finished work, a deferral, two similar actions,
and a question that needs only one source. The cases were written before the first run by the same AI assistant as the fixes. That run and the next one were refused by the overloaded
model ([second](../evaluation/results/flash_lite_run_2_2026-12-22.md) and [third report](../evaluation/results/flash_lite_run_3_2026-12-22.md)), but
the [fourth](../evaluation/results/flash_lite_run_4_2026-12-23.md) was complete: all control checks were met. On the sample data D68 and D70 reached
their goal. D69 did not: one risk was still proposed twice without a hint. The model compared the findings but missed this pair, and the word rule
only runs if that comparison fails, although it would have found the pair similar.

**D72. A day in an answer has to come from the cited words.** The acceptance audit showed that an answer could name the 18th
with a genuine quote that says the eleventh. Now every day named in a claim must be in a quote in any format ("11 January",
"the eleventh", "2027-01-11"), be what a quote means by the rules of D17, counted from the day it was said ("by Thursday"),
or be the date of the conversation itself. "Next Friday" stays unresolved here too, so an answer may repeat it but not turn it
into a date. A wrong day goes back to the model once; if it stays, no answer is shown. Only the quoted words count, not the
rest of the passage, so the reader sees where the date comes from, and a date set by a reviewer is marked as such.
*Trade-offs:* a right date is refused if the model quotes other words. The date of a conversation is accepted even where a
claim uses it as a deadline. Months, years and clock times alone, and "the first" to "the third" without a month, are not checked.
In the [live run](../evaluation/results/flash_lite_run_4_2026-12-23.md) all days in the answers passed. The model named no wrong day,
so a refusal has only been seen in offline tests.

**D73. Gemini 3.5 Flash Lite is the default model.** It is the only model with a complete result for extraction, chat and answers
([report](../evaluation/results/flash_lite_run_2026-12-22.md)). Gemini 3.8 Flash processed 2 of 7 transcript parts and 1 of 2 chat
batches, and its free tier allows 20 requests a day, about two runs over the sample data. For Flash Lite the owner's dashboard
shows 500 a day and 15 a minute. *Trade-offs:* the two models were never compared on the same complete task, so this does not say that
Flash Lite is the better model. It was overloaded as well: two later runs were refused before a [fourth](../evaluation/results/flash_lite_run_4_2026-12-23.md) was complete. Reports name the model that they
measured and stay as they are. A `GEMINI_MODEL` in an existing `.env` file still wins, so it has to be changed or removed there.

**D74. The work was compressed into one day instead of seven.** Phases 1 to 9, the measurements and the first fixes were made on
22 December 2026, and the fixes after the acceptance audit in the night after it. The order of the suggested plan was kept
in the main: the labels came before the extraction, and the path from transcript to tracker before questions, chat and digest. The
history was never rewritten, so it shows the real times. *Trade-off:* the fixes were measured in one live run only, on the next morning.

## Interpretations of ambiguous requirements

| # | Ambiguity | Interpretation |
|---|---|---|
| A1 | Chat signals only need approval when they lead to a write (M9), but digests may not contain unapproved items (M10) | Stricter reading: only approved signals appear in digests |
| A2 | Noise must not be stored, yet precision and recall are required for every class | Noise never reaches storage. Evaluation counts a message of a completed batch that was not stored as noise |
| A3 | Sample data is called "supplied", but candidates must create it | Synthetic data was written to the stated shape and is disclosed as AI-generated |
| A4 | Three golden decisions and two golden risks are expected but missing from the sample-data description | They were planted and labelled in the synthetic transcripts |
| A5 | Two direct-message *records* in one place, a direct-message *thread* in another | One direct-message channel containing at least two messages; all are excluded |
| A6 | Approver identity is required, but authentication is out of scope | A self-declared approver name is recorded for audit |
| A7 | A source can lack consent and also be malformed | Consent is checked first, so nothing is parsed without it |
| A8 | A deferral can itself be called a decision ("we decided to defer") | Approving the deferred proposal is always wrong. Since D66, an explicit "postponed" record counts as wrong too, because a strict reading of the brief would keep it out of the decision log too |
| A9 | The brief does not define which messages belong to a day's digest | Same local calendar day in `APP_TIMEZONE`, up to the run time. What comes after the run is in no scheduled digest, because the next one starts at midnight. A manual digest with a later time shows it |
| A10 | Consent could apply to a chat export or to each channel | Both must be `true`. Direct messages are excluded even then |

## Assumptions

- All sample data is synthetic. No real meeting or chat content is used.
- The application has one local user and listens on localhost only.

## Limitations

- For uploads, the web framework receives the whole request before the application sees it. A refused
  transcript is therefore held briefly in server memory or a temporary file, but it is never read, stored or
  logged. For local files, a refused transcript is never opened.
- A transcript that stops early but is well formed is accepted, because a quiet ending looks the same.
- Only the text format in `docs/architecture.md` is supported: no audio, VTT or JSON transcripts.
- Gitleaks is not installed on the development machine. Commits are scanned with `detect-secrets`
  (run on demand through `uvx`, not a project dependency) and reviewed by hand.

- On 2026-12-22 the live model was often overloaded (HTTP 503 and timeouts) before the smoke test passed.
  See [the recorded results](../evaluation/results/llm_smoke_2026-12-22.md). The same happened with every other model that was tried.
- Google lists the model as free of charge, but the API does not reveal whether a key's project has billing
  enabled. The owner confirmed that billing is switched off.
- **Free-tier limits:** 500 requests a day and 15 a minute for the default model `gemini-3.5-flash-lite`, according to the owner's
  dashboard on 2026-12-22, and 20 a day for `gemini-3.8-flash`, according to the API's own error message. The daily count
  appears to include requests that were refused with HTTP 503. Both sample meetings take at least nine requests. Google can
  change these limits.

- A literal quote proves that the words were said, not that the model understood them. The owner and topic checks
  are simple word rules: "Send Hannah the plan" names Hannah without making her the owner. Human review stays
  necessary.
- The word rules (commitments, refusals, date phrases) are written for English, and the topic check needs
  languages that put spaces between words.
- Model answers are stored at the end of a run. If the server is killed during a run, they are lost and the source
  can be processed again only after the run expires (time limit plus one minute).

- The reviewer's name is typed in, not verified. It is an audit label: anyone who can reach the API can use any name.
- The checks protect against mistakes and direct API calls, not against someone who can change the database file.
- An attempt whose process is killed is logged late: at the first start or write that is at least a minute later.
- If a tracker stored an item but reported a failure, and the proposal was then edited, later attempts fail with a
  clear message, because the old item has other content. This cannot happen with the mock.
- **Search:** only word forms are recognized, not synonyms, and stemming is made for English. Languages written without
  spaces are not split into words. The weights and limits were chosen while looking at the golden questions, so
  results on new questions may be worse.
- **Citations:** a literal quote with a shared topic word does not prove that a claim is true. The model can still
  misread a correct quote or reverse its meaning. Days are checked (D72), but other numbers and clock times are not.
- **Put-off matters** in answers are recognized by a few English words, such as "parked" or "postponed". "Let's leave it until
  autumn" is not noticed by the rules, only by the model.
- An approved record that later discussion contradicts is still shown as approved, until a person changes it.
- **Chat consent:** an export is one file, so a refused or excluded message is briefly in server memory. It is not
  validated, stored, logged or sent.
- **Chat format:** a reply whose thread started before the exported period, or an author who has left the channel, rejects
  the file. Edited and deleted messages are not handled; an edited one is a conflict.
- **Chat audit:** the stored model answers show the numbers of noise messages, but not their ID, author or text.
- A message that was noise in one export is classified again if a later export contains it, and may get another class.
- The automated tests of review and tracker writes use scripted extraction results. During the audit, the same checks were run by hand on
  a copy of the proposals that Gemini 3.5 Flash Lite had made: three approvals and two repeats gave three items, and every attempt
  to write a pending or rejected proposal was refused.
- **Slow tracker:** a tracker call holds the only write lock of the database (D36). With the mock this takes no noticeable time.
- **Platform:** installation, seeding, start and tests were checked on Windows 11 only.
- **Digest gaps:** messages and approvals after `DIGEST_TIME` are not carried over to the next day, and slots missed while
  the backend was not running are not made up. Both need a manual digest.
- **Digest snapshot:** a stored digest does not change if an item is edited or rejected later.
- **Digest order:** the rules were written while the two golden cases were known, so they are not tested on unseen days.
- **Clock changes:** if `DIGEST_TIME` lies in the hour that is skipped in spring, APScheduler decides whether the job runs
  that day. The default time zone has no clock changes.
- **Incomplete live runs:** with Gemini 3.8 Flash, extraction processed 2 of 7 parts and chat classification 1 of
  2 batches. It was the default model until D73. With Gemini Helium, extraction processed 4 of 7 parts. The free models were often overloaded (HTTP 503 or a
  timeout). [Two attempts with Gemini 4 Hydrogen](../evaluation/results/hydrogen_run_2026-12-22.md) got no answer at all.
  Only [Gemini 3.5 Flash Lite](../evaluation/results/flash_lite_run_2026-12-22.md) completed all suites, once and in two sessions. Two later
  runs with it were refused as overloaded, and [a fourth](../evaluation/results/flash_lite_run_4_2026-12-23.md) was complete for all suites but chat.
- **Repeats:** if the comparison of findings fails, repeated proposals reach the reviewer, with a question (D69). Repeats in
  very different words get none. If the comparison is answered but misses a pair, there is no question either: in the latest live run the
  same risk was proposed as `high` and as `medium`. The comparison is not tried again later. A decision repeated in another
  meeting is always proposed again, because each source is processed by itself.
- **Incomplete citations:** in the first complete run, two of three cross-source answers cited only one of their two sources. With the
  changes of D70 all three were complete. The check behind it compares words and cannot judge meaning.

- **Interface:** a session belongs to one browser tab. Reloading the page forgets the name, the answer to a question and
  the outcome of a request that is still running; the backend finishes that request all the same.
- **Interface tests** run the pages in one thread. The behaviour on a real double click was checked by hand in Edge with a
  scripted model, not in the test suite.
- **Stopping during a model call:** the backend waits ten seconds, prints an error trace and ends. The run counts as
  unfinished until it expires.
- **API access:** any program on this computer can use the API. Only requests from other websites are refused.
- **Demo-day files** made shortly after midnight have times of the day before. The command says so.

## Unresolved

- Consent withdrawn after ingestion is not handled: stored sources cannot be deleted yet.
