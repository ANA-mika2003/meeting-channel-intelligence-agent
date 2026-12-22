"""The digest evaluation: it passes the golden cases, and it notices when a rule is broken."""

import json
import shutil
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from app import digest as rules
from evaluation import digest as evaluation
from evaluation import run_eval
from evaluation.digest import (
    approve_as_simulated,
    approved_labels,
    ineligible_ids,
    replay,
    score_digests,
    settings_for,
    store_everything,
)
from tests.dataset import load_golden
from tests.test_proposals import rows

GOLDEN = load_golden()["digest"]
SPARSE = GOLDEN["sparse_case"]
CHANNEL = "coalesce(m.channel_id, source.channel_id) = :channel_id"
APPROVED = "p.status = 'approved'"


@pytest.fixture(scope="module")
def prepared(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[int, str]]:
    """A database with all sources and the golden labels as pending proposals."""
    path = tmp_path_factory.mktemp("replay") / "prepared.db"
    return path, store_everything(path, settings_for(path, GOLDEN, GOLDEN["timezone"]))


def copy_and_approve(
    prepared: tuple[Path, dict[int, str]], target: Path, labels: set[str], at: str
) -> tuple[Any, dict[int, str]]:
    source, ids = prepared
    shutil.copy(source, target)
    approve_as_simulated(target, ids, labels, at)
    return settings_for(target, GOLDEN, GOLDEN["timezone"]), ids


def failed_metrics(prepared: tuple[Path, dict[int, str]], folder: Path) -> set[str]:
    """Score all three replays and return the names of the missed targets."""
    at = GOLDEN["simulated_approvals"]["approved_at"]
    labels = approved_labels(GOLDEN) | approved_labels(SPARSE)
    settings, ids = copy_and_approve(prepared, folder / "main.db", labels, at)
    only_bad, _ = copy_and_approve(prepared, folder / "bad.db", ineligible_ids(GOLDEN), at)
    full, sparse = replay(GOLDEN, settings, ids), replay(SPARSE, settings, ids)
    metrics = score_digests(GOLDEN, full, sparse, replay(GOLDEN, only_bad, ids), True)
    return {metric.name for metric in metrics if metric.met is False}


def test_the_suite_passes_the_golden_cases_without_a_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse(*_: Any) -> None:
        raise AssertionError("the digest suite must not use a model")

    monkeypatch.setattr("app.adapters.create_llm_client", refuse)
    monkeypatch.setattr(run_eval, "RESULTS_FOLDER", tmp_path)
    arguments = ["run_eval", "--name", "x", "--suite", "digest", "--database"]
    monkeypatch.setattr(sys, "argv", [*arguments, str(tmp_path / "eval.db")])

    assert run_eval.main() == 0

    report = json.loads((tmp_path / "digest_x.json").read_text(encoding="utf-8"))
    text = (tmp_path / "digest_x.md").read_text(encoding="utf-8")
    assert all(metric["met"] for metric in report["metrics"])
    assert "**Simulated input:**" in text
    assert run_eval.main() == 2, "an earlier database is never mixed with a new run"


def test_the_replay_stores_no_noise_and_no_direct_messages(
    prepared: tuple[Path, dict[int, str]],
) -> None:
    path, ids = prepared
    exclusion = load_golden()["direct_message_exclusion"]

    assert {"mr-0013", *exclusion["message_ids"]}.isdisjoint(ids.values())
    assert ineligible_ids(GOLDEN) & set(ids.values()), "the others can be approved by mistake"
    assert {row[0] for row in rows(path, "SELECT status FROM proposals")} == {"pending"}


@pytest.mark.parametrize(
    ("rule", "replacement", "missed"),
    [
        (CHANNEL, ":channel_id = :channel_id", "Items when only ineligible records are approved"),
        (
            ") BETWEEN :start AND :cutoff",
            ") > 0 AND :start < :cutoff",
            "Items when only ineligible records are approved",
        ),
        (
            "AND v.decision = 'approved'",
            "AND v.decision = 'rejected'",
            "Expected items in their section",
        ),
    ],
)
def test_the_suite_notices_a_missing_rule(
    prepared: tuple[Path, dict[int, str]], tmp_path: Path, rule: str, replacement: str, missed: str
) -> None:
    assert rules._ELIGIBLE.count(rule) == 1
    with patch.object(rules, "_ELIGIBLE", rules._ELIGIBLE.replace(rule, replacement)):
        assert missed in failed_metrics(prepared, tmp_path)


def test_the_suite_notices_a_wrong_citation(
    prepared: tuple[Path, dict[int, str]], tmp_path: Path
) -> None:
    with patch.object(evaluation, "messages_by_id", return_value=_with_other_texts()):
        assert "Items without a valid citation" in failed_metrics(prepared, tmp_path)


def _with_other_texts() -> dict[str, dict[str, str]]:
    from tests.dataset import messages_by_id

    return {key: {"text": "Something else"} for key in messages_by_id()}


def test_approvals_after_the_cutoff_give_an_empty_digest(
    prepared: tuple[Path, dict[int, str]], tmp_path: Path
) -> None:
    """What a clock override shows if the approvals are made today: nothing, and it says so."""
    late = "2026-12-09T18:00:01+05:30"
    labels = approved_labels(GOLDEN)
    settings, ids = copy_and_approve(prepared, tmp_path / "late.db", labels, late)

    result = replay(GOLDEN, settings, ids)

    assert result.items == []
    assert result.digest.notes
