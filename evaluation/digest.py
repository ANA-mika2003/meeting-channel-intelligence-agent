"""Replay the digests of the golden cases. Needs no model and no key.

    uv run python -m evaluation.run_eval --name baseline --suite digest

The golden labels take the place of what the models would have found: they are stored as pending
proposals through the application's own persistence, and approved through the approval service with
its clock set to the simulated time. The digests are then made by the scheduled job itself, with
the clock at the time of the case. So this measures the digest only, not the models before it.
"""

import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.adapters import LocalFileSource
from app.approval import approve
from app.chat import ingest_chat
from app.config import Settings, load_settings
from app.db import connect, transaction
from app.digest import LIMITS
from app.digest_runs import generate_digest, get_digest, list_digests, render_markdown
from app.extraction import Extraction
from app.grounding import Candidate, Evidence
from app.ingestion import list_segments, list_sources
from app.proposals import claim_run, list_proposals, save_run
from app.scheduler import run_due_digests
from app.schemas import (
    UNSPECIFIED,
    ActionPayload,
    ApprovalRequest,
    ChunkReport,
    DecisionPayload,
    Digest,
    DigestItem,
    Proposal,
    RiskPayload,
    RunStatus,
    Segment,
)
from evaluation.reporting import describe_code_and_labels, write_report
from evaluation.scoring import Metric
from evaluation.signals import CHAT_EXPORT
from seed import MEETINGS_FOLDER, seed_meetings
from tests.dataset import load_golden, load_segments, messages_by_id
from tests.fakes import SortingClient

STAND_IN = "golden-labels"
CLASS_BY_SECTION = {"moved": "decision", "needs_attention": "blocker", "to_decide": "question"}
MOVED_PREFIXES = ("Decided: ", "Agreed: ")


class Replay(NamedTuple):
    """One digest with the golden or message ID behind each proposal."""

    digest: Digest
    ids: Mapping[int, str]

    def shown(self, section: str) -> list[str]:
        return [self.ids[item.proposal_id] for item in getattr(self.digest.content, section)]

    @property
    def items(self) -> list[DigestItem]:
        return [item for section in LIMITS for item in getattr(self.digest.content, section)]

    @property
    def all_shown(self) -> list[str]:
        return [self.ids[item.proposal_id] for item in self.items]


def settings_for(database: Path, case: Mapping[str, Any], timezone: str) -> Settings:
    """Schedule the digest at the time of the case. The local ``.env`` file is not read."""
    run_at = datetime.fromisoformat(case["run_at"]).astimezone(ZoneInfo(timezone))
    environ = {
        "DATABASE_PATH": str(database),
        "APP_TIMEZONE": timezone,
        "DIGEST_TIME": f"{run_at:%H:%M}",
        "GEMINI_MODEL": STAND_IN,
    }
    return load_settings(environ=environ, env_file=None)


# --- Preparing the records ------------------------------------------------------------------------


def store_everything(database: Path, settings: Settings) -> dict[int, str]:
    """Store the sources and all labels as pending proposals. Returns the label of each proposal."""
    golden = load_golden()
    seed_meetings(database, MEETINGS_FOLDER)
    for source in list_sources(database, limit=200).items:
        _store_labels(database, source.source_id, golden, settings)
    classes = {label["message_id"]: label["label"] for label in golden["chat_labels"]}
    digest = golden["digest"]
    for sections in (digest["also_eligible"], digest["sparse_case"]["eligible"]):
        for section, keys in sections.items():
            classes |= {key: CLASS_BY_SECTION[section] for key in keys if key not in classes}
    # Noise has no record that could be approved, here as in the application.
    classes |= {e["message_id"]: "noise" for e in digest["ineligible"] if e["reason"] == "Noise"}
    messages = messages_by_id()
    by_text = {messages[key]["text"]: name for key, name in classes.items() if key in messages}
    # A message without a label is kept, so that only the digest's own rules can leave it out.
    client = SortingClient(lambda line: by_text.get(line["text"], "question"))
    ingest_chat(database, LocalFileSource(CHAT_EXPORT), settings, lambda: client)
    return {proposal.proposal_id: _label_of(proposal) for proposal in _all_proposals(database)}


def _store_labels(
    database: Path, source_id: str, golden: Mapping[str, Any], settings: Settings
) -> None:
    page = list_segments(database, source_id, limit=1000)
    segments = {segment.timestamp: segment for segment in page.items} if page else {}
    found = [
        Candidate(payload, "confirmed", _evidence(label, segments), ({"golden_id": label["id"]},))
        for payload, label in _payloads(source_id, golden)
    ]
    chunk = ChunkReport(
        first_segment=1,
        last_segment=len(segments),
        status="completed",
        attempts=1,
        problem=None,
        dropped=[],
    )
    claim = claim_run(database, source_id, "meeting", settings, STAND_IN, "")
    extraction = Extraction(confirmed=found, chunks=[chunk])
    with connect(database) as connection, transaction(connection):
        save_run(connection, claim, RunStatus.SUCCEEDED, extraction, [], time.monotonic())


def _payloads(
    source_id: str, golden: Mapping[str, Any]
) -> list[tuple[ActionPayload | DecisionPayload | RiskPayload, Mapping[str, Any]]]:
    """Word the labels of one meeting as the extraction would have stored them."""
    common = {"confidence": "high"}
    actions = [
        ActionPayload(
            description=label["what"],
            owner=label["owner"],
            due_date=label["due_date"],
            due_text=label["due_text"],
            speaker=label["evidence"]["speaker"],
            **common,
        )
        for label in golden["actions"]
    ]
    decisions = [
        DecisionPayload(
            description=label["what"],
            stated_by=label["stated_by"],
            rationale=label["rationale"] or UNSPECIFIED,
            alternatives=label["alternatives"],
            **common,
        )
        for label in golden["decisions"]
    ]
    risks = [
        RiskPayload(
            description=label["what"],
            affected_area=label["affected_area"],
            severity=label["severity"],
            severity_reason=label["severity_reason"],
            owner=label.get("owner", UNSPECIFIED),
            owner_named=label["owner_named"],
            speaker=label["evidence"]["speaker"],
            **common,
        )
        for label in golden["risks"]
    ]
    labels = [*golden["actions"], *golden["decisions"], *golden["risks"]]
    pairs = zip([*actions, *decisions, *risks], labels, strict=True)
    return [(payload, label) for payload, label in pairs if label["source_id"] == source_id]


def _evidence(label: Mapping[str, Any], segments: Mapping[str, Segment]) -> tuple[Evidence, ...]:
    """Return the quotes of a label. A second source is left out: a proposal has only one."""
    return tuple(
        Evidence("evidence", segments[entry["timestamp"]], entry["quote"])
        for entry in [label["evidence"], *label["also_accepted"]]
        if entry["source_id"] == label["source_id"]
    )


def _all_proposals(database: Path) -> list[Proposal]:
    page = list_proposals(database, limit=200)
    if page.next_cursor is not None:
        raise RuntimeError("The sample data has more proposals than this evaluation reads.")
    return page.items


def _label_of(proposal: Proposal) -> str:
    """Identify a proposal by its place in the sample data."""
    main = proposal.evidence[0]
    if main.message_id:
        return main.message_id
    golden = load_golden()
    return next(
        label["id"]
        for label in golden[f"{proposal.kind}s"]
        if label["what"] == proposal.payload.description
    )


def approve_as_simulated(
    database: Path, ids: Mapping[int, str], labels: set[str], approved_at: str
) -> None:
    """Approve through the real service, with its clock at the simulated time."""
    moment = datetime.fromisoformat(approved_at).astimezone(UTC).isoformat()
    with patch("app.approval.utc_now", return_value=moment):
        for proposal in _all_proposals(database):
            if ids[proposal.proposal_id] in labels:
                approve(
                    database,
                    proposal.proposal_id,
                    ApprovalRequest(
                        expected_revision=proposal.revision,
                        payload_sha256=proposal.payload_sha256,
                        reviewer="Simulated reviewer",
                    ),
                )


