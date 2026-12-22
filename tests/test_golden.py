"""Integrity checks on the golden labels. They validate the labels, not any model output."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from typing import Any

import pytest

from app.config import PROJECT_ROOT
from evaluation.reporting import hash_annotations
from tests.dataset import (
    channels_by_id,
    load_chat,
    load_golden,
    load_meetings,
    load_segments,
    messages_by_id,
)

SPRINT = "mtg-2026-12-07-sprint-planning"
CLIENT = "mtg-2026-12-09-client-status"
UNSPECIFIED = "UNSPECIFIED"
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday"]
DAYS_OF_MONTH = {"seventeenth": 17, "eighteenth": 18}


def find_evidence(node: Any) -> Iterator[dict[str, Any]]:
    """Yield every evidence reference below a node: a dictionary with a quote and its author."""
    if isinstance(node, dict):
        if "quote" in node and ("speaker" in node or "author" in node):
            yield node
        for child in node.values():
            yield from find_evidence(child)
    elif isinstance(node, list):
        for child in node:
            yield from find_evidence(child)


def resolve_due_date(wording: str | None, meeting_date: date) -> str:
    """Apply the documented date rules, independently of how the labels were written."""
    words = (wording or "").lower().split()
    if "today" in words:
        return meeting_date.isoformat()
    if "tomorrow" in words:
        return (meeting_date + timedelta(days=1)).isoformat()
    if words[-4:] == ["end", "of", "next", "week"]:
        return (meeting_date + timedelta(days=7 + 4 - meeting_date.weekday())).isoformat()
    if words and words[-1] in WEEKDAYS:
        days_ahead = (WEEKDAYS.index(words[-1]) - meeting_date.weekday()) % 7 or 7
        return (meeting_date + timedelta(days=days_ahead)).isoformat()
    if words and words[-1] in DAYS_OF_MONTH:
        return meeting_date.replace(day=DAYS_OF_MONTH[words[-1]]).isoformat()
    return UNSPECIFIED


def by_id(section: str) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in load_golden()[section]}


# --- Evidence -----------------------------------------------------------------


def test_every_quote_is_literal_and_correctly_attributed() -> None:
    checked = 0
    for item in find_evidence(load_golden()):
        if "message_id" in item:
            message = messages_by_id()[item["message_id"]]
            assert item["source_id"] == load_chat()["source_id"]
            assert channels_by_id()[message["channel_id"]]["channel_type"] == "project"
            author, text = message["author"], message["text"]
            assert item["author"] == author
        else:
            assert item["source_id"] in {SPRINT, CLIENT}, "only accepted meetings are evidence"
            segment = load_segments(item["source_id"])[item["timestamp"]]
            assert item["speaker"] == segment.speaker
            text = segment.text
        assert item["quote"] in text
        checked += 1
    assert checked >= 60


def test_fabricated_quotes_fail_the_check_that_real_quotes_pass() -> None:
    probes = load_golden()["fabricated_evidence"]

    assert len({probe["kind"] for probe in probes}) == len(probes) == 5
    for probe in probes:
        cited_segment = load_segments(probe["source_id"])[probe["timestamp"]]
        assert probe["quote"] not in cited_segment.text


def test_golden_ids_are_unique() -> None:
    golden = load_golden()
    sections = ("actions", "decisions", "risks", "negative_cases", "borderline", "questions")
    ids = [item["id"] for section in sections for item in golden[section]]

    assert len(ids) == len(set(ids))


# --- Actions, decisions and risks -----------------------------------------------


def test_actions_cover_the_required_edge_cases() -> None:
    actions = load_golden()["actions"]
    participants = {p["name"] for m in load_meetings().values() for p in m["participants"]}
    owners = Counter(action["owner"] for action in actions)

    assert Counter(action["source_id"] for action in actions) == {SPRINT: 7, CLIENT: 7}
    assert owners[UNSPECIFIED] == 2
    assert set(owners) - {UNSPECIFIED} <= participants
    assert {"Priya Nair", "Priyanka Rao"} <= set(owners)
    on_behalf = {
        a["id"] for a in actions if a["owner"] not in {a["evidence"]["speaker"], UNSPECIFIED}
    }
    assert on_behalf == {"action-02", "action-09"}
    assert sum(bool(action["also_accepted"]) for action in actions) >= 5, "repeated commitments"


def test_every_unspecified_field_raises_exactly_one_open_question() -> None:
    for action in load_golden()["actions"]:
        missing = [field for field in ("owner", "due_date") if action[field] == UNSPECIFIED]
        assert [question["field"] for question in action["open_questions"]] == missing


def test_due_dates_follow_the_documented_rules_and_quote_the_source() -> None:
    due_dates = []
    for action in load_golden()["actions"]:
        meeting = load_meetings()[action["source_id"]]
        meeting_date = datetime.fromisoformat(meeting["started_at"]).date()
        assert action["due_date"] == resolve_due_date(action["due_text"], meeting_date)
        if action["due_text"] is not None:
            assert action["due_text"] in action["evidence"]["quote"]
        due_dates.append(action["due_date"])
    assert due_dates.count(UNSPECIFIED) == 4


def test_actions_sharing_a_recap_segment_are_told_apart_by_topic() -> None:
    actions = by_id("actions")
    sharing: dict[tuple[str, str], set[str]] = defaultdict(set)
    for action_id, action in actions.items():
        for item in find_evidence(action):
            sharing[item["source_id"], item["timestamp"]].add(action_id)
    groups = [group for group in sharing.values() if len(group) > 1]

    assert sorted(map(len, groups)) == [3, 5]
    assert {key for key, action in actions.items() if "identity_terms" in action} == set().union(
        *groups
    )
    for group in groups:
        for action_id in group:
            terms = actions[action_id]["identity_terms"]
            matching = {
                key for key in group if any(t in actions[key]["what"].lower() for t in terms)
            }
            assert matching == {action_id}, "terms must fit this action and no other in the segment"
            owner_and_date = (
                f"{actions[action_id]['owner']} {actions[action_id]['due_text']}".lower()
            )
            assert not any(term in owner_and_date for term in terms)


def test_three_decisions_have_rationale_and_alternatives() -> None:
    decisions = load_golden()["decisions"]

    assert len(decisions) == 3
    for decision in decisions:
        assert decision["rationale"]
        assert len(decision["alternatives"]) >= 2
        assert decision["stated_by"] == decision["evidence"]["speaker"]


def test_two_risks_have_a_severity_supported_by_their_own_quote() -> None:
    risks = load_golden()["risks"]

    assert {risk["id"]: risk["severity"] for risk in risks} == {
        "risk-01": "medium",
        "risk-02": "high",
    }
    for risk in risks:
        assert risk["severity_reason"]
        assert risk["severity_evidence"]["quote"] in risk["evidence"]["quote"]


def test_negative_cases_never_overlap_positive_labels() -> None:
    golden = load_golden()
    positive = {
        (item["source_id"], item["timestamp"])
        for section in ("actions", "decisions", "risks")
        for item in find_evidence(golden[section])
    }
    negative = {
        (item["source_id"], item["timestamp"]) for item in find_evidence(golden["negative_cases"])
    }

    assert not positive & negative
    deferred = [n for n in golden["negative_cases"] if n["kind"] == "deferred_decision"]
    assert len(deferred) == 1
    assert "decision" in deferred[0]["must_not_yield"]


def test_deferring_the_reporting_module_is_kept_apart_from_approving_it() -> None:
    case = by_id("negative_cases")["negative-01"]
    deferral = case["explicit_deferral"]
    proposal_segments = {(e["source_id"], e["timestamp"]) for e in case["evidence"]}
    deferral_segments = {(e["source_id"], e["timestamp"]) for e in deferral["evidence"]}

    assert len(proposal_segments) == 3
    assert {source_id for source_id, _ in deferral_segments} == {SPRINT, CLIENT}
    assert not proposal_segments & deferral_segments
    wording = deferral["wording_must_include_one_of"]
    assert any(term in deferral["what"].lower() for term in wording)
    assert not any(term in case["forbidden_claim"].lower() for term in wording)


def test_digression_is_long_and_contains_no_label() -> None:
    golden = load_golden()
    span = golden["digression"]
    inside = [
        segment
        for timestamp, segment in load_segments(span["source_id"]).items()
        if span["from_timestamp"] <= timestamp <= span["to_timestamp"]
    ]
    inside_timestamps = {segment.timestamp for segment in inside}

    assert inside[-1].offset_seconds - inside[0].offset_seconds >= 90
    assert not any(
        item["source_id"] == span["source_id"] and item["timestamp"] in inside_timestamps
        for section in ("actions", "decisions", "risks", "borderline")
        for item in find_evidence(golden[section])
    )


def test_expected_ingestion_outcomes_match_the_fixtures() -> None:
    expected = load_golden()["expected_ingestion"]

    assert set(expected) == set(load_meetings())
    assert Counter(expected.values()) == {
        "accepted": 2,
        "refused_without_consent": 1,
        "rejected_as_malformed": 1,
    }
    for source_id, outcome in expected.items():
        assert load_meetings()[source_id]["consent"] is (outcome != "refused_without_consent")


# --- Questions and chat -----------------------------------------------------------


def test_five_questions_are_answerable_and_one_is_not() -> None:
    questions = load_golden()["questions"]
    answerable = [question for question in questions if question["answerable"]]
    unanswerable = [question for question in questions if not question["answerable"]]

    assert (len(answerable), len(unanswerable)) == (5, 1)
    assert all(question["evidence"] for question in answerable)
    assert unanswerable[0]["evidence"] == []
    for question in questions:
        sources = {item["source_id"] for item in question["evidence"]}
        assert question["cross_source"] is (len(sources) > 1)
    assert sum(question["cross_source"] for question in questions) >= 2


def test_twenty_chat_labels_come_from_both_project_channels_and_cover_all_classes() -> None:
    labels = load_golden()["chat_labels"]
    channels = Counter(messages_by_id()[item["message_id"]]["channel_id"] for item in labels)

    assert len({item["message_id"] for item in labels}) == len(labels) == 20
    assert Counter(item["label"] for item in labels) == {
        "decision": 4,
        "blocker": 4,
        "question": 4,
        "request": 4,
        "noise": 4,
    }
    assert set(channels) == {"harbor-delivery", "meridian-rollout"}


def test_chat_evidence_needed_by_questions_is_never_expected_to_be_noise() -> None:
    golden = load_golden()
    needed = {
        (item["message_id"], question["id"])
        for question in golden["questions"]
        for item in question["evidence"]
        if "message_id" in item
    }
    retained = golden["chat_evidence_retention"]["messages"]
    labels = {item["message_id"]: item["label"] for item in golden["chat_labels"]}

    assert {(m["message_id"], qa_id) for m in retained for qa_id in m["needed_by"]} == needed
    for message in retained:
        assert message["expected_label"] != "noise"
        assert labels.get(message["message_id"], message["expected_label"]) != "noise"


def test_direct_message_exclusion_lists_every_direct_message() -> None:
    exclusion = load_golden()["direct_message_exclusion"]
    direct = {
        message_id: message["text"]
        for message_id, message in messages_by_id().items()
        if channels_by_id()[message["channel_id"]]["channel_type"] == "direct_message"
    }

    assert set(exclusion["message_ids"]) == set(direct)
    for phrase in exclusion["leak_phrases"]:
        containing = {key for key, item in messages_by_id().items() if phrase in item["text"]}
        assert containing and containing <= set(direct), "phrase must identify a direct message"


# --- Digest -------------------------------------------------------------------------


def chat_is_in_scope(message_id: str, channel_id: str, run_at: datetime) -> bool:
    """Same channel, same local day and not after the digest run."""
    message = messages_by_id()[message_id]
    sent = datetime.fromisoformat(message["timestamp"]).astimezone(run_at.tzinfo)
    return message["channel_id"] == channel_id and sent.date() == run_at.date() and sent <= run_at


def test_digest_evidence_belongs_to_the_channel_and_day() -> None:
    digest = load_golden()["digest"]
    run_at = datetime.fromisoformat(digest["run_at"])
    channel_id = digest["channel_id"]
    actions = by_id("actions")

    assert {name: len(items) for name, items in digest["expected"].items()} == {
        "moved": 3,
        "needs_attention": 2,
        "to_decide": 1,
    }
    for item in find_evidence(digest["expected"]):
        if "message_id" in item:
            assert chat_is_in_scope(item["message_id"], channel_id, run_at)
        else:
            meeting = load_meetings()[item["source_id"]]
            started = datetime.fromisoformat(meeting["started_at"])
            assert meeting["channel_id"] == channel_id
            assert started.date() == run_at.date()
            assert started + timedelta(seconds=meeting["duration_seconds"]) <= run_at
    assert all(actions[key]["source_id"] == CLIENT for key in digest["also_eligible"]["moved"])
    assert all(
        chat_is_in_scope(key, channel_id, run_at) for key in digest["also_eligible"]["to_decide"]
    )


def test_digest_replay_uses_only_items_approved_before_the_cutoff() -> None:
    digest = load_golden()["digest"]
    known_ids = {**by_id("actions"), **by_id("decisions"), **by_id("risks")}

    for case in (digest, digest["sparse_case"]):
        run_at = datetime.fromisoformat(case["run_at"])
        approvals = case["simulated_approvals"]
        approved_at = datetime.fromisoformat(approvals["approved_at"])
        assert approved_at <= datetime.fromisoformat(case["approval_cutoff"]) <= run_at
        assert datetime.fromisoformat(case["source_event_cutoff"]) <= run_at
        assert set(approvals["golden_ids"]) <= set(known_ids)
        for message_id in approvals["message_ids"]:
            assert chat_is_in_scope(message_id, case["channel_id"], run_at)
            assert datetime.fromisoformat(messages_by_id()[message_id]["timestamp"]) <= approved_at

    approved = {*digest["simulated_approvals"]["golden_ids"]}
    approved |= {*digest["simulated_approvals"]["message_ids"]}
    items = [item for section in digest["expected"].values() for item in section]
    expected = {item.get("golden_id") or item["evidence"]["message_id"] for item in items}
    also_eligible = {key for keys in digest["also_eligible"].values() for key in keys}
    assert expected | also_eligible == approved


def test_sparse_digest_has_one_approved_item_and_leaves_out_the_pending_one() -> None:
    sparse = load_golden()["digest"]["sparse_case"]
    run_at = datetime.fromisoformat(sparse["run_at"])
    eligible = {key for keys in sparse["eligible"].values() for key in keys}

    assert eligible == set(sparse["simulated_approvals"]["message_ids"])
    assert len(eligible) == 1
    assert sparse["pending_message_ids"]
    for message_id in sparse["pending_message_ids"]:
        assert chat_is_in_scope(message_id, sparse["channel_id"], run_at), (
            "only approval excludes it"
        )
        assert message_id not in eligible


def test_digest_presents_decisions_as_decided_and_supports_the_leave_date() -> None:
    expected = load_golden()["digest"]["expected"]

    for item in expected["moved"]:
        assert item["status"] == "confirmed_decision"
        assert item["what"].startswith("Decided: ")
    risk = next(i for i in expected["needs_attention"] if i.get("golden_id") == "risk-02")
    assert "18th" in risk["what"]
    assert any("eighteenth" in item["quote"] for item in risk["supporting_evidence"])


def test_ineligible_digest_items_are_real_but_out_of_scope() -> None:
    digest = load_golden()["digest"]
    run_at = datetime.fromisoformat(digest["run_at"])

    for item in digest["ineligible"]:
        if "golden_id" in item:
            source_id = by_id("decisions")[item["golden_id"]]["source_id"]
            assert load_meetings()[source_id]["channel_id"] != digest["channel_id"]
        elif item["reason"] != "Noise":
            assert not chat_is_in_scope(item["message_id"], digest["channel_id"], run_at)


# --- Separation from the application --------------------------------------------------


def test_the_human_review_covers_exactly_these_labels() -> None:
    """If this fails, a label changed after the review: the owner has to review it again."""
    golden = load_golden()
    provenance = golden["provenance"]

    assert provenance["human_reviewed"] is True
    assert provenance["review_status"] == "reviewed_by_project_owner"
    assert provenance["reviewed_annotations_sha256"] == hash_annotations(golden)


@pytest.mark.parametrize("term", ["golden", *load_meetings(), load_chat()["source_id"]])
def test_application_code_never_refers_to_labels_or_fixture_ids(term: str) -> None:
    """Covers present and future code: services, prompts and the entry-point scripts."""
    files = [
        *(PROJECT_ROOT / "app").rglob("*.py"),
        *(PROJECT_ROOT / "prompts").rglob("*.md"),
        *PROJECT_ROOT.glob("*.py"),
    ]

    assert files
    assert [str(path) for path in files if term in path.read_text(encoding="utf-8").lower()] == []
