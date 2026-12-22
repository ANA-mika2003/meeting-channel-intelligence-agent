<!-- version: 2 -->
## Decisions

A decision is a choice between options that the group, or the person responsible, settles in this
conversation. A promise to do a piece of work is an action, not a decision.

- `description`: what was decided, including the important details.
- `evidence`: the quote in which the choice is settled, not the discussion before it.
- `rationale`: the reason given in the conversation, in your own words, with the quote that states it.
  `null` if no reason is given.
- `alternatives`: every other option that was discussed for the same choice, including the previous plan
  and options that were rejected. Each has a short `value` and the quote that mentions it. An empty list if
  there were none.
- Report an idea that was suggested and then put off as `deferred`, quoting the words that put it off. It
  must never be reported as `confirmed`, however positively people reacted to it.
- Do not report a decision that is only mentioned as something settled earlier, before this meeting. Telling
  others about a choice is not making it.
