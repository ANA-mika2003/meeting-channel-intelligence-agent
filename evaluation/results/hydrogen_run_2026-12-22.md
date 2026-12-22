# Evaluation attempts with Gemini 4 Hydrogen, 2026-12-22

**Not executed.** Two attempts, 92 minutes apart, stopped in the smoke test by their own rule after two failed requests in
a row. Nothing was measured for chat classification (M9) or question answering (M8), so no workbook target was tested.

| Suite | Coverage in both attempts | Workbook target | Met |
|---|---|---|---|
| Chat classification, M9 | 0 of 2 batches | Precision at least 0.70 | not tested |
| Questions, M8 | 0 of 6 questions | Expected source among the first three, 5 of 5; not found, 1 of 1 | not tested |

## First attempt

| Item | Value |
|---|---|
| Model | `gemini-4-hydrogen`, thinking level `low`, set with `GEMINI_MODEL` for this run only |
| Code revision | `fe272e4` |
| Requests | 2 of at most 12, retries included. No quota error |
| Compatibility | Not shown. Google's documentation lists structured output and this thinking level as supported |

| # | Step | UTC | Result | Seconds |
|---|---|---|---|---|
| 1 | smoke | 14:58:56 | HTTP 503, high demand | 1.4 |
| 2 | smoke | 14:59:57 | HTTP 503, high demand | 1.1 |

## Second attempt

| Item | Value |
|---|---|
| Model | The same model and settings |
| Code revision | `382a9b3` |
| Requests | 2 of at most 10, retries included. No quota error |
| Compatibility | Still not shown, because no request was answered |

| # | Step | UTC | Result | Seconds |
|---|---|---|---|---|
| 3 | smoke | 16:31:11 | HTTP 503, high demand | 0.8 |
| 4 | smoke | 16:32:12 | HTTP 503, high demand | 0.5 |

This was the last approved attempt with this model.

The results of [Gemini Helium](helium_run_2026-12-22.md) and Gemini 3.8 Flash are separate and unchanged.
