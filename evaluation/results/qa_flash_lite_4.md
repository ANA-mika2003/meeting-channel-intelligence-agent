# Question answering evaluation: flash_lite_4

Measured 2026-12-23T05:12:08+00:00 on 2 meetings and 33 chat messages, without approved records.

There are only 3 distinct sources, so the top 3 source IDs can contain all of them. That figure shows little more than that the source was found. The stricter figures say more about the ranking.

| Metric | Result | Target | Met |
|---|---|---|---|
| Correct source ID in the top 3 distinct source IDs | 5 of 5 questions | 5 of 5 | yes |
| Stricter: expected meeting or single message in the top 3 | 5 of 5 questions | reported | – |
| Required passages in the top 3 passages | 6 of 8 passages | reported | – |
| Required passages retrieved | 8 of 8 passages | 8 of 8 | yes |
| Cross-source questions, all sources retrieved | 3 of 3 questions | 3 of 3 | yes |
| Cross-source questions, all passages retrieved | 3 of 3 questions | 3 of 3 | yes |
| Technical failures | 0 of 6 questions | 0 | yes |
| Unanswerable questions reported as not found | 1 of 1 | 1 of 1 | yes |
| Wrongly reported as not found | 0 of 5 | 0 | yes |
| Citations that are not literal source text | 0 (of 13 citations) | 0 | yes |
| Required passages cited | 8 of 8 passages | 8 of 8 | yes |
| Cross-source questions, all sources cited | 3 of 3 questions | 3 of 3 | yes |
| Cross-source questions, all passages cited | 3 of 3 questions | 3 of 3 | yes |

## Questions

- qa-01: 00:06:43 in mtg-2026-12-07-sprint-planning: rank 6. Status answered: The first launch includes Leeds and Rotterdam. The other nine depots will follow once Leeds and Rotterdam are stable. Starting with only two depots allows the team to handle issues if something goes wrong.
- qa-02: 00:04:10 in mtg-2026-12-09-client-status: rank 2; mr-0030 in chat-2026-12-11-harbor-workspace: rank 1. Status answered: The pilot goes live on Monday the eleventh of January. The date was moved to be clear of the stock count. The client's management has confirmed the date in writing.
- qa-03: 00:12:06 in mtg-2026-12-07-sprint-planning: rank 3; 00:02:18 in mtg-2026-12-09-client-status: rank 13. Status answered: No, the reporting module was not agreed for the sprint and stays parked until the pilot provides real numbers.
- qa-04: 00:04:48 in mtg-2026-12-09-client-status: rank 1; mr-0034 in chat-2026-12-11-harbor-workspace: rank 2. Status answered: Yes, Victor signed off the firewall rule for the gate scanners before he went on leave.
- qa-05: hd-0024 in chat-2026-12-11-harbor-workspace: rank 2. Status answered: QR codes are being printed on the gate labels. QR codes are being printed because they still scan at an angle.
- qa-06: no evidence exists; the search found 14 related passages. Status not_found: Not found in the available sources.

## Setup

| Item | Value |
|---|---|
| dataset_version | 1 |
| golden_sha256 | da2b8a6072b270d482003d3a6b30c5f298200b1381807ef9279fdabed34acee1 |
| golden_annotations_sha256 | 3871b6459102b6da32d3d149f9179ffffd93ae7fe8a0292241abe3c86b398519 |
| golden_human_reviewed | True |
| code | 784d619 |
| provider_requests | 6 (all retries included; shared hard limit 25, 19 used so far) |
| request_results | 200, 200, 200, 200, 200, 200 |
| model_named_in_answers | gemini-3.5-flash-lite |
| chat classified by | gemini/gemini-3.5-flash-lite |
| model | gemini/gemini-3.5-flash-lite |
