# Evaluation attempt with Gemini 4 Hydrogen, 2026-12-22

**Not executed.** Both requests of the smoke test were refused, so the run stopped by its own rule after two failed
requests in a row. Nothing was measured for chat classification (M9) or question answering (M8).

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

The results of [Gemini Helium](helium_run_2026-12-22.md) and Gemini 3.8 Flash are separate and unchanged.
