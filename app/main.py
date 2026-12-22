"""FastAPI application: routing and request validation only, no business logic."""

import sys
from typing import Literal

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel

from app import __version__
from app.config import ConfigurationError, Settings, load_settings


class HealthResponse(BaseModel):
    """Liveness only: the API process is up. It says nothing about the LLM or other services."""

    status: Literal["ok"] = "ok"
    version: str = __version__


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application.

    A factory rather than a module-level ``app`` keeps imports free of side effects, makes invalid
    configuration fail at startup, and lets tests pass their own settings.
    """
    app = FastAPI(title="Meeting & Channel Intelligence Agent", version=__version__)
    app.state.settings = settings if settings is not None else load_settings()

    @app.get("/health", tags=["system"])
    def health() -> HealthResponse:
        """Report that the API process is running and serving requests."""
        return HealthResponse()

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
