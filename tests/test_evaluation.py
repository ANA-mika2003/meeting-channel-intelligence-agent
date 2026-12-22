"""The scorer itself: perfect predictions pass, and every kind of mistake is counted."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.config import load_settings
from app.schemas import QuestionResponse
from evaluation import questions, run_eval
from evaluation.scoring import (
    Metric,
    Prediction,
    check_quotes,
    find_invented_dates,
    match,
    quotes_in,
    score,
    shared_words,
)
from tests.dataset import load_golden, load_segments
from tests.test_extraction import ScriptedClient, answer

GOLDEN = load_golden()
SPRINT = GOLDEN["actions"][0]["source_id"]


def predict(label: dict[str, Any], kind: str, number: int = 1, **changes: Any) -> Prediction:
    """A prediction that agrees with a label, except for ``changes`` to its payload."""
    payload = {
        "description": label["what"],
        "owner": label.get("owner"),
        "due_date": label.get("due_date"),
        "severity": label.get("severity"),
        "open_questions": label.get("open_questions", []),
        "confidence": "high",
    }
    main = label["evidence"]
    return Prediction(
        f"P{number:03}",
        kind,
        main["source_id"],
        payload | changes,
        [{"timestamp": main["timestamp"], "quote": main["quote"]}],
    )


def perfect() -> list[Prediction]:
    labels = [
        (kind, label) for kind in ("action", "decision", "risk") for label in GOLDEN[kind + "s"]
    ]
    return [predict(label, kind, n) for n, (kind, label) in enumerate(labels, start=1)]


def measure(predictions: list[Prediction]) -> dict[str, Metric]:
    return {metric.name: metric for metric in score(predictions, GOLDEN)[0]}


def test_perfect_predictions_meet_every_target() -> None:
    metrics = measure(perfect())

    assert {name for name, metric in metrics.items() if metric.met is False} == set()
    assert metrics["Action recall"].value == "1.00 (14 of 14)"
    assert metrics["Action false positives"].value.startswith("0 of 14")
    assert metrics["Open questions as expected"].value == "1.00 (14 of 14)"


def test_no_predictions_meet_no_target() -> None:
    metrics = measure([])

    assert not any(metric.met for metric in metrics.values())
    assert metrics["Named-owner accuracy"].value == "n/a (0 cases)"
    assert metrics["Invented dates"].value == "0 (of 0 dated actions)"


def test_wrong_owner_and_date_lower_accuracy_but_not_recall() -> None:
    label = GOLDEN["actions"][0]
    predictions = perfect()
    predictions[0] = predict(label, "action", owner="Priya Nair", due_date="2026-12-11")

    metrics = measure(predictions)

    assert metrics["Action recall"].value == "1.00 (14 of 14)"
    assert metrics["Named-owner accuracy"].value == "0.92 (11 of 12)"
    assert metrics["Date accuracy"].value == "0.90 (9 of 10)"
    assert metrics["Invented dates"].met, "a wrong date is not an invented one"


def test_a_guessed_owner_or_date_is_counted() -> None:
    predictions = perfect()
    predictions[3] = predict(
        GOLDEN["actions"][3], "action", 4, owner="Rohan Kulkarni", due_date="2026-12-18"
    )

    metrics = measure(predictions)

    assert metrics["Ownerless actions found as UNSPECIFIED"].value == "1 of 2"
    assert metrics["Invented dates"].value.startswith("1 ")
    assert metrics["Invented dates"].met is False


def recap(label: dict[str, Any], number: int, **changes: Any) -> Prediction:
    where = label["also_accepted"][0]
    prediction = predict(label, "action", number, **changes)
    return prediction._replace(
        evidence=[{"timestamp": where["timestamp"], "quote": where["quote"]}]
    )


def test_recap_items_are_told_apart_by_topic_and_not_by_owner() -> None:
    labels = [a for a in GOLDEN["actions"] if a["source_id"] == SPRINT and "identity_terms" in a]
    predictions = [recap(label, n, owner="Nobody") for n, label in enumerate(labels, start=1)]

    matching = match(predictions, GOLDEN["actions"])

    assert {key: p.payload["description"] for key, p in matching.pairs.items()} == {
        label["id"]: label["what"] for label in labels
    }
    vague = recap(labels[0], 9, description="Do the thing from the list")
    assert match([vague], GOLDEN["actions"]).pairs == {}


def test_a_repeat_is_a_false_positive_and_never_raises_recall() -> None:
    label = GOLDEN["actions"][0]
    dated = predict(label, "action", 1)

    matching = match([dated, recap(label, 2)], GOLDEN["actions"])

    assert list(matching.pairs) == [label["id"]]
    assert [(p.id, repeated["id"]) for p, repeated in matching.duplicates] == [
        ("P002", label["id"])
    ]
    assert [p.id for p in matching.false_positives] == ["P002"]
    assert find_invented_dates(matching, GOLDEN["actions"]) == []


def test_an_unrelated_dated_action_is_a_false_positive_with_an_invented_date() -> None:
    extra = predict(GOLDEN["actions"][0], "action", 99)._replace(
        evidence=[{"timestamp": "00:07:18", "quote": "She's mostly fur."}]
    )

    metrics = measure([*perfect(), extra])

    assert metrics["Action false positives"].value.startswith("1 of 15")
    assert metrics["Invented dates"].met is False
    assert metrics["Other negative cases violated"].met is False, "it cites the digression"


@pytest.mark.parametrize(
    ("place", "description", "allowed"),
    [
        ("evidence", "Pull the reporting module into the sprint", False),
        (
            "evidence",
            "Reporting module is postponed",
            False,
        ),  # cites the proposal, not the deferral
        ("deferral", "Build the reporting module", False),
        ("deferral", "Reporting module stays parked for now", True),
    ],
)
def test_only_an_explicit_deferral_may_mention_the_deferred_proposal(
    place: str, description: str, allowed: bool
) -> None:
    case = GOLDEN["negative_cases"][0]
    source = case["evidence"] if place == "evidence" else case["explicit_deferral"]["evidence"]
    label = {"what": description, "evidence": source[0]}

    metric = measure([*perfect(), predict(label, "decision", 50)])["Deferred proposal approved"]

    assert metric.met is allowed


def test_a_borderline_finding_is_listed_separately() -> None:
    borderline = GOLDEN["borderline"][0]
    extra = predict(borderline | {"evidence": borderline["evidence"][0]}, "decision", 60)

    _, matchings, _ = score([*perfect(), extra], GOLDEN)

    assert [p.id for p in matchings["decision"].borderline] == ["P060"]
    assert matchings["decision"].false_positives == []


def test_quote_overlap_uses_the_shorter_quote() -> None:
    assert shared_words("by Friday", "I'll send the list by Friday.") == 1.0
    assert shared_words("one two three four", "one five six seven") == 0.25
    assert shared_words("", "anything") == 0.0


def test_quote_checks_catch_every_fabricated_probe() -> None:
    for probe in GOLDEN["fabricated_evidence"]:
        texts = {time: s.text for time, s in load_segments(probe["source_id"]).items()}
        result = check_quotes([(probe["timestamp"], probe["quote"])], texts)
        assert result.wrong_segment + result.not_found == 1, probe["id"]
        assert (result.wrong_segment == 1) is (probe["kind"] == "wrong_timestamp")


def test_raw_answers_are_searched_for_quotes_at_any_depth() -> None:
    raw = {"actions": [{"evidence": {"segment": 3, "quote": "a"}, "owner": None}], "risks": []}

    assert list(quotes_in(raw)) == [(3, "a")]


def test_the_runner_scores_the_real_pipeline_and_reports_failures_honestly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    label = GOLDEN["actions"][0]
    found = {
        "description": label["what"],
        "standing": "confirmed",
        "evidence": {"segment": 16, "quote": "never said"},
        "owner": None,
        "deadline": None,
        "confidence": "high",
    }
    # One fabricated quote, then answers that the schema rejects until every attempt is used up.
    client = ScriptedClient(answer(actions=[found]), *["not json"] * 60)
    settings = load_settings(environ={}, env_file=None)
    monkeypatch.setattr(run_eval, "load_settings", lambda: settings)
    monkeypatch.setattr(run_eval, "create_llm_client", lambda _: client)
    monkeypatch.setattr(run_eval, "RESULTS_FOLDER", tmp_path / "results")
    monkeypatch.setattr(
        "sys.argv", ["run_eval", "--name", "test", "--database", str(tmp_path / "eval.db")]
    )

    assert run_eval.main() == 1

    report = json.loads((tmp_path / "results/extraction_test.json").read_text(encoding="utf-8"))
    metrics = {metric["name"]: metric for metric in report["metrics"]}
    assert report["complete"] is False
    assert metrics["Action recall"]["value"] == "0.00 (0 of 14)"
    assert metrics["Invalid quotes in raw model output"]["value"].startswith("1 (of 1 quotes")
    assert metrics["Fabricated quotes in stored proposals"]["met"] is False, "0 of 0 proves nothing"
    assert "INCOMPLETE" in capsys.readouterr().out
    assert "**Incomplete:**" in (tmp_path / "results/extraction_test.md").read_text("utf-8")


# --- Questions ------------------------------------------------------------------------------------

MEETINGS = {"mtg-2026-12-07-sprint-planning", "mtg-2026-12-09-client-status"}
CASES = questions.load_cases(GOLDEN["questions"], MEETINGS)


def respond(case: questions.Case, status: str, cite: bool = True) -> QuestionResponse:
    """An answer that cites all stored evidence of a question, or none."""
    citations = [
        {
            "basis": "discussion",
            "source_id": source_id,
            "source_title": "x",
            "segment_id": "x",
            "timestamp": time,
            "spoken_at": "x",
            "speaker": "x",
            "quote": load_segments(source_id)[time].text,
            "approved_record": None,
            "record_excerpt": None,
        }
        for source_id, time in (case.stored if cite else [])
    ]
    return QuestionResponse(
        status=status,
        answer=None,
        claims=[{"text": "x", "citations": citations}] if citations else [],
        sources=[],
        passages=[],
    )


def values(metrics: list[Metric]) -> dict[str, tuple[str, bool | None]]:
    return {metric.name: (metric.value, metric.met) for metric in metrics}


def test_questions_that_need_chat_are_told_apart() -> None:
    assert {case.id for case in CASES if case.complete} == {"qa-01", "qa-03"}
    assert {case.id for case in CASES if case.missing} == {"qa-02", "qa-04", "qa-05"}
    assert [case.id for case in CASES if not case.answerable] == ["qa-06"]


def test_perfect_answers_without_chat_do_not_meet_the_full_targets() -> None:
    answers = {case.id: respond(case, "answered" if case.stored else "not_found") for case in CASES}

    result = values(questions.score_answers(CASES, answers))

    assert result["Technical failures"] == ("0 of 6 questions", True)
    assert result["Unanswerable questions reported as not found"] == ("1 of 1", True)
    assert result["Wrongly reported as not found"][1] is None
    assert result["Citations that are not literal source text"] == ("0 (of 5 citations)", True)
    assert result["Required passages cited"] == (
        "5 of 5 evaluable passages; 3 of 8 not evaluable without chat",
        None,
    )
    assert result["Cross-source questions, all passages cited"][0].startswith("1 of 1 evaluable")


def test_failures_are_neither_abstentions_nor_left_out() -> None:
    answers = {case.id: respond(case, "failed", cite=False) for case in CASES}

    result = values(questions.score_answers(CASES, answers))

    assert result["Technical failures"] == ("6 of 6 questions", False)
    assert result["Unanswerable questions reported as not found"] == ("0 of 1", False)
    assert result["Required passages cited"][1] is False
    assert result["Citations that are not literal source text"] == ("0 (of 0 citations)", False)


def test_an_altered_quote_in_an_answer_is_counted() -> None:
    answers = {case.id: respond(case, "answered") for case in CASES}
    citation = answers["qa-01"].claims[0].citations[0]
    citation.quote = citation.quote.replace("Leeds", "Lyon")

    result = values(questions.score_answers(CASES, answers))

    assert result["Citations that are not literal source text"] == ("1 (of 5 citations)", False)


def test_the_retrieval_suite_runs_without_a_model_and_admits_what_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden(*_: object) -> None:
        raise AssertionError("the retrieval suite must not use a model")

    monkeypatch.setattr(questions, "create_llm_client", forbidden)
    monkeypatch.setattr(run_eval, "RESULTS_FOLDER", tmp_path)
    arguments = ["run_eval", "--name", "x", "--suite", "retrieval", "--database"]
    monkeypatch.setattr("sys.argv", [*arguments, str(tmp_path / "eval.db")])

    assert run_eval.main() == 1, "incomplete without chat"

    report = json.loads((tmp_path / "retrieval_x.json").read_text(encoding="utf-8"))
    assert report["complete"] is False
    assert all(metric["met"] is not True for metric in report["metrics"])
    text = (tmp_path / "retrieval_x.md").read_text(encoding="utf-8")
    assert "This is not the full M8 evaluation" in text
    assert "hd-0024 in chat-2026-12-11-harbor-workspace: not evaluable" in text
    assert "PASS" not in capsys.readouterr().out


def test_the_answer_suite_needs_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(questions, "load_settings", lambda: load_settings({}, None))

    assert questions.measure_questions("x", "qa", tmp_path / "eval.db", tmp_path) == 2

    assert "NOT EXECUTED" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []
