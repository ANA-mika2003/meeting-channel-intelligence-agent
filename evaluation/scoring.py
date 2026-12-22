"""Scoring extraction results against the golden labels.

Implements the evaluation contract in ``docs/architecture.md``, which was fixed before any
extraction existed. Pure functions: no model, no database, no files.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from itertools import chain
from typing import Any, NamedTuple

from app.grounding import content_words

UNSPECIFIED = "UNSPECIFIED"
MIN_SHARED_WORDS = 0.5

Label = dict[str, Any]
Segments = Mapping[str, Mapping[str, Any]]  # source ID -> timestamp -> segment with .text


class Prediction(NamedTuple):
    """One stored proposal. ``evidence`` holds only the quotes for the item itself."""

    id: str
    kind: str
    source_id: str
    payload: dict[str, Any]
    evidence: list[dict[str, str]]  # timestamp and quote
    severity_evidence: tuple[dict[str, str], ...] = ()  # the same, for the severity of a risk


def as_prediction(proposal: Mapping[str, Any]) -> Prediction:
    """Read a stored or saved proposal. Reports from earlier versions have fewer fields."""

    def quotes_for(field: str) -> list[dict[str, str]]:
        found = (e for e in proposal["evidence"] if e["field"] == field)
        return [{"timestamp": e["timestamp"], "quote": e["quote"]} for e in found]

    return Prediction(
        id=f"P{proposal['proposal_id']:03}",
        kind=proposal["kind"],
        source_id=proposal["source_id"],
        payload=proposal["payload"],
        evidence=quotes_for("evidence"),
        severity_evidence=tuple(quotes_for("severity")),
    )


class Matching(NamedTuple):
    """One-to-one assignment of predictions to labels, plus what is left over."""

    pairs: dict[str, Prediction]  # label ID -> prediction
    duplicates: list[tuple[Prediction, Label]]
    borderline: list[Prediction]
    false_positives: list[Prediction]  # includes the duplicates


class Metric(NamedTuple):
    name: str
    value: str
    target: str
    met: bool | None  # None: reported without a target


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


def shared_words(first: str, second: str) -> float:
    """Return the share of the shorter quote's distinct words that both quotes contain."""
    a, b = _words(first), _words(second)
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _covers(quotes: Iterable[Mapping[str, str]], expected: Mapping[str, str]) -> bool:
    """True if quotes from the expected segment contain at least half of the expected words.

    Unlike :func:`shared_words`, a short quote cannot pass by repeating a few of them.
    """
    said = (_words(q["quote"]) for q in quotes if q["timestamp"] == expected["timestamp"])
    wanted = _words(expected["quote"])
    return len(wanted & set(chain.from_iterable(said))) >= MIN_SHARED_WORDS * len(wanted)


def _label_evidence(label: Label) -> list[dict[str, str]]:
    evidence = label["evidence"]
    return [
        *(evidence if isinstance(evidence, list) else [evidence]),
        *label.get("also_accepted", []),
    ]


def _similarity(prediction: Prediction, label: Label, shared: set[tuple[str, str]]) -> float:
    """Return how well a prediction fits a label, or 0 if they may not be matched."""
    best = 0.0
    description = prediction.payload["description"].casefold()
    for theirs in _label_evidence(label):
        place = (theirs["source_id"], theirs["timestamp"])
        if place in shared and not any(t in description for t in label.get("identity_terms", [])):
            continue
        for mine in prediction.evidence:
            if (prediction.source_id, mine["timestamp"]) == place:
                best = max(best, shared_words(mine["quote"], theirs["quote"]))
    return best if best >= MIN_SHARED_WORDS else 0.0


def match(
    predictions: Sequence[Prediction], labels: Sequence[Label], borderline: Sequence[Label] = ()
) -> Matching:
    """Assign predictions to labels of the same kind, best fit first, each used at most once.

    Owner, date and severity are ignored, so that wrong values lower the accuracy figures instead
    of disappearing from them. Takes O(P * G) comparisons for P predictions and G labels.
    """
    places = Counter(
        place
        for label in labels
        for place in {(e["source_id"], e["timestamp"]) for e in _label_evidence(label)}
    )
    shared = {place for place, count in places.items() if count > 1}
    options = sorted(
        (-similarity, prediction.id, label["id"], prediction, label)
        for prediction in predictions
        for label in labels
        if (similarity := _similarity(prediction, label, shared))
    )
    pairs: dict[str, Prediction] = {}
    used: set[str] = set()
    first_choice: dict[str, Label] = {}
    for _, prediction_id, label_id, prediction, label in options:
        first_choice.setdefault(prediction_id, label)
        if prediction_id not in used and label_id not in pairs:
            pairs[label_id] = prediction
            used.add(prediction_id)

    left_over = [p for p in predictions if p.id not in used]
    accepted = [p for p in left_over if any(_similarity(p, b, set()) for b in borderline)]
    accepted_ids = {p.id for p in accepted if p.id not in first_choice}
    return Matching(
        pairs=pairs,
        duplicates=[(p, first_choice[p.id]) for p in left_over if p.id in first_choice],
        borderline=[p for p in left_over if p.id in accepted_ids],
        false_positives=[p for p in left_over if p.id not in accepted_ids],
    )


