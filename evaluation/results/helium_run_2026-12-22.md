# Evaluation run with Gemini Helium, 2026-12-22

A second model was tried because the daily quota of `gemini-3.8-flash` was used up. The model was set with the environment
variable `GEMINI_MODEL=gemini-helium` for this run only. The default model, prompts, labels and code are unchanged.

**Incomplete.** The run stopped by its own rule after three failed requests in a row. Only extraction from one of the
two meetings was measured. Chat classification (M9) and question answering (M8) were **not executed**.

| Item | Value |
|---|---|
| Model | `gemini-helium`, thinking level `low`. Every answer named this model |
| Code revision | `538b8be` |
| Time | 14:23 to 14:28 UTC |
| Requests | 13 of at most 18, all retries included: 7 answered, 6 refused with HTTP 503 ("high demand") |
| Latency of an answered request | 2.4 to 8.9 s, median 6.8 s |
| Quota | No quota error. Google does not publish the free daily limit of this model, so it is not known |

## What was measured

| Step | Coverage | Requests | Outcome |
|---|---|---|---|
| Smoke test | 1 structured answer | 2 | Passed at the second attempt. The adapter works with this model without changes |
| Extraction, M3 to M5 | 4 of 7 transcript parts | 11 | [Report](extraction_helium.md). Incomplete |
| Chat classification, M9 | 0 of 2 batches | 0 | Not executed |
| Questions, M8 | 0 of 6 questions | 0 | Not executed |

The four parts are the whole sprint planning meeting. No part of the client status call was answered, so every missed label
belongs to that call:

| Labels found | Sprint planning, complete | Client status, not processed | Both | Target | Met |
|---|---|---|---|---|---|
| Actions | 7 of 7 | 0 of 7 | 7 of 14 | at least 0.70 | no, incomplete |
| Decisions | 2 of 2 | 0 of 1 | 2 of 3 | 3 of 3 | no, incomplete |
| Risks | 1 of 1 | 0 of 1 | 1 of 2 | 2 of 2 | no, incomplete |

In the processed meeting there were no false positives, no fabricated quotes (31 checked), no invented dates and no wrong
owners. The deferred reporting module was recognized and not proposed. One answer named an owner whom its quote did not
support. The evidence check refused it, and the corrected answer was accepted.

## What this does not show

- One meeting with ten labels is a small sample, and the labels are not reviewed by a person yet.
- It is no comparison with [Gemini 3.8 Flash](extraction_baseline.md): that run covered 2 of 7 parts, and other ones.

## Requests

| # | Step | UTC | Result | Seconds |
|---|---|---|---|---|
| 1 | smoke | 14:23:22 | HTTP 503 | 2.2 |
| 2 | smoke | 14:23:55 | HTTP 200 | 6.8 |
| 3 | extraction | 14:24:11 | HTTP 200 | 7.6 |
| 4 | extraction | 14:24:24 | HTTP 200 | 8.9 |
| 5 | extraction | 14:24:37 | HTTP 200 | 7.4 |
| 6 | extraction | 14:24:50 | HTTP 503 | 2.0 |
| 7 | extraction | 14:25:22 | HTTP 200 | 5.2 |
| 8 | extraction | 14:25:28 | HTTP 503 | 2.5 |
| 9 | extraction | 14:26:00 | HTTP 200 | 5.8 |
| 10 | extraction | 14:26:06 | HTTP 200 | 2.4 |
| 11 | extraction | 14:26:19 | HTTP 503 | 2.5 |
| 12 | extraction | 14:26:52 | HTTP 503 | 5.5 |
| 13 | extraction | 14:27:27 | HTTP 503 | 2.3 |
