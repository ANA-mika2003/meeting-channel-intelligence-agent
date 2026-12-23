# Fourth evaluation run with Gemini 3.5 Flash Lite, 2026-12-23

The first complete run with the fixes of [decisions D68 to D70 and D72](../../docs/decisions.md): extraction (M3 to M5), questions (M8) and the
independent control cases. Prompts, code, labels and settings were fixed before the run and not changed after it.

**Complete, and every target of the workbook for M3, M4, M5 and M8 is met.** One weakness is not fixed: the firewall risk is still
proposed twice, without a hint to the reviewer.

| Item | Value |
|---|---|
| Model | `gemini-3.5-flash-lite`, thinking level `low`. Every answer named this model |
| Code revision | `784d619`, with prompts `extraction-2`, `actions-2`, `decisions-2`, `risks-1` and `qa-4` |
| Labels | The same as in all earlier runs (`golden_annotations_sha256` `3871b645…`) |
| Time | 05:07 to 05:13 UTC, in one session |
| Requests | 23 of at most 25, all retries included: 22 answered, 1 refused with HTTP 503. No quota error |
| Latency of an answered request | 1.3 to 4.0 s, median 2.2 s |
| Coverage | [Extraction](extraction_flash_lite_4.md) 7 of 7 parts and both comparisons, [questions](qa_flash_lite_4.md) 6 of 6, [control cases](control_flash_lite_4.md) complete |
| Not repeated | Chat classification (M9). Its code and prompt have not changed since the [first run](flash_lite_run_2026-12-22.md), and the questions use the messages classified there |

## Comparison with the first complete run

The first run is the [baseline](flash_lite_run_2026-12-22.md), with its extraction figures [under the same scoring rules](extraction_rescored.md).

| Metric | Target | Baseline, 22 December | This run |
|---|---|---|---|
| M3 action recall | at least 0.70 | 0.93 (13 of 14) | **1.00 (14 of 14)** |
| M3 actions without an owner as `UNSPECIFIED` | 2 of 2 | 1 of 2 | **2 of 2** |
| M3 named owners right | at least 0.90 | 1.00 (12 of 12) | 1.00 (12 of 12) |
| M3 invented dates | 0 | 0 of 12 | 0 of 10 |
| M3 dates right | reported | 9 of 10 | 10 of 10 |
| M3 action false positives | reported | 4 of 17, 3 of them repeats | 1 of 15, no repeat |
| M3 open questions as labelled | reported | 12 of 13 | 13 of 14 |
| M4 decisions | 3 of 3 | 3 of 3 | 3 of 3 |
| M4 deferred matter recorded | 0 | 0 | 0, set aside in both meetings |
| M4 decision false positives | reported | 2 of 6, both repeats | 1 of 5, a repeat |
| M5 risks fully grounded, with the right severity | 2 of 2 | 2 of 2 | 2 of 2 |
| M5 risk false positives | reported | 3 of 5, 1 of them a repeat | **4 of 6, 1 of them a repeat** |
| M3 to M5 fabricated quotes stored | 0 | 0 of 77 | 0 of 95 |
| M3 to M5 invalid quotes in raw answers | reported | 0 of 114 | 1 of 119, refused and corrected |
| Repeats among all proposals | reported | 6 of 28 | 2 of 26 |
| M8 right source in the top three | 5 of 5 | 5 of 5 | 5 of 5 |
| M8 unanswerable question is "not found" | 1 of 1 | 1 of 1 | 1 of 1 |
| M8 required passages cited | 8 of 8 | 6 of 8 | **8 of 8** |
| M8 cross-source questions with all sources | 3 of 3 | 1 of 3 | **3 of 3** |
| M8 citations that are not literal | 0 | 0 of 9 | 0 of 13 |

## Control cases

Two invented meetings about another subject, with expectations written before the first attempt. All 7 checks are met: 2 of 2 pieces of work
without an owner, 0 of 5 traps (suggestions, a deferral, finished work), two similar actions kept apart, the decision, one risk told in two
places as one `high` risk, and both answers with every necessary source and no other. So the fixes also work on this other text, and they did
not propose too much there. No person has reviewed these cases.

