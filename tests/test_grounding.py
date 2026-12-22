"""Evidence checks and merging, using an invented garden club unrelated to the sample data."""

from datetime import date
from typing import Any

import pytest

from app.grounding import (
    Candidate,
    Checked,
    EvidenceChecker,
    apply_links,
    ask_about_repeats,
    merge,
    merge_overlaps,
)
from app.schemas import UNSPECIFIED, CandidateLink, ChunkFindings, Segment

PARTICIPANTS = ["Ana Lima", "Bo Chen", "Anan Lind", "Dan Fox", "Dan Hill"]
WEDNESDAY = date(2026, 3, 4)

LINES = [
    ("Ana Lima", "Somebody has to repair the greenhouse roof before the first storm."),  # 1
    ("Bo Chen", "Not me, I can't climb. I'll order the rose compost by Friday."),  # 2
    ("Ana Lima", "Dan Fox told me he'll paint the fence tomorrow."),  # 3
    ("Ana Lima", "Dan will bring the ladder."),  # 4
    ("Bo Chen", "Mr Okafor from the council sends the permit, probably sometime next week."),  # 5
    ("Ana Lima", "We go with gravel paths, because mud ruins the shoes. No bark, no paving."),  # 6
    ("Bo Chen", "Yes, let's do that."),  # 7
    ("Bo Chen", "If the pump fails we lose every seedling. We could water by hand, though."),  # 8
    ("Ana Lima", "So: Bo, the rose compost, Friday. Dan Fox, the fence paint, tomorrow."),  # 9
    ("Ana Lima", "Let's leave the gravel paths until autumn after all."),  # 10
]
SEGMENTS = [
    # Lines 6 and 7 share a second: only the ID tells them apart.
    Segment(
        segment_id=f"garden:{n:05}",
        ordinal=n,
        timestamp=f"00:00:{min(n, 6) if n < 8 else n:02}",
        start_seconds=min(n, 6) if n < 8 else n,
        speaker=speaker,
        text=text,
    )
    for n, (speaker, text) in enumerate(LINES, start=1)
]


def quote(segment: int, text: str | None = None, value: str | None = None) -> dict[str, Any]:
    text = LINES[segment - 1][1] if text is None else text
    return {"segment": segment, "quote": text} | ({} if value is None else {"value": value})


def action(description: str, evidence: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "description": description,
        "standing": "confirmed",
        "evidence": evidence,
        "owner": None,
        "deadline": None,
        "confidence": "high",
    } | changes


def decision(description: str, evidence: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "description": description,
        "standing": "confirmed",
        "evidence": evidence,
        "rationale": None,
        "alternatives": [],
        "confidence": "high",
    } | changes


def risk(description: str, evidence: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "description": description,
        "affected_area": "Seedlings",
        "evidence": evidence,
        "severity": "medium",
        "severity_reason": "Watering by hand is possible",
        "severity_evidence": evidence,
        "owner": None,
        "confidence": "medium",
    } | changes


def findings(**items: list[dict[str, Any]]) -> ChunkFindings:
    return ChunkFindings.model_validate({"actions": [], "decisions": [], "risks": []} | items)


def check(**items: list[dict[str, Any]]) -> Checked:
    [result] = EvidenceChecker(SEGMENTS, PARTICIPANTS, WEDNESDAY).check(findings(**items))
    return result


COMPOST = action(
    "Order the rose compost",
    quote(2, "I'll order the rose compost by Friday."),
    owner=quote(2, "I'll order the rose compost", value="Bo Chen"),
    deadline=quote(2, "by Friday"),
)
FENCE = action(
    "Paint the fence",
    quote(3),
    owner=quote(3, "Dan Fox told me he'll paint the fence", value="Dan Fox"),
    deadline=quote(3, "tomorrow"),
)


# --- Quotes ---------------------------------------------------------------------------


def test_a_supported_action_gets_its_speaker_time_and_date_from_the_source() -> None:
    result = check(actions=[FENCE])

    assert result.problems == []
    payload = result.candidate.payload
    assert (payload.owner, payload.speaker) == ("Dan Fox", "Ana Lima"), "speaker is not owner"
    assert (payload.due_date, payload.due_text) == ("2026-03-05", "tomorrow")
    assert payload.open_questions == []
    assert [(e.field, e.segment.segment_id) for e in result.candidate.evidence] == [
        ("evidence", "garden:00003"),
        ("owner", "garden:00003"),
        ("deadline", "garden:00003"),
    ]
    assert result.candidate.originals == ({"kind": "action", **FENCE},)


