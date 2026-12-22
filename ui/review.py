"""The review queue: see a proposal with its evidence, then edit, approve or reject it."""

import json
from functools import partial
from typing import Any

import streamlit as st

from ui.api import Api, Json
from ui.components import Job, Notice, escape, evidence, facts, page_of, readable, request_button

# How each value that a reviewer may change is entered. The backend decides what it accepts.
SEVERITIES = ["low", "medium", "high", "UNSPECIFIED"]
SIGNALS = ["decision", "blocker", "question", "request"]
EDITABLE: dict[str, dict[str, list[str] | None]] = {
    "action": {"description": None, "owner": None, "due_date": None},
    "decision": {"description": None, "rationale": None, "alternatives": None},
    "risk": {
        "description": None,
        "affected_area": None,
        "severity": SEVERITIES,
        "severity_reason": None,
        "owner": None,
    },
    "signal": {"signal": SIGNALS, "description": None},
}


def queue(api: Api, _: Json) -> None:
    left, middle, right = st.columns(3)
    status = left.selectbox("Status", ["pending", "approved", "rejected", "all"])
    source_id = middle.text_input("Source ID", placeholder="all sources").strip() or None
    right.text_input("Your name", key="reviewer", max_chars=100, help="It is not verified.")

    filters = {"status": None if status == "all" else status, "source_id": source_id}
    items = page_of(f"proposals-{status}-{source_id}", partial(api.proposals, **filters))
    if not items:
        st.info("There is nothing here.")
        return
    labels = {item["proposal_id"]: _label(item) for item in items}
    chosen: Any = st.selectbox("Proposal", list(labels), format_func=labels.__getitem__)
    _show_proposal(api, api.proposal(chosen))


def _label(item: Json) -> str:
    text = " ".join(item["payload"]["description"].split())
    kind = item["payload"].get("signal", item["kind"])
    return f"{item['proposal_id']} · {kind} · {item['status']} · {text[:90]}"


def _show_proposal(api: Api, proposal: Json) -> None:
    values, quotes = st.columns(2)
    with values:
        st.subheader(f"Proposal {proposal['proposal_id']}, revision {proposal['revision']}")
        payload = proposal["payload"]
        questions = [question["question"] for question in payload["open_questions"]]
        facts(
            {"status": proposal["status"], "source": proposal["source_id"]}
            | {name: _in_lines(v) for name, v in payload.items() if name != "open_questions"}
            | {"open questions": "\n".join(questions)}
            | {"set by a reviewer": ", ".join(proposal["human_corrected_fields"])}
            | {"tracker": proposal["execution_status"]}
        )
    with quotes:
        st.subheader("Evidence")
        evidence(proposal["evidence"])
    if proposal["status"] != "rejected" and proposal["execution_status"] != "succeeded":
        _show_decisions(api, proposal)
    elif proposal["status"] == "approved":
        st.caption("This action is in the tracker, so it can no longer be changed here.")
    _show_history(proposal)


def _in_lines(value: Any) -> Any:
    return "\n".join(map(str, value)) if isinstance(value, list) else value


# --- Decisions ------------------------------------------------------------------------------------


def _show_decisions(api: Api, proposal: Json) -> None:
    """Offer the decisions. Each one names the revision and the hash of what is shown here."""
    revision = f"{proposal['proposal_id']}-{proposal['revision']}"
    names = (
        ["Edit", "Reject"] if proposal["status"] == "approved" else ["Approve", "Edit", "Reject"]
    )
    tabs = dict(zip(names, st.tabs(names), strict=True))
    if "Approve" in tabs:
        with tabs["Approve"]:
            if proposal["kind"] == "action":
                st.write("Approving this action writes it to the tracker at once.")
            else:
                st.write("Approving this record writes nothing to the tracker.")
            st.caption(f"Payload SHA-256: {proposal['payload_sha256']}")
            request_button(
                f"Approve revision {proposal['revision']}",
                f"approve-{revision}",
                partial(_decision_job, api, proposal, "approve"),
                type="primary",
            )
    with tabs["Edit"], st.form(f"edit-{revision}"):
        st.caption(
            "An edit makes a new revision, which needs its own approval. The original stays stored."
        )
        for name, options in EDITABLE[proposal["kind"]].items():
            _show_field(f"{name}-{revision}", name, proposal["payload"][name], options)
        st.text_input("Reason", key=f"edit-reason-{revision}")
        request_button(
            "Save as new revision",
            f"edit-{revision}",
            partial(_edit_job, api, proposal, revision),
            in_form=True,
        )
    with tabs["Reject"], st.form(f"reject-{revision}"):
        st.caption("A rejection is final.")
        st.text_input("Reason", key=f"reject-reason-{revision}")
        request_button(
            f"Reject revision {proposal['revision']}",
            f"reject-{revision}",
            partial(_decision_job, api, proposal, "reject", f"reject-reason-{revision}"),
            in_form=True,
        )


