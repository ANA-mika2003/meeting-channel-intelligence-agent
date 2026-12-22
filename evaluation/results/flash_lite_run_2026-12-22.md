# Evaluation run with Gemini 3.5 Flash Lite, 2026-12-22

One model for all suites, in one new database: chat classification (M9), then questions (M8), then extraction (M3 to M5).
The model was set with `GEMINI_MODEL=gemini-3.5-flash-lite` for this run only. The default model, prompts, labels and code are
unchanged.

**M9 and M8 are complete. Extraction is incomplete:** the run stopped by its own rule after two failed requests in a row.

| Item | Value |
|---|---|
| Model | `gemini-3.5-flash-lite`, thinking level `low`. Every answer named this model |
| Code revision | `c780f37` |
| Time | 16:38 to 16:44 UTC |
| Requests | 18 of at most 25, all retries included: 14 answered, 4 refused with HTTP 503 ("high demand") |
| Latency of an answered request | 1.3 to 10.5 s, median 5.4 s |
| Quota | No quota error. The project owner's dashboard shows 500 requests a day and 15 a minute |

## Workbook targets

| Capability | Coverage | Workbook target | Result | Met |
|---|---|---|---|---|
| M9, [report](chat_flash_lite.md) | 2 of 2 batches, 20 of 20 labels | Precision at least 0.70 | 1.00 | yes |
| M9 | | No direct message stored | 0 | yes |
| M8, [report](qa_flash_lite.md) | 6 of 6 questions | Correct source in the top three for 5 questions | 5 of 5 | yes |
| M8 | | The sixth question is "not found" | 1 of 1 | yes |
| M3, [report](extraction_flash_lite.md) | 3 of 7 parts | Action recall at least 0.70 | 6 of 14 | no, incomplete |
| M3 | | Ownerless actions as `UNSPECIFIED`, 2 of 2 | 0 of 2 | no, incomplete |
| M4 | 3 of 7 parts | 3 of 3 decisions, deferral not recorded | 2 of 3, deferral set aside | no, incomplete |
| M5 | 3 of 7 parts | 2 of 2 risks | 1 of 2 | no, incomplete |

## What went wrong

- **M8, citations:** all six outcomes agree with the labels, and all 9 citations are literal. But the answers cite only 6 of the
  8 passages that the labels ask for. Two of the three cross-source questions cite one source instead of two. For the
  firewall question, the answer says "before the security lead went on leave" and cites the sign-off, but not the date of
  the leave. Finding the right source in the top three is easy with only three sources.
- **M3, a missed action:** the model treated the ownerless check of the old booking records as a mere proposal, so it was
  set aside. This is an error of the model, not a gap in coverage. The closing recap mentions the check again, in a part that
  was not processed.
- **M5, an extra risk:** the duplicate booking bug, which is not labelled as a risk, was reported as one.

In the processed parts there were no other false positives, no fabricated quotes (33 checked), no invented dates and no wrong
owners. No part of the client status call was processed. The last part of the sprint planning is missing too, and so is
the comparison of repeated items.

## What this does not show

- The samples are small: 20 labelled messages and 6 questions. A perfect figure here is no promise for other data.
- The default model, `gemini-3.8-flash`, has no complete result for any of these capabilities.
- The reports say that the labels are not reviewed by a person. The project owner reviewed and accepted them on the same day,
  before this run. The labels file will say so after the evaluations.

## Requests

| # | Step | UTC | Result | Seconds |
|---|---|---|---|---|
| 1 | smoke | 16:38:36 | HTTP 200 | 4.3 |
| 2 | chat | 16:38:41 | HTTP 200 | 6.5 |
| 3 | chat | 16:38:54 | HTTP 503 | 2.1 |
| 4 | chat | 16:39:56 | HTTP 200 | 3.1 |
| 5 | qa | 16:39:59 | HTTP 200 | 6.0 |
| 6 | qa | 16:40:12 | HTTP 200 | 1.9 |
| 7 | qa | 16:40:25 | HTTP 200 | 10.5 |
| 8 | qa | 16:40:38 | HTTP 200 | 1.8 |
| 9 | qa | 16:40:51 | HTTP 200 | 3.9 |
| 10 | qa | 16:41:05 | HTTP 200 | 1.3 |
| 11 | extraction | 16:41:18 | HTTP 503 | 3.0 |
| 12 | extraction | 16:42:21 | HTTP 200 | 8.8 |
| 13 | extraction | 16:42:30 | HTTP 200 | 5.1 |
| 14 | extraction | 16:42:43 | HTTP 200 | 8.2 |
| 15 | extraction | 16:42:56 | HTTP 200 | 5.6 |
| 16 | extraction | 16:43:09 | HTTP 200 | 6.3 |
| 17 | extraction | 16:43:22 | HTTP 503 | 1.9 |
| 18 | extraction | 16:44:24 | HTTP 503 | 2.1 |
