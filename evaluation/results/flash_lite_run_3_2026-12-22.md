# Third evaluation run with Gemini 3.5 Flash Lite, 2026-12-22

A second attempt to check the fixes of [decisions D68 to D71](../../docs/decisions.md) with the real model.

**Not executed.** The first two requests were refused with HTTP 503 ("currently experiencing high demand"), so the run stopped by its
own rule after two failures in a row. **Nothing was measured, and the fixes are not proven live.**

| Item | Value |
|---|---|
| Model | `gemini-3.5-flash-lite`, thinking level `low` |
| Code revision | `59d58a9`, with prompts `extraction-2`, `actions-2`, `decisions-2` and `qa-3` |
| Requests | 2 of at most 21, both refused. No quota error |
| Coverage | Control cases 0 of 3 requests, questions 0 of 6, extraction 0 of 7 parts |

| # | Step | UTC | Result | Seconds |
|---|---|---|---|---|
| 1 | control | 18:17:07 | HTTP 503 | 2.2 |
| 2 | control | 18:18:09 | HTTP 503 | 1.8 |

Chat classification was not part of this run, because its code and prompt had not changed since the
[complete run](flash_lite_run_2026-12-22.md). The generated reports are not kept here: they would show zeros for work that was never
sent, which says nothing about quality.
