"""FastAPI application: routing and request validation only, no business logic."""

import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Path, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import __version__, ingestion, proposals
from app.adapters import LLMClient, StreamSource, create_llm_client
from app.config import ConfigurationError, Settings, load_settings
from app.db import initialize_database
from app.schemas import (
    ExtractionRun,
    Identifier,
    IngestionAttempt,
    IngestionOutcome,
    MeetingUploadResult,
    Page,
    Proposal,
    ProposalDetail,
    RunStatus,
    Segment,
    SourceSummary,
)

# Both files plus room for the multipart headers.
MAX_REQUEST_BYTES = ingestion.MAX_TRANSCRIPT_BYTES + ingestion.MAX_METADATA_BYTES + 16 * 1024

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

PageLimit = Annotated[int, Query(ge=1, le=200)]
RowCursor = Annotated[int, Query(ge=0, le=ingestion.MAX_ROW_ID)]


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
    if request.method == "POST":
        declared = request.headers.get("content-length", "0")
        if "transfer-encoding" in request.headers or not declared.isdecimal():
            return JSONResponse({"detail": "A Content-Length header is required."}, 411)
        if len(declared) > 12 or int(declared) > MAX_REQUEST_BYTES:
            return JSONResponse(
                {"detail": f"The request is larger than {MAX_REQUEST_BYTES} bytes."}, 413
            )
    return await call_next(request)


async def hide_rejected_input(request: Request, error: RequestValidationError) -> JSONResponse:
    """Report which parameter is wrong. FastAPI's default answer would repeat its value."""
    problems = [{"loc": item["loc"], "msg": item["msg"]} for item in error.errors()]
    return JSONResponse({"detail": problems}, 422)


def create_app(settings: Settings | None = None, llm_client: LLMClient | None = None) -> FastAPI:
    """Build the application.

    A factory rather than a module-level ``app`` keeps imports free of side effects, makes invalid
    configuration fail at startup, and lets tests pass their own settings. The database is created
    when the server starts, not when the application is built. The model client is created when it
    is first needed, so that everything else works without an API key.
    """
    settings = settings if settings is not None else load_settings()
    database_path = settings.database_path

    def get_llm_client() -> LLMClient:
        return llm_client or create_llm_client(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        initialize_database(database_path)
        yield

    app = FastAPI(
        title="Meeting & Channel Intelligence Agent", version=__version__, lifespan=lifespan
    )
    app.state.settings = settings
    app.middleware("http")(limit_request_size)
    app.add_exception_handler(RequestValidationError, hide_rejected_input)

    @app.get("/health", tags=["system"])
    def health() -> HealthResponse:
        """Report that the API process is running and serving requests."""
        return HealthResponse()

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
        """List the normalized segments of one source in spoken order."""
        page = ingestion.list_segments(database_path, source_id, limit, after)
        if page is None:
            raise HTTPException(404, "No stored source has this ID.")
        return page

    @app.get("/ingestion-attempts", tags=["ingestion"])
    def list_attempts(
        limit: PageLimit = 50,
        before: Annotated[int, Query(ge=1, le=ingestion.MAX_ROW_ID)] = ingestion.MAX_ROW_ID,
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
        limit: PageLimit = 50, after: RowCursor = 0, source_id: Identifier | None = None
    ) -> Page[Proposal]:
        """List pending proposals with their evidence, oldest first."""
        return proposals.list_proposals(database_path, limit, after, source_id)

    @app.get("/proposals/{proposal_id}", tags=["proposals"])
    def get_proposal(
        proposal_id: Annotated[int, Path(ge=1, le=ingestion.MAX_ROW_ID)],
    ) -> ProposalDetail:
        """Show one proposal together with the model's original output."""
        proposal = proposals.get_proposal(database_path, proposal_id)
        if proposal is None:
            raise HTTPException(404, "No proposal has this ID.")
        return proposal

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
