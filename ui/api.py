"""The interface's only way to the application: HTTP requests to the backend.

Nothing here decides anything. Every rule is checked by the backend, and this module turns its
answers and refusals into Python values and readable errors.
"""

from typing import Any
from urllib.parse import quote

import httpx

READ_SECONDS = 30.0
# Extraction and classification stop after at most an hour, whatever is configured. The free model
# is often slow, so the interface waits instead of giving up on a request that is still working.
MODEL_SECONDS = 3700.0

Json = dict[str, Any]


class ApiError(Exception):
    """A request that failed or was refused. The message can be shown as plain text."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status  # None if the backend gave no answer


class Api:
    """One method per operation of the backend that the interface uses."""

    def __init__(self, base_url: str) -> None:
        # Requests to this machine must not go through a proxy from the environment.
        self._client = httpx.Client(base_url=base_url, timeout=READ_SECONDS, trust_env=False)

    def status(self) -> Json:
        return self._send("GET", "/status")

    # Sources

    def upload_meeting(self, metadata: bytes, transcript: bytes) -> Json:
        files = {
            "metadata": ("metadata.json", metadata, "application/json"),
            "transcript": ("transcript.txt", transcript, "text/plain"),
        }
        return self._upload("/sources/meetings", files)

    def upload_chat(self, export: bytes) -> Json:
        return self._upload(
            "/sources/chats", {"export": ("export.json", export, "application/json")}
        )

    def sources(self, cursor: Any = None) -> Json:
        return self._list("/sources", after=cursor)

    def segments(self, source_id: str, cursor: Any = None) -> Json:
        return self._list(f"/sources/{quote(source_id, safe='')}/segments", after=cursor)

    def ingestion_attempts(self, cursor: Any = None) -> Json:
        return self._list("/ingestion-attempts", before=cursor)

    def extraction(self, source_id: str) -> Json | None:
        """Return the latest run, or None if the source has not been processed."""
        try:
            return self._send("GET", f"/sources/{quote(source_id, safe='')}/extraction")
        except ApiError as error:
            if error.status == 404:
                return None
            raise

    def extract(self, source_id: str) -> Json:
        """Extract from a stored meeting. A failed run is an answer too, with its reasons."""
        path = f"/sources/{quote(source_id, safe='')}/extraction"
        return self._send("POST", path, also_answers=(502,), timeout=MODEL_SECONDS)

    # Review

    def proposals(self, cursor: Any = None, **filters: Any) -> Json:
        return self._list("/proposals", after=cursor, **filters)

    def proposal(self, proposal_id: int) -> Json:
        return self._send("GET", f"/proposals/{proposal_id}")

    def edit(
        self, proposal_id: int, revision: int, reviewer: str, reason: str, changes: Json
    ) -> Json:
        body = {
            "expected_revision": revision,
            "reviewer": reviewer,
            "reason": reason,
            "changes": changes,
        }
        return self._send("PATCH", f"/proposals/{proposal_id}", json=body)

    def decide(
        self,
        proposal_id: int,
        decision: str,
        revision: int,
        payload_sha256: str,
        reviewer: str,
        reason: str | None = None,
    ) -> Json:
        """Approve or reject exactly the revision and payload that the reviewer was shown."""
        body = {
            "expected_revision": revision,
            "payload_sha256": payload_sha256,
            "reviewer": reviewer,
        }
        if reason:
            body["reason"] = reason
        return self._send("POST", f"/proposals/{proposal_id}/{decision}", json=body)

    # Tracker

    def tracker_items(self, cursor: Any = None) -> Json:
        return self._list("/tracker/items", after=cursor)

    def write_attempts(self, cursor: Any = None) -> Json:
        return self._list("/tracker/write-attempts", before=cursor)

    def recover_writes(self) -> list[Json]:
        return self._send("POST", "/tracker/recover")

    # Questions

    def ask(self, question: str) -> Json:
        """Ask a question. "Failed" is an answer too, and says why."""
        body = {"question": question}
        return self._send(
            "POST", "/qa/query", json=body, also_answers=(502,), timeout=MODEL_SECONDS
        )

    # Digests

    def make_digest(self, channel_id: str, run_at: str | None) -> Json:
        return self._send("POST", "/digests", json={"channel_id": channel_id, "run_at": run_at})

    def digests(self, cursor: Any = None, **filters: Any) -> Json:
        return self._list("/digests", before=cursor, **filters)

    def digest(self, digest_id: int) -> Json:
        return self._send("GET", f"/digests/{digest_id}")

    def digest_file(self, digest_id: int) -> str:
        return self._request("GET", f"/digests/{digest_id}/markdown").text

    def digest_runs(self, cursor: Any = None) -> Json:
        return self._list("/digest-runs", before=cursor)

    # HTTP

    def _upload(self, path: str, files: Json) -> Json:
        """Send files. Refusals such as missing consent come with a body of the same form."""
        refusals = (403, 409, 413, 422)
        answer = self._send("POST", path, files=files, also_answers=refusals, timeout=MODEL_SECONDS)
        if "outcome" not in answer:  # refused by the web framework, before the ingestion
            raise ApiError(_explain(answer))
        return answer

    def _list(self, path: str, **parameters: Any) -> Json:
        used = {name: value for name, value in parameters.items() if value is not None}
        return self._send("GET", path, params=used)

    def _send(self, method: str, path: str, **options: Any) -> Any:
        return self._request(method, path, **options).json()

    def _request(
        self, method: str, path: str, also_answers: tuple[int, ...] = (), **options: Any
    ) -> httpx.Response:
        try:
            response = self._client.request(method, path, **options)
        except httpx.TimeoutException:
            raise ApiError(
                "The backend did not answer in time. It may still be working, so look at the "
                "result before you repeat this."
            ) from None
        except httpx.TransportError:
            raise ApiError(
                "The backend cannot be reached. Start the application with: uv run python run.py"
            ) from None
        if response.is_success or response.status_code in also_answers:
            return response
        try:
            message = _explain(response.json())
        except ValueError:
            message = f"The backend reported an internal error (HTTP {response.status_code})."
        raise ApiError(message, response.status_code)


def _explain(body: Any) -> str:
    """Turn the backend's ``detail`` into text: a sentence, or a list of invalid fields."""
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, list):
        return "; ".join(
            f"{'.'.join(map(str, problem['loc'][1:])) or 'request'}: {problem['msg']}"
            for problem in detail
        )
    return str(detail or "The backend refused the request.")