def approved_labels(case: Mapping[str, Any]) -> set[str]:
    return {*case["simulated_approvals"]["golden_ids"], *case["simulated_approvals"]["message_ids"]}


def replay(case: Mapping[str, Any], settings: Settings, ids: Mapping[int, str]) -> Replay:
    """Let the scheduled job run at the time of the case, and return the digest it made."""
    with patch("app.scheduler.utc_now", return_value=case["run_at"]):
        run_due_digests(settings)
    page = list_digests(settings.database_path, 200, 10**9, case["channel_id"])
    digest = get_digest(settings.database_path, page.items[0].digest_id) if page.items else None
    if digest is None:
        raise RuntimeError("The scheduled job made no digest. See the table digest_runs.")
    return Replay(digest, ids)


# --- Measuring ------------------------------------------------------------------------------------


def is_cited(item: DigestItem) -> bool:
    """Check the evidence of an item against the sample files, not against the database."""
    return bool(item.evidence) and all(
        entry.quote in messages_by_id()[entry.message_id]["text"]
        if entry.message_id
        else entry.quote in load_segments(item.source_id)[entry.timestamp].text
        for entry in item.evidence
    )


def ineligible_ids(case: Mapping[str, Any]) -> set[str]:
    return {entry.get("golden_id") or entry["message_id"] for entry in case["ineligible"]}


def _expected_ids(case: Mapping[str, Any]) -> dict[str, list[str]]:
    return {
        section: [entry.get("golden_id") or entry["evidence"]["message_id"] for entry in entries]
        for section, entries in case["expected"].items()
    }


def _none(name: str, bad: Sequence[str], checked: int) -> Metric:
    return Metric(name, f"{len(bad)} (of {checked})", "0", not bad and checked > 0)


def score_digests(
    golden: Mapping[str, Any], full: Replay, sparse: Replay, refused: Replay, is_same: bool
) -> list[Metric]:
    """Compare the three replays with the golden cases."""
    case, sparse_case = golden, golden["sparse_case"]
    expected = _expected_ids(case)
    counts = {name: len(full.shown(name)) for name in LIMITS}
    hits = sum(key in full.shown(name) for name, keys in expected.items() for key in keys)
    total = sum(map(len, expected.values()))
    items = [*full.items, *sparse.items]
    uncited = [item.text for item in items if not is_cited(item)]
    lines = [item.text for replayed in (full, sparse) for item in replayed.digest.content.moved]
    unapproved = [key for key in full.all_shown if key not in approved_labels(case)]
    unapproved += [key for key in sparse.all_shown if key not in approved_labels(sparse_case)]
    ineligible = ineligible_ids(case)
    stored = ineligible & set(refused.ids.values())
    found = len(refused.items) + sum(refused.digest.content.left_out.values())
    eligible = {name: keys for name, keys in sparse_case["eligible"].items()}
    sparse_shown = {name: sparse.shown(name) for name in LIMITS}
    return [
        Metric(
            "Items moved / needing attention / to decide",
            "/".join(str(counts[name]) for name in LIMITS),
            "/".join(str(case["required_counts"][name]) for name in LIMITS),
            counts == case["required_counts"],
        ),
        Metric(
            "Expected items in their section",
            f"{hits} of {total}",
            f"{total} of {total}",
            hits == total,
        ),
        _none("Unapproved items", unapproved, len(items)),
        _none("Items without a valid citation", uncited, len(items)),
        _none(
            "Moved items not worded as decided or agreed",
            [line for line in lines if not line.startswith(MOVED_PREFIXES)],
            len(lines),
        ),
        Metric(
            "Items when only ineligible records are approved",
            f"{found} (of {len(stored)} approved)",
            "0",
            found == 0 and len(stored) > 0,
        ),
        Metric(
            "Sparse case: exactly the eligible items",
            "/".join(str(len(sparse_shown[name])) for name in LIMITS),
            "/".join(str(len(eligible[name])) for name in LIMITS),
            sparse_shown == eligible,
        ),
        Metric(
            "Sparse case: says that it is short",
            "yes" if sparse.digest.notes else "no",
            "yes",
            bool(sparse.digest.notes),
        ),
        Metric(
            "Manual run for the same time returns the same digest",
            "yes" if is_same else "no",
            "yes",
            is_same,
        ),
    ]


