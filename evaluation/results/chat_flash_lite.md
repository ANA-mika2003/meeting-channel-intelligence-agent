# Chat classification evaluation: flash_lite

Measured 2026-12-22T16:39:59+00:00 with the real pipeline and model on 92 messages, of which 20 have a label. With so few labels, one message changes a figure a lot.

| Metric | Result | Target | Met |
|---|---|---|---|
| Precision (mean of the five classes) | 1.00 | >= 0.70 | yes |
| Class decision | precision 1.00 (4 of 4), recall 1.00 (4 of 4) | reported | – |
| Class blocker | precision 1.00 (4 of 4), recall 1.00 (4 of 4) | reported | – |
| Class question | precision 1.00 (4 of 4), recall 1.00 (4 of 4) | reported | – |
| Class request | precision 1.00 (4 of 4), recall 1.00 (4 of 4) | reported | – |
| Class noise | precision 1.00 (4 of 4), recall 1.00 (4 of 4) | reported | – |
| Correct labels | 1.00 (20 of 20) | reported | – |
| Labelled messages without a valid class | 0 | 0 | yes |
| Evidence for questions that was kept | 3 of 3 | 3 of 3 | yes |
| Direct-message leakage | 0 (of 5 markers, in the database and 2 prompts) | 0 | yes |

## Confusion matrix

| true \ predicted | decision | blocker | question | request | noise | none |
|---|---|---|---|---|---|---|
| decision | 4 | 0 | 0 | 0 | 0 | 0 |
| blocker | 0 | 4 | 0 | 0 | 0 | 0 |
| question | 0 | 0 | 4 | 0 | 0 | 0 |
| request | 0 | 0 | 0 | 4 | 0 | 0 |
| noise | 0 | 0 | 0 | 0 | 4 | 0 |

## Wrong labels

None.

## All messages

- blocker: 5
- decision: 10
- noise: 59
- question: 13
- request: 5

## Direct-message markers found

None.

## Batches

- run 1, messages 1 to 55: completed after 1 calls.
- run 1, messages 56 to 92: completed after 1 calls.

## Setup

| Item | Value |
|---|---|
| dataset_version | 1 |
| golden_sha256 | 8eb939995a1cea2ed54f7f83fc3adae8fe2f8427b2fcbf6f715a99d9eb86208e |
| golden_human_reviewed | False |
| code | c780f37 |
| provider_requests | 3 (all retries included; shared hard limit 25, 4 used so far) |
| request_results | 200, 503, 200 |
| model_named_in_answers | gemini-3.5-flash-lite |
| model | gemini/gemini-3.5-flash-lite |
| thinking_level | low |
| prompt_version | signals-1 |
| batch_messages | 60 |
| max_attempts | 3 |
| model_calls | 2 |
| seconds | 78.5 |