@pytest.mark.parametrize(
    ("evidence", "problem"),
    [
        (quote(3, "Dan Fox will paint the fence."), "not a literal part of segment 3"),
        (quote(3, "dan fox told me he'll paint the fence"), "not a literal part"),
        (quote(3, "Dan Fox told me he\u2019ll paint the fence"), "not a literal part"),
        (quote(3, "  "), "the quote is empty"),
        (quote(4, "he'll paint the fence tomorrow"), "the quote is in segment 3, not 4"),
        (quote(99, "paint the fence in Paris"), "there is no segment 99"),
        (quote(1, "first storm. Not me"), "not a literal part"),
    ],
)
def test_an_item_without_a_literal_quote_is_rejected(evidence: dict, problem: str) -> None:
    result = check(actions=[action("Paint the fence", evidence)])

    assert result.candidate is None
    assert problem in result.problems[0]
    assert evidence["quote"].strip() == "" or evidence["quote"] not in result.problems[0]


def test_a_literal_quote_about_something_else_is_not_evidence() -> None:
    unrelated = check(actions=[action("Hire a marching band", quote(3))])
    only_an_echo = check(decisions=[decision("Use gravel paths", quote(7))])
    too_short = check(decisions=[decision("Use gravel paths", quote(6, "No bark"))])

    assert unrelated.candidate is only_an_echo.candidate is None
    assert "shares no word" in only_an_echo.problems[0]
    assert too_short.problems and too_short.candidate, "the segment supports it, the quote does not"


# --- Owners -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        (None, UNSPECIFIED),
        (quote(1, value="UNSPECIFIED"), UNSPECIFIED),
        (quote(1, value="Somebody"), UNSPECIFIED),
        (quote(1, value="the team"), UNSPECIFIED),
        (quote(2, "I'll order the rose compost", value="Bo Chen"), "Bo Chen"),
        (quote(2, "I'll order the rose compost", value="bo"), "Bo Chen"),
        (quote(9, "Bo, the rose compost", value="Bo Chen"), "Bo Chen"),
        (quote(5, "Mr Okafor from the council", value="Mr Okafor"), "Mr Okafor"),
    ],
)
def test_supported_and_absent_owners(owner: dict | None, expected: str) -> None:
    result = check(actions=[action("Repair the greenhouse roof", quote(1), owner=owner)])

    assert result.problems == []
    assert result.candidate.payload.owner == expected
    asked = [question.field for question in result.candidate.payload.open_questions]
    assert ("owner" in asked) is (expected == UNSPECIFIED)


@pytest.mark.parametrize(
    ("owner", "why"),
    [
        (quote(1, value="Ana Lima"), "the speaker only says that it is needed"),
        (quote(2, "Not me, I can't climb", value="Bo Chen"), "a refusal"),
        (quote(3, value="Anan Lind"), "a similar name"),
        (quote(4, value="Dan Fox"), "two people are called Dan"),
        (quote(4, value="Dan"), "two people are called Dan"),
        (quote(5, value="Mr Peter Okafor"), "the first name was never spoken"),
        (quote(3, "Dan Hill will do it", value="Dan Hill"), "an invented quote"),
    ],
)
def test_an_unsupported_owner_is_never_kept(owner: dict, why: str) -> None:
    result = check(actions=[action("Repair the greenhouse roof", quote(1), owner=owner)])

    assert result.problems[0].startswith("owner:"), why
    assert result.candidate.payload.owner == UNSPECIFIED, why
    assert "owner" not in {evidence.field for evidence in result.candidate.evidence}


# --- Deadlines, decisions and risks -------------------------------------------------------


def test_vague_deadline_keeps_its_wording_and_raises_a_question() -> None:
    result = check(
        actions=[action("Send the permit", quote(5), deadline=quote(5, "sometime next week"))]
    )

    payload = result.candidate.payload
    assert (payload.due_date, payload.due_text) == (UNSPECIFIED, "sometime next week")
    question = next(q for q in payload.open_questions if q.field == "due_date")
    assert "sometime next week" in question.question


