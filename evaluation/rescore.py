"""Apply the current scoring rules to the proposals in saved extraction reports.

Nothing is extracted again and no model is called. The saved reports are only read, and the revised
figures go to a report of their own:

    uv run python -m evaluation.rescore extraction_baseline extraction_helium
"""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.schemas import ExtractionRun
from evaluation.reporting import describe_code_and_labels, metric_table, write_text_files
from evaluation.run_eval import RESULTS_FOLDER, build_details
from evaluation.scoring import Metric, as_prediction

CARRIED_OVER = ("Fabricated quotes in stored proposals", "Invalid quotes in raw model output")


def rescore(saved: dict[str, Any]) -> dict[str, Any]:
    """Score the saved proposals again. Quote checks did not change and are carried over."""
    predictions = [as_prediction(item) for item in saved["proposals"]]
    runs = [ExtractionRun.model_validate(run) for run in saved["runs"]]
    metrics, details = build_details(predictions, runs)
    carried_over = [Metric(**m) for m in saved["metrics"] if m["name"] in CARRIED_OVER]
    metrics += carried_over
    if not saved["complete"]:  # missing parts could still break a target
        metrics = [m._replace(met=None) if m.met else m for m in metrics]
    return {
        "report": saved["name"],
        "model": saved["setup"]["model"],
        "measured_at": saved["measured_at"],
        "complete": saved["complete"],
        "saved_golden_sha256": saved["setup"]["golden_sha256"],
        "metrics": [metric._asdict() for metric in metrics],
        "details": details,
    }


def render(report: dict[str, Any]) -> str:
    lines = [
        "# Extraction, rescored with the revised rules",
        "",
        "The same saved proposals as in the original reports, scored offline with the rules of the "
        "[evaluation contract](../../docs/architecture.md#evaluation-contract). No model was "
        "called, and the original reports are unchanged.",
    ]
    for run in report["runs"]:
        state = "complete" if run["complete"] else "**incomplete**, so recall is understated"
        source = f"[extraction_{run['report']}.md](extraction_{run['report']}.md)"
        lines += ["", f"## {run['report']}: {', '.join(run['model'])}", ""]
        lines += [f"Measured {run['measured_at']}, {state}. Original: {source}.", ""]
        lines += metric_table(run["metrics"])
        for title, items in run["details"].items():
            if items:
                lines += ["", f"### {title}", "", *(f"- {item}" for item in items)]
    lines += ["", "## Setup", "", "| Item | Value |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in report["setup"].items()]
    return "\n".join(lines) + "\n"


def main(arguments: Sequence[str] | None = None, folder: Path = RESULTS_FOLDER) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("reports", nargs="+", help="saved reports, such as extraction_baseline")
    names = parser.parse_args(arguments).reports
    saved = [json.loads((folder / f"{n}.json").read_text(encoding="utf-8")) for n in names]
    report = {
        "rescored_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "setup": describe_code_and_labels(),
        "runs": [rescore(item) for item in saved],
    }
    write_text_files(report, render(report), folder / "extraction_rescored")
    print(f"Report: {folder / 'extraction_rescored.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
