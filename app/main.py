"""FastAPI application: routing and request validation only, no business logic."""

import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Path, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from app import (
    __version__,
    approval,
    chat,
    digest_runs,
    ingestion,
    proposals,
    qa,
    status,
    tracker,
)
from app.adapters import LLMClient, StreamSource, create_llm_client
from app.config import ConfigurationError, Settings, load_settings
from app.db import initialize_database
from app.scheduler import create_scheduler, next_run
from app.schemas import (
    AnswerStatus,
    ApprovalRequest,
    ApprovalResult,
    ChatUploadResult,
    Digest,
    DigestRequest,
    DigestRun,
    DigestSummary,
    EditRequest,
    ExtractionRun,
    Identifier,
    IngestionAttempt,
    IngestionOutcome,
    MeetingUploadResult,
    Page,
    Proposal,
    ProposalDetail,
    ProposalStatus,
    QuestionRequest,
    QuestionResponse,
    RejectionRequest,
    RunStatus,
    Segment,
    SourceSummary,
    SystemStatus,
    TrackerItem,
    WriteAttempt,
    WriteOutcome,
)

# The files plus room for the multipart headers. All other requests are small JSON objects.
MAX_UPLOAD_BYTES = {
    "/sources/meetings": ingestion.MAX_TRANSCRIPT_BYTES + ingestion.MAX_METADATA_BYTES + 16 * 1024,
    "/sources/chats": chat.MAX_EXPORT_BYTES + 16 * 1024,
}
MAX_JSON_BYTES = 64 * 1024

STATUS_BY_OUTCOME = {
    IngestionOutcome.ACCEPTED: 201,
    IngestionOutcome.DUPLICATE: 200,
    IngestionOutcome.REFUSED_WITHOUT_CONSENT: 403,
    IngestionOutcome.REJECTED_CONFLICT: 409,
    IngestionOutcome.REJECTED_TOO_LARGE: 413,
    IngestionOutcome.REJECTED_INVALID_METADATA: 422,
    IngestionOutcome.REJECTED_AS_MALFORMED: 422,
}

EXTRACTION_ERRORS = {
    403: "The source has no valid consent",
    404: "No stored source has this ID",
    409: "This source is being processed by another request",
    503: "The model is not configured",
}

REVIEW_ERRORS = {
    403: "The source has no valid consent",
    404: "No proposal has this ID",
    409: "The proposal is not in the state that the request assumes",
}

DIGEST_ERRORS = {
    403: "A cited source has no valid consent",
    404: "Nothing is stored under this ID",
}

PageLimit = Annotated[int, Query(ge=1, le=200)]
RowCursor = Annotated[int, Query(ge=0, le=ingestion.MAX_ROW_ID)]
NewestFirstCursor = Annotated[int, Query(ge=1, le=ingestion.MAX_ROW_ID)]
ProposalId = Annotated[int, Path(ge=1, le=ingestion.MAX_ROW_ID)]
DigestId = Annotated[int, Path(ge=1, le=ingestion.MAX_ROW_ID)]


class HealthResponse(BaseModel):
    """Liveness only: the API process is up. It says nothing about the LLM or other services."""

    status: Literal["ok"] = "ok"
    version: str = __version__