def _show_field(key: str, name: str, value: Any, options: list[str] | None) -> None:
    label = readable(name).capitalize()
    if options:
        st.selectbox(label, options, index=options.index(value), key=key)
    elif isinstance(value, list):
        st.text_area(f"{label} (one per line)", "\n".join(value), key=key)
    else:
        hint = "A date such as 2026-01-31, or UNSPECIFIED" if name == "due_date" else None
        st.text_input(label, value, key=key, help=hint)


def _reviewer() -> str:
    return st.session_state.get("reviewer", "").strip()


def _decision_job(
    api: Api, proposal: Json, decision: str, reason_key: str | None = None
) -> Job | Notice:
    if not _reviewer():
        return Notice("warning", "Enter your name first.")
    reason = st.session_state[reason_key].strip() if reason_key else None
    if reason_key and not reason:
        return Notice("warning", "Enter a reason for the rejection.")
    call = partial(
        api.decide,
        proposal["proposal_id"],
        decision,
        proposal["revision"],
        proposal["payload_sha256"],
        _reviewer(),
        reason,
    )
    done = _describe_approval if decision == "approve" else _describe_rejection
    return Job("Storing your decision.", call, done)


def _describe_approval(result: Json) -> Notice:
    title = f"Proposal {result['proposal']['proposal_id']} is approved."
    execution = result["execution"]
    if execution is None:
        return Notice("success", title)
    if execution["outcome"] in ("created", "deduplicated"):
        return Notice("success", title, f"Tracker item: {execution['tracker_item_id']}")
    return Notice(
        "warning",
        f"{title} The tracker write did not succeed and can be repeated on the page Tracker.",
        execution["reason"],
    )


def _describe_rejection(proposal: Json) -> Notice:
    return Notice("success", f"Proposal {proposal['proposal_id']} is rejected.")


def _edit_job(api: Api, proposal: Json, revision: str) -> Job | Notice:
    """Send only the values that differ from what is stored."""
    changes = {}
    for name in EDITABLE[proposal["kind"]]:
        before, entered = proposal["payload"][name], st.session_state[f"{name}-{revision}"]
        if isinstance(before, list):
            entered = [line.strip() for line in entered.splitlines() if line.strip()]
        elif isinstance(entered, str):
            entered = entered.strip()
        if entered != before:
            changes[name] = entered
    reason = st.session_state[f"edit-reason-{revision}"].strip()
    if not changes:
        return Notice("warning", "Nothing was changed.")
    if not _reviewer() or not reason:
        return Notice("warning", "Enter your name and a reason first.")
    call = partial(
        api.edit, proposal["proposal_id"], proposal["revision"], _reviewer(), reason, changes
    )
    return Job("Storing the new revision.", call, _describe_edit)


def _describe_edit(proposal: Json) -> Notice:
    number, revision = proposal["proposal_id"], proposal["revision"]
    return Notice("success", f"Revision {revision} of proposal {number} is stored and pending.")


# --- History --------------------------------------------------------------------------------------


def _show_history(proposal: Json) -> None:
    with st.expander("History and original model output"):
        for revision in proposal["revisions"]:
            author = revision["author"] or f"the model ({proposal['model']})"
            st.caption(
                f"Revision {revision['revision']} by {escape(author)}, "
                f"{escape(revision['created_at'])}"
            )
            for change in revision["corrections"]:
                st.text(f"{change['field']}: {change['before']} → {change['after']}")
            if revision["reason"]:
                st.text(f"Reason: {revision['reason']}")
        for review in proposal["reviews"]:
            st.caption(
                f"Revision {review['revision']} {escape(review['decision'])} by "
                f"{escape(review['reviewer'])} (not verified), {escape(review['decided_at'])}"
            )
            if review["reason"]:
                st.text(f"Reason: {review['reason']}")
        st.caption("Original model output, never changed:")
        st.code(json.dumps(proposal["original_output"], ensure_ascii=False, indent=1), "json")
