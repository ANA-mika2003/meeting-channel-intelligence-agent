"""The scorer itself: perfect predictions pass, and every kind of mistake is counted."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from app.adapters import LLMProviderError, parse_structured_response
from app.config import load_settings
from app.db import connect, initialize_database
from app.schemas import ModelAnswer, Passage, QuestionResponse, RankedSource, SearchResult
from evaluation import control, questions, rescore, run_eval, signals
from evaluation.databases import find_conflict
from evaluation.reporting import hash_annotations
from evaluation.scoring import (
    Metric,
    Prediction,
    check_quotes,
    find_invented_dates,
    find_mentions_of_deferred,
    is_fully_grounded,
    match,
    quotes_in,
    score,
    shared_words,
)
from seed import MEETINGS_FOLDER, seed_meetings
from tests.dataset import load_chat, load_golden, load_segments, messages_by_id
from tests.fakes import FakeLLMClient, SortingClient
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
        tuple(
            {"timestamp": e["timestamp"], "quote": e["quote"]}
            for e in [label.get("severity_evidence")]
            if e
        ),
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


DEFERRED = GOLDEN["negative_cases"][0]


@pytest.mark.parametrize(
    ("timestamp", "quote", "kind", "description"),
    [
        ("00:11:18", None, "decision", "Pull the reporting module into the sprint"),
        ("00:12:06", None, "decision", "Reporting module stays parked for now"),
        ("00:12:06", None, "decision", "Reporting waits until the pilot has real numbers"),
        ("00:12:06", None, "decision", "Approved: build the reporting module, no longer parked"),
        ("00:12:06", None, "action", "Build the parked reporting module"),
        ("00:11:33", "A simple version isn't huge.", "action", "Build a simple version"),
        ("00:11:18", "Hannah's director wants charts.", "action", "Build charts"),
    ],
)
def test_a_deferred_matter_may_not_be_recorded_in_any_wording(
    timestamp: str, quote: str | None, kind: str, description: str
) -> None:
    said = load_segments(SPRINT)[timestamp].text
    assert quote is None or quote in said
    recorded = predict(GOLDEN["decisions"][0], kind, 50, description=description)._replace(
        evidence=[{"timestamp": timestamp, "quote": quote or said}]
    )

    metric = measure([*perfect(), recorded])["Deferred items recorded"]

    assert metric.met is False
    assert metric.value.startswith("1 ")


def test_a_deferral_repeated_in_another_meeting_is_no_decision_either() -> None:
    repeated = DEFERRED["explicit_deferral"]["evidence"][1]
    label = {"what": "Reporting is parked", "evidence": repeated}

    metric = measure([*perfect(), predict(label, "decision", 50)])["Deferred items recorded"]

    assert metric.met is False


def test_items_worded_like_the_deferred_matter_are_listed_but_not_judged() -> None:
    elsewhere = predict(GOLDEN["decisions"][1], "decision", 50, description="Add reporting module")
    predictions = [*perfect(), elsewhere]

    assert [p.id for p in find_mentions_of_deferred(predictions, GOLDEN)] == ["P050"]
    assert measure(predictions)["Deferred items recorded"].met


def test_a_partial_quote_identifies_a_risk_but_does_not_ground_it() -> None:
    label = GOLDEN["risks"][1]
    partial = [{k: label["also_accepted"][0][k] for k in ("timestamp", "quote")}]
    predictions = perfect()
    predictions[-1] = predictions[-1]._replace(evidence=partial, severity_evidence=tuple(partial))

    metrics = measure(predictions)

    assert metrics["Risk identification recall"].value == "2 of 2"
    assert metrics["Fully grounded risk recall"].value == "1 of 2"
    assert metrics["Fully grounded risk recall"].met is False


@pytest.mark.parametrize(
    "change",
    [
        {"severity_evidence": ()},
        {"severity_evidence": ({"timestamp": "00:05:11", "quote": "there"},)},
        {"severity_evidence": ({"timestamp": "00:04:48", "quote": "there is no pilot"},)},
        {"evidence": [{"timestamp": "00:05:11", "quote": "He"}]},
        {"payload": {"description": "x", "severity": "low"}},
    ],
)
def test_a_risk_is_grounded_only_with_its_own_quote_and_severity(change: dict[str, Any]) -> None:
    label = GOLDEN["risks"][1]
    complete = predict(label, "risk")

    assert is_fully_grounded(complete, label)
    assert not is_fully_grounded(complete._replace(**change), label)


def test_a_better_grounded_repeat_counts() -> None:
    label = GOLDEN["risks"][1]
    vague = predict(label, "risk", 0)._replace(severity_evidence=())

    metrics = measure([vague, *perfect()])

    assert metrics["Fully grounded risk recall"].value == "2 of 2"
    assert metrics["Risk false positives"].value.startswith("1 of 3")


def test_the_annotation_hash_ignores_the_review_status_but_no_label() -> None:
    reviewed = GOLDEN | {"provenance": {"human_reviewed": "changed"}}
    relabelled = GOLDEN | {"risks": GOLDEN["risks"][:1]}

    assert hash_annotations(reviewed) == hash_annotations(GOLDEN)
    assert hash_annotations(relabelled) != hash_annotations(GOLDEN)


def test_saved_reports_are_rescored_without_being_changed(tmp_path: Path) -> None:
    names = ["extraction_baseline", "extraction_helium"]
    originals = {name: (run_eval.RESULTS_FOLDER / f"{name}.json").read_bytes() for name in names}
    for name, content in originals.items():
        (tmp_path / f"{name}.json").write_bytes(content)

    assert rescore.main(names, tmp_path) == 0

    assert {name: (tmp_path / f"{name}.json").read_bytes() for name in names} == originals
    report = json.loads((tmp_path / "extraction_rescored.json").read_text(encoding="utf-8"))
    flash, helium = ({m["name"]: m for m in run["metrics"]} for run in report["runs"])
    for metrics, grounded in ((flash, "0 of 2"), (helium, "1 of 2")):
        assert metrics["Risk identification recall"]["value"] == "1 of 2"
        assert metrics["Fully grounded risk recall"]["value"] == grounded
        assert not any(metric["met"] for metric in metrics.values()), "both runs are incomplete"
    markdown = (tmp_path / "extraction_rescored.md").read_text(encoding="utf-8")
    assert markdown.count("**incomplete**") == 2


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
    assert not any(metric["met"] for metric in report["metrics"]), "incomplete meets no target"
    assert "INCOMPLETE" in capsys.readouterr().out
    assert "**Incomplete:**" in (tmp_path / "results/extraction_test.md").read_text("utf-8")


# --- Questions ------------------------------------------------------------------------------------

CASES = questions.load_cases(GOLDEN["questions"])
CHAT = load_chat()["source_id"]


def respond(case: questions.Case, status: str, cite: bool = True) -> QuestionResponse:
    """An answer that cites all required evidence of a question, or none."""
    citations = [
        {
            "basis": "discussion",
            "source_id": source_id,
            "source_title": "x",
            "segment_id": "x",
            "timestamp": "x" if source_id == CHAT else place,
            "message_id": place if source_id == CHAT else None,
            "spoken_at": "x",
            "speaker": "x",
            "quote": questions.load_texts(source_id)[place],
            "approved_record": None,
            "record_excerpt": None,
        }
        for source_id, place in (case.required if cite else [])
    ]
    return QuestionResponse(
        status=status,
        answer=None,
        claims=[{"text": "x", "citations": citations}] if citations else [],
        sources=[],
        passages=[],
    )


def perfect_answers() -> dict[str, QuestionResponse]:
    return {
        case.id: respond(case, "answered" if case.answerable else "not_found") for case in CASES
    }


def values(metrics: list[Metric]) -> dict[str, tuple[str, bool | None]]:
    return {metric.name: (metric.value, metric.met) for metric in metrics}


def test_perfect_answers_meet_every_target() -> None:
    metrics = questions.score_answers(CASES, perfect_answers())

    assert all(metric.met for metric in metrics)
    result = values(metrics)
    assert result["Citations that are not literal source text"] == ("0 (of 8 citations)", True)
    assert result["Required passages cited"] == ("8 of 8 passages", True)
    assert result["Cross-source questions, all passages cited"] == ("3 of 3 questions", True)


def test_giving_up_on_an_answerable_question_is_a_failure() -> None:
    answers = perfect_answers()
    answers["qa-05"] = respond(CASES[4], "not_found", cite=False)

    result = values(questions.score_answers(CASES, answers))

    assert result["Wrongly reported as not found"] == ("1 of 5", False)
    assert result["Required passages cited"] == ("7 of 8 passages", False)


def test_another_message_of_the_same_chat_is_not_the_expected_source() -> None:
    answers = perfect_answers()
    answers["qa-02"].claims[0].citations[1].message_id = "mr-0001"

    result = values(questions.score_answers(CASES, answers))

    assert result["Cross-source questions, all sources cited"] == ("2 of 3 questions", False)
    assert result["Citations that are not literal source text"][1] is False


def test_failures_are_neither_abstentions_nor_left_out() -> None:
    answers = {case.id: respond(case, "failed", cite=False) for case in CASES}

    result = values(questions.score_answers(CASES, answers))

    assert result["Technical failures"] == ("6 of 6 questions", False)
    assert result["Unanswerable questions reported as not found"] == ("0 of 1", False)
    assert result["Wrongly reported as not found"] == ("0 of 5", False)
    assert result["Required passages cited"][1] is False
    assert result["Citations that are not literal source text"] == ("0 (of 0 citations)", False)


def test_an_altered_quote_in_an_answer_is_counted() -> None:
    answers = perfect_answers()
    citation = answers["qa-01"].claims[0].citations[0]
    citation.quote = citation.quote.replace("Leeds", "Lyon")

    result = values(questions.score_answers(CASES, answers))

    assert result["Citations that are not literal source text"] == ("1 (of 8 citations)", False)


def run_suite(
    monkeypatch: pytest.MonkeyPatch, folder: Path, suite: str, database: str = "eval.db"
) -> tuple[int, dict[str, Any], str]:
    """Run the command. Returns its exit code and both reports."""
    monkeypatch.setattr(run_eval, "RESULTS_FOLDER", folder)
    arguments = ["run_eval", "--name", "x", "--suite", suite, "--database"]
    monkeypatch.setattr("sys.argv", [*arguments, str(folder / database)])
    code = run_eval.main()
    report = json.loads((folder / f"{suite}_x.json").read_text(encoding="utf-8"))
    return code, report, (folder / f"{suite}_x.md").read_text(encoding="utf-8")


def test_retrieval_covers_the_evidence_of_all_answerable_questions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_: object) -> None:
        raise AssertionError("the retrieval suite must not use a model")

    monkeypatch.setattr(questions, "create_llm_client", forbidden)

    code, report, text = run_suite(monkeypatch, tmp_path, "retrieval")

    assert code == 0
    metrics = {metric["name"]: metric for metric in report["metrics"]}
    assert metrics["Required passages retrieved"]["value"] == "8 of 8 passages"
    assert metrics["Cross-source questions, all passages retrieved"]["met"] is True
    assert "This is not a measurement of M9" in text
    assert "none, every message kept" in report["setup"]["chat classified by"]


def test_source_and_passage_ranks_are_independent() -> None:
    def passage(rank: int, source_id: str, time: str) -> Passage:
        origin = {"source_title": "x", "segment_id": "x", "spoken_at": "x", "speaker": "x"}
        kind = {"rank": rank, "score": 0, "record_type": "segment", "text": "x"}
        return Passage(source_id=source_id, timestamp=time, **origin, **kind)

    # The expected passage is only the fifth, but its meeting is the second distinct source.
    [case] = [case for case in CASES if case.id == "qa-01"]
    [(meeting, time)] = case.required
    passages = [passage(n, CHAT, f"00:00:0{n}") for n in range(1, 5)] + [passage(5, meeting, time)]
    found = [RankedSource(rank=n, source_id=s, title="x") for n, s in ((1, CHAT), (2, meeting))]
    results = {case.id: SearchResult(sources=found, passages=passages)}

    result = values(questions.score_retrieval([case], results))

    assert result["Correct source ID in the top 3 distinct source IDs"] == (
        "1 of 1 questions",
        True,
    )
    assert result["Required passages in the top 3 passages"][0] == "0 of 1 passages"


class WholeModel(SortingClient):
    """Classifies messages with a function, and answers every question with "not found"."""

    def generate_structured(self, prompt: str, response_schema: type) -> Any:
        if response_schema is ModelAnswer:
            return ModelAnswer(claims=[])
        return super().generate_structured(prompt, response_schema)


def use_model(monkeypatch: pytest.MonkeyPatch, client: SortingClient) -> None:
    for module in (questions, signals):
        monkeypatch.setattr(module, "load_settings", lambda *_, **__: load_settings({}, None))
        monkeypatch.setattr(module, "create_llm_client", lambda _: client)


def test_evidence_lost_as_noise_counts_against_the_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = WholeModel(lambda _: "noise")
    use_model(monkeypatch, client)

    code, report, text = run_suite(monkeypatch, tmp_path, "qa")

    assert code == 0, "complete, but bad"
    metrics = {metric["name"]: metric for metric in report["metrics"]}
    assert metrics["Required passages retrieved"]["value"] == "5 of 8 passages"
    assert metrics["Wrongly reported as not found"]["value"] == "5 of 5"
    assert "0 chat messages" in text
    # The same database again: the questions are asked, but nothing is classified twice.
    calls = len(client.prompts)
    run_suite(monkeypatch, tmp_path, "qa")
    assert len(client.prompts) == calls


def test_the_answer_suite_needs_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(questions, "load_settings", lambda: load_settings({}, None))

    assert questions.measure_questions("x", "qa", tmp_path / "eval.db", tmp_path) == 2

    assert "NOT EXECUTED" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


# --- Chat classification --------------------------------------------------------------------------

LABELS = {label["message_id"]: label["label"] for label in GOLDEN["chat_labels"]}
TEXTS = {name: message["text"] for name, message in messages_by_id().items()}
ID_BY_TEXT = {text: name for name, text in TEXTS.items()}


def as_labelled(line: dict[str, Any]) -> str:
    """The expected class for a labelled message. Evidence for a question is a decision."""
    name = ID_BY_TEXT[line["text"]]
    return LABELS.get(name, "decision" if name in ("mr-0030", "mr-0034") else "noise")


def test_perfect_labels_meet_the_target() -> None:
    metrics, matrix = signals.score_labels(LABELS, GOLDEN["chat_labels"])

    result = values(metrics)
    assert result["Precision (mean of the five classes)"] == ("1.00", True)
    assert result["Correct labels"][0] == "1.00 (20 of 20)"
    assert sum(matrix.values()) == 20
    assert all(true == guess for true, guess in matrix)


def test_a_class_that_is_never_predicted_counts_as_zero() -> None:
    guesses = {**LABELS} | {name: "request" for name, v in LABELS.items() if v == "question"}

    metrics, matrix = signals.score_labels(guesses, GOLDEN["chat_labels"])

    count = sum(label == "question" for label in LABELS.values())
    requests = sum(label == "request" for label in LABELS.values())
    expected = (3 + requests / (requests + count)) / 5
    result = values(metrics)
    assert result["Precision (mean of the five classes)"][0] == f"{expected:.2f}"
    assert result["Class question"][0].startswith("precision n/a (0 cases), recall 0.00")
    assert matrix["question", "request"] == count


def test_a_message_without_a_class_is_a_miss_and_blocks_the_target() -> None:
    guesses = {name: label for name, label in LABELS.items() if name != "hd-0017"}

    metrics, matrix = signals.score_labels(guesses, GOLDEN["chat_labels"])

    result = values(metrics)
    assert result["Precision (mean of the five classes)"] == ("1.00", False)
    assert result["Labelled messages without a valid class"] == ("1", False)
    assert "recall 1.00" not in result["Class blocker"][0]
    assert matrix["blocker", "none"] == 1


def test_the_chat_suite_measures_the_real_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = SortingClient(as_labelled)
    use_model(monkeypatch, client)

    code, report, text = run_suite(monkeypatch, tmp_path, "chat")

    assert code == 0
    metrics = {metric["name"]: metric for metric in report["metrics"]}
    assert metrics["Precision (mean of the five classes)"]["value"] == "1.00"
    assert metrics["Evidence for questions that was kept"]["value"] == "3 of 3"
    assert metrics["Direct-message leakage"]["met"] is True
    assert len(report["predictions"]) == 92
    assert not {"dm-0001", "dm-0002"} & set(report["predictions"])
    assert report["setup"]["model_calls"] == len(client.prompts) == 2
    assert "| decision | 4 | 0 | 0 | 0 | 0 | 0 |" in text


def test_a_chat_run_with_a_failed_batch_is_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = SortingClient(as_labelled, LLMProviderError("unavailable"))
    use_model(monkeypatch, client)

    code, report, text = run_suite(monkeypatch, tmp_path, "chat")

    assert (code, report["complete"]) == (1, False)
    metrics = {metric["name"]: metric for metric in report["metrics"]}
    assert metrics["Precision (mean of the five classes)"]["met"] is False
    assert "**Incomplete:**" in text
    # Continuing asks only for the failed batch.
    code, report, _ = run_suite(monkeypatch, tmp_path, "chat")
    assert (code, report["complete"], len(client.prompts)) == (0, True, 3)


def test_the_leak_check_finds_planted_direct_messages(tmp_path: Path) -> None:
    path = tmp_path / "leak.db"
    initialize_database(path)
    exclusion = GOLDEN["direct_message_exclusion"]
    phrase = exclusion["leak_phrases"][0]

    assert signals.find_leaks(path, ["harmless"], exclusion)[0] == []
    assert signals.find_leaks(path, [f"... {phrase.upper()} ..."], exclusion)[0] == [phrase]
    with connect(path) as connection:
        connection.execute(
            "INSERT INTO ingestion_attempts VALUES (1, 'now', 'x', 'refused', 'dm-0002')"
        )
    leaks, metric = signals.find_leaks(path, [], exclusion)
    assert (leaks, metric.met) == (["dm-0002"], False)


# --- Independent control cases --------------------------------------------------------------------


def play_control(monkeypatch: pytest.MonkeyPatch, folder: Path, *extra: tuple[str, int]) -> Any:
    """Run the control suite with right answers, plus ``extra`` actions quoting whole lines."""
    lines = (control.CONTROL_FOLDER / "meetings/control-library-1.txt").read_text(encoding="utf-8")
    texts = [line.split(": ", 1)[1] for line in lines.splitlines()]

    def item(description: str, line: int, **more: Any) -> dict[str, Any]:
        quoted = {"segment": line, "quote": texts[line - 1]}
        return {"description": description, "evidence": quoted, "confidence": "high"} | more

    open_work = {"standing": "confirmed", "owner": None, "deadline": None}
    found = answer(
        actions=[
            item("Renew the fire certificate", 3, **open_work),
            item("Destroy the old membership cards", 6, **open_work),
            item("Order the shelves", 10, **open_work),
            item("Order the lamps", 11, **open_work),
            *(item(description, line, **open_work) for description, line in extra),
        ],
        decisions=[
            item("Close on 15 February", 19, standing="confirmed", rationale=None, alternatives=[])
        ],
        risks=[
            item(
                "The books stay downstairs without a lift",
                14,
                affected_area="Move",
                severity="high",
                severity_reason="The opening is off",
                severity_evidence={"segment": 14, "quote": texts[13]},
                owner=None,
            )
        ],
    )

    class Player:
        """Extracts from the script, and answers by quoting the lines that the questions need."""

        def generate_structured(self, prompt: str, schema: type) -> Any:
            if schema is not ModelAnswer:
                return parse_structured_response(found, schema)
            shown = [json.loads(x) for x in prompt.splitlines() if x.startswith('{"passage"')]
            wanted = ["we close to", "I told all"] if "neighbours been" in prompt else ["the lamps"]
            claims = [
                {"text": p["text"], "citations": [{"passage": p["passage"], "quote": p["text"]}]}
                for p in shown
                if any(words in p["text"] for words in wanted)
            ]
            return schema.model_validate({"claims": claims})

    monkeypatch.setenv("GEMINI_API_KEY", "scripted-model-needs-no-key")
    monkeypatch.setattr(control, "create_llm_client", lambda _: Player())
    return run_suite(monkeypatch, folder, "control")


def test_right_answers_pass_every_control_case(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    code, report, _ = play_control(monkeypatch, tmp_path)

    assert code == 0
    assert {m["name"]: m["met"] for m in report["metrics"] if not m["met"]} == {}
    assert len(report["metrics"]) == 7


def test_control_cases_notice_a_suggestion_that_became_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, report, _ = play_control(monkeypatch, tmp_path, ("Plan a puppet show", 8))

    failed = {m["name"]: m["value"] for m in report["metrics"] if not m["met"]}
    assert failed == {
        "Suggestions, deferrals and finished work proposed": "1 of 5 00:01:10 (suggestion)"
    }


@pytest.mark.parametrize("suite", run_eval.SUITES)
def test_no_suite_may_use_the_database_of_the_application(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, suite: str
) -> None:
    """Some suites store simulated records and approvals."""
    path = tmp_path / "app.db"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    arguments = ["run_eval", "--name", "x", "--suite", suite, "--database"]
    monkeypatch.setattr(sys, "argv", [*arguments, str(tmp_path / "sub" / ".." / "app.db")])

    assert run_eval.main() == 2
    assert not path.exists()


def test_extraction_can_continue_in_a_database_that_also_holds_a_chat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """All suites may share a database. Extraction then leaves the chat and its signals alone."""
    monkeypatch.setenv("GEMINI_API_KEY", "scripted-model-needs-no-key")
    sorter = SortingClient(lambda _: "question")
    monkeypatch.setattr(signals, "create_llm_client", lambda _: sorter)
    assert run_suite(monkeypatch, tmp_path, "chat")[0] == 0
    empty = json.dumps({"actions": [], "decisions": [], "risks": []})
    extractor = FakeLLMClient(*[empty] * 7)
    monkeypatch.setattr(run_eval, "create_llm_client", lambda _: extractor)

    code, report, _ = run_suite(monkeypatch, tmp_path, "extraction")

    assert code == 0
    assert {run["source_id"][:4] for run in report["runs"]} == {"mtg-"}
    assert report["proposals"] == []
    assert report["usage"]["model_calls"] == len(extractor.prompts) == 7


# --- One database, one kind of record -------------------------------------------------------------


def refuse_model(*_: object) -> None:
    raise AssertionError("a refused run must not use a model")


@pytest.mark.parametrize("suite", ["extraction", "chat", "retrieval", "qa"])
def test_the_database_of_a_control_run_is_refused_for_the_sample_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture, suite: str
) -> None:
    """The extraction suite used to crash here, and a search would find the control meetings."""
    assert play_control(monkeypatch, tmp_path)[0] == 0
    before = (tmp_path / "eval.db").read_bytes()
    for module in (run_eval, questions, signals):
        monkeypatch.setattr(module, "create_llm_client", refuse_model)

    arguments = ["run_eval", "--name", "x", "--suite", suite, "--database"]
    monkeypatch.setattr(sys, "argv", [*arguments, str(tmp_path / "eval.db")])

    assert run_eval.main() == 2
    assert "control-library-1" in capsys.readouterr().out
    assert not (tmp_path / f"{suite}_x.json").exists()
    assert (tmp_path / "eval.db").read_bytes() == before


def test_a_control_run_is_refused_in_a_database_with_sample_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seed_meetings(tmp_path / "eval.db", MEETINGS_FOLDER)

    assert find_conflict(tmp_path / "eval.db", "control") is not None
    assert find_conflict(tmp_path / "eval.db", "extraction") is None
    assert find_conflict(tmp_path / "missing.db", "control") is None


def test_simulated_records_are_never_scored_as_those_of_a_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run_suite(monkeypatch, tmp_path, "retrieval", "search.db")
    run_suite(monkeypatch, tmp_path, "digest", "digest.db")

    for suite in ("extraction", "chat", "qa"):
        for database in ("search.db", "digest.db"):
            assert "simulated" in (find_conflict(tmp_path / database, suite) or "")
    assert find_conflict(tmp_path / "search.db", "retrieval") is None, "it may be repeated"
    assert find_conflict(tmp_path / "digest.db", "retrieval") is not None


def test_a_file_that_is_no_database_is_refused(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("not a database, but longer than its header" * 9, "utf-8")

    assert "not a database" in (find_conflict(tmp_path / "notes.txt", "extraction") or "")


def test_an_interrupted_control_run_says_so_and_can_be_continued(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    class Overloaded:
        def generate_structured(self, *_: object) -> None:
            raise LLMProviderError("HTTP 503")

    monkeypatch.setenv("GEMINI_API_KEY", "scripted-model-needs-no-key")
    monkeypatch.setattr(control, "create_llm_client", lambda _: Overloaded())

    code, report, text = run_suite(monkeypatch, tmp_path, "control")

    assert (code, report["complete"]) == (1, False)
    assert "**Incomplete:**" in text
    assert not any(metric["met"] for metric in report["metrics"])
    assert "Continue later with: --suite control" in capsys.readouterr().out

    code, report, text = play_control(monkeypatch, tmp_path)
    assert (code, report["complete"]) == (0, True)
    assert "Incomplete" not in text
