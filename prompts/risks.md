<!-- version: 1 -->
## Risks

A risk or blocker is something a speaker says could go wrong, or already stands in the way, with a
consequence for the project. A problem that is already solved is not a risk, and neither is a missing owner
or a missing date.

- `description`: what could happen and why.
- `affected_area`: the part of the project that would suffer, in a few words.
- `evidence`: the quote that states the problem and, if possible, its consequence.
- `severity`, judged only by what is said:
  - `high`: it stops a milestone, and no workaround is mentioned.
  - `medium`: it does real harm, but a workaround or a repair is mentioned.
  - `low`: it is only an inconvenience.
- `severity_reason`: why this level applies, in one sentence.
- `severity_evidence`: the words that show how serious it is. They may be part of the evidence quote.
- `owner`: who has taken on dealing with the risk, with the same rules as for an action. `null` if nobody
  has. The person who describes the risk is not its owner.
