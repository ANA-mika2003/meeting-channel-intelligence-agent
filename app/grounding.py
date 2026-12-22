"""Checking what the model claims against the stored source, and merging repeated findings.

Nothing the model says is taken on trust. Quotes are looked up in the stored segment, and speakers,
times and dates are derived from that segment. A literal quote proves that the words were said, not
that they mean what the model claims. The extra checks here (who commits, whether the quote is about
the claim) catch common mismatches; a person still reviews every proposal.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any, NamedTuple

from app.dates import mentions_calendar_date, resolve_deadline
from app.schemas import (
    UNSPECIFIED,
    ActionPayload,
    CandidateLink,
    ChunkFindings,
    DecisionPayload,
    ModelAction,
    ModelDecision,
    ModelQuote,
    ModelRisk,
    ModelStatement,
    OpenQuestion,
    RiskPayload,
    Segment,
    SignalPayload,
    Standing,
)

NO_ONE = frozenset(
    ("unspecified", "unknown", "none", "n/a", "tbd", "someone", "somebody", "anyone", "anybody")
    + ("everyone", "nobody", "we", "us", "team", "group", "they", "he", "she")
)
STOP_WORDS = frozenset(
    ("about", "been", "could", "does", "from", "going", "have", "into", "just", "like", "make")
    + ("more", "need", "needs", "should", "some", "that", "them", "then", "there", "they", "this")
    + ("were", "what", "when", "will", "with", "would", "your")
)
# These words say that something was put off. A simple English word rule, not an understanding.
PUT_OFF = r"\b(?:defer|postpon|park(?:ed|ing it)|shelv|on hold|put off|not commit)"
_SAYS_PUT_OFF = re.compile(PUT_OFF, re.IGNORECASE)
# Wording that calls work necessary, and wording that makes it an idea, a condition or a denial.
_NECESSARY = re.compile(r"\b(?:ha(?:s|ve) to|needs? to|must|(?:is|are) required)\b", re.IGNORECASE)
_TENTATIVE = re.compile(
    r"\b(?:maybe|perhaps|possibly|probably|could|might|would|should|if|think|suggest\w*|ideas?"
    r"|nice|wish|hope|someday|one day|eventually|some point|no|not|never|nobody)\b"
    r"|n['\u2019]t\b|['\u2019]d\b|\?",
    re.IGNORECASE,
)
SEVERITIES = (UNSPECIFIED, "low", "medium", "high")
SAMENESS = 0.5  # share of the shorter description's words that two descriptions must have in common

# "I'll do it", "that's me" and "will do" commit the speaker; "it can't be me" does not.
_SELF_COMMITMENT = re.compile(
    r"\b(?:I|me|my|mine|myself|will do|on it|yes|yep|yeah|sure)\b", re.IGNORECASE
)
_REFUSAL = re.compile(
    r"\b(?:not|can['\u2019]t be|cannot be|won['\u2019]t be) me\b"
    r"|\bI (?:can['\u2019]t|cannot|won['\u2019]t|couldn['\u2019]t)\b",
    re.IGNORECASE,
)


class Evidence(NamedTuple):
    """A verified quote. ``field`` names what it supports; "evidence" is the item itself."""

    field: str
    segment: Segment
    quote: str


class Candidate(NamedTuple):
    """A finding whose evidence has been verified. The first evidence entry is the main one."""

    payload: ActionPayload | DecisionPayload | RiskPayload | SignalPayload
    standing: Standing
    evidence: tuple[Evidence, ...]
    originals: tuple[dict[str, Any], ...]  # the model's own items, never modified
    proposal_id: int | None = None  # set if it is already stored

    @property
    def main(self) -> Evidence:
        return self.evidence[0]

    @classmethod
    def stored(
        cls,
        proposal_id: int,
        payload: ActionPayload | DecisionPayload | RiskPayload,
        evidence: Iterable[tuple[str, Segment, str]],
    ) -> "Candidate":
        """Rebuild a stored proposal, so that new findings can be compared with it."""
        verified = tuple(Evidence(*entry) for entry in evidence)
        return cls(payload, "confirmed", verified, (), proposal_id)


class Checked(NamedTuple):
    """Result of checking one item.

    With problems, ``candidate`` is what remains when every unsupported optional value is replaced
    by UNSPECIFIED, or None if the item itself is unsupported.
    """

    item: ModelAction | ModelDecision | ModelRisk
    candidate: Candidate | None
    problems: list[str]

    @property
    def key(self) -> tuple[str, int, str]:
        """Identifies the item when the model returns a corrected version of it."""
        return type(self.item).__name__, self.item.evidence.segment, self.item.evidence.quote


def content_words(text: str) -> set[str]:
    """Return the first five letters of every meaningful word, as a simple form of stemming."""
    words = re.findall(r"[^\W_]{4,}", text.casefold())
    return {word[:5] for word in words if word not in STOP_WORDS}


def says_put_off(text: str) -> bool:
    return _SAYS_PUT_OFF.search(text) is not None


def _name_parts(name: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", name))


class EvidenceChecker:
    """Checks model items against the authoritative segments of one chunk.

    Segments are looked up in a dictionary, so checking an item takes time linear in the length of
    its quotes and of the segments they cite.
    """

    def __init__(
        self, segments: Iterable[Segment], participants: Sequence[str], meeting_date: date
    ) -> None:
        self._segments = {segment.ordinal: segment for segment in segments}
        self._participants = participants
        self._meeting_date = meeting_date

    def check(self, findings: ChunkFindings) -> list[Checked]:
        return [
            *map(self._check_action, findings.actions),
            *map(self._check_decision, findings.decisions),
            *map(self._check_risk, findings.risks),
        ]

    def _check_action(self, item: ModelAction) -> Checked:
        problems: list[str] = []
        main = self._main_evidence(item, problems)
        if main is None:
            return Checked(item, None, problems)
        owner, evidence = self._owner(item.owner, problems)
        due_date = UNSPECIFIED
        deadline = item.deadline and self._quote("deadline", item.deadline, problems)
        if deadline:
            evidence.append(deadline)
            resolved = resolve_deadline(deadline.quote, deadline.segment.text, self._meeting_date)
            due_date = resolved.isoformat() if resolved else UNSPECIFIED
        payload = ActionPayload(
            description=item.description,
            owner=owner,
            due_date=due_date,
            due_text=deadline.quote if deadline else None,
            speaker=main.segment.speaker,
            confidence=item.confidence,
        )
        return self._finish(item, item.standing, payload, [main, *evidence], problems)

    def _check_decision(self, item: ModelDecision) -> Checked:
        problems: list[str] = []
        main = self._main_evidence(item, problems)
        if main is None:
            return Checked(item, None, problems)
        rationale = item.rationale and self._quote("rationale", item.rationale, problems)
        alternatives = [
            (option.value, found)
            for option in item.alternatives
            if (found := self._quote("alternative", option, problems))
        ]
        payload = DecisionPayload(
            description=item.description,
            stated_by=main.segment.speaker,
            rationale=item.rationale.value if item.rationale and rationale else UNSPECIFIED,
            alternatives=[value for value, _ in alternatives],
            confidence=item.confidence,
        )
        evidence = [
            main,
            *([rationale] if rationale else []),
            *(found for _, found in alternatives),
        ]
        return self._finish(item, item.standing, payload, evidence, problems)

    def _check_risk(self, item: ModelRisk) -> Checked:
        problems: list[str] = []
        main = self._main_evidence(item, problems)
        if main is None:
            return Checked(item, None, problems)
        severity = self._quote("severity", item.severity_evidence, problems)
        owner, evidence = self._owner(item.owner, problems)
        payload = RiskPayload(
            description=item.description,
            affected_area=item.affected_area,
            severity=item.severity if severity else UNSPECIFIED,
            severity_reason=item.severity_reason if severity else UNSPECIFIED,
            owner=owner,
            owner_named=owner != UNSPECIFIED,
            speaker=main.segment.speaker,
            confidence=item.confidence,
        )
        evidence = [main, *([severity] if severity else []), *evidence]
        return self._finish(item, "confirmed", payload, evidence, problems)

    @staticmethod
    def _finish(
        item: ModelAction | ModelDecision | ModelRisk,
        standing: Standing,
        payload: ActionPayload | DecisionPayload | RiskPayload,
        evidence: list[Evidence],
        problems: list[str],
    ) -> Checked:
        original = {"kind": payload.kind, **item.model_dump(mode="json")}
        candidate = Candidate(add_open_questions(payload), standing, tuple(evidence), (original,))
        return Checked(item, candidate, problems)

    def _quote(self, field: str, claim: ModelQuote, problems: list[str]) -> Evidence | None:
        """Return the evidence if the quote is literally in the segment it cites.

        The comparison is exact. Problems never repeat the quote, because they become instructions
        for the next attempt and the quote is untrusted.
        """
        segment = self._segments.get(claim.segment)
        if not claim.quote.strip():
            problems.append(f"{field}: the quote is empty")
        elif segment is not None and claim.quote in segment.text:
            return Evidence(field, segment, claim.quote)
        elif elsewhere := [n for n, s in self._segments.items() if claim.quote in s.text]:
            problems.append(f"{field}: the quote is in segment {elsewhere[0]}, not {claim.segment}")
        elif segment is None:
            problems.append(f"{field}: there is no segment {claim.segment} in this transcript part")
        else:
            problems.append(
                f"{field}: the quote is not a literal part of segment {claim.segment}; copy the "
                "words exactly, from one segment"
            )
        return None

    def _main_evidence(
        self, item: ModelAction | ModelDecision | ModelRisk, problems: list[str]
    ) -> Evidence | None:
        """Check the item's own quote, including whether it is about the described matter at all."""
        found = self._quote("evidence", item.evidence, problems)
        if found is None:
            return None
        topic = content_words(item.description)
        if topic & content_words(found.quote):
            return found
        problems.append(
            "evidence: the quote shares no word with the description; quote the words that state it"
        )
        return found if topic & content_words(found.segment.text) else None

    def _owner(
        self, claim: ModelStatement | None, problems: list[str]
    ) -> tuple[str, list[Evidence]]:
        """Return the owner's name and its evidence, or UNSPECIFIED if the source does not say.

        The quote must name the person, or be a commitment by that person about themselves. Being
        the speaker is never enough. A person outside the meeting keeps the name that was spoken.
        """
        if claim is None or claim.value.strip().casefold().removeprefix("the ") in NO_ONE:
            return UNSPECIFIED, []
        found = self._quote("owner", claim, problems)
        if found is None:
            return UNSPECIFIED, []

        name = claim.value.strip()
        wanted = _name_parts(name.casefold())
        matches = [p for p in self._participants if wanted <= _name_parts(p.casefold())]
        exact = [p for p in matches if p.casefold() == name.casefold()]
        if len(exact or matches) > 1:
            problems.append(
                "owner: several participants have this name; give the full name or null"
            )
            return UNSPECIFIED, []
        listed = bool(matches)
        if listed:
            name = (exact or matches)[0]

        parts = _name_parts(name)
        spoken = parts & _name_parts(found.quote)
        if listed and spoken:
            if any(spoken <= _name_parts(p) for p in self._participants if p != name):
                problems.append("owner: the name in the quote fits several participants; use null")
                return UNSPECIFIED, []
            return name, [found]
        if not listed and parts and parts == spoken:
            return name, [found]
        if (
            found.segment.speaker == name
            and _SELF_COMMITMENT.search(found.quote)
            and not _REFUSAL.search(found.quote)
        ):
            return name, [found]
        problems.append(
            "owner: the quote neither names this person nor shows them taking the work on; quote "
            "words that do, or use null"
        )
        return UNSPECIFIED, []


