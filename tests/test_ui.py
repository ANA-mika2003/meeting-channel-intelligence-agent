"""The interface against the real backend over real HTTP. Only the model is scripted.

Every test drives the pages the way a browser does: enter values, click, look at what is shown.
"""

import json
import re
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from pydantic import BaseModel
from streamlit.navigation.page import calc_hash
from streamlit.testing.v1 import AppTest

from app.adapters import LLMProviderError
from app.config import PROJECT_ROOT, Settings, load_settings
from app.main import create_app
from app.schemas import BatchLabels, ModelAnswer
from tests.fakes import SortingClient
from tests.test_chat import channel, make_export, message
from tests.test_extraction import NO_LINKS, ScriptedClient, answer
from tests.test_grounding import FENCE
from tests.test_proposals import METADATA, PATHS, PUMP, TRANSCRIPT, rows
from tests.test_qa import PassageClient
from ui.components import Job, Notice, Session, accept, escape, send

FENCE_ID, DECISION_ID, RISK_ID = 1, 2, 3


class ModelDouble:
    """Plays the model for all three kinds of calls, and remembers them."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.extraction: Any = ScriptedClient(
            answer(actions=[FENCE], decisions=[PATHS], risks=[PUMP]), NO_LINKS
        )
        self.answers: Any = PassageClient()
        self.classes: dict[str, str] = {}
        self.delay = 0.0

    @property
    def calls(self) -> int:
        return len(self.prompts)

    def generate_structured(self, prompt: str, response_schema: type[BaseModel]) -> Any:
        self.prompts.append(prompt)
        time.sleep(self.delay)
        if response_schema is BatchLabels:
            client: Any = SortingClient(lambda line: self.classes[line["text"]])
        else:
            client = self.answers if response_schema is ModelAnswer else self.extraction
        return client.generate_structured(prompt, response_schema)


class Backend:
    """The real application on a free local port."""

    def __init__(self, settings: Settings, model: ModelDouble | None) -> None:
        self.settings, self.model = settings, model
        config = uvicorn.Config(create_app(settings, model), port=0, log_level="error")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run)

    def __enter__(self) -> "Backend":
        self._thread.start()
        while not self._server.started:
            assert self._thread.is_alive(), "the backend did not start"
            time.sleep(0.01)
        self.url = f"http://127.0.0.1:{self._server.servers[0].sockets[0].getsockname()[1]}"
        return self

    def __exit__(self, *_: object) -> None:
        self._server.should_exit = True
        self._thread.join(10)

    def rows(self, query: str) -> list[tuple]:
        return rows(self.settings.database_path, query)


def settings_in(folder: Path, **changes: str) -> Settings:
    environ = {"DATABASE_PATH": str(folder / "ui.db"), "APP_TIMEZONE": "UTC"} | changes
    return load_settings(environ=environ, env_file=None)


@pytest.fixture
def backend(tmp_path: Path) -> Iterator[Backend]:
    settings = settings_in(tmp_path, GEMINI_API_KEY="scripted-model-needs-no-key")
    with Backend(settings, ModelDouble()) as running:
        yield running


@pytest.fixture
def browser(backend: Backend, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    monkeypatch.setenv("API_BASE_URL", backend.url)
    return open_page("overview")


def open_page(name: str, at: AppTest | None = None) -> AppTest:
    """Open a page as a click in the navigation does."""
    at = at or AppTest.from_file(str(PROJECT_ROOT / "ui" / "app.py"), default_timeout=30)
    at._page_hash = calc_hash("" if name == "overview" else name)
    at.run()
    assert not at.exception, at.exception
    return at


def click(at: AppTest, label: str) -> AppTest:
    [button] = [button for button in at.button if button.label == label]
    button.click().run()
    assert not at.exception, at.exception
    return at


def field(elements: Any, label: str) -> Any:
    """The first input with this label. Forms of other tabs can contain the same one again."""
    return next(element for element in elements if element.label == label)


def everything_shown(at: AppTest) -> str:
    """All text on the page, including tables."""
    parts = [str(element.value) for kind in TEXT_KINDS for element in at.get(kind)]
    return "\n".join([*parts, *(frame.value.to_string() for frame in at.dataframe)])


TEXT_KINDS = ("text", "markdown", "caption", "success", "info", "warning", "error", "code")


def upload_meeting(at: AppTest, **changes: Any) -> AppTest:
    open_page("sources", at)
    metadata = json.dumps(METADATA | changes).encode()
    field(at.file_uploader, "Metadata (JSON)").set_value(("m.json", metadata, "application/json"))
    field(at.file_uploader, "Transcript (text)").set_value(
        ("t.txt", TRANSCRIPT.encode(), "text/plain")
    )
    return click(at, "Upload meeting")


@pytest.fixture
def queue(browser: AppTest) -> AppTest:
    """The review queue with an action, a decision and a risk, and a reviewer's name."""
    upload_meeting(browser)
    open_page("review-queue", browser)
    field(browser.text_input, "Your name").input("Rae").run()
    return browser


