"""All pages except the review queue. Each one shows what the backend returns, unchanged."""

from datetime import datetime
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st

from ui.api import Api, Json
from ui.components import (
    Job,
    Notice,
    escape,
    evidence,
    facts,
    needs_model,
    page_of,
    request_button,
    session,
    table,
)

# --- Overview -------------------------------------------------------------------------------------


def overview(api: Api, status: Json) -> None:
    st.write(
        "Meetings and chat exports become proposals with literal quotes. Nothing is final until a "
        "person approves it. Only approved actions reach the tracker."
    )
    figures = {
        "Sources": status["sources"],
        "Waiting for review": status["proposals"]["pending"],
        "Approved": status["proposals"]["approved"],
        "Rejected": status["proposals"]["rejected"],
        "Tracker writes": status["tracker_writes"],
        "Digests": status["digests"],
    }
    for column, (name, value) in zip(st.columns(len(figures)), figures.items(), strict=True):
        column.metric(name, value)

    if not status["sources"]:
        st.info("No source is stored yet. Run: uv run python seed.py, or upload a file.")
    if status["unfinished_writes"]:
        st.warning(
            f"{status['unfinished_writes']} approved actions are not in the tracker yet. "
            "See the page Tracker."
        )
    st.subheader("What is available")
    model = "available" if status["model_configured"] else "not available, no model is configured"
    facts(
        {
            "Without a model": "Upload meetings, review, tracker, digest",
            "With a model": f"Extraction, chat classification, questions: {model}",
            "Next digest": _next_digest(status),
        }
    )
    if not status["model_configured"]:
        st.caption("To use a model, set GEMINI\\_API\\_KEY in the file .env and restart.")


def _next_digest(status: Json) -> str:
    if status["next_digest_at"] is None:
        return "The scheduler is not running."
    return f"{_minute(status['next_digest_at'])} ({status['timezone']}), for every channel"


def _minute(moment: str) -> str:
    return datetime.fromisoformat(moment).strftime("%Y-%m-%d %H:%M")


# --- Sources --------------------------------------------------------------------------------------

OUTCOMES = {
    "accepted": ("success", "The source was stored."),
    "duplicate": ("info", "This source is stored already. Nothing was added."),
    "refused_without_consent": ("error", "Refused: there is no consent. Nothing was stored."),
    "rejected_conflict": ("error", "Rejected: a different source with this ID is stored."),
    "rejected_too_large": ("error", "Rejected: the file is too large. Nothing was stored."),
    "rejected_invalid_metadata": ("error", "Rejected: the metadata are invalid."),
    "rejected_as_malformed": ("error", "Rejected: the file is malformed. Nothing was stored."),
}


def sources(api: Api, status: Json) -> None:
    stored, meeting, chat, log = st.tabs(
        ["Stored sources", "Upload meeting", "Upload chat export", "Ingestion log"]
    )
    with stored:
        _stored_sources(api, status)
    with meeting, st.form("meeting"):
        st.file_uploader("Metadata (JSON)", type="json", key="metadata")
        st.file_uploader("Transcript (text)", type="txt", key="transcript")
        if status["model_configured"]:
            st.caption(
                "After the consent check, the transcript is sent to Google for extraction. This "
                "can take several minutes. Use synthetic data only."
            )
        else:
            st.caption("The meeting is stored, but not extracted: no model is configured.")
        request_button("Upload meeting", "upload-meeting", partial(_meeting_job, api), in_form=True)
    with chat:
        available = needs_model(status, "Chat classification")
        with st.form("chat"):
            st.file_uploader("Chat export (JSON)", type="json", key="export")
            st.caption(
                "Direct messages and channels without consent are left out first. If some messages "
                "stay unclassified, upload the same file again."
            )
            request_button(
                "Upload and classify",
                "upload-chat",
                partial(_chat_job, api),
                in_form=True,
                disabled=not available,
            )
    with log:
        table(
            page_of("ingestion-attempts", api.ingestion_attempts),
            {
                "attempted_at": "Time",
                "source_id": "Source",
                "outcome": "Outcome",
                "reason": "Reason",
            },
            "Nothing has been ingested yet.",
        )


def _meeting_job(api: Api) -> Job | Notice:
    metadata, transcript = st.session_state.metadata, st.session_state.transcript
    if metadata is None or transcript is None:
        return Notice("warning", "Choose both files first.")
    call = partial(api.upload_meeting, metadata.getvalue(), transcript.getvalue())
    return Job("Storing and extracting. This can take minutes.", call, _describe_upload)


def _chat_job(api: Api) -> Job | Notice:
    export = st.session_state.export
    if export is None:
        return Notice("warning", "Choose a file first.")
    call = partial(api.upload_chat, export.getvalue())
    return Job("Storing and classifying. This can take minutes.", call, _describe_upload)


