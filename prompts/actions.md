<!-- version: 2 -->
## Actions

An action is a piece of future work that someone commits to, or that the group agrees must be done even
though nobody has taken it on yet. Report such work with `owner: null`; it is the easiest to overlook. An
idea that nobody calls necessary is only `proposed`. A problem and the work that solves it are two items:
report the work here, even if you also report the problem as a risk.

- `description`: the work, starting with a verb. Leave out the owner and the deadline.
- `evidence`: the quote that states the commitment or the need.
- `owner`: who will do the work. This is often not the speaker.
  - `value`: the full name as written in the participant list. For a person who is not listed, use the name
    exactly as it is spoken.
  - `segment` and `quote`: words that show this person will do it. Either the person says so ("I'll do
    it"), or someone names them ("Lena said she'll send it").
  - `null` if nobody has taken it on, if the named person declines, or if it is unclear who is meant. The
    person who points out that something is needed is not its owner.
- `deadline`: only the words that say when, for example `by Tuesday`, with their segment number. Include
  words that make it vague ("probably next month") or conditional ("once the contract is signed"). Do not
  calculate a date. `null` if no time is mentioned for this action.

Example. For the segment `41 | 00:20:07 | Omar Farouk | Lena told me she'll book the venue by Tuesday.`
the action is "Book the venue", the owner value is the full name of Lena from the participant list, the
owner quote is `Lena told me she'll book the venue by Tuesday` and the deadline quote is `by Tuesday`.
