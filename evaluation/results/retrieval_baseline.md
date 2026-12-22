# Retrieval evaluation: baseline

Measured 2026-12-22T08:01:42+00:00 on 2 meetings, without approved records.

**Incomplete:** 3 of 6 questions need chat messages, which cannot be ingested before M9. This is not the full M8 evaluation.

Search only: no model was asked, so this says nothing about answers or about recognizing the unanswerable question. With so few sources, finding the right one is easy; the passage figures say more. The index settings were chosen while looking at these same questions, so results on new questions may be worse.

| Metric | Result | Target | Met |
|---|---|---|---|
| Correct source in the top 3 | 4 of 4 evaluable questions; 1 of 5 not evaluable without chat | 5 of 5 | – |
| Required passages in the top 3 passages | 3 of 5 evaluable passages; 3 of 8 not evaluable without chat | reported | – |
| Required passages retrieved | 5 of 5 evaluable passages; 3 of 8 not evaluable without chat | 8 of 8 | – |
| Cross-source questions, all sources retrieved | 1 of 1 evaluable questions; 2 of 3 not evaluable without chat | 3 of 3 | – |
| Cross-source questions, all passages retrieved | 1 of 1 evaluable questions; 2 of 3 not evaluable without chat | 3 of 3 | – |

## Questions

- qa-01: 00:06:43 in mtg-2026-12-07-sprint-planning: rank 5
- qa-02: 00:04:10 in mtg-2026-12-09-client-status: rank 1; mr-0030 in chat-2026-12-11-harbor-workspace: not evaluable, chat is not ingested
- qa-03: 00:12:06 in mtg-2026-12-07-sprint-planning: rank 3; 00:02:18 in mtg-2026-12-09-client-status: rank 11
- qa-04: 00:04:48 in mtg-2026-12-09-client-status: rank 1; mr-0034 in chat-2026-12-11-harbor-workspace: not evaluable, chat is not ingested
- qa-05: hd-0024 in chat-2026-12-11-harbor-workspace: not evaluable, chat is not ingested
- qa-06: no evidence exists; the search found 12 related passages

## Setup

| Item | Value |
|---|---|
| dataset_version | 1 |
| golden_sha256 | 8eb939995a1cea2ed54f7f83fc3adae8fe2f8427b2fcbf6f715a99d9eb86208e |
| golden_human_reviewed | False |
| code | dcaba2e |