async def limit_request_size(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Refuse oversized requests before the framework saves an upload to a temporary file.

    The size must be declared up front. Chunked requests declare none, so they are refused; the
    server itself makes sure that a body is no longer than declared. Without either header, HTTP
    defines that there is no body.
    """
    if request.method in ("POST", "PATCH"):
        maximum = MAX_UPLOAD_BYTES.get(request.url.path, MAX_JSON_BYTES)
        declared = request.headers.get("content-length", "0")
        if "transfer-encoding" in request.headers or not declared.isdecimal():
            return JSONResponse({"detail": "A Content-Length header is required."}, 411)
        if len(declared) > 12 or int(declared) > maximum:
            return JSONResponse({"detail": f"The request is larger than {maximum} bytes."}, 413)
    return await call_next(request)


def is_from_another_site(request: Request, own_hosts: set[str]) -> bool:
    """Recognize requests that another website makes through the browser of the user.

    There is no login, so being on this machine is all that protects the API. A browser names the
    page behind a request in ``Origin``, and the name used to reach this server in ``Host``. The
    second check stops a website whose own name was pointed at 127.0.0.1.
    """
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    foreign_origin = origin is not None and origin != f"{request.url.scheme}://{host}"
    return foreign_origin or host.rsplit(":", 1)[0] not in own_hosts


async def hide_rejected_input(request: Request, error: RequestValidationError) -> JSONResponse:
    """Report which parameter is wrong. FastAPI's default answer would repeat its value."""
    problems = [
        # The name of an unexpected field is input as well.
        {
            "loc": item["loc"][:-1] if item["type"] == "extra_forbidden" else item["loc"],
            "msg": item["msg"],
        }
        for item in error.errors()
    ]
    return JSONResponse({"detail": problems}, 422)


async def explain_refused_review(_: Request, error: proposals.ProcessingError) -> JSONResponse:
    """Answer a refused review, execution or digest. These messages never contain source content."""
    status = 409
    if isinstance(error, approval.ProposalNotFoundError | digest_runs.ChannelNotFoundError):
        status = 404
    elif isinstance(error, proposals.ConsentMissingError):
        status = 403
    elif isinstance(error, approval.InvalidChangeError | digest_runs.InvalidRunTimeError):
        status = 422
    return JSONResponse({"detail": str(error)}, status)


def create_app(settings: Settings | None = None, llm_client: LLMClient | None = None) -> FastAPI:
    """Build the application.

    A factory rather than a module-level ``app`` keeps imports free of side effects, makes invalid
    configuration fail at startup, and lets tests pass their own settings. The database is created
    and the scheduler runs when the server starts, not when the application is built. The model
    client is created when it is first needed, so that everything else works without an API key.
    """
    settings = settings if settings is not None else load_settings()
    database_path = settings.database_path

    own_hosts = {settings.api_host, "127.0.0.1", "localhost"}

    review_responses = {code: {"description": text} for code, text in REVIEW_ERRORS.items()}

    def get_llm_client() -> LLMClient:
        return llm_client or create_llm_client(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        initialize_database(database_path)
        tracker.log_interrupted(database_path)
        scheduler = create_scheduler(settings)
        scheduler.start()
        app.state.scheduler = scheduler
        try:
            yield
        finally:
            scheduler.shutdown()  # waits for a job that is running

    app = FastAPI(
        title="Meeting & Channel Intelligence Agent", version=__version__, lifespan=lifespan
    )
    app.state.settings = settings
    app.middleware("http")(limit_request_size)

    @app.middleware("http")
    async def refuse_other_sites(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if is_from_another_site(request, own_hosts):
            return JSONResponse({"detail": "Requests from other websites are refused."}, 403)
        return await call_next(request)

    app.add_exception_handler(RequestValidationError, hide_rejected_input)
    app.add_exception_handler(proposals.ProcessingError, explain_refused_review)

    @app.get("/health", tags=["system"])
    def health() -> HealthResponse:
        """Report that the API process is running and serving requests."""
        return HealthResponse()

    @app.get("/status", tags=["system"])
    def read_status(request: Request) -> SystemStatus:
        """Show what is configured, without secrets, and how much is stored."""
        scheduler = getattr(request.app.state, "scheduler", None)
        return status.read_status(database_path, settings, next_run(scheduler))

    @app.post(
        "/sources/meetings",
        tags=["ingestion"],
        status_code=201,
        responses={
            code: {"model": MeetingUploadResult} for code in sorted({*STATUS_BY_OUTCOME.values()})
        },
    )
    def ingest_meeting(
        metadata: UploadFile, transcript: UploadFile, response: Response
    ) -> MeetingUploadResult:
        """Ingest a meeting from a JSON metadata file and a text transcript, then extract from it.

        File names are ignored. The status code reflects the ingestion outcome. A new meeting
        is sent to the model before this returns, which can take minutes; `extraction` holds the
        result.
        """
        result = proposals.ingest_and_extract(
            database_path,
            StreamSource(metadata.file),
            StreamSource(transcript.file),
            settings,
            get_llm_client,
        )
        response.status_code = STATUS_BY_OUTCOME[result.outcome]
        return result

    @app.post(
        "/sources/chats",
        tags=["ingestion"],
        status_code=201,
        responses={
            code: {"model": ChatUploadResult} for code in sorted({*STATUS_BY_OUTCOME.values()})
        },
    )
    def ingest_chat(export: UploadFile, response: Response) -> ChatUploadResult:
        """Ingest a chat export from a JSON file and classify its messages.

        Direct messages and channels without consent are left out before anything else happens.
        This calls the model and can take minutes. Signals become pending proposals; noise is not
        stored. The status code reflects the ingestion outcome, and `classification` holds the
        rest. After an incomplete classification, upload the same file again.
        """
        result = chat.ingest_chat(
            database_path, StreamSource(export.file), settings, get_llm_client
        )
        response.status_code = STATUS_BY_OUTCOME[result.outcome]
        return result

    @app.get("/sources", tags=["ingestion"])
    def list_sources(limit: PageLimit = 50, after: Identifier | None = None) -> Page[SourceSummary]:
        """List stored sources in order of their ID."""
        return ingestion.list_sources(database_path, limit, after or "")

    @app.get("/sources/{source_id}/segments", tags=["ingestion"])
    def list_segments(
        source_id: Annotated[Identifier, Path()],
        limit: PageLimit = 100,
        after: Annotated[int, Query(ge=0, le=10**9)] = 0,
    ) -> Page[Segment]:
        """List the turns of a meeting in spoken order, or the stored messages of a chat."""
        page = ingestion.list_segments(database_path, source_id, limit, after)
        if page is None:
            raise HTTPException(404, "No stored source has this ID.")
        return page

    @app.get("/ingestion-attempts", tags=["ingestion"])
    def list_attempts(
        limit: PageLimit = 50,
        before: NewestFirstCursor = ingestion.MAX_ROW_ID,
    ) -> Page[IngestionAttempt]:
        """List every ingestion attempt, including refusals and rejections, newest first."""
        return ingestion.list_attempts(database_path, limit, before)

    @app.post(
        "/sources/{source_id}/extraction",
        tags=["extraction"],
        status_code=201,
        responses={
            200: {"model": ExtractionRun, "description": "Already processed; nothing was done"},
            502: {"model": ExtractionRun, "description": "The model gave no usable answer"},
            **{code: {"description": text} for code, text in EXTRACTION_ERRORS.items()},
        },
    )
    def extract_source(
        source_id: Annotated[Identifier, Path()], response: Response
    ) -> ExtractionRun:
        """Extract proposals from a stored source, or finish an earlier incomplete extraction.

        This calls the model and can take minutes.
        """
        try:
            run, is_new = proposals.process_source(
                database_path, source_id, get_llm_client(), settings
            )
        except proposals.SourceNotFoundError as error:
            raise HTTPException(404, str(error)) from None
        except proposals.ConsentMissingError as error:
            raise HTTPException(403, str(error)) from None
        except proposals.AlreadyRunningError as error:
            raise HTTPException(409, str(error)) from None
        except ConfigurationError as error:
            raise HTTPException(503, str(error)) from None
        if not is_new:
            response.status_code = 200
        elif run.status is RunStatus.FAILED:
            response.status_code = 502
        return run

    @app.get("/sources/{source_id}/extraction", tags=["extraction"])
    def latest_extraction(source_id: Annotated[Identifier, Path()]) -> ExtractionRun:
        """Show the latest extraction of a source, including failures and findings set aside."""
        run = proposals.latest_run(database_path, source_id)
        if run is None:
            raise HTTPException(404, "This source has not been processed.")
        return run

    @app.get("/proposals", tags=["proposals"])
    def list_proposals(
        limit: PageLimit = 50,
        after: RowCursor = 0,
        source_id: Identifier | None = None,
        status: ProposalStatus | None = None,
    ) -> Page[Proposal]:
        """List proposals with their evidence, oldest first, optionally of one status only."""
        return proposals.list_proposals(database_path, limit, after, source_id, status)

    @app.get("/proposals/{proposal_id}", tags=["proposals"])
    def get_proposal(proposal_id: ProposalId) -> ProposalDetail:
        """Show one proposal with the model's original output, all revisions and all reviews."""
        proposal = proposals.get_proposal(database_path, proposal_id)
        if proposal is None:
            raise HTTPException(404, "No proposal has this ID.")
        return proposal

    @app.patch("/proposals/{proposal_id}", tags=["review"], responses=review_responses)
    def edit_proposal(proposal_id: ProposalId, request: EditRequest) -> ProposalDetail:
        """Store corrected values as a new revision. It is pending, whatever the status was."""
        return approval.edit_proposal(database_path, proposal_id, request)

    @app.post("/proposals/{proposal_id}/approve", tags=["review"], responses=review_responses)
    def approve_proposal(proposal_id: ProposalId, request: ApprovalRequest) -> ApprovalResult:
        """Approve one exact revision. An action is then written to the tracker.

        The approval is stored even if that write fails; `execution` says what happened.
        """
        return tracker.approve_and_execute(database_path, proposal_id, request, settings)

    @app.post("/proposals/{proposal_id}/reject", tags=["review"], responses=review_responses)
    def reject_proposal(proposal_id: ProposalId, request: RejectionRequest) -> ProposalDetail:
        """Reject one exact revision for good."""
        return approval.reject(database_path, proposal_id, request)

    @app.post(
        "/proposals/{proposal_id}/execute",
        tags=["tracker"],
        responses={
            404: {"description": REVIEW_ERRORS[404]},
            409: {"description": "The proposal is not an approved, unchanged action"},
            502: {"model": WriteAttempt, "description": "The tracker did not accept the item"},
        },
    )
    def execute_proposal(proposal_id: ProposalId, response: Response) -> WriteAttempt:
        """Write an approved action to the tracker, or confirm that this was already done.

        Takes no content: what is written is the stored payload that was approved.
        """
        attempt = tracker.execute(database_path, proposal_id, settings)
        if attempt.outcome is WriteOutcome.FAILED:
            response.status_code = 502
        return attempt

    @app.post("/tracker/recover", tags=["tracker"])
    def recover_executions(limit: PageLimit = 50) -> list[WriteAttempt]:
        """Execute approved actions that are still queued or failed, for example after a crash."""
        return tracker.recover(database_path, settings, limit)

    @app.get("/tracker/items", tags=["tracker"])
    def list_tracker_items(
        limit: PageLimit = 50, after: Annotated[str | None, Query(max_length=100)] = None
    ) -> Page[TrackerItem]:
        """List the items in the tracker, including those that other people created."""
        return tracker.list_items(database_path, settings, limit, after)

    @app.get("/tracker/write-attempts", tags=["tracker"])
    def list_write_attempts(
        limit: PageLimit = 50, before: NewestFirstCursor = ingestion.MAX_ROW_ID
    ) -> Page[WriteAttempt]:
        """List every attempt to write to the tracker, whatever came of it, newest first."""
        return tracker.list_write_attempts(database_path, limit, before)

    @app.post(
        "/qa/query",
        tags=["questions"],
        responses={
            409: {"description": "The evidence changed while the question was being answered"},
            502: {"model": QuestionResponse, "description": "No usable answer from the model"},
            503: {"description": EXTRACTION_ERRORS[503]},
        },
    )
    def answer_question(request: QuestionRequest, response: Response) -> QuestionResponse:
        """Answer a question from stored sources, with a verified citation for every claim.

        `not_found` is a normal answer: the available sources do not contain what was asked. This
        changes nothing. It calls the model, unless the search finds no passage at all.
        """
        try:
            result = qa.answer_question(database_path, request, settings, get_llm_client)
        except ConfigurationError as error:
            raise HTTPException(503, str(error)) from None
        if result.status is AnswerStatus.FAILED:
            response.status_code = 502
        return result

    @app.post(
        "/digests",
        tags=["digests"],
        status_code=201,
        responses={
            200: {"model": Digest, "description": "This digest already existed"},
            409: {"description": "A stored record was changed, so no digest was made"},
            **{code: {"description": text} for code, text in DIGEST_ERRORS.items()},
        },
    )
    def generate_digest(request: DigestRequest, response: Response) -> Digest:
        """Make the digest of a channel now, or as of `run_at`, exactly as the scheduler does.

        A digest covers one local day up to that time and contains only records approved by then.
        For the same channel, day and time, the stored digest is returned unchanged.
        """
        digest, is_new = digest_runs.generate_digest(
            database_path, settings, request.channel_id, request.run_at
        )
        if not is_new:
            response.status_code = 200
        return digest

    @app.get("/digests", tags=["digests"])
    def list_digests(
        limit: PageLimit = 50,
        before: NewestFirstCursor = ingestion.MAX_ROW_ID,
        channel_id: Identifier | None = None,
    ) -> Page[DigestSummary]:
        """List stored digests, scheduled and manual, newest first."""
        return digest_runs.list_digests(database_path, limit, before, channel_id)

    def find_digest(digest_id: int) -> Digest:
        digest = digest_runs.get_digest(database_path, digest_id)
        if digest is None:
            raise HTTPException(404, "No digest has this ID.")
        return digest

    digest_responses = {code: {"description": text} for code, text in DIGEST_ERRORS.items()}

    @app.get("/digests/{digest_id}", tags=["digests"], responses=digest_responses)
    def get_digest(digest_id: DigestId) -> Digest:
        """Show a digest with the evidence of every item."""
        return find_digest(digest_id)

    @app.get(
        "/digests/{digest_id}/markdown",
        tags=["digests"],
        response_class=PlainTextResponse,
        responses=digest_responses,
    )
    def download_digest(digest_id: DigestId) -> PlainTextResponse:
        """Download a digest as a Markdown file. Nothing is posted anywhere."""
        digest = find_digest(digest_id)
        name = f"digest-{digest.channel_id}-{digest.local_date}-{digest_id}.md"
        return PlainTextResponse(
            digest_runs.render_markdown(digest),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/digest-runs", tags=["digests"])
    def list_digest_runs(
        limit: PageLimit = 50, before: NewestFirstCursor = ingestion.MAX_ROW_ID
    ) -> Page[DigestRun]:
        """List every attempt to make a digest, including duplicates and failures, newest first."""
        return digest_runs.list_runs(database_path, limit, before)

    return app


def main() -> None:
    """Run the backend on the configured host and port."""
    try:
        settings = load_settings()
    except ConfigurationError as error:
        sys.exit(str(error))
    uvicorn.run(create_app(settings), host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    main()