def choose(at: AppTest, label: str, value: Any) -> AppTest:
    field(at.selectbox, label).set_value(value).run()
    assert not at.exception, at.exception
    return at


# --- Sources --------------------------------------------------------------------------------------


def test_an_uploaded_meeting_is_stored_and_extracted(browser: AppTest, backend: Backend) -> None:
    upload_meeting(browser)

    assert browser.success[0].value == "The source was stored."
    text = everything_shown(browser)
    assert "Model run: succeeded, 3 proposals" in text
    assert "Dan will bring the ladder." in text, "the stored text can be read"
    assert backend.rows("SELECT count(*) FROM proposals") == [(3,)]

    upload_meeting(browser)
    assert "stored already" in browser.info[0].value
    assert backend.model is not None
    assert backend.model.calls == 1


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"consent": False}, "Refused: there is no consent."),
        ({"consent": "true"}, "Refused: there is no consent."),
        ({"started_at": "yesterday"}, "Rejected: the metadata are invalid."),
    ],
)
def test_a_refused_meeting_is_explained(
    browser: AppTest, backend: Backend, changes: dict[str, Any], expected: str
) -> None:
    upload_meeting(browser, **changes)

    assert browser.error[0].value.startswith(expected)
    assert backend.rows("SELECT count(*) FROM sources") == [(0,)]
    assert backend.model is not None
    assert backend.model.calls == 0


def test_a_missing_file_sends_nothing(browser: AppTest, backend: Backend) -> None:
    click(open_page("sources", browser), "Upload meeting")

    assert browser.warning[0].value == "Choose both files first."
    assert backend.rows("SELECT count(*) FROM ingestion_attempts") == [(0,)]


def test_a_provider_outage_is_shown_and_can_be_finished_later(
    browser: AppTest, backend: Backend
) -> None:
    assert backend.model is not None
    works = backend.model.extraction
    backend.model.extraction = ScriptedClient(LLMProviderError("HTTP 503, overloaded"))
    upload_meeting(browser)
    assert browser.warning[0].value == "The source was stored."
    assert "HTTP 503, overloaded" in everything_shown(browser)

    backend.model.extraction = works
    click(browser, "Extract from this meeting")

    assert browser.success[0].value == "The extraction has ended."
    assert backend.rows("SELECT count(*) FROM proposals") == [(3,)]
    assert "Extract from this meeting" not in [button.label for button in browser.button]


def test_long_lists_have_pages(browser: AppTest, backend: Backend) -> None:
    with httpx.Client(base_url=backend.url) as client:
        for number in range(55):
            metadata = METADATA | {"consent": False, "source_id": f"refused-{number:02}"}
            files = {
                "metadata": ("m.json", json.dumps(metadata).encode()),
                "transcript": ("t.txt", b"x"),
            }
            assert client.post("/sources/meetings", files=files).status_code == 403
    open_page("sources", browser)
    assert "refused-54" in everything_shown(browser)
    assert "refused-04" not in everything_shown(browser)

    click(browser, "Next")
    assert "refused-04" in everything_shown(browser)
    assert next(b for b in browser.button if b.label == "Next").disabled

    click(browser, "Previous")
    assert "refused-54" in everything_shown(browser)


# --- Review ---------------------------------------------------------------------------------------


