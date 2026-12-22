"""The interface: navigation and connection. Start it together with the backend, using run.py."""

import os
from functools import partial

import streamlit as st

from ui import pages, review
from ui.api import Api, ApiError
from ui.components import escape, run_job, show_notice

PAGES = (
    ("Overview", pages.overview, ":material/home:"),
    ("Sources", pages.sources, ":material/folder_open:"),
    ("Review Queue", review.queue, ":material/fact_check:"),
    ("Tracker", pages.tracker, ":material/checklist:"),
    ("Ask Intelligence", pages.ask, ":material/search:"),
    ("Daily Digest", pages.digest, ":material/today:"),
)

# Streamlit would load the image of a named icon or an emoji for the browser tab from the internet.
ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    '<path fill="#1f5fbf" d="M4 5h24v17H14l-7 6v-6H4z"/></svg>'
)


@st.cache_resource
def connect(base_url: str) -> Api:
    """Share one HTTP client between all reruns and browser tabs."""
    return Api(base_url)


def main() -> None:
    st.set_page_config("Meeting & Channel Intelligence", ICON, layout="wide")
    api = connect(os.environ.get("API_BASE_URL", "http://127.0.0.1:8000"))
    run_job()
    try:
        status = api.status()
    except ApiError as error:
        st.title("Meeting & Channel Intelligence")
        st.error("The application is not available.")
        st.text(str(error))
        st.button("Try again")
        return

    page = st.navigation(
        [
            st.Page(
                partial(show, api, status),
                title=title,
                icon=icon,
                url_path=title.lower().replace(" ", "-"),
                default=show is pages.overview,
            )
            for title, show, icon in PAGES
        ]
    )
    with st.sidebar:
        st.caption(f"Version {escape(status['version'])}. Runs on this computer only.")
        st.caption(
            f"Model: {escape(status['model'])}"
            if status["model_configured"]
            else "Model: not configured"
        )
    st.title(page.title)
    show_notice()
    try:
        page.run()
    except ApiError as error:
        st.error("This page could not be loaded completely.")
        st.text(str(error))


main()