def _describe_upload(result: Json) -> Notice:
    """Say what happened to the file, and separately what the model did with it."""
    level, title = OUTCOMES.get(result["outcome"], ("info", "The backend answered."))
    lines = [result["reason"]]
    run = result.get("extraction") or result.get("classification")
    problem = result.get("extraction_problem") or result.get("classification_problem")
    if run:
        lines += _describe_run(run)
        if run["status"] in ("partial", "failed"):
            level = "warning"
    if result.get("discarded_as_noise") is not None:
        lines.append(f"Messages discarded as noise: {result['discarded_as_noise']}")
    if problem:
        level = "warning"
        lines.append(problem)
    return Notice(level, title, "\n".join(filter(None, lines)))


def _describe_run(run: Json) -> list[str]:
    parts = [f"Model run: {run['status']}, {run['proposals']} proposals"]
    done = sum(chunk["status"] == "completed" for chunk in run["chunks"])
    parts.append(f"Parts processed: {done} of {len(run['chunks'])}")
    parts += [chunk["problem"] for chunk in run["chunks"] if chunk["problem"]]
    return parts + run["problems"]


def _stored_sources(api: Api, status: Json) -> None:
    items = page_of("sources", api.sources)
    table(
        items,
        {
            "source_id": "Source",
            "source_type": "Type",
            "title": "Title",
            "started_at": "Start",
            "channel_id": "Channel",
            "segment_count": "Segments",
        },
        "No source is stored yet.",
    )
    if not items:
        return
    chosen = st.selectbox("Source", [item["source_id"] for item in items])
    source = next(item for item in items if item["source_id"] == chosen)
    run = api.extraction(chosen)
    facts({"Model run": "\n".join(_describe_run(run)) if run else "Not processed by a model yet"})
    if source["source_type"] == "meeting" and (run is None or run["status"] in _UNFINISHED):
        available = needs_model(status, "Extraction")
        request_button(
            "Extract from this meeting",
            "extract",
            lambda: Job(
                "Extracting. This can take minutes.",
                partial(api.extract, chosen),
                _describe_extract,
            ),
            disabled=not available,
        )
    with st.expander("Stored text"):
        table(
            page_of(f"segments-{chosen}", partial(api.segments, chosen)),
            {"timestamp": "Time", "speaker": "Speaker", "text": "Text"},
            "No text is stored for this source.",
        )


_UNFINISHED = ("partial", "failed")


def _describe_extract(run: Json) -> Notice:
    level = {"failed": "error", "partial": "warning"}.get(run["status"], "success")
    return Notice(level, "The extraction has ended.", "\n".join(_describe_run(run)))


# --- Tracker --------------------------------------------------------------------------------------


def tracker(api: Api, status: Json) -> None:
    st.caption(
        "A local stand-in for a real tracker. It also holds sample items of other people. This "
        "application writes only approved actions, each one once."
    )
    open_writes = status["unfinished_writes"]
    if open_writes:
        st.warning(f"{open_writes} approved actions are not in the tracker yet.")
        request_button(
            "Write them now",
            "recover",
            lambda: Job("Writing to the tracker.", api.recover_writes, _describe_recovery),
        )
    items, log = st.tabs(["Items", "Write log"])
    with items:
        shown = page_of("tracker-items", api.tracker_items)
        table(
            shown,
            {
                "item_id": "ID",
                "title": "Title",
                "assignee": "Assignee",
                "due_date": "Due date",
                "status": "Status",
            },
            "The tracker is empty.",
        )
        if shown:
            chosen = st.selectbox("Item", [item["item_id"] for item in shown])
            item = next(item for item in shown if item["item_id"] == chosen)
            st.text(item["description"] or "This item has no description.")
    with log:
        table(
            page_of("write-attempts", api.write_attempts),
            {
                "attempted_at": "Time",
                "proposal_id": "Proposal",
                "outcome": "Outcome",
                "reason": "Reason",
                "tracker_item_id": "Item",
            },
            "Nothing has been written yet.",
        )


def _describe_recovery(attempts: list[Json]) -> Notice:
    lines = [f"Proposal {a['proposal_id']}: {a['outcome']}, {a['reason']}" for a in attempts]
    clean = all(a["outcome"] in ("created", "deduplicated") for a in attempts)
    return Notice(
        "success" if clean else "warning", "The open writes were tried.", "\n".join(lines)
    )


# --- Questions ------------------------------------------------------------------------------------

ANSWERS = {
    "answered": ("success", "Answered. Every statement below has a verified quote."),
    "not_found": ("info", "Not found. The available sources do not answer this question."),
    "failed": ("error", "No answer was obtained. This says nothing about the sources."),
}
BASIS = {
    "discussion": "said in a source, not reviewed",
    "approved_record": "approved record",
    "human_correction": "set by a reviewer, the source does not say it",
}