def test_an_approval_names_the_revision_and_hash_that_were_shown(
    queue: AppTest, backend: Backend
) -> None:
    query = "SELECT payload_sha256 FROM proposal_revisions ORDER BY proposal_id"
    sha256 = backend.rows(query)[FENCE_ID - 1][0]
    assert sha256 in everything_shown(queue)

    click(queue, "Approve revision 1")

    assert queue.success[0].value == f"Proposal {FENCE_ID} is approved."
    query = "SELECT proposal_id, revision, payload_sha256, decision, reviewer FROM reviews"
    assert backend.rows(query) == [(FENCE_ID, 1, sha256, "approved", "Rae")]
    open_page("tracker", queue)
    assert "Paint the fence" in everything_shown(queue)
    assert backend.rows("SELECT outcome FROM write_attempts") == [("created",)]


def test_an_edit_makes_a_revision_that_needs_its_own_approval(
    queue: AppTest, backend: Backend
) -> None:
    field(queue.text_input, "Owner").input("Dan Hill")
    field(queue.text_input, "Reason").input("Confirmed by phone")
    click(queue, "Save as new revision")

    assert "Revision 2 of proposal 1 is stored and pending." in queue.success[0].value
    text = everything_shown(queue)
    assert "owner: Dan Fox → Dan Hill" in text
    assert '"value": "Dan Fox"' in text, "the original model output is still there"
    assert backend.rows("SELECT count(*) FROM mock_tracker_items") == [(0,)]

    click(queue, "Approve revision 2")
    assert backend.rows("SELECT assignee FROM mock_tracker_items") == [("Dan Hill",)]


def test_a_rejection_needs_a_reason_and_writes_nothing(queue: AppTest, backend: Backend) -> None:
    click(queue, "Reject revision 1")
    assert queue.warning[0].value == "Enter a reason for the rejection."

    queue.text_input(key=f"reject-reason-{FENCE_ID}-1").input("Already done")
    click(queue, "Reject revision 1")

    assert queue.success[0].value == f"Proposal {FENCE_ID} is rejected."
    assert backend.rows("SELECT decision, reason FROM reviews") == [("rejected", "Already done")]
    assert backend.rows("SELECT count(*) FROM write_attempts") == [(0,)]


def test_a_decision_needs_a_name(browser: AppTest, backend: Backend) -> None:
    upload_meeting(browser)
    click(open_page("review-queue", browser), "Approve revision 1")

    assert browser.warning[0].value == "Enter your name first."
    assert backend.rows("SELECT count(*) FROM reviews") == [(0,)]


def test_a_stale_page_cannot_approve_what_was_not_shown(queue: AppTest, backend: Backend) -> None:
    """Somebody else edits the proposal while this page shows revision 1."""
    edit = {
        "expected_revision": 1,
        "reviewer": "Bo",
        "reason": "x",
        "changes": {"owner": "Somebody Else"},
    }
    assert httpx.patch(f"{backend.url}/proposals/{FENCE_ID}", json=edit).status_code == 200

    click(queue, "Approve revision 1")

    assert queue.error[0].value == "This did not work."
    text = everything_shown(queue)
    assert "revision 1 is not current" in text
    assert "Somebody Else" in text, "the page now shows the current revision"
    assert "Approve revision 2" in [button.label for button in queue.button]
    assert backend.rows("SELECT count(*) FROM reviews") == [(0,)]


def test_an_invalid_value_is_explained_and_kept(queue: AppTest, backend: Backend) -> None:
    field(queue.text_input, "Due date").input("next Friday")
    field(queue.text_input, "Reason").input("x")
    click(queue, "Save as new revision")

    assert "due_date" in everything_shown(queue)
    assert field(queue.text_input, "Due date").value == "next Friday", "nothing has to be retyped"
    assert backend.rows("SELECT count(*) FROM proposal_revisions") == [(3,)]


def test_decisions_and_risks_are_never_written_to_the_tracker(
    queue: AppTest, backend: Backend
) -> None:
    for proposal_id in (DECISION_ID, RISK_ID):
        choose(queue, "Proposal", proposal_id)
        click(queue, "Approve revision 1")

    assert backend.rows("SELECT count(*) FROM reviews") == [(2,)]
    assert backend.rows("SELECT count(*) FROM write_attempts") == [(0,)]


# --- One request per click ------------------------------------------------------------------------


