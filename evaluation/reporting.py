"""What the question and chat suites share: identifying a run, and writing its report."""

import hashlib
import json
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT
from tests.dataset import DATA_DIR, load_golden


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
        "golden_human_reviewed": load_golden()["provenance"]["human_reviewed"],
        "code": git.stdout.strip() or "unknown",
    }


def render(report: Mapping[str, Any]) -> str:
    """Write a report as Markdown. ``sections`` maps further headings to finished lines."""
    marks = {True: "yes", False: "**no**", None: "–"}
    lines = [
        f"# {report['title']}: {report['name']}",
        "",
        "\n\n".join(report["notes"]),
        "",
        "| Metric | Result | Target | Met |",
        "|---|---|---|---|",
        *(
            f"| {m['name']} | {m['value']} | {m['target']} | {marks[m['met']]} |"
            for m in report["metrics"]
        ),
    ]
    for title, content in report["sections"].items():
        lines += ["", f"## {title}", "", *content]
    lines += ["", "## Setup", "", "| Item | Value |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in report["setup"].items()]
    return "\n".join(lines) + "\n"


def write_report(report: Mapping[str, Any], target: Path) -> None:
    """Write ``target`` as JSON and Markdown, and print the metrics."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    target.with_suffix(".md").write_text(render(report), encoding="utf-8", newline="\n")
    for metric in report["metrics"]:
        mark = {True: "PASS", False: "FAIL", None: "    "}[metric["met"]]
        print(f"{mark}  {metric['name']:<48} {metric['value']}  [target: {metric['target']}]")
    print(f"Report: {target.with_suffix('.md')}")