# --- Metrics --------------------------------------------------------------------------------------


def _ratio(name: str, part: int, whole: int, target: float | None = None) -> Metric:
    """A share with its counts. Nothing to divide by is "n/a" and never meets a target."""
    wanted = "reported" if target is None else f">= {target:.2f}"
    if whole == 0:
        return Metric(name, "n/a (0 cases)", wanted, None if target is None else False)
    met = None if target is None else part / whole >= target
    return Metric(name, f"{part / whole:.2f} ({part} of {whole})", wanted, met)


def _all_of(name: str, part: int, whole: int) -> Metric:
    return Metric(name, f"{part} of {whole}", f"{whole} of {whole}", part == whole)


def _none_of(name: str, count: int, checked: int, unit: str) -> Metric:
    """A count that must be zero. Zero out of zero proves nothing, so it does not pass."""
    return Metric(name, f"{count} (of {checked} {unit})", "0", count == 0 and checked > 0)


def _false_positives(kind: str, matching: Matching, predicted: int) -> Metric:
    wrong, repeated = len(matching.false_positives), len(matching.duplicates)
    value = f"{wrong} of {predicted} predictions ({repeated} duplicates)"
    return Metric(f"{kind.capitalize()} false positives", value, "reported", None)


def find_invented_dates(matching: Matching, actions: Sequence[Label]) -> list[Prediction]:
    """Return actions with a concrete date where the label has none, or without any label."""
    labels = {label["id"]: label for label in actions}
    counterpart = {p.id: labels[label_id] for label_id, p in matching.pairs.items()}
    counterpart |= {p.id: label for p, label in matching.duplicates}
    return [
        prediction
        for prediction in [*matching.pairs.values(), *matching.false_positives]
        if prediction.payload["due_date"] != UNSPECIFIED
        and counterpart.get(prediction.id, {"due_date": UNSPECIFIED})["due_date"] == UNSPECIFIED
    ]