def ask(api: Api, status: Json) -> None:
    available = needs_model(status, "Asking a question")
    with st.form("question"):
        st.text_input(
            "Question", key="question", max_chars=500, placeholder="Which depots launch first?"
        )
        request_button(
            "Ask", "ask", partial(_question_job, api), in_form=True, disabled=not available
        )
    state = session()
    if state.answer is None:
        return
    answer = state.answer
    st.subheader("Answer")
    st.text(state.question)
    level, title = ANSWERS[answer["status"]]
    {"success": st.success, "info": st.info, "error": st.error}[level](title)
    if answer["problem"]:
        st.text(answer["problem"])
    for claim in answer["claims"]:
        with st.container(border=True):
            st.text(claim["text"])
            for citation in claim["citations"]:
                _show_citation(citation)
    with st.expander(f"What the search found ({len(answer['passages'])} passages)"):
        table(
            answer["passages"],
            {
                "rank": "Rank",
                "source_title": "Source",
                "timestamp": "Time",
                "speaker": "Speaker",
                "text": "Text",
            },
            "Nothing.",
        )


def _question_job(api: Api) -> Job | Notice:
    question = st.session_state.question.strip()
    if len(question) < 3:
        return Notice("warning", "Enter a question first.")
    state = session()

    def done(answer: Json) -> Notice | None:
        state.question, state.answer = question, answer
        return None

    return Job("Searching and asking the model.", partial(api.ask, question), done)


def _show_citation(citation: Json) -> None:
    st.text(f"“{citation['quote']}”")
    origin = [citation["source_title"], citation["speaker"], citation["timestamp"]]
    origin += [citation["segment_id"], BASIS[citation["basis"]]]
    st.caption(" · ".join(map(escape, origin)))
    if citation["record_excerpt"]:
        st.caption("The approved record says:")
        st.text(citation["record_excerpt"])


# --- Digest ---------------------------------------------------------------------------------------

SECTIONS = {
    "moved": "Things that moved",
    "needs_attention": "Needs attention",
    "to_decide": "To decide",
}
MADE_BY = {"schedule": "scheduled", "manual": "preview made by hand"}


def digest(api: Api, status: Json) -> None:
    st.caption(f"Next scheduled digest: {escape(_next_digest(status))}")
    stored, preview, log = st.tabs(["Digests", "Make a preview", "Run log"])
    with stored:
        _stored_digests(api)
    with preview:
        _preview_form(api, status)
    with log:
        table(
            page_of("digest-runs", api.digest_runs),
            {
                "ran_at": "Time",
                "started_by": "Started by",
                "channel_id": "Channel",
                "local_date": "Day",
                "slot": "Slot",
                "outcome": "Outcome",
                "reason": "Reason",
            },
            "No digest has been made yet.",
        )


def _preview_form(api: Api, status: Json) -> None:
    if not status["channels"]:
        st.info("No channel is stored yet.")
        return
    st.write(
        "A preview shows what was said and approved by a given time. It is stored, but the "
        "scheduled digest is made all the same."
    )
    now = datetime.now(ZoneInfo(status["timezone"]))
    with st.form("preview"):
        st.selectbox("Channel", status["channels"], key="channel")
        st.radio("Time", ["Now", "A time in the past"], key="when", horizontal=True)
        day, clock = st.columns(2)
        day.date_input("Day in the past", now.date(), max_value=now.date(), key="day")
        clock.time_input(f"Time ({status['timezone']})", now.time(), key="clock", step=60)
        st.caption(
            "Approvals count from the moment they were given. A past day shows nothing that was "
            "approved later."
        )
        request_button(
            "Make preview", "preview", partial(_preview_job, api, status["timezone"]), in_form=True
        )


def _preview_job(api: Api, timezone: str) -> Job:
    state = st.session_state
    run_at = None
    if state.when != "Now":
        moment = datetime.combine(state.day, state.clock, tzinfo=ZoneInfo(timezone))
        run_at = moment.isoformat()

    def done(made: Json) -> Notice:
        return Notice("success", f"Digest {made['digest_id']} is ready.")

    return Job("Making the digest.", partial(api.make_digest, state.channel, run_at), done)


def _stored_digests(api: Api) -> None:
    items = page_of("digests", api.digests)
    if not items:
        st.info("No digest has been made yet.")
        return
    labels = {
        item["digest_id"]: f"{item['digest_id']}: {item['channel_name']}, {item['local_date']} "
        f"{item['slot'][:5]}, {MADE_BY[item['started_by']]}"
        for item in items
    }
    chosen: Any = st.selectbox("Digest", list(labels), format_func=labels.__getitem__)
    shown = api.digest(chosen)
    st.text(f"Covers {_minute(shown['starts_at'])} to {_minute(shown['cutoff'])}")
    for note in shown["notes"]:
        st.info(escape(note))
    for name, heading in SECTIONS.items():
        st.subheader(heading)
        for item in shown["content"][name]:
            st.text(item["text"])
            with st.expander(f"Evidence and approval of proposal {item['proposal_id']}"):
                st.caption(escape(item["source_title"]))
                evidence(item["evidence"])
                facts(
                    {
                        "Approved by": item["reviewer"],
                        "Approved at": item["approved_at"],
                        "Corrected": ", ".join(item["human_corrected_fields"]),
                    }
                )
        if not shown["content"][name]:
            st.caption("Nothing.")
    st.download_button(
        "Download as Markdown",
        api.digest_file(chosen),
        file_name=f"digest-{shown['channel_id']}-{shown['local_date']}-{chosen}.md",
        mime="text/markdown",
        on_click="ignore",
    )
