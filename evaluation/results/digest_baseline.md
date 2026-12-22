# Digest evaluation: baseline

Measured 2026-12-22T08:58:35+00:00 by replaying 2026-12-09T18:00:00+05:30. No model was used.

**Simulated input:** the golden labels were stored as proposals and approved with a simulated time. This measures the digest rules, not whether the models would find these records, and not a real review.

The order of the items follows fixed rules that were written while these two cases were known, so it is no evidence for a good choice on other days.

| Metric | Result | Target | Met |
|---|---|---|---|
| Items moved / needing attention / to decide | 3/2/1 | 3/2/1 | yes |
| Expected items in their section | 6 of 6 | 6 of 6 | yes |
| Unapproved items | 0 (of 7) | 0 | yes |
| Items without a valid citation | 0 (of 7) | 0 | yes |
| Moved items not worded as decided or agreed | 0 (of 3) | 0 | yes |
| Items when only ineligible records are approved | 0 (of 4 approved) | 0 | yes |
| Sparse case: exactly the eligible items | 0/0/1 | 0/0/1 | yes |
| Sparse case: says that it is short | yes | yes | yes |
| Manual run for the same time returns the same digest | yes | yes | yes |

## Items

- meridian-rollout, moved: mr-0017, mr-0022, decision-03
- meridian-rollout, needs_attention: mr-0018, risk-02
- meridian-rollout, to_decide: mr-0024
- harbor-delivery, moved: none
- harbor-delivery, needs_attention: none
- harbor-delivery, to_decide: hd-0039
- only ineligible records approved, moved: none
- only ineligible records approved, needs_attention: none
- only ineligible records approved, to_decide: none

## Ineligible records

- decision-02: approved
- dm-0001: never stored
- hd-0039: approved
- mr-0006: approved
- mr-0013: never stored
- mr-0028: approved

## Unexpected items

None.

## Digest file of meridian-rollout

```markdown
# Daily digest: Meridian rollout, 2026-12-09

Covers 2026-12-09T00:00:00+05:30 to 2026-12-09T18:00:00+05:30 (Asia/Kolkata). Approved records only.

## Things that moved

1. Decided: True. Decided then, tablets get mounted on the wall at both gates so they can't wander off.
   - Source: Chat channel Meridian rollout, Marek Nowak, 2026-12-09T10:26:00+05:30, `chat-2026-12-11-harbor-workspace:mr-0017`: “True. Decided then, tablets get mounted on the wall at both gates so they can't wander off.”
   - Approved by Simulated reviewer at 2026-12-09T12:15:00+00:00
2. Decided: Booking reference, for both depots, final answer. Plates get mixed up whenever trailers are swapped.
   - Source: Chat channel Meridian rollout, Marek Nowak, 2026-12-09T13:22:00+05:30, `chat-2026-12-11-harbor-workspace:mr-0022`: “Booking reference, for both depots, final answer. Plates get mixed up whenever trailers are swapped.”
   - Approved by Simulated reviewer at 2026-12-09T12:15:00+00:00
3. Decided: The pilot goes live on Monday 11 January 2027 instead of 5 January
   - Source: Meridian weekly status call, Hannah Whitlock, 00:04:10, `mtg-2026-12-09-client-status:00034`: “The pilot goes live on Monday the eleventh of January instead of the fifth, so that we're clear of the stock count.”
   - Source: Meridian weekly status call, Hannah Whitlock, 00:10:36, `mtg-2026-12-09-client-status:00086`: “We're live on the eleventh of January.”
   - Approved by Simulated reviewer at 2026-12-09T12:15:00+00:00

## Needs attention

1. Blocked: The test tablets can't get onto the Rotterdam wifi at all, so nobody there can open Harbor yet.
   - Source: Chat channel Meridian rollout, Olu Adeyemi, 2026-12-09T11:40:00+05:30, `chat-2026-12-11-harbor-workspace:mr-0018`: “The test tablets can't get onto the Rotterdam wifi at all, so nobody there can open Harbor yet.”
   - Approved by Simulated reviewer at 2026-12-09T12:15:00+00:00
2. Risk \(high\): The only approver for the scanner firewall rule goes on leave before it may be signed off
   - Source: Meridian weekly status call, Olu Adeyemi, 00:05:11, `mtg-2026-12-09-client-status:00042`: “He's the only one who can approve it. If it isn't signed off before he goes, the scanners can't reach Harbor and there is no pilot on the eleventh.”
   - Source: Meridian weekly status call, Olu Adeyemi, 00:04:48, `mtg-2026-12-09-client-status:00040`: “Victor's on leave from the eighteenth until the middle of January”
   - Approved by Simulated reviewer at 2026-12-09T12:15:00+00:00

## To decide

1. Open question from Hannah Whitlock: One we still have to choose: during the pilot, do hauliers get a phone number for help, or only an email address? I can argue it both ways.
   - Source: Chat channel Meridian rollout, Hannah Whitlock, 2026-12-09T14:10:00+05:30, `chat-2026-12-11-harbor-workspace:mr-0024`: “One we still have to choose: during the pilot, do hauliers get a phone number for help, or only an email address? I can argue it both ways.”
   - Approved by Simulated reviewer at 2026-12-09T12:15:00+00:00

## Notes

- Approved records of this day that are not shown: 8.
```

## Digest file of harbor-delivery

```markdown
# Daily digest: Harbor delivery, 2026-12-09

Covers 2026-12-09T00:00:00+05:30 to 2026-12-09T18:00:00+05:30 (Asia/Kolkata). Approved records only.

## Things that moved

Nothing.

## Needs attention

Nothing.

## To decide

1. Open question from Daniel Osei: The depot filter forgets what you picked when you go back a page. Not sure if that's a bug or just how we built it?
   - Source: Chat channel Harbor delivery, Daniel Osei, 2026-12-09T16:05:00+05:30, `chat-2026-12-11-harbor-workspace:hd-0039`: “The depot filter forgets what you picked when you go back a page. Not sure if that's a bug or just how we built it?”
   - Approved by Simulated reviewer at 2026-12-09T12:15:00+00:00

## Notes

- This digest has 0/0/1 items instead of 3/2/1. Nothing was added.
```

## Setup

| Item | Value |
|---|---|
| dataset_version | 1 |
| golden_sha256 | 8eb939995a1cea2ed54f7f83fc3adae8fe2f8427b2fcbf6f715a99d9eb86208e |
| golden_human_reviewed | False |
| code | b499d2b |
| timezone | Asia/Kolkata |
| model_calls | 0 |