def add_open_questions[PayloadT: ActionPayload | DecisionPayload | RiskPayload](
    payload: PayloadT, extra: Sequence[OpenQuestion] = ()
) -> PayloadT:
    """Ask one question for every value that the source leaves open."""
    questions = []
    if isinstance(payload, ActionPayload):
        if payload.owner == UNSPECIFIED:
            questions.append(("owner", f"Who will do this: {payload.description}?"))
        if payload.due_date == UNSPECIFIED:
            said = f' The source only says "{payload.due_text}".' if payload.due_text else ""
            questions.append(("due_date", f"By what date: {payload.description}?{said}"))
    elif isinstance(payload, DecisionPayload):
        if payload.rationale == UNSPECIFIED:
            questions.append(("rationale", f"Why was this decided: {payload.description}?"))
    else:
        if payload.owner == UNSPECIFIED:
            questions.append(("owner", f"Who will deal with this risk: {payload.description}?"))
        if payload.severity == UNSPECIFIED:
            questions.append(("severity", f"How serious is this risk: {payload.description}?"))
    asked = [OpenQuestion(field=field, question=question) for field, question in questions]
    return payload.model_copy(update={"open_questions": [*asked, *extra]})


def confirm_necessary_work(candidate: Candidate) -> Candidate:
    """Propose work that the source calls necessary, even if the model calls it a mere idea.

    Models tend to do that if nobody takes the work on. The quoted sentence has to be about the
    described work, call it necessary and contain nothing tentative. The reviewer is asked whether
    it was agreed, because the rule knows a few English words and does not understand the sentence.
    """
    payload = candidate.payload
    if not isinstance(payload, ActionPayload) or candidate.standing != "proposed":
        return candidate
    topic = content_words(payload.description)
    if not any(
        _NECESSARY.search(sentence)
        and not _TENTATIVE.search(sentence)
        and topic & content_words(sentence)
        for sentence in re.findall(r"[^.;!?]+[.;!?]?", candidate.main.quote)
    ):
        return candidate
    question = "The source calls this necessary, but shows no agreement. Is it wanted?"
    return candidate._replace(payload=_with_question(payload, question), standing="confirmed")


