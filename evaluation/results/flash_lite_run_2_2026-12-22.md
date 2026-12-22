# Second evaluation run with Gemini 3.5 Flash Lite, 2026-12-22

This run was meant to check the fixes for ownerless work, repeats and incomplete citations
([decisions D68 to D71](../../docs/decisions.md)) with the real model.

**Incomplete, and the fixes are not proven live.** The run stopped by its own rule after two failed requests in a row. Only one of
seven transcript parts was answered, and none of the fixes applies to that part. The chat, questions and control cases were
**not executed**.

| Item | Value |
|---|---|
| Model | `gemini-3.5-flash-lite`, thinking level `low`, set for this run only |
| Code revision | `59d58a9`, with prompts `extraction-2`, `actions-2`, `decisions-2` and `qa-3` |
| Requests | 4 of at most 25: 1 answered, 3 refused with HTTP 503 ("high demand"). No quota error |
| Coverage | [Extraction](extraction_flash_lite_2.md) 1 of 7 parts, chat 0 of 2 batches, questions 0 of 6, control cases 0 of 3 requests |

In the answered part, all 3 labelled items were found with the right values, and no quote was invented. The report shows
the duplicate booking bug as an unlabelled risk again.

| # | Step | UTC | Result | Seconds |
|---|---|---|---|---|
| 1 | extraction | 17:46:15 | HTTP 503 | 2.0 |
| 2 | extraction | 17:47:17 | HTTP 200 | 10.1 |
| 3 | extraction | 17:47:28 | HTTP 503 | 1.7 |
| 4 | extraction | 17:48:30 | HTTP 503 | 1.9 |

## What can be said without the model

The saved extraction answers of the [first run](flash_lite_run_2026-12-22.md) were processed again offline, with the backend before
the fixes (`4935be6` plus the stricter scoring) and after them (`59d58a9`). In both cases the comparison of repeats was treated as
refused, so these figures differ from the report of the first run. This shows the effect of the backend rules only. The changed
prompts have no measured effect yet.

| Same saved answers | Before | After |
|---|---|---|
| Actions found | 13 of 14 | 13 of 14 |
| Statements of ownerless work that are proposed | 2 | 3, now including the first mention of the check of the old records |
| Ownerless labels found | 1 of 2 | 1 of 2. The other one is missing in the model's answer, which only the prompt can change |
| Repeats among the proposals | 11 of 33 | 12 of 34 |
| Repeats that carry a question for the reviewer | 0 | 10 |
| Other proposals with such a question | 0 | 1 ("Handle the old records", plausibly the same work) |
| Unlabelled proposals that are no repeats | 3 | 3 |
| Open questions as labelled | 12 of 13 | 11 of 13, because the recovered action also asks whether it is wanted |
| Deferred items recorded | 0 | 0 |
| Decisions, risks identified, risks fully grounded | 3 of 3, 2 of 2, 2 of 2 | the same |

The new citation rule was applied to the six saved answers. It would return only the firewall answer to the model, which is one of
the two with a missing source. The other one, about the reporting module, depends on the changed prompt.