def _discussion_of(case: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """Return the first and last labelled time of a deferred matter, for each source."""
    times: dict[str, list[str]] = {}
    for entry in [*case["evidence"], *case["explicit_deferral"]["evidence"]]:
        times.setdefault(entry["source_id"], []).append(entry["timestamp"])
    return {source_id: (min(found), max(found)) for source_id, found in times.items()}


def find_mentions_of_deferred(
    predictions: Iterable[Prediction], golden: Mapping[str, Any]
) -> list[Prediction]:
    """Return actions and decisions worded like a deferred matter, for a person to check.

    Wording decides nothing: this only points at items that cite other parts of the conversation.
    """
    topics = [
        words
        for case in golden["negative_cases"]
        if "explicit_deferral" in case
        for words in [content_words(case["explicit_deferral"]["what"])]
    ]
    return [
        prediction
        for prediction in predictions
        if prediction.kind in ("action", "decision")
        and any(len(content_words(prediction.payload["description"]) & t) >= 2 for t in topics)
    ]


def is_fully_grounded(prediction: Prediction, label: Label) -> bool:
    """True if a risk has the expected severity, and quotes both the risk and its severity.

    The brief asks for a severity that is "defensible from the quote alone". A partial quote, such
    as one that only names an absence, identifies the risk but does not show how serious it is.
    """
    return (
        prediction.payload["severity"] == label["severity"]
        and _covers(prediction.evidence, label["evidence"])
        and _covers(prediction.severity_evidence, label["severity_evidence"])
    )


def find_forbidden(
    predictions: Iterable[Prediction], golden: Mapping[str, Any]
) -> list[tuple[str, Prediction]]:
    """Return predictions that turn a negative case into an item, with the ID of the case.

    A deferred matter must not become an item in any wording, so every quote from its discussion
    counts, from the first proposal to the deferral.
    """
    found = []
    digression = golden["digression"]
    for prediction in predictions:
        for case in golden["negative_cases"]:
            if prediction.kind not in case["must_not_yield"]:
                continue
            if "explicit_deferral" in case:
                first, last = _discussion_of(case).get(prediction.source_id, ("", ""))
                if any(first <= mine["timestamp"] <= last for mine in prediction.evidence):
                    found.append((case["id"], prediction))
                continue
            if any(
                (prediction.source_id, mine["timestamp"]) == (e["source_id"], e["timestamp"])
                and shared_words(mine["quote"], e["quote"]) >= MIN_SHARED_WORDS
                for mine in prediction.evidence
                for e in case["evidence"]
            ):
                found.append((case["id"], prediction))
        if prediction.source_id == digression["source_id"] and any(
            digression["from_timestamp"] <= mine["timestamp"] <= digression["to_timestamp"]
            for mine in prediction.evidence
        ):
            found.append(("digression", prediction))
    return found


def score(
    predictions: Sequence[Prediction], golden: Mapping[str, Any]
) -> tuple[list[Metric], dict[str, Matching], list[tuple[str, Prediction]]]:
    """Compute every metric of the contract that depends on proposals and labels."""
    by_kind = {
        kind: [p for p in predictions if p.kind == kind] for kind in ("action", "decision", "risk")
    }
    matchings = {
        kind: match(
            by_kind[kind],
            golden[f"{kind}s"],
            [label for label in golden["borderline"] if label["type"] == kind],
        )
        for kind in by_kind
    }
    forbidden = find_forbidden(predictions, golden)

    actions = matchings["action"]
    matched = [
        (label, actions.pairs[label["id"]].payload)
        for label in golden["actions"]
        if label["id"] in actions.pairs
    ]
    named = [(label, p) for label, p in matched if label["owner"] != UNSPECIFIED]
    dated = [(label, p) for label, p in matched if label["due_date"] != UNSPECIFIED]
    ownerless = [label for label in golden["actions"] if label["owner"] == UNSPECIFIED]
    ownerless_found = [p for label, p in matched if label["owner"] == UNSPECIFIED]
    questions_right = [
        {q["field"] for q in p["open_questions"]} == {q["field"] for q in label["open_questions"]}
        for label, p in matched
    ]
    risks = [
        (label, matchings["risk"].pairs[label["id"]].payload)
        for label in golden["risks"]
        if label["id"] in matchings["risk"].pairs
    ]
    risk_labels = {label["id"]: label for label in golden["risks"]}
    identified = [  # a repeat may be the better grounded one
        *((risk_labels[label_id], p) for label_id, p in matchings["risk"].pairs.items()),
        *((label, p) for p, label in matchings["risk"].duplicates),
    ]
    grounded = {label["id"] for label, p in identified if is_fully_grounded(p, label)}
    metrics = [
        _ratio("Action recall", len(matched), len(golden["actions"]), 0.70),
        _false_positives("action", actions, len(by_kind["action"])),
        _ratio(
            "Named-owner accuracy",
            sum(p["owner"].strip().casefold() == label["owner"].casefold() for label, p in named),
            len(named),
            0.90,
        ),
        _all_of(
            "Ownerless actions found as UNSPECIFIED",
            sum(p["owner"] == UNSPECIFIED for p in ownerless_found),
            len(ownerless),
        ),
        _none_of(
            "Invented dates",
            len(find_invented_dates(actions, golden["actions"])),
            sum(p.payload["due_date"] != UNSPECIFIED for p in by_kind["action"]),
            "dated actions",
        ),
        _ratio(
            "Date accuracy",
            sum(p["due_date"] == label["due_date"] for label, p in dated),
            len(dated),
        ),
        _ratio("Open questions as expected", sum(questions_right), len(matched)),
        _all_of("Decision recall", len(matchings["decision"].pairs), len(golden["decisions"])),
        _false_positives("decision", matchings["decision"], len(by_kind["decision"])),
        _none_of(
            "Deferred items recorded",
            sum(case_id == "negative-01" for case_id, _ in forbidden),
            len(by_kind["action"]) + len(by_kind["decision"]),
            "actions and decisions",
        ),
        _none_of(
            "Other negative cases violated",
            sum(case_id != "negative-01" for case_id, _ in forbidden),
            len(predictions),
            "predictions",
        ),
        _all_of("Risk identification recall", len(risks), len(golden["risks"])),
        _all_of("Fully grounded risk recall", len(grounded), len(golden["risks"])),
        _ratio(
            "Risk severity as expected",
            sum(p["severity"] == label["severity"] for label, p in risks),
            len(risks),
        ),
        _false_positives("risk", matchings["risk"], len(by_kind["risk"])),
    ]
    return metrics, matchings, forbidden


# --- Quotes ---------------------------------------------------------------------------------------


class QuoteCheck(NamedTuple):
    checked: int
    wrong_segment: int  # literal, but in another segment of the same source
    not_found: int  # not in the source at all


def check_quotes(claims: Iterable[tuple[int | str, str]], texts: Mapping[Any, str]) -> QuoteCheck:
    """Compare quotes with the text of the segment each one cites, exactly as written."""
    checked = wrong = missing = 0
    everything = "\n".join(texts.values())
    for place, quote in claims:
        checked += 1
        if quote.strip() and quote in texts.get(place, ""):
            continue
        if quote.strip() and quote in everything:
            wrong += 1
        else:
            missing += 1
    return QuoteCheck(checked, wrong, missing)


def quotes_in(node: Any) -> Iterable[tuple[int, str]]:
    """Yield every (segment number, quote) pair in a raw model answer."""
    if isinstance(node, dict):
        if isinstance(node.get("quote"), str) and isinstance(node.get("segment"), int):
            yield node["segment"], node["quote"]
        for child in node.values():
            yield from quotes_in(child)
    elif isinstance(node, list):
        for child in node:
            yield from quotes_in(child)
