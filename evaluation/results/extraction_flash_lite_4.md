# Extraction evaluation: flash_lite_4

Measured 2026-12-23T05:07:31+00:00 with the real pipeline and model. The labels were written with an AI assistant and reviewed by a person.

| Metric | Result | Target | Met |
|---|---|---|---|
| Action recall | 1.00 (14 of 14) | >= 0.70 | yes |
| Action false positives | 1 of 15 predictions (0 duplicates) | reported | – |
| Named-owner accuracy | 1.00 (12 of 12) | >= 0.90 | yes |
| Ownerless actions found as UNSPECIFIED | 2 of 2 | 2 of 2 | yes |
| Invented dates | 0 (of 10 dated actions) | 0 | yes |
| Date accuracy | 1.00 (10 of 10) | reported | – |
| Open questions as expected | 0.93 (13 of 14) | reported | – |
| Decision recall | 3 of 3 | 3 of 3 | yes |
| Decision false positives | 1 of 5 predictions (1 duplicates) | reported | – |
| Deferred items recorded | 0 (of 20 actions and decisions) | 0 | yes |
| Other negative cases violated | 0 (of 26 predictions) | 0 | yes |
| Risk identification recall | 2 of 2 | 2 of 2 | yes |
| Fully grounded risk recall | 2 of 2 | 2 of 2 | yes |
| Risk severity as expected | 0.50 (1 of 2) | reported | – |
| Risk false positives | 4 of 6 predictions (1 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 95 quotes) | 0 | yes |
| Invalid quotes in raw model output | 1 (of 119 quotes; 1 not in the source, 0 with a wrong segment) | reported | – |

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
| code | 784d619 |
| provider_requests | 13 (all retries included; shared hard limit 25, 13 used so far) |
| request_results | 200, 200, 200, 200, 200, 200, 200, 503, 200, 200, 200, 200, 200 |
| model_named_in_answers | gemini-3.5-flash-lite |
| chunk_target_tokens | 1500 |
| chunk_overlap_percent | 18 |
| max_attempts | 3 |
| model_calls | 12 |
| calls_without_usable_answer | 0 |
| corrective_or_repeated_calls | 3 |
| total_model_seconds | 100.8 |
| median_call_seconds | 3.5 |
| slowest_call_seconds | 66.8 |

## Processing

| Source | Status | Segments | Attempts | Problem |
|---|---|---|---|---|
| mtg-2026-12-07-sprint-planning (run 1: succeeded) | completed | 1–37 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 1: succeeded) | completed | 30–69 | 1 | – |
| mtg-2026-12-07-sprint-planning (run 1: succeeded) | completed | 63–105 | 2 | – |
| mtg-2026-12-07-sprint-planning (run 1: succeeded) | completed | 99–108 | 2 | – |
| mtg-2026-12-09-client-status (run 2: succeeded) | completed | 1–41 | 2 | – |
| mtg-2026-12-09-client-status (run 2: succeeded) | completed | 35–75 | 1 | – |
| mtg-2026-12-09-client-status (run 2: succeeded) | completed | 70–90 | 1 | – |

## Missed labels

None.

## Wrong values in matched items

- risk-02 severity: expected high, got P016 risk "Gate scanners cannot communicate externally without a firewall rule signed off by security lead Victor, who is on leave until mid-January" (UNSPECIFIED, medium, confidence high) at 00:04:48 in mtg-2026-12-09-client-status

## Unmatched predictions (false positives)

- P012 action "Handle the old records" (UNSPECIFIED, UNSPECIFIED, confidence low) at 00:13:43 in mtg-2026-12-07-sprint-planning
- P013 decision "Go with thirty-minute slots" (confidence high) at 00:01:50 in mtg-2026-12-09-client-status [repeats decision-01]
- P001 risk "Connection drops cause duplicate bookings when hauliers click confirm" (Priyanka Rao, medium, confidence high) at 00:01:35 in mtg-2026-12-07-sprint-planning
- P017 risk "Gate scanners cannot communicate with Harbor and the pilot cannot happen on the eleventh if the firewall rule is not signed off before Victor goes on leave." (UNSPECIFIED, high, confidence high) at 00:05:11 in mtg-2026-12-09-client-status [repeats risk-02]
- P024 risk "Drivers do not read English, making a standard sign useless." (UNSPECIFIED, medium, confidence high) at 00:09:18 in mtg-2026-12-09-client-status
- P026 risk "Lack of weekend support for Leeds depot on Saturdays" (UNSPECIFIED, medium, confidence medium) at 00:09:56 in mtg-2026-12-09-client-status

## Negative cases violated

None.

## Acceptable extra findings (borderline)

- P021 decision "Conduct training starting with shift leads first, who will then show everyone else" (confidence high) at 00:06:50 in mtg-2026-12-09-client-status

## Worded like a deferred matter, to check by hand

None.

## Verified findings that were not proposed

- deferred: decision "Pull the reporting module into this sprint" at 00:12:06 in mtg-2026-12-07-sprint-planning
- deferred: decision "Park reporting side charts until there is real pilot data" at 00:02:18 in mtg-2026-12-09-client-status