def test_a_deadline_that_was_never_said_is_removed() -> None:
    result = check(actions=[COMPOST | {"deadline": quote(2, "by Saturday")}])

    assert result.problems[0].startswith("deadline:")
    assert (result.candidate.payload.due_date, result.candidate.payload.due_text) == (
        UNSPECIFIED,
        None,
    )


def test_decision_keeps_only_supported_reasons_and_alternatives() -> None:
    result = check(
        decisions=[
            decision(
                "Use gravel for the paths",
                quote(6, "We go with gravel paths"),
                rationale=quote(6, "because it is cheap", value="Cheaper"),
                alternatives=[
                    quote(6, "No bark", value="Bark"),
                    quote(6, "concrete", value="Concrete"),
                ],
            )
        ]
    )

    payload = result.candidate.payload
    assert [problem.split(":")[0] for problem in result.problems] == ["rationale", "alternative"]
    assert (payload.stated_by, payload.alternatives) == ("Ana Lima", ["Bark"])
    assert payload.rationale == UNSPECIFIED
    assert [question.field for question in payload.open_questions] == ["rationale"]


def test_risk_severity_needs_its_own_evidence() -> None:
    pump = quote(8, "If the pump fails we lose every seedling.")
    supported = check(risks=[risk("The pump fails and the seedlings die", pump)])
    unsupported = check(
        risks=[
            risk("The pump fails and seedlings die", pump, severity_evidence=quote(8, "disaster"))
        ]
    )

    assert supported.problems == []
    assert supported.candidate.payload.severity == "medium"
    assert supported.candidate.payload.owner_named is False
    assert unsupported.candidate.payload.severity == UNSPECIFIED
    assert unsupported.candidate.payload.severity_reason == UNSPECIFIED


# --- Merging ----------------------------------------------------------------------------------


def candidates(**items: list[dict[str, Any]]) -> list[Candidate]:
    checked = EvidenceChecker(SEGMENTS, PARTICIPANTS, WEDNESDAY).check(findings(**items))
    assert [result.problems for result in checked] == [[] for _ in checked]
    return [result.candidate for result in checked]


RECAP_COMPOST = action(
    "Order rose compost",
    quote(9, "Bo, the rose compost, Friday."),
    owner=quote(9, "Bo, the rose compost", value="Bo Chen"),
    deadline=quote(9, "Friday"),
)
RECAP_FENCE = action(
    "Paint the fence",
    quote(9, "Dan Fox, the fence paint, tomorrow."),
    owner=quote(9, "Dan Fox, the fence paint", value="Dan Fox"),
    deadline=quote(9, "tomorrow"),
)


def test_the_same_words_found_by_two_chunks_become_one_item() -> None:
    longer = COMPOST | {"evidence": quote(2), "description": "Order compost for the roses"}

    [merged] = merge_overlaps(candidates(actions=[COMPOST, longer]))

    assert merged.payload.description == "Order the rose compost"
    assert len(merged.originals) == 2, "both original answers are kept"


def test_different_work_in_one_sentence_or_one_recap_stays_apart() -> None:
    sentence = quote(2, "I'll order the rose compost by Friday.")
    same_quote = [COMPOST, action("Order a Friday delivery van", sentence)]
    recap = candidates(actions=[RECAP_COMPOST, RECAP_FENCE])

    assert len(merge_overlaps(candidates(actions=same_quote))) == 2
    assert len(merge_overlaps(recap)) == 2
    link = CandidateLink(candidate=2, same_as=1, overturned_by=None)
    assert len(apply_links(recap, [link]).kept) == 2, "not even if the model says so"
    ownerless = candidates(actions=[i | {"owner": None} for i in (RECAP_COMPOST, RECAP_FENCE)])
    assert len(apply_links(ownerless, [link]).kept) == 2, "nor if no owner tells them apart"


def test_a_recap_is_merged_into_the_original_statement() -> None:
    items = merge_overlaps(candidates(actions=[COMPOST, FENCE, RECAP_COMPOST, RECAP_FENCE]))
    links = [
        CandidateLink(candidate=3, same_as=1, overturned_by=None),
        CandidateLink(candidate=4, same_as=2, overturned_by=None),
    ]

    kept = apply_links(items, links).kept

    assert [candidate.payload.description for candidate in kept] == [
        "Order the rose compost",
        "Paint the fence",
    ]
    assert {evidence.segment.ordinal for evidence in kept[0].evidence} == {2, 9}


