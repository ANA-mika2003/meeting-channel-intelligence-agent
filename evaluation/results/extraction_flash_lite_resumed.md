# Extraction evaluation: flash_lite_resumed

Measured 2026-12-22T17:15:04+00:00 with the real pipeline and model. The labels were written with an AI assistant and are not reviewed by a person yet.

| Metric | Result | Target | Met |
|---|---|---|---|
| Action recall | 0.93 (13 of 14) | >= 0.70 | yes |
| Action false positives | 4 of 17 predictions (3 duplicates) | reported | – |
| Named-owner accuracy | 1.00 (12 of 12) | >= 0.90 | yes |
| Ownerless actions found as UNSPECIFIED | 1 of 2 | 2 of 2 | **no** |
| Invented dates | 0 (of 12 dated actions) | 0 | yes |
| Date accuracy | 0.90 (9 of 10) | reported | – |
| Open questions as expected | 0.92 (12 of 13) | reported | – |
| Decision recall | 3 of 3 | 3 of 3 | yes |
| Decision false positives | 2 of 6 predictions (2 duplicates) | reported | – |
| Deferred proposal approved | 0 (of 23 actions and decisions) | 0 | yes |
| Other negative cases violated | 0 (of 28 predictions) | 0 | yes |
| Risk recall | 2 of 2 | 2 of 2 | yes |
| Risk severity as expected | 0.50 (1 of 2) | reported | – |
| Risk false positives | 3 of 5 predictions (1 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 77 quotes) | 0 | yes |
| Invalid quotes in raw model output | 0 (of 114 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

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
| code | 4935be6 |
| provider_requests | 15 (all retries included; shared hard limit 7, 7 used so far) |
| request_results | 503, 200, 200, 200, 200, 200, 503, 503, 503, 200, 200, 200, 200, 200, 503 |
| model_named_in_answers | gemini-3.5-flash-lite |
| chunk_target_tokens | 1500 |
| chunk_overlap_percent | 18 |
| max_attempts | 3 |
| model_calls | 15 |
| calls_without_usable_answer | 5 |
| corrective_or_repeated_calls | 2 |
| total_model_seconds | 310.4 |
| median_call_seconds | 5.4 |
| slowest_call_seconds | 94.4 |

## Processing

| Source | Status | Segments | Attempts | Problem |
|---|---|---|---|---|
| mtg-2026-12-07-sprint-planning (run 2: partial) | completed | 1–37 | 3 | – |
| mtg-2026-12-07-sprint-planning (run 2: partial) | completed | 30–69 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 2: partial) | completed | 63–105 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 2: partial) | failed | 99–108 | 1 | Gemini request failed for model gemini-3.5-flash-lite (APIConnectionError): two requests in a row failed [attempts: 3] |

Run 2: repeated or overturned items may remain, comparison failed: not sent: two requests in a row failed

| mtg-2026-12-07-sprint-planning (run 4: succeeded) | completed | 99–108 | 1 | – |
| mtg-2026-12-09-client-status (run 3: failed) | failed | 1–41 | 1 | not sent: two requests in a row failed |
| mtg-2026-12-09-client-status (run 3: failed) | failed | 35–75 | 1 | not sent: two requests in a row failed |
| mtg-2026-12-09-client-status (run 3: failed) | not_attempted | 70–90 | 0 | skipped after repeated provider failures |
| mtg-2026-12-09-client-status (run 5: partial) | completed | 1–41 | 1 | – |
| mtg-2026-12-09-client-status (run 5: partial) | completed | 35–75 | 1 | – |
| mtg-2026-12-09-client-status (run 5: partial) | completed | 70–90 | 1 | – |

Run 5: repeated or overturned items may remain, comparison failed: Gemini request failed for model gemini-3.5-flash-lite (APIConnectionError): the limit of 7 additional requests is used up [attempts: 3]


## Missed labels

- action-14: Have the driver instructions translated into Dutch and Polish

## Wrong values in matched items

- action-10 due_date: expected 2026-12-10, got P052 action "Submit the firewall request" (Olu Adeyemi, UNSPECIFIED, confidence high) at 00:05:58 in mtg-2026-12-09-client-status
- risk-02 severity: expected high, got P049 risk "Gate scanners cannot communicate externally without a firewall rule signed off by Victor, who is going on leave until mid-January" (UNSPECIFIED, medium, confidence high) at 00:04:48 in mtg-2026-12-09-client-status

## Unmatched predictions (false positives)

- P044 action "Handle the old records" (UNSPECIFIED, UNSPECIFIED, confidence medium) at 00:13:43 in mtg-2026-12-07-sprint-planning
- P058 action "Put the firewall request in" (Olu Adeyemi, 2026-12-10, confidence high) at 00:10:36 in mtg-2026-12-09-client-status [repeats action-10]
- P059 action "Provide the user list" (Hannah Whitlock, 2026-12-11, confidence high) at 00:10:36 in mtg-2026-12-09-client-status [repeats action-11]
- P060 action "Provide the revised plan" (Priya Nair, 2026-12-14, confidence high) at 00:10:36 in mtg-2026-12-09-client-status [repeats action-08]
- P046 decision "Adopt thirty-minute slots for bookings" (confidence high) at 00:01:50 in mtg-2026-12-09-client-status [repeats decision-01]
- P061 decision "Go live on the eleventh of January" (confidence high) at 00:10:36 in mtg-2026-12-09-client-status [repeats decision-03]
- P034 risk "Browser sends duplicate requests when connection drops, creating multiple bookings for the same truck" (Priyanka Rao, medium, confidence high) at 00:01:35 in mtg-2026-12-07-sprint-planning
- P050 risk "Gate scanners cannot talk to anything outside and there is no pilot on the eleventh if security sign-off is not obtained before Victor goes on leave" (UNSPECIFIED, high, confidence high) at 00:05:11 in mtg-2026-12-09-client-status [repeats risk-02]
- P057 risk "Drivers do not read English, so instructions like scan here are useless" (UNSPECIFIED, medium, confidence high) at 00:09:18 in mtg-2026-12-09-client-status

## Negative cases violated

None.

## Acceptable extra findings (borderline)

- P054 decision "Conduct training starting with shift leads first, who will then show everybody else" (confidence high) at 00:06:50 in mtg-2026-12-09-client-status

## Verified findings that were not proposed

- deferred: decision "The reporting module stays parked until the pilot has given us some real numbers" at 00:12:06 in mtg-2026-12-07-sprint-planning
- proposed: action "Check the migration path for those old records before we touch production" at 00:09:44 in mtg-2026-12-07-sprint-planning
- deferred: decision "Park reporting until there is real pilot data" at 00:02:18 in mtg-2026-12-09-client-status
