# Chat classification evaluation: baseline

Measured 2026-12-22T08:41:35+00:00 with the real pipeline and model on 92 messages, of which 20 have a label. With so few labels, one message changes a figure a lot.

**Incomplete:** some messages have no valid class, so no target is final.

| Metric | Result | Target | Met |
|---|---|---|---|
| Precision (mean of the five classes) | 1.00 | >= 0.70 | **no** |
| Class decision | precision 1.00 (2 of 2), recall 0.50 (2 of 4) | reported | – |
| Class blocker | precision 1.00 (2 of 2), recall 0.50 (2 of 4) | reported | – |
| Class question | precision 1.00 (3 of 3), recall 0.75 (3 of 4) | reported | – |
| Class request | precision 1.00 (2 of 2), recall 0.50 (2 of 4) | reported | – |
| Class noise | precision 1.00 (1 of 1), recall 0.25 (1 of 4) | reported | – |
| Correct labels | 0.50 (10 of 20) | reported | – |
| Labelled messages without a valid class | 10 | 0 | **no** |
| Evidence for questions that was kept | 1 of 3 | 3 of 3 | **no** |
| Direct-message leakage | 0 (of 5 markers, in the database and 2 prompts) | 0 | yes |

## Confusion matrix

| true \ predicted | decision | blocker | question | request | noise | none |
|---|---|---|---|---|---|---|
| decision | 2 | 0 | 0 | 0 | 0 | 2 |
| blocker | 0 | 2 | 0 | 0 | 0 | 2 |
| question | 0 | 0 | 3 | 0 | 0 | 1 |
| request | 0 | 0 | 0 | 2 | 0 | 2 |
| noise | 0 | 0 | 0 | 0 | 1 | 3 |

## Wrong labels

- hd-0008: expected noise, got none
- hd-0009: expected question, got none
- hd-0012: expected request, got none
- hd-0017: expected blocker, got none
- hd-0024: expected decision, got none
- hd-0026: expected noise, got none
- hd-0031: expected request, got none
- hd-0041: expected noise, got none
- hd-0050: expected blocker, got none
- hd-0053: expected decision, got none

## All messages

- blocker: 3
- decision: 4
- noise: 21
- none: 55
- question: 7
- request: 2

## Direct-message markers found

None.

## Batches

- run 1, messages 1 to 55: failed after 1 calls. Gemini request failed for model gemini-3.8-flash (HTTP 503): Error code: 503 - {'error': {'message': 'gemini-3.8-flash is currently experiencing high demand, spikes in demand are usually temporary. Please try again later.', 'code': 'service_unavailable'}} [attempts: 3]
- run 1, messages 56 to 92: completed after 1 calls.

## Setup

| Item | Value |
|---|---|
| dataset_version | 1 |
| golden_sha256 | 8eb939995a1cea2ed54f7f83fc3adae8fe2f8427b2fcbf6f715a99d9eb86208e |
| golden_human_reviewed | False |
| code | f15c081 |
| provider_requests | 4 (hard limit 4, all retries included) |
| request_results | ReadTimeout, 503, 503, 200 |
| model | gemini/gemini-3.8-flash |
| thinking_level | low |
| prompt_version | signals-1 |
| batch_messages | 60 |
| max_attempts | 2 |
| model_calls | 2 |
| seconds | 240.5 |
