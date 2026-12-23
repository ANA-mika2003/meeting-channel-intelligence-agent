# Independent control cases: flash_lite_4

Measured 2026-12-23T05:13:00+00:00 on two invented meetings that are not part of the sample data. The expectations were written by the AI assistant before the run and are not reviewed by a person.

| Metric | Result | Target | Met |
|---|---|---|---|
| Ownerless work proposed as UNSPECIFIED, with questions | 2 of 2 | 2 of 2 | yes |
| Suggestions, deferrals and finished work proposed | 0 of 5 | 0 | yes |
| Two similar actions kept apart | True | True | yes |
| Decisions found | 1 of 1 | 1 of 1 | yes |
| One risk told in two places | high | high | yes |
| Answers that cite every necessary place | 2 of 2 | 2 of 2 | yes |
| Answers that cite nothing else | 2 of 2 | 2 of 2 | yes |

## Proposals

- action "Renew the fire certificate for the new reading room" at 00:00:24
- action "Shred the old membership cards" at 00:00:50
- action "Order the shelves for the children's corner" at 00:01:24
- action "Order the lamps for the children's corner" at 00:01:33
- risk "The lift could fail on moving day, leaving four thousand books on the ground floor and causing the opening to be cancelled." at 00:01:56
- decision "Close the library to the public on Monday the fifteenth of February" at 00:02:38

## Set aside

- deferred: "Postpone renaming the library until the summer"

## Answers

- When does the library close to the public, and have the neighbours been told? answered: The library closes to the public on Monday the fifteenth of February. The neighbours have been told.
- Who orders the lamps for the children's corner? answered: Ines Moreau orders the lamps for the children's corner.

## Setup

| Item | Value |
|---|---|
| dataset_version | 1 |
| golden_sha256 | da2b8a6072b270d482003d3a6b30c5f298200b1381807ef9279fdabed34acee1 |
| golden_annotations_sha256 | 3871b6459102b6da32d3d149f9179ffffd93ae7fe8a0292241abe3c86b398519 |
| golden_human_reviewed | True |
| code | 784d619 |
| provider_requests | 4 (all retries included; shared hard limit 25, 23 used so far) |
| request_results | 200, 200, 200, 200 |
| model_named_in_answers | gemini-3.5-flash-lite |
| model | gemini/gemini-3.5-flash-lite |
| prompt_version | extraction-2 actions-2 decisions-2 risks-1 reconciliation-1 |
