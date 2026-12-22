# Extraction evaluation: helium

> **Incomplete:** some parts were not processed, so recall is understated.

Measured 2026-12-22T14:24:10+00:00 with the real pipeline and model. The labels were written with an AI assistant and are not reviewed by a person yet.

| Metric | Result | Target | Met |
|---|---|---|---|
| Action recall | 0.50 (7 of 14) | >= 0.70 | **no** |
| Action false positives | 0 of 7 predictions (0 duplicates) | reported | – |
| Named-owner accuracy | 1.00 (6 of 6) | >= 0.90 | – |
| Ownerless actions found as UNSPECIFIED | 1 of 2 | 2 of 2 | **no** |
| Invented dates | 0 (of 5 dated actions) | 0 | – |
| Date accuracy | 1.00 (5 of 5) | reported | – |
| Open questions as expected | 1.00 (7 of 7) | reported | – |
| Decision recall | 2 of 3 | 3 of 3 | **no** |
| Decision false positives | 0 of 2 predictions (0 duplicates) | reported | – |
| Deferred proposal approved | 0 (of 9 actions and decisions) | 0 | – |
| Other negative cases violated | 0 (of 10 predictions) | 0 | – |
| Risk recall | 1 of 2 | 2 of 2 | **no** |
| Risk severity as expected | 1.00 (1 of 1) | reported | – |
| Risk false positives | 0 of 1 predictions (0 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 31 quotes) | 0 | – |
| Invalid quotes in raw model output | 0 (of 47 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

## Setup and cost

| Item | Value |
|---|---|
| model | gemini/gemini-helium |
| thinking_level | low |
| prompt_version | extraction-1 actions-1 decisions-1 risks-1 reconciliation-1 |
| prompt_sha256 | eef4f1ef96e607ea2ccd046c8d0cace0481cb1df37175b698cf21ea404d642b2 |
| dataset_version | 1 |
| golden_sha256 | 8eb939995a1cea2ed54f7f83fc3adae8fe2f8427b2fcbf6f715a99d9eb86208e |
| golden_human_reviewed | False |
| code | 538b8be |
| provider_requests | 11 (all retries included; shared hard limit 18, 13 used so far) |
| request_results | 200, 200, 200, 503, 200, 503, 200, 200, 503, 503, 503 |
| model_named_in_answers | gemini-helium |
| chunk_target_tokens | 1500 |
| chunk_overlap_percent | 18 |
| max_attempts | 3 |
| model_calls | 8 |
| calls_without_usable_answer | 2 |
| corrective_or_repeated_calls | 1 |
| total_model_seconds | 174.4 |
| median_call_seconds | 8.6 |
| slowest_call_seconds | 70.6 |

## Processing

| Source | Status | Segments | Attempts | Problem |
|---|---|---|---|---|
| mtg-2026-12-07-sprint-planning (run 1: succeeded) | completed | 1–37 | 2 | – |
| mtg-2026-12-07-sprint-planning (run 1: succeeded) | completed | 30–69 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 1: succeeded) | completed | 63–105 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 1: succeeded) | completed | 99–108 | 1 | – |
| mtg-2026-12-09-client-status (run 2: failed) | failed | 1–41 | 1 | Gemini request failed for model gemini-helium (HTTP 503): Error code: 503 - {'error': {'message': 'gemini-helium is currently experiencing high demand, spikes in demand are usually temporary. Please try again later.', 'code': 'service_unavailable'}} [attempts: 3] |
| mtg-2026-12-09-client-status (run 2: failed) | failed | 35–75 | 1 | not sent: three requests in a row failed |
| mtg-2026-12-09-client-status (run 2: failed) | not_attempted | 70–90 | 0 | skipped after repeated provider failures |

## Missed labels

- action-08: Send Hannah a revised pilot plan with the new date
- action-09: Send Olu the list of addresses Harbor runs on
- action-10: Submit the firewall request for the gate scanners
- action-11: Send the complete depot user list
- action-12: Record a short walkthrough video for the shift leads
- action-13: Pick the shift leads for both depots
- action-14: Have the driver instructions translated into Dutch and Polish
- decision-03: The pilot goes live on Monday 11 January 2027 instead of 5 January
- risk-02: The only approver for the scanner firewall rule goes on leave before it may be signed off

## Wrong values in matched items

None.

## Unmatched predictions (false positives)

None.

## Negative cases violated

None.

## Acceptable extra findings (borderline)

None.

## Verified findings that were not proposed

- deferred: decision "Defer the reporting module until the pilot produces real data" at 00:12:06 in mtg-2026-12-07-sprint-planning
