"""What the question and chat suites share: identifying a run, and writing its report."""

import hashlib
import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT
from tests.dataset import DATA_DIR, load_golden


def hash_annotations(golden: Mapping[str, Any]) -> str:
    """Return the hash of the labels alone, without the notes on who wrote and reviewed them.

    Two reports with the same value were measured against the same labels, even if the review status
    changed in between and the hash of the whole file differs.
    """
    labels = {name: value for name, value in golden.items() if name != "provenance"}
    canonical = json.dumps(labels, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def describe_code_and_labels() -> dict[str, Any]:
    """Identify the exact code and labels behind a report."""
    golden_bytes = (DATA_DIR / "golden.json").read_bytes()
    git = subprocess.run(  # noqa: S603
        ["git", "describe", "--always", "--dirty"],  # noqa: S607
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "dataset_version": load_golden()["schema_version"],
        "golden_sha256": hashlib.sha256(golden_bytes.replace(b"\r\n", b"\n")).hexdigest(),
        "golden_annotations_sha256": hash_annotations(load_golden()),
        "golden_human_reviewed": load_golden()["provenance"]["human_reviewed"],
        "code": git.stdout.strip() or "unknown",
    }


def metric_table(metrics: Sequence[Mapping[str, Any]]) -> list[str]:
    marks = {True: "yes", False: "**no**", None: "–"}
    rows = (f"| {m['name']} | {m['value']} | {m['target']} | {marks[m['met']]} |" for m in metrics)
    return ["| Metric | Result | Target | Met |", "|---|---|---|---|", *rows]


def render(report: Mapping[str, Any]) -> str:
    """Write a report as Markdown. ``sections`` maps further headings to finished lines."""
    lines = [
        f"# {report['title']}: {report['name']}",
        "",
        "\n\n".join(report["notes"]),
        "",
        *metric_table(report["metrics"]),
    ]
    for title, content in report["sections"].items():
        lines += ["", f"## {title}", "", *content]
    lines += ["", "## Setup", "", "| Item | Value |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in report["setup"].items()]
    return "\n".join(lines) + "\n"


def write_text_files(report: Mapping[str, Any], markdown: str, target: Path) -> None:
    """Write ``target`` as JSON and Markdown."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    target.with_suffix(".md").write_text(markdown, encoding="utf-8", newline="\n")


def write_report(report: Mapping[str, Any], target: Path) -> None:
    """Write ``target`` as JSON and Markdown, and print the metrics."""
    write_text_files(report, render(report), target)
    for metric in report["metrics"]:
        mark = {True: "PASS", False: "FAIL", None: "    "}[metric["met"]]
        print(f"{mark}  {metric['name']:<48} {metric['value']}  [target: {metric['target']}]")
    print(f"Report: {target.with_suffix('.md')}")
