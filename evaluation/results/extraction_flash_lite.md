# Extraction evaluation: flash_lite

> **Incomplete:** some parts were not processed, so recall is understated.

Measured 2026-12-22T16:41:06+00:00 with the real pipeline and model. The labels were written with an AI assistant and are not reviewed by a person yet.

| Metric | Result | Target | Met |
|---|---|---|---|
| Action recall | 0.43 (6 of 14) | >= 0.70 | **no** |
| Action false positives | 0 of 6 predictions (0 duplicates) | reported | – |
| Named-owner accuracy | 1.00 (6 of 6) | >= 0.90 | – |
| Ownerless actions found as UNSPECIFIED | 0 of 2 | 2 of 2 | **no** |
| Invented dates | 0 (of 5 dated actions) | 0 | – |
| Date accuracy | 1.00 (5 of 5) | reported | – |
| Open questions as expected | 1.00 (6 of 6) | reported | – |
| Decision recall | 2 of 3 | 3 of 3 | **no** |
| Decision false positives | 0 of 2 predictions (0 duplicates) | reported | – |
| Deferred proposal approved | 0 (of 8 actions and decisions) | 0 | – |
| Other negative cases violated | 0 (of 10 predictions) | 0 | – |
| Risk recall | 1 of 2 | 2 of 2 | **no** |
| Risk severity as expected | 1.00 (1 of 1) | reported | – |
| Risk false positives | 1 of 2 predictions (0 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 33 quotes) | 0 | – |
| Invalid quotes in raw model output | 0 (of 48 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

## Setup and cost

| Item | Value |
|---|---|
| model | gemini/gemini-3.5-flash-lite |
| thinking_level | low |
| prompt_version | extraction-1 actions-1 decisions-1 risks-1 reconciliation-1 |
| prompt_sha256 | eef4f1ef96e607ea2ccd046c8d0cace0481cb1df37175b698cf21ea404d642b2 |
| dataset_version | 1 |
| golden_sha256 | 8eb939995a1cea2ed54f7f83fc3adae8fe2f8427b2fcbf6f715a99d9eb86208e |
| golden_human_reviewed | False |
| code | c780f37 |
| provider_requests | 8 (all retries included; shared hard limit 25, 18 used so far) |
| request_results | 503, 200, 200, 200, 200, 200, 503, 503 |
| model_named_in_answers | gemini-3.5-flash-lite |
| chunk_target_tokens | 1500 |
| chunk_overlap_percent | 18 |
| max_attempts | 3 |
| model_calls | 9 |
| calls_without_usable_answer | 4 |
| corrective_or_repeated_calls | 2 |
| total_model_seconds | 193.0 |
| median_call_seconds | 5.9 |
| slowest_call_seconds | 94.4 |

## Processing

| Source | Status | Segments | Attempts | Problem |
|---|---|---|---|---|
| mtg-2026-12-07-sprint-planning (run 2: partial) | completed | 1–37 | 3 | – |
| mtg-2026-12-07-sprint-planning (run 2: partial) | completed | 30–69 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 2: partial) | completed | 63–105 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 2: partial) | failed | 99–108 | 1 | Gemini request failed for model gemini-3.5-flash-lite (APIConnectionError): two requests in a row failed [attempts: 3] |

Run 2: repeated or overturned items may remain, comparison failed: not sent: two requests in a row failed

| mtg-2026-12-09-client-status (run 3: failed) | failed | 1–41 | 1 | not sent: two requests in a row failed |
| mtg-2026-12-09-client-status (run 3: failed) | failed | 35–75 | 1 | not sent: two requests in a row failed |
| mtg-2026-12-09-client-status (run 3: failed) | not_attempted | 70–90 | 0 | skipped after repeated provider failures |

## Missed labels

- action-04: Check the migration path for the old booking records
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

- P034 risk "Browser sends duplicate requests when connection drops, creating multiple bookings for the same truck" (Priyanka Rao, medium, confidence high) at 00:01:35 in mtg-2026-12-07-sprint-planning

## Negative cases violated

None.

## Acceptable extra findings (borderline)

None.

## Verified findings that were not proposed

- deferred: decision "The reporting module stays parked until the pilot has given us some real numbers" at 00:12:06 in mtg-2026-12-07-sprint-planning
- proposed: action "Check the migration path for those old records before we touch production" at 00:09:44 in mtg-2026-12-07-sprint-planning