def measure_digest(name: str, database: Path, results_folder: Path) -> int:
    """Replay the golden cases, write the report and return the exit code of ``run_eval``."""
    refused_database = database.with_name(f"{database.stem}-ineligible{database.suffix}")
    for path in (database, refused_database):
        if path.exists():
            print(f"NOT EXECUTED: {path} exists. This suite needs a new database.")
            return 2
    golden = load_golden()["digest"]
    timezone = golden["timezone"]
    settings = settings_for(database, golden, timezone)
    ids = store_everything(database, settings)
    with connect(database) as connection:
        connection.execute("VACUUM INTO ?", (str(refused_database),))

    approvals = golden["simulated_approvals"]
    for case in (golden, golden["sparse_case"]):
        approved_at = case["simulated_approvals"]["approved_at"]
        approve_as_simulated(database, ids, approved_labels(case), approved_at)
    full = replay(golden, settings, ids)
    sparse = replay(golden["sparse_case"], settings, ids)
    run_at = datetime.fromisoformat(golden["run_at"])
    manual, is_new = generate_digest(database, settings, golden["channel_id"], run_at)

    # Approving exactly the ineligible records leaves only channel, day and cutoff to refuse them.
    # Items that did not fit are counted too, so none can hide behind the limits.
    refused_settings = settings_for(refused_database, golden, timezone)
    approve_as_simulated(refused_database, ids, ineligible_ids(golden), approvals["approved_at"])
    refused = replay(golden, refused_settings, ids)

    is_same = manual == full.digest and not is_new
    metrics = score_digests(golden, full, sparse, refused, is_same)
    expected = {key for keys in _expected_ids(golden).values() for key in keys}
    report = {
        "title": "Digest evaluation",
        "name": name,
        "complete": True,
        "notes": [
            f"Measured {datetime.now(UTC).isoformat(timespec='seconds')} by replaying "
            f"{golden['run_at']}. No model was used.",
            "**Simulated input:** the golden labels were stored as proposals and approved with a "
            "simulated time. This measures the digest rules, not whether the models would find "
            "these records, and not a real review.",
            "The order of the items follows fixed rules that were written while these two cases "
            "were known, so it is no evidence for a good choice on other days.",
        ],
        "metrics": [metric._asdict() for metric in metrics],
        "sections": {
            "Items": [
                f"- {channel}, {section}: {', '.join(replayed.shown(section)) or 'none'}"
                for channel, replayed in (
                    (golden["channel_id"], full),
                    (golden["sparse_case"]["channel_id"], sparse),
                    ("only ineligible records approved", refused),
                )
                for section in LIMITS
            ],
            "Ineligible records": [
                f"- {key}: {'approved' if key in ids.values() else 'never stored'}"
                for key in sorted(ineligible_ids(golden))
            ],
            "Unexpected items": [f"- {key}" for key in full.all_shown if key not in expected]
            or ["None."],
            **{
                f"Digest file of {replayed.digest.channel_id}": [
                    "```markdown",
                    *render_markdown(replayed.digest).splitlines(),
                    "```",
                ]
                for replayed in (full, sparse)
            },
        },
        "setup": describe_code_and_labels() | {"timezone": timezone, "model_calls": 0},
    }
    write_report(report, results_folder / f"digest_{name}")
    return 0 if all(metric.met is not False for metric in metrics) else 1
