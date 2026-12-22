"""Building blocks of the pages: safe text, notices, lists, and requests that are sent only once."""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, NamedTuple

import streamlit as st

from ui.api import ApiError, Json


class Notice(NamedTuple):
    """The outcome of the last operation. ``detail`` may contain text from a source."""

    level: str  # success, info, warning or error
    title: str
    detail: str = ""


class Job(NamedTuple):
    """A request to the backend that a person has asked for."""

    label: str
    call: Callable[[], Any]
    done: Callable[[Any], Notice | None]


@dataclass
class Session:
    """What one browser tab remembers between reruns.

    This is one plain object on purpose. Streamlit may interrupt a script at any access to
    ``st.session_state``, and the result of a request must not get lost that way.
    """

    turn: int = 0  # goes up with every accepted request
    job: Job | None = None
    notice: Notice | None = None
    question: str = ""
    answer: Json | None = None
    cursors: dict[str, list[Any]] = field(default_factory=dict)
    lock: Any = field(default_factory=Lock)  # held while a request is accepted or sent


def session() -> Session:
    if "session" not in st.session_state:
        st.session_state.session = Session()
    return st.session_state.session


# --- Requests -------------------------------------------------------------------------------------


# A click during a rerun starts a second thread for the same tab, while the first one may still be
# waiting for the backend. That is why accepting and sending are protected by a lock.


def accept(state: Session, turn: int, prepare: Callable[[], Job | Notice]) -> None:
    """Take on a request, unless its button is from an earlier turn.

    A second click on the same button arrives with the old number. So a double click, or a click
    while a request is running, never sends a request twice.
    """
    if not state.lock.acquire(blocking=False):
        return
    try:
        if turn != state.turn or state.job is not None:
            return
        prepared = prepare()
        if isinstance(prepared, Notice):  # an input is missing, so nothing is sent
            state.notice = prepared
            return
        state.turn += 1
        state.job = prepared
    finally:
        state.lock.release()


def send(state: Session) -> None:
    """Send the accepted request and remember its outcome.

    If another thread is sending it already, this only waits until that has ended. Nothing of
    Streamlit is used in here, because that could interrupt the thread before the outcome is kept.
    """
    with state.lock:
        if state.job is None:
            return
        try:
            state.notice = state.job.done(state.job.call())
        except ApiError as error:
            state.notice = Notice("error", "This did not work.", str(error))
        finally:
            state.job = None


def request_button(
    label: str,
    key: str,
    prepare: Callable[[], Job | Notice],
    *,
    in_form: bool = False,
    **options: Any,
) -> None:
    """Show a button that sends one request. ``prepare`` runs at the click and reads the inputs."""
    state = session()
    button = st.form_submit_button if in_form else st.button
    # The number is part of the key, so a used button does not exist any more.
    button(
        label,
        key=f"{key}-{state.turn}",
        on_click=accept,
        args=(state, state.turn, prepare),
        **options,
    )


def run_job() -> None:
    """Send the accepted request, if there is one, and then show the page with its outcome."""
    state = session()
    if (job := state.job) is None:
        return
    with st.spinner(job.label):
        send(state)
    st.rerun()


def show_notice() -> None:
    """Show the outcome of the last operation once."""
    state = session()
    if state.notice is None:
        return
    notice, state.notice = state.notice, None
    boxes = {"success": st.success, "info": st.info, "warning": st.warning, "error": st.error}
    boxes[notice.level](notice.title)
    if notice.detail:
        st.text(notice.detail)


# --- Text -----------------------------------------------------------------------------------------
# Text from sources, people and models is shown with st.text or in a table, which interpret nothing.
# Captions and labels do interpret Markdown, so text for them is escaped. Otherwise a message could
# show a link, or load an image from another server.


def escape(text: Any) -> str:
    """Make text harmless inside a caption or label."""
    line = " ".join(str(text).split())
    return re.sub(r"([!-/:-@\[-`{-~])", r"\\\1", line)


def readable(name: str) -> str:
    """Turn a field name of the API into words."""
    return name.replace("_", " ")


def facts(values: Mapping[str, Any]) -> None:
    """Show names and values below each other. Values are plain text."""
    for name, value in values.items():
        left, right = st.columns([1, 4])
        left.caption(readable(name))
        right.text("–" if value in (None, "", []) else str(value))


def evidence(entries: Sequence[Json]) -> None:
    """Show literal quotes with their origin."""
    for entry in entries:
        with st.container(border=True):
            st.text(f"“{entry['quote']}”")
            origin = [entry["speaker"], entry["timestamp"], entry["segment_id"]]
            if entry["field"] != "evidence":
                origin.append(f"supports: {readable(entry['field'])}")
            st.caption(" · ".join(map(escape, origin)))


def table(rows: Sequence[Json], columns: Mapping[str, str], empty: str) -> None:
    """Show the given fields of each row under readable headings."""
    if not rows:
        st.info(empty)
        return
    st.dataframe(
        [{heading: row[name] for name, heading in columns.items()} for row in rows],
        hide_index=True,
    )


# --- Lists ----------------------------------------------------------------------------------------


def page_of(key: str, fetch: Callable[[Any], Json]) -> list[Json]:
    """Fetch the current page of a list and show buttons for the pages before and after it."""
    trail = session().cursors.setdefault(key, [None])
    page = fetch(trail[-1])
    following = page["next_cursor"]
    if len(trail) > 1 or following is not None:
        back, onward, position = st.columns([1, 1, 4])
        back.button("Previous", key=f"{key}-back", on_click=trail.pop, disabled=len(trail) == 1)
        onward.button(
            "Next",
            key=f"{key}-next",
            on_click=trail.append,
            args=(following,),
            disabled=following is None,
        )
        position.caption(f"Page {len(trail)}")
    return page["items"]


def needs_model(status: Json, what: str) -> bool:
    """Say clearly if a function is unavailable. Returns whether the model is configured."""
    if status["model_configured"]:
        st.caption(
            f"{what} sends text to Google ({escape(status['model'])}). Use synthetic data only."
        )
        return True
    st.warning(
        f"{what} is not available, because no model is configured. Set GEMINI_API_KEY in the file "
        ".env and restart the application."
    )
    return False