## Which fix had an effect

| Fix | What this run shows |
|---|---|
| D68, work without an owner | **Used.** The model called the translation of the driver instructions a mere suggestion. The backend rule proposed it anyway, and asks the reviewer whether it is wanted. The other action, the migration check, came from the model |
| D69, hint about repeats | **Not used, and that is a gap.** The hint is only added if the model's comparison fails. Here the model answered but did not connect the two firewall risks, so the word rule never ran. Checked afterwards, it does find their descriptions similar |
| D70, a source for every part | The answers were complete at the first attempt. The prompt was enough, so the check in the backend had nothing to refuse |
| D72, days in answers | Every day named in the answers passed. The model named no wrong day, so a refusal has only been seen in offline tests |

The three corrections during the extraction worked as designed: one quote with a missing word, and two owners that the quote did not support,
went back to the model and came back right.

## What went wrong

- **The firewall risk is there twice.** One proposal quotes the consequence and is `high`, as labelled. The other quotes only the leave and
  is `medium`. The reviewer has to notice that, because no hint is shown. The report lists the severity as wrong, because it pairs the label with the second one.
- **A decision is repeated:** thirty-minute slots, made in one meeting and confirmed in the other. Each source is processed by itself.
- **Three risks are not in the labels,** one more than before: duplicate bookings, drivers who do not read English, and no weekend support in Leeds.
  Each has a literal quote. The last one rests on a question of the client ("And if something breaks on a Saturday?"), so it is
  the weakest. This is the view of the AI assistant, not of a person.
- **A vague action,** "Handle the old records", is proposed again, with low confidence.

## What this does not show

- It is one run. Another one can give other results.
- The fixes were made after the mistakes on these same meetings and questions were known, so the better figures here prove less than the control cases.
- In the baseline, the comparison of the findings of the client meeting was refused by the provider. A part of the fall in repeats comes from
  the fact that it was answered this time, not from the fixes.
- The samples are small: two meetings, 6 questions and two short control meetings.

## Requests

| # | Step | UTC | Result | Seconds |
|---|---|---|---|---|
| 1 | extraction | 05:07:31 | HTTP 200 | 3.0 |
| 2 | extraction | 05:07:44 | HTTP 200 | 3.6 |
| 3 | extraction | 05:07:58 | HTTP 200 | 3.5 |
| 4 | extraction | 05:08:10 | HTTP 200 | 1.7 |
| 5 | extraction | 05:08:23 | HTTP 200 | 3.2 |
| 6 | extraction | 05:08:36 | HTTP 200 | 1.7 |
| 7 | extraction | 05:08:49 | HTTP 200 | 1.4 |
| 8 | extraction | 05:09:02 | HTTP 503 | 3.1 |
| 9 | extraction | 05:10:05 | HTTP 200 | 3.3 |
| 10 | extraction | 05:10:09 | HTTP 200 | 2.6 |
| 11 | extraction | 05:10:22 | HTTP 200 | 4.0 |
| 12 | extraction | 05:10:35 | HTTP 200 | 3.2 |
| 13 | extraction | 05:10:48 | HTTP 200 | 1.6 |
| 14 | qa | 05:11:02 | HTTP 200 | 1.9 |
| 15 | qa | 05:11:14 | HTTP 200 | 2.2 |
| 16 | qa | 05:11:27 | HTTP 200 | 1.5 |
| 17 | qa | 05:11:40 | HTTP 200 | 2.7 |
| 18 | qa | 05:11:53 | HTTP 200 | 1.6 |
| 19 | qa | 05:12:06 | HTTP 200 | 2.2 |
| 20 | control | 05:12:19 | HTTP 200 | 3.0 |
| 21 | control | 05:12:32 | HTTP 200 | 1.5 |
| 22 | control | 05:12:45 | HTTP 200 | 1.5 |
| 23 | control | 05:12:59 | HTTP 200 | 1.3 |
