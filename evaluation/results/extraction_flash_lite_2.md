# Extraction evaluation: flash_lite_2

> **Incomplete:** some parts were not processed, so recall is understated.

Measured 2026-12-22T17:46:14+00:00 with the real pipeline and model. The labels were written with an AI assistant and reviewed by a person.

| Metric | Result | Target | Met |
|---|---|---|---|
| Action recall | 0.14 (2 of 14) | >= 0.70 | **no** |
| Action false positives | 0 of 2 predictions (0 duplicates) | reported | – |
| Named-owner accuracy | 1.00 (2 of 2) | >= 0.90 | – |
| Ownerless actions found as UNSPECIFIED | 0 of 2 | 2 of 2 | **no** |
| Invented dates | 0 (of 2 dated actions) | 0 | – |
| Date accuracy | 1.00 (2 of 2) | reported | – |
| Open questions as expected | 1.00 (2 of 2) | reported | – |
| Decision recall | 1 of 3 | 3 of 3 | **no** |
| Decision false positives | 0 of 1 predictions (0 duplicates) | reported | – |
| Deferred items recorded | 0 (of 3 actions and decisions) | 0 | – |
| Other negative cases violated | 0 (of 4 predictions) | 0 | – |
| Risk identification recall | 0 of 2 | 2 of 2 | **no** |
| Fully grounded risk recall | 0 of 2 | 2 of 2 | **no** |
| Risk severity as expected | n/a (0 cases) | reported | – |
| Risk false positives | 1 of 1 predictions (0 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 14 quotes) | 0 | – |
| Invalid quotes in raw model output | 0 (of 14 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

## Setup and cost

| Item | Value |
|---|---|
| model | gemini/gemini-3.5-flash-lite |
| thinking_level | low |
| prompt_version | extraction-2 actions-2 decisions-2 risks-1 reconciliation-1 |
| prompt_sha256 | ee4ec9c9337f33cefbde49f7afeaee45a522e4b4fb752a5d49c805d5fa2ade41 |
| dataset_version | 1 |
| golden_sha256 | da2b8a6072b270d482003d3a6b30c5f298200b1381807ef9279fdabed34acee1 |
| golden_annotations_sha256 | 3871b6459102b6da32d3d149f9179ffffd93ae7fe8a0292241abe3c86b398519 |
| golden_human_reviewed | True |
| code | 59d58a9 |
| provider_requests | 4 (all retries included; shared hard limit 25, 4 used so far) |
| request_results | 503, 200, 503, 503 |
| model_named_in_answers | gemini-3.5-flash-lite |
| chunk_target_tokens | 1500 |
| chunk_overlap_percent | 18 |
| max_attempts | 3 |
| model_calls | 5 |
| calls_without_usable_answer | 4 |
| corrective_or_repeated_calls | 0 |
| total_model_seconds | 167.2 |
| median_call_seconds | 0.0 |
| slowest_call_seconds | 94.3 |

## Processing

| Source | Status | Segments | Attempts | Problem |
|---|---|---|---|---|
| mtg-2026-12-07-sprint-planning (run 1: partial) | completed | 1–37 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 1: partial) | failed | 30–69 | 1 | Gemini request failed for model gemini-3.5-flash-lite (APIConnectionError): two requests in a row failed [attempts: 3] |
| mtg-2026-12-07-sprint-planning (run 1: partial) | failed | 63–105 | 1 | not sent: two requests in a row failed |
| mtg-2026-12-07-sprint-planning (run 1: partial) | not_attempted | 99–108 | 0 | skipped after repeated provider failures |
| mtg-2026-12-09-client-status (run 2: failed) | failed | 1–41 | 1 | not sent: two requests in a row failed |
| mtg-2026-12-09-client-status (run 2: failed) | failed | 35–75 | 1 | not sent: two requests in a row failed |
| mtg-2026-12-09-client-status (run 2: failed) | not_attempted | 70–90 | 0 | skipped after repeated provider failures |

## Missed labels

- action-03: Put the depot filter behind the feature flag
- action-04: Check the migration path for the old booking records
- action-05: Give staging its own database with anonymised data
- action-06: Write a regression checklist for the booking flow
- action-07: Email Hannah to ask for the depot user list
- action-08: Send Hannah a revised pilot plan with the new date
- action-09: Send Olu the list of addresses Harbor runs on
- action-10: Submit the firewall request for the gate scanners
- action-11: Send the complete depot user list
- action-12: Record a short walkthrough video for the shift leads
- action-13: Pick the shift leads for both depots
- action-14: Have the driver instructions translated into Dutch and Polish
- decision-02: The pilot starts with Leeds and Rotterdam only; the other nine depots follow once those are stable
- decision-03: The pilot goes live on Monday 11 January 2027 instead of 5 January
- risk-01: A bad import of the old spreadsheet records creates phantom bookings on day one
- risk-02: The only approver for the scanner firewall rule goes on leave before it may be signed off

## Wrong values in matched items

None.

## Unmatched predictions (false positives)

- P001 risk "Browser connection drops cause duplicate bookings when hauliers click confirm" (Priyanka Rao, medium, confidence high) at 00:01:35 in mtg-2026-12-07-sprint-planning

## Negative cases violated

None.

## Acceptable extra findings (borderline)

None.

## Worded like a deferred matter, to check by hand

None.

## Verified findings that were not proposed

None.
