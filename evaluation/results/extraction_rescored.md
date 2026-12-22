# Extraction, rescored with the revised rules

The same saved proposals as in the original reports, scored offline with the rules of the [evaluation contract](../../docs/architecture.md#evaluation-contract). No model was called, and the original reports are unchanged.

## baseline: gemini/gemini-3.8-flash

Measured 2026-12-22T08:04:24+00:00, **incomplete**, so recall is understated. Original: [extraction_baseline.md](extraction_baseline.md).

| Metric | Result | Target | Met |
|---|---|---|---|
| Action recall | 0.21 (3 of 14) | >= 0.70 | **no** |
| Action false positives | 0 of 3 predictions (0 duplicates) | reported | – |
| Named-owner accuracy | 1.00 (3 of 3) | >= 0.90 | – |
| Ownerless actions found as UNSPECIFIED | 0 of 2 | 2 of 2 | **no** |
| Invented dates | 0 (of 3 dated actions) | 0 | – |
| Date accuracy | 1.00 (3 of 3) | reported | – |
| Open questions as expected | 1.00 (3 of 3) | reported | – |
| Decision recall | 2 of 3 | 3 of 3 | **no** |
| Decision false positives | 0 of 2 predictions (0 duplicates) | reported | – |
| Deferred items recorded | 0 (of 5 actions and decisions) | 0 | – |
| Other negative cases violated | 0 (of 6 predictions) | 0 | – |
| Risk identification recall | 1 of 2 | 2 of 2 | **no** |
| Fully grounded risk recall | 0 of 2 | 2 of 2 | **no** |
| Risk severity as expected | 1.00 (1 of 1) | reported | – |
| Risk false positives | 0 of 1 predictions (0 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 21 quotes) | 0 | – |
| Invalid quotes in raw model output | 0 (of 21 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

### Missed labels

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

## helium: gemini/gemini-helium

Measured 2026-12-22T14:24:10+00:00, **incomplete**, so recall is understated. Original: [extraction_helium.md](extraction_helium.md).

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
| Deferred items recorded | 0 (of 9 actions and decisions) | 0 | – |
| Other negative cases violated | 0 (of 10 predictions) | 0 | – |
| Risk identification recall | 1 of 2 | 2 of 2 | **no** |
| Fully grounded risk recall | 1 of 2 | 2 of 2 | **no** |
| Risk severity as expected | 1.00 (1 of 1) | reported | – |
| Risk false positives | 0 of 1 predictions (0 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 31 quotes) | 0 | – |
| Invalid quotes in raw model output | 0 (of 47 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

### Missed labels

- action-08: Send Hannah a revised pilot plan with the new date
- action-09: Send Olu the list of addresses Harbor runs on
- action-10: Submit the firewall request for the gate scanners
- action-11: Send the complete depot user list
- action-12: Record a short walkthrough video for the shift leads
- action-13: Pick the shift leads for both depots
- action-14: Have the driver instructions translated into Dutch and Polish
- decision-03: The pilot goes live on Monday 11 January 2027 instead of 5 January
- risk-02: The only approver for the scanner firewall rule goes on leave before it may be signed off

### Verified findings that were not proposed

- deferred: decision "Defer the reporting module until the pilot produces real data" at 00:12:06 in mtg-2026-12-07-sprint-planning

## flash_lite: gemini/gemini-3.5-flash-lite

Measured 2026-12-22T16:41:06+00:00, **incomplete**, so recall is understated. Original: [extraction_flash_lite.md](extraction_flash_lite.md).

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
| Deferred items recorded | 0 (of 8 actions and decisions) | 0 | – |
| Other negative cases violated | 0 (of 10 predictions) | 0 | – |
| Risk identification recall | 1 of 2 | 2 of 2 | **no** |
| Fully grounded risk recall | 1 of 2 | 2 of 2 | **no** |
| Risk severity as expected | 1.00 (1 of 1) | reported | – |
| Risk false positives | 1 of 2 predictions (0 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 33 quotes) | 0 | – |
| Invalid quotes in raw model output | 0 (of 48 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

### Missed labels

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

### Unmatched predictions (false positives)

- P034 risk "Browser sends duplicate requests when connection drops, creating multiple bookings for the same truck" (Priyanka Rao, medium, confidence high) at 00:01:35 in mtg-2026-12-07-sprint-planning

### Verified findings that were not proposed

- deferred: decision "The reporting module stays parked until the pilot has given us some real numbers" at 00:12:06 in mtg-2026-12-07-sprint-planning
- proposed: action "Check the migration path for those old records before we touch production" at 00:09:44 in mtg-2026-12-07-sprint-planning

## flash_lite_resumed: gemini/gemini-3.5-flash-lite

Measured 2026-12-22T17:15:04+00:00, complete. Original: [extraction_flash_lite_resumed.md](extraction_flash_lite_resumed.md).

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
| Deferred items recorded | 0 (of 23 actions and decisions) | 0 | yes |
| Other negative cases violated | 0 (of 28 predictions) | 0 | yes |
| Risk identification recall | 2 of 2 | 2 of 2 | yes |
| Fully grounded risk recall | 2 of 2 | 2 of 2 | yes |
| Risk severity as expected | 0.50 (1 of 2) | reported | – |
| Risk false positives | 3 of 5 predictions (1 duplicates) | reported | – |
| Fabricated quotes in stored proposals | 0 (of 77 quotes) | 0 | yes |
| Invalid quotes in raw model output | 0 (of 114 quotes; 0 not in the source, 0 with a wrong segment) | reported | – |

### Missed labels

- action-14: Have the driver instructions translated into Dutch and Polish

### Wrong values in matched items

- action-10 due_date: expected 2026-12-10, got P052 action "Submit the firewall request" (Olu Adeyemi, UNSPECIFIED, confidence high) at 00:05:58 in mtg-2026-12-09-client-status
- risk-02 severity: expected high, got P049 risk "Gate scanners cannot communicate externally without a firewall rule signed off by Victor, who is going on leave until mid-January" (UNSPECIFIED, medium, confidence high) at 00:04:48 in mtg-2026-12-09-client-status

### Unmatched predictions (false positives)

- P044 action "Handle the old records" (UNSPECIFIED, UNSPECIFIED, confidence medium) at 00:13:43 in mtg-2026-12-07-sprint-planning
- P058 action "Put the firewall request in" (Olu Adeyemi, 2026-12-10, confidence high) at 00:10:36 in mtg-2026-12-09-client-status [repeats action-10]
- P059 action "Provide the user list" (Hannah Whitlock, 2026-12-11, confidence high) at 00:10:36 in mtg-2026-12-09-client-status [repeats action-11]
- P060 action "Provide the revised plan" (Priya Nair, 2026-12-14, confidence high) at 00:10:36 in mtg-2026-12-09-client-status [repeats action-08]
- P046 decision "Adopt thirty-minute slots for bookings" (confidence high) at 00:01:50 in mtg-2026-12-09-client-status [repeats decision-01]
- P061 decision "Go live on the eleventh of January" (confidence high) at 00:10:36 in mtg-2026-12-09-client-status [repeats decision-03]
- P034 risk "Browser sends duplicate requests when connection drops, creating multiple bookings for the same truck" (Priyanka Rao, medium, confidence high) at 00:01:35 in mtg-2026-12-07-sprint-planning
- P050 risk "Gate scanners cannot talk to anything outside and there is no pilot on the eleventh if security sign-off is not obtained before Victor goes on leave" (UNSPECIFIED, high, confidence high) at 00:05:11 in mtg-2026-12-09-client-status [repeats risk-02]
- P057 risk "Drivers do not read English, so instructions like scan here are useless" (UNSPECIFIED, medium, confidence high) at 00:09:18 in mtg-2026-12-09-client-status

### Acceptable extra findings (borderline)

- P054 decision "Conduct training starting with shift leads first, who will then show everybody else" (confidence high) at 00:06:50 in mtg-2026-12-09-client-status

### Verified findings that were not proposed

- deferred: decision "The reporting module stays parked until the pilot has given us some real numbers" at 00:12:06 in mtg-2026-12-07-sprint-planning
- proposed: action "Check the migration path for those old records before we touch production" at 00:09:44 in mtg-2026-12-07-sprint-planning
- deferred: decision "Park reporting until there is real pilot data" at 00:02:18 in mtg-2026-12-09-client-status

## Setup

| Item | Value |
|---|---|
| dataset_version | 1 |
| golden_sha256 | da2b8a6072b270d482003d3a6b30c5f298200b1381807ef9279fdabed34acee1 |
| golden_annotations_sha256 | 3871b6459102b6da32d3d149f9179ffffd93ae7fe8a0292241abe3c86b398519 |
| golden_human_reviewed | True |
| code | 0fc0c37 |
