# Extraction evaluation: baseline

> **Incomplete:** some parts were not processed, so recall is understated.

Measured 2026-12-22T08:04:24+00:00 with the real pipeline and model. The labels were written with an AI assistant and are not reviewed by a person yet.

| Metric | Result | Target | Met |
|---|---|---|---|
| Action recall | 0.21 (3 of 14) | >= 0.70 | **no** |
| Action false positives | 0 of 3 predictions (0 duplicates) | reported | – |
| Named-owner accuracy | 1.00 (3 of 3) | >= 0.90 | yes |
| Ownerless actions found as UNSPECIFIED | 0 of 2 | 2 of 2 | **no** |
| Invented dates | 0 (of 3 dated actions) | 0 | yes |
| Date accuracy | 1.00 (3 of 3) | reported | – |
| Open questions as expected | 1.00 (3 of 3) | reported | – |
| Decision recall | 2 of 3 | 3 of 3 | **no** |
| Decision false positives | 0 of 2 predictions (0 duplicates) | reported | – |
| Deferred proposal approved | 0 (of 5 actions and decisions) | 0 | yes |
| Other negative cases violated | 0 (of 6 predictions) | 0 | yes |
| Risk recall | 1 of 2 | 2 of 2 | **no** |
| Risk severity as expected | 1.00 (1 of 1) | reported | – |
| Risk false positives | 0 of 1 predictions (0 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 21 quotes) | 0 | yes |
| Invalid quotes in raw model output | 0 (of 21 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

## Setup and cost

| Item | Value |
|---|---|
| model | gemini/gemini-3.8-flash |
| thinking_level | low |
| prompt_version | extraction-1 actions-1 decisions-1 risks-1 reconciliation-1 |
| prompt_sha256 | eef4f1ef96e607ea2ccd046c8d0cace0481cb1df37175b698cf21ea404d642b2 |
| dataset_version | 1 |
| golden_sha256 | 8eb939995a1cea2ed54f7f83fc3adae8fe2f8427b2fcbf6f715a99d9eb86208e |
| golden_human_reviewed | False |
| code | d0c2bc0 |
| chunk_target_tokens | 1500 |
| chunk_overlap_percent | 18 |
| max_attempts | 3 |
| model_calls | 10 |
| calls_without_usable_answer | 8 |
| corrective_or_repeated_calls | 0 |
| total_model_seconds | 655.0 |
| median_call_seconds | 39.0 |
| slowest_call_seconds | 149.4 |

## Processing

| Source | Status | Segments | Attempts | Problem |
|---|---|---|---|---|
| mtg-2026-12-07-sprint-planning (run 1: failed) | failed | 1–37 | 1 | Gemini request failed for model gemini-3.8-flash (HTTP 503): Error code: 503 - {'error': {'message': 'gemini-3.8-flash is currently experiencing high demand, spikes in demand are usually temporary. Please try again later.', 'code': 'service_unavailable'}} [attempts: 3] |
| mtg-2026-12-07-sprint-planning (run 1: failed) | failed | 30–69 | 1 | Gemini request failed for model gemini-3.8-flash (HTTP 429): Error code: 429 - {'error': {'message': 'Rate limit exceeded for model gemini-3.8-flash (limit: 20 requests per day on Free Tier). Please retry in 41m54s or upgrade your tier at https://aistudio.google.com/rate-limit.', 'code': 'too_many_requests'}} [the provider asked to wait 2514 s, more than the 30 s limit; try again later] |
| mtg-2026-12-07-sprint-planning (run 1: failed) | not_attempted | 63–105 | 0 | skipped after repeated provider failures |
| mtg-2026-12-07-sprint-planning (run 1: failed) | not_attempted | 99–108 | 0 | skipped after repeated provider failures |
| mtg-2026-12-07-sprint-planning (run 3: partial) | completed | 1–37 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 3: partial) | failed | 30–69 | 1 | Gemini request failed for model gemini-3.8-flash (HTTP 503): Error code: 503 - {'error': {'message': 'gemini-3.8-flash is currently experiencing high demand, spikes in demand are usually temporary. Please try again later.', 'code': 'service_unavailable'}} [attempts: 2] |
| mtg-2026-12-07-sprint-planning (run 3: partial) | failed | 63–105 | 1 | Gemini request failed for model gemini-3.8-flash (HTTP 503): Error code: 503 - {'error': {'message': 'gemini-3.8-flash is currently experiencing high demand, spikes in demand are usually temporary. Please try again later.', 'code': 'service_unavailable'}} [attempts: 2] |
| mtg-2026-12-07-sprint-planning (run 3: partial) | not_attempted | 99–108 | 0 | skipped after repeated provider failures |
| mtg-2026-12-09-client-status (run 2: failed) | failed | 1–41 | 1 | Gemini request failed for model gemini-3.8-flash (HTTP 429): Error code: 429 - {'error': {'message': 'Rate limit exceeded for model gemini-3.8-flash (limit: 20 requests per day on Free Tier). Please retry in 41m41s or upgrade your tier at https://aistudio.google.com/rate-limit.', 'code': 'too_many_requests'}} [the provider asked to wait 2501 s, more than the 30 s limit; try again later] |
| mtg-2026-12-09-client-status (run 2: failed) | failed | 35–75 | 1 | Gemini request failed for model gemini-3.8-flash (HTTP 429): Error code: 429 - {'error': {'message': 'Rate limit exceeded for model gemini-3.8-flash (limit: 20 requests per day on Free Tier). Please retry in 41m41s or upgrade your tier at https://aistudio.google.com/rate-limit.', 'code': 'too_many_requests'}} [the provider asked to wait 2501 s, more than the 30 s limit; try again later] |
| mtg-2026-12-09-client-status (run 2: failed) | not_attempted | 70–90 | 0 | skipped after repeated provider failures |
| mtg-2026-12-09-client-status (run 4: partial) | completed | 1–41 | 1 | – |
| mtg-2026-12-09-client-status (run 4: partial) | failed | 35–75 | 1 | Gemini request failed for model gemini-3.8-flash (HTTP 503): Error code: 503 - {'error': {'message': 'gemini-3.8-flash is currently experiencing high demand, spikes in demand are usually temporary. Please try again later.', 'code': 'service_unavailable'}} [attempts: 2] |
| mtg-2026-12-09-client-status (run 4: partial) | failed | 70–90 | 1 | Gemini request failed for model gemini-3.8-flash (HTTP 503): Error code: 503 - {'error': {'message': 'gemini-3.8-flash is currently experiencing high demand, spikes in demand are usually temporary. Please try again later.', 'code': 'service_unavailable'}} [attempts: 2] |

## Missed labels

- action-03: Put the depot filter behind the feature flag
- action-04: Check the migration path for the old booking records
- action-05: Give staging its own database with anonymised data
- action-06: Write a regression checklist for the booking flow
- action-07: Email Hannah to ask for the depot user list
- action-09: Send Olu the list of addresses Harbor runs on
- action-10: Submit the firewall request for the gate scanners
- action-11: Send the complete depot user list
- action-12: Record a short walkthrough video for the shift leads
- action-13: Pick the shift leads for both depots
- action-14: Have the driver instructions translated into Dutch and Polish
- decision-02: The pilot starts with Leeds and Rotterdam only; the other nine depots follow once those are stable
- risk-01: A bad import of the old spreadsheet records creates phantom bookings on day one

## Wrong values in matched items

None.

## Unmatched predictions (false positives)

None.

## Negative cases violated

None.

## Acceptable extra findings (borderline)

None.

## Verified findings that were not proposed

None.