def _with_question[PayloadT: ActionPayload | DecisionPayload | RiskPayload](
    payload: PayloadT, question: str
) -> PayloadT:
    """Ask the reviewer about the item as a whole. It stays until the description is edited."""
    asked = OpenQuestion(field="description", question=question)
    return payload.model_copy(update={"open_questions": [*payload.open_questions, asked]})


# --- Merging repeated findings ----------------------------------------------------------------


def _is_similar(first: str, second: str) -> bool:
    a, b = content_words(first), content_words(second)
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= SAMENESS


def _quotes_overlap(first: Evidence, second: Evidence) -> bool:
    """True if two quotes from the same segment share at least one character position."""
    a, b = first.segment.text.find(first.quote), second.segment.text.find(second.quote)
    return a < b + len(second.quote) and b < a + len(first.quote)


def merge(first: Candidate, second: Candidate) -> Candidate | None:
    """Combine two findings about the same matter, or return None if they must stay apart.

    ``second`` was said later. It fills gaps and may move a deadline, but a different named owner
    means a different action. Items read out one after another in a single turn also stay apart:
    they cite the same segment, but different words and different work.
    """
    a, b = first.payload, second.payload
    if a.kind != b.kind:
        return None
    second_main = {e.segment.ordinal: e for e in second.evidence if e.field == "evidence"}
    for mine in first.evidence:
        theirs = second_main.get(mine.segment.ordinal) if mine.field == "evidence" else None
        apart = theirs is not None and not _quotes_overlap(mine, theirs)
        if apart and not _is_similar(a.description, b.description):
            return None

    # What was asked about the first finding stays open. Whether the item as a whole is wanted is
    # settled if the second one raises no such doubt.
    extra = [
        question
        for question in a.open_questions
        if getattr(a, question.field) != UNSPECIFIED
        and (question.field != "description" or question in b.open_questions)
    ]
    if isinstance(a, DecisionPayload):
        known = [*a.alternatives]
        known += [o for o in b.alternatives if not any(_is_similar(o, k) for k in known)]
        changes: dict[str, Any] = {"alternatives": known}
        if a.rationale == UNSPECIFIED:
            changes["rationale"] = b.rationale
    else:
        if UNSPECIFIED not in (a.owner, b.owner) and a.owner != b.owner:
            return None
        changes = {"owner": b.owner if a.owner == UNSPECIFIED else a.owner}
        if isinstance(a, RiskPayload):
            changes["owner_named"] = changes["owner"] != UNSPECIFIED
            # A part of a long meeting may end before the consequence is mentioned, so the more
            # serious judgement counts, whichever came first. The evidence of both is kept.
            if SEVERITIES.index(b.severity) > SEVERITIES.index(a.severity):
                changes |= {"severity": b.severity, "severity_reason": b.severity_reason}
            if a.severity != b.severity and UNSPECIFIED not in (a.severity, b.severity):
                question = (
                    f"Judged {a.severity} at {first.main.segment.timestamp} and {b.severity} at "
                    f"{second.main.segment.timestamp}. Which severity is right?"
                )
                extra.append(OpenQuestion(field="severity", question=question))
        elif b.due_date != UNSPECIFIED:
            changes |= {"due_date": b.due_date, "due_text": b.due_text}
            if a.due_date not in (UNSPECIFIED, b.due_date):
                question = f'The deadline changed from "{a.due_text}" to "{b.due_text}". Correct?'
                extra.append(OpenQuestion(field="due_date", question=question))
        elif a.due_text is None:
            changes["due_text"] = b.due_text

    return first._replace(
        payload=add_open_questions(a.model_copy(update=changes), extra),
        evidence=tuple(dict.fromkeys(first.evidence + second.evidence)),
        originals=first.originals + second.originals,
        proposal_id=first.proposal_id or second.proposal_id,
    )