def test_merging_fills_gaps_but_never_joins_different_owners() -> None:
    ownerless = COMPOST | {"owner": None, "deadline": None}
    first, second, other = candidates(
        actions=[ownerless, RECAP_COMPOST, RECAP_COMPOST | {"owner": FENCE["owner"]}]
    )

    filled = merge(first, second)
    assert (filled.payload.owner, filled.payload.due_date) == ("Bo Chen", "2026-03-06")
    assert filled.payload.open_questions == []
    assert merge(second, other) is None


def test_a_later_deadline_replaces_the_earlier_one_and_asks() -> None:
    first, second = candidates(
        actions=[COMPOST, RECAP_COMPOST | {"deadline": quote(9, "tomorrow")}]
    )

    merged = merge(first, second)

    assert merged.payload.due_date == "2026-03-05"
    [question] = merged.payload.open_questions
    assert "by Friday" in question.question
    assert "tomorrow" in question.question


PUMP = risk(
    "The pump may fail",
    quote(8, "If the pump fails"),
    severity="medium",
    severity_evidence=quote(8, "We could water by hand"),
)
PUMP_LOSS = risk(
    "A failing pump kills the seedlings",
    quote(8, "If the pump fails we lose every seedling."),
    severity="high",
    severity_evidence=quote(8, "we lose every seedling"),
)


@pytest.mark.parametrize("order", [(PUMP, PUMP_LOSS), (PUMP_LOSS, PUMP)])
def test_the_more_serious_judgement_of_one_risk_counts_and_is_questioned(order: tuple) -> None:
    first, second = candidates(risks=[*order])

    merged = merge(merge(first, second), second)

    assert merged.payload.severity == "high"
    questions = {q.field: q.question for q in merged.payload.open_questions}
    assert "medium" in questions["severity"]
    assert "high" in questions["severity"]
    assert {e.quote for e in merged.evidence if e.field == "severity"} == {
        "We could water by hand",
        "we lose every seedling",
    }


def test_risks_with_the_same_severity_raise_no_question() -> None:
    merged = merge(*candidates(risks=[PUMP, PUMP_LOSS | {"severity": "medium"}]))

    assert [q.field for q in merged.payload.open_questions] == ["owner"]


def test_possible_repeats_are_questioned_but_different_work_is_not() -> None:
    items = candidates(actions=[COMPOST, FENCE, RECAP_COMPOST, RECAP_FENCE])
    other_owner = candidates(actions=[COMPOST, RECAP_COMPOST | {"owner": FENCE["owner"]}])

    marked = ask_about_repeats(items)

    assert [len(c.payload.open_questions) for c in marked] == [0, 0, 1, 1]
    assert [c.payload.description for c in marked] == [c.payload.description for c in items]
    assert ask_about_repeats(other_owner) == other_owner
    different_work = candidates(actions=[COMPOST | {"owner": None}, FENCE | {"owner": None}])
    assert ask_about_repeats(different_work) == different_work, "no owner is not the same owner"


def test_only_a_later_verified_reversal_overturns_a_decision() -> None:
    paths = decision("Use gravel paths", quote(6, "We go with gravel paths"))
    reversal = decision("Gravel paths wait until autumn", quote(10), standing="deferred")
    items = candidates(decisions=[paths, reversal])
    link = CandidateLink(candidate=1, same_as=None, overturned_by=2)

    linked = apply_links(items, [link])
    assert [c.payload.description for c in linked.overturned] == ["Use gravel paths"]
    assert [c.standing for c in linked.kept] == ["deferred"]

    without_reversal = candidates(decisions=[paths, reversal | {"standing": "confirmed"}])
    assert apply_links(without_reversal, [link]).overturned == []
    earlier = decision("Order the compost", quote(2), standing="withdrawn")
    backwards = CandidateLink(candidate=2, same_as=None, overturned_by=1)
    assert apply_links(candidates(decisions=[earlier, paths]), [backwards]).overturned == []


@pytest.mark.parametrize("link", [(1, 1, None), (99, 1, None), (1, 99, None), (1, None, 99)])
def test_links_to_nothing_are_ignored(link: tuple) -> None:
    items = candidates(actions=[COMPOST, FENCE])
    [suggestion] = [CandidateLink(candidate=link[0], same_as=link[1], overturned_by=link[2])]

    assert apply_links(items, [suggestion]).kept == items