def test_a_used_button_sends_nothing_again(queue: AppTest, backend: Backend) -> None:
    [button] = [button for button in queue.button if button.label == "Approve revision 1"]
    both_clicks = button.click().root.get_widget_states()

    queue._run(both_clicks)
    queue._run(both_clicks)  # the browser sends the second one with the old button as well

    assert not queue.exception

    assert backend.rows("SELECT count(*) FROM reviews") == [(1,)]
    assert backend.rows("SELECT count(*) FROM write_attempts") == [(1,)]


def test_a_click_during_a_request_is_ignored() -> None:
    sent = []
    job = Job("x", lambda: sent.append(1), lambda _: None)
    state = Session()

    accept(state, 0, lambda: job)
    accept(state, 0, lambda: job)  # while the first one waits or runs
    state.job = None
    accept(state, 0, lambda: job)  # queued during the request, handled after it

    assert (state.turn, state.job) == (1, None)
    accept(state, 1, lambda: job)
    assert state.job is job, "a new button works"


def test_a_rerun_during_a_request_waits_for_it_instead_of_sending_it_again() -> None:
    """The server runs the second click in a second thread, which AppTest cannot imitate."""
    is_sending, may_answer = threading.Event(), threading.Event()
    sent = []

    def call() -> str:
        sent.append(1)
        is_sending.set()
        may_answer.wait(10)
        return "stored"

    state = Session()
    job = Job("x", call, lambda result: Notice("success", result))
    accept(state, 0, lambda: job)
    first = threading.Thread(target=send, args=(state,))
    first.start()
    assert is_sending.wait(10)

    accept(state, 0, lambda: job)
    accept(state, 1, lambda: job)
    second = threading.Thread(target=send, args=(state,))
    second.start()
    second.join(0.2)
    assert second.is_alive(), "it waits, so that it can show the outcome"
    may_answer.set()
    first.join(10)
    second.join(10)

    assert len(sent) == 1
    assert state.notice == Notice("success", "stored")
    assert (state.turn, state.job) == (1, None)


def test_a_missing_input_uses_up_nothing() -> None:
    state = Session()

    accept(state, 0, lambda: Notice("warning", "Enter your name first."))

    assert (state.turn, state.job) == (0, None)
    assert state.notice is not None


# --- Questions ------------------------------------------------------------------------------------


def ask(at: AppTest, question: str) -> AppTest:
    open_page("ask-intelligence", at)
    field(at.text_input, "Question").input(question)
    return click(at, "Ask")


def test_an_answer_is_shown_with_its_citations(queue: AppTest, backend: Backend) -> None:
    assert backend.model is not None
    backend.model.answers = PassageClient(
        [("The paths will be gravel.", [("We go with gravel paths", "We go with gravel paths")])]
    )
    ask(queue, "Which paths do we build?")

    text = everything_shown(queue)
    assert "The paths will be gravel." in text
    assert "“We go with gravel paths”" in text
    assert "said in a source" in text
    calls = backend.model.calls
    open_page("tracker", queue)
    open_page("ask-intelligence", queue)
    assert "The paths will be gravel." in everything_shown(queue)
    assert backend.model.calls == calls, "looking at an answer again asks nothing"


def test_not_found_and_failed_are_different_answers(queue: AppTest, backend: Backend) -> None:
    assert backend.model is not None
    backend.model.answers = PassageClient([], LLMProviderError("HTTP 429, quota used up"))

    ask(queue, "Who painted the fence?")
    assert queue.info[0].value.startswith("Not found.")

    ask(queue, "Who painted the fence?")
    assert queue.error[0].value.startswith("No answer was obtained.")
    assert "HTTP 429, quota used up" in everything_shown(queue)


# --- Digest ---------------------------------------------------------------------------------------


def test_a_preview_can_be_made_read_and_downloaded(browser: AppTest, backend: Backend) -> None:
    started = datetime.now(UTC) - timedelta(minutes=2)
    upload_meeting(browser, channel_id="beds", started_at=started.isoformat(timespec="seconds"))
    open_page("review-queue", browser)
    field(browser.text_input, "Your name").input("Rae").run()
    choose(browser, "Proposal", DECISION_ID)
    click(browser, "Approve revision 1")

    click(open_page("daily-digest", browser), "Make preview")

    assert browser.success[0].value == "Digest 1 is ready."
    text = everything_shown(browser)
    assert "Decided: Use gravel paths" in text
    assert "We go with gravel paths" in text
    assert "preview made by hand" in field(browser.selectbox, "Digest").options[0]
    assert browser.get("download_button")
    assert backend.rows("SELECT started_by, outcome FROM digest_runs") == [("manual", "created")]