def merge_overlaps(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Merge findings that two overlapping chunks both took from the same words.

    Two findings are the same if they cite overlapping words of one segment and have similar
    descriptions. Grouping by segment in a dictionary limits comparisons to findings that share one,
    so this takes close to linear time. The result is in the order in which things were said.
    """
    by_segment: dict[tuple[str, str, int], list[Candidate]] = defaultdict(list)
    for candidate in candidates:
        ordinal = candidate.main.segment.ordinal
        group = by_segment[candidate.payload.kind, candidate.standing, ordinal]
        for index, known in enumerate(group):
            same = _quotes_overlap(known.main, candidate.main) and _is_similar(
                known.payload.description, candidate.payload.description
            )
            if same and (merged := merge(known, candidate)):
                group[index] = merged
                break
        else:
            group.append(candidate)
    return sorted(
        (candidate for group in by_segment.values() for candidate in group),
        key=lambda candidate: candidate.main.segment.ordinal,
    )


def ask_about_repeats(candidates: Sequence[Candidate]) -> list[Candidate]:
    """Mark findings that may repeat an earlier one, for when the model could not compare them.

    Nothing is merged: "send the report" and "send the test report" may be different work, and rules
    cannot tell. The reviewer sees both and is asked. Takes O(C^2) comparisons for C findings.
    """
    result: list[Candidate] = []
    for candidate in candidates:
        earlier = next((e for e in result if _may_repeat(e, candidate)), None)
        if earlier is not None and candidate.proposal_id is None:
            question = (
                f'Is this the same as "{earlier.payload.description}" at '
                f"{earlier.main.segment.timestamp}? The automatic comparison failed."
            )
            candidate = candidate._replace(payload=_with_question(candidate.payload, question))
        result.append(candidate)
    return result


def _may_repeat(earlier: Candidate, later: Candidate) -> bool:
    return (
        earlier.standing == later.standing == "confirmed"
        and _is_similar(earlier.payload.description, later.payload.description)
        and merge(earlier, later) is not None
    )


class Linked(NamedTuple):
    """Candidates after the model's links were applied."""

    kept: list[Candidate]
    overturned: list[Candidate]


def apply_links(candidates: Sequence[Candidate], links: Iterable[CandidateLink]) -> Linked:
    """Apply the model's suggested links. IDs are positions in ``candidates``, starting at 1.

    A link is a suggestion. An item is only overturned by a verified later statement that defers or
    withdraws something, and only merged if :func:`merge` allows it. Every other link is ignored,
    which at worst leaves a repeated proposal for the reviewer. Candidates must be in spoken order.
    """
    groups = dict(enumerate(candidates, start=1))
    overturned = []
    same: list[tuple[int, int]] = []
    for link in links:
        item, reason = groups.get(link.candidate), groups.get(link.overturned_by or 0)
        if (
            item
            and reason
            and item.standing == "confirmed"
            and reason.standing in ("deferred", "withdrawn")
            and reason.main.segment.ordinal >= item.main.segment.ordinal
        ):
            overturned.append(item)
            del groups[link.candidate]
        elif link.same_as and link.same_as != link.candidate:
            same.append((max(link.candidate, link.same_as), min(link.candidate, link.same_as)))

    merged_into: dict[int, int] = {}
    for later, earlier in sorted(set(same)):
        earlier = merged_into.get(earlier, earlier)
        if later not in groups or earlier not in groups or later == earlier:
            continue
        if groups[later].standing != groups[earlier].standing:
            continue
        if merged := merge(groups[earlier], groups[later]):
            groups[earlier] = merged
            del groups[later]
            merged_into[later] = earlier
    return Linked(list(groups.values()), overturned)


# --- Keeping what was put off out of the decisions ------------------------------------------------


class Separated(NamedTuple):
    """Confirmed findings, and those that turned out to be put off."""

    kept: list[Candidate]
    put_off: list[Candidate]


def separate_put_off(
    confirmed: Iterable[Candidate], put_off: Sequence[Candidate], segments: Sequence[Segment]
) -> Separated:
    """Check the decisions that the model calls confirmed against what the source says.

    A decision is held back if the same words also support a finding that was put off, or if its
    own quote says that the matter was put off. If only a later statement suggests it, the
    decision is kept with a question for the reviewer, because this may be about something else.
    Stored proposals are left to the reviewer. Takes O(D * (P + S)) comparisons for D decisions, P
    findings that were put off and S segments that say something was put off.
    """
    later = [segment for segment in segments if says_put_off(segment.text)]
    result = Separated([], [])
    for candidate in confirmed:
        if candidate.payload.kind != "decision" or candidate.proposal_id is not None:
            result.kept.append(candidate)
        elif _quotes_put_off(candidate) or any(_same_words(candidate, p) for p in put_off):
            result.put_off.append(candidate)
        else:
            result.kept.append(_ask_if_put_off(candidate, later))
    return result


def _same_words(first: Candidate, second: Candidate) -> bool:
    return (
        first.main.segment.ordinal == second.main.segment.ordinal
        and _quotes_overlap(first.main, second.main)
        and _is_similar(first.payload.description, second.payload.description)
    )


def _quotes_put_off(candidate: Candidate) -> bool:
    """True if a sentence of the quote puts the described matter off without a new date.

    "Postponed to 11 January" settles something, so it stays a decision.
    """
    topic = content_words(candidate.payload.description)
    return any(
        says_put_off(sentence)
        and topic & content_words(sentence)
        and not mentions_calendar_date(sentence)
        for sentence in re.split(r"[.;!?]", candidate.main.quote)
    )


def _ask_if_put_off(candidate: Candidate, later: Iterable[Segment]) -> Candidate:
    topic = content_words(candidate.payload.description)
    for segment in later:
        if (
            segment.ordinal > candidate.main.segment.ordinal
            and len(topic & content_words(segment.text)) >= 2
        ):
            question = f"Was this put off later, at {segment.timestamp}? Check before approving."
            return candidate._replace(payload=_with_question(candidate.payload, question))
    return candidate
