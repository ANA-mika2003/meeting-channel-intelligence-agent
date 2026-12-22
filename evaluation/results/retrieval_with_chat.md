# Retrieval evaluation: with_chat

Measured 2026-12-22T08:50:30+00:00 on 2 meetings and 92 chat messages, without approved records.

There are only 3 distinct sources, so the top 3 source IDs can contain all of them. That figure shows little more than that the source was found. The stricter figures say more about the ranking.

Search only: no model was asked, so this says nothing about answers or about recognizing the unanswerable question. The index settings were chosen while looking at these same questions, so results on new questions may be worse.

**No classifier was used:** a stand-in kept every eligible chat message, noise included. This is not a measurement of M9. A real classifier removes noise, which changes the ranking, and may wrongly remove a message that a question needs.

| Metric | Result | Target | Met |
|---|---|---|---|
| Correct source ID in the top 3 distinct source IDs | 5 of 5 questions | 5 of 5 | yes |
| Stricter: expected meeting or single message in the top 3 | 4 of 5 questions | reported | – |
| Required passages in the top 3 passages | 6 of 8 passages | reported | – |
| Required passages retrieved | 8 of 8 passages | 8 of 8 | yes |
| Cross-source questions, all sources retrieved | 3 of 3 questions | 3 of 3 | yes |
| Cross-source questions, all passages retrieved | 3 of 3 questions | 3 of 3 | yes |

## Questions

- qa-01: 00:06:43 in mtg-2026-12-07-sprint-planning: rank 6
- qa-02: 00:04:10 in mtg-2026-12-09-client-status: rank 2; mr-0030 in chat-2026-12-11-harbor-workspace: rank 1
- qa-03: 00:12:06 in mtg-2026-12-07-sprint-planning: rank 3; 00:02:18 in mtg-2026-12-09-client-status: rank 17
- qa-04: 00:04:48 in mtg-2026-12-09-client-status: rank 1; mr-0034 in chat-2026-12-11-harbor-workspace: rank 2
- qa-05: hd-0024 in chat-2026-12-11-harbor-workspace: rank 2
- qa-06: no evidence exists; the search found 19 related passages

## Setup

| Item | Value |
|---|---|
| dataset_version | 1 |
| golden_sha256 | 8eb939995a1cea2ed54f7f83fc3adae8fe2f8427b2fcbf6f715a99d9eb86208e |
| golden_human_reviewed | False |
| code | 9f08ea2 |
| chat classified by | gemini/none, every message kept |