# --- Without a model, without a backend -----------------------------------------------------------


def test_without_a_key_only_the_model_functions_are_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with Backend(settings_in(tmp_path), None) as backend:
        monkeypatch.setenv("API_BASE_URL", backend.url)
        at = open_page("overview")
        assert "no model is configured" in everything_shown(at)

        open_page("ask-intelligence", at)
        assert "GEMINI_API_KEY" in at.warning[0].value
        assert field(at.button, "Ask").disabled

        upload_meeting(at)
        assert at.warning[0].value == "The source was stored."
        assert "not extracted" in everything_shown(at)
        assert field(at.button, "Upload and classify").disabled
        assert field(at.button, "Extract from this meeting").disabled
        for name in ("review-queue", "tracker", "daily-digest"):
            open_page(name, at)
            assert not at.error


def test_a_backend_that_is_gone_is_reported(browser: AppTest, backend: Backend) -> None:
    backend.__exit__()

    browser.run()

    assert browser.error[0].value == "The application is not available."
    assert "uv run python run.py" in browser.text[0].value


# --- Safety ---------------------------------------------------------------------------------------

ATTACK = "![x](https://evil.test/a.png) <img src=x onerror=alert(1)> [link](https://evil.test)"


def test_source_text_is_never_interpreted(browser: AppTest, backend: Backend) -> None:
    assert backend.model is not None
    backend.model.classes = {ATTACK: "question"}
    sent = (datetime.now(UTC) - timedelta(minutes=1)).isoformat(timespec="seconds")
    export = make_export(
        messages=[message(1, "beds", ATTACK, timestamp=sent, author="**Ana** Lima")],
        channels=[channel("beds", name="Beds <b>", members=["**Ana** Lima"]), channel("tools")],
        exported_at=sent,
    )
    open_page("sources", browser)
    data = ("c.json", json.dumps(export).encode(), "application/json")
    field(browser.file_uploader, "Chat export (JSON)").set_value(data)
    click(browser, "Upload and classify")
    interpreted = [formatted_text(browser)]
    open_page("review-queue", browser)
    field(browser.text_input, "Your name").input("<b>Rae</b>").run()
    assert ATTACK in [text.value for text in browser.text]
    interpreted.append(formatted_text(browser))
    click(browser, "Approve revision 1")
    click(open_page("daily-digest", browser), "Make preview")
    assert any(ATTACK in text.value for text in browser.text)
    interpreted.append(formatted_text(browser))

    for text in interpreted:
        assert "](https" not in text
        assert "<img" not in text
        assert "<b>" not in text.replace(r"\<b\>", "")
        assert "**Ana**" not in text


def formatted_text(at: AppTest) -> str:
    """Everything that Streamlit would interpret as Markdown, with the labels of expanders."""
    kinds = ("markdown", "caption", "success", "info", "warning", "error", "subheader", "title")
    parts = [str(element.value) for kind in kinds for element in at.get(kind)]
    return "\n".join([*parts, *(box.label for box in at.expander)])


def test_escaped_text_keeps_no_active_character() -> None:
    escaped = escape("a\n# b :smile: $x$ `c` https://evil.test *d* _e_ |")

    assert "\n" not in escaped
    assert re.sub(r"\\[!-/:-@\[-`{-~]", "", escaped).replace(" ", "").isalnum()


def test_the_interface_can_only_use_http() -> None:
    """No way around the API: no application code, database, model or raw HTML."""
    for path in (PROJECT_ROOT / "ui").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        modules = re.findall(r"^(?:from|import) ([\w.]+)", source, re.MULTILINE)
        allowed = {"ui", "streamlit", "httpx", *sys.stdlib_module_names} - {"sqlite3"}
        assert {module.split(".")[0] for module in modules} <= allowed, path.name
        for word in ("unsafe_allow_html", "st.html", "components.v1", "GEMINI_API_KEY="):
            assert word not in source, path.name
