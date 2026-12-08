# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Application factory, used as `uvicorn --factory results_api.main:create_app`."""

import time
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from results_api import docs, problems
from results_api.api import create_router
from results_api.models import Health, ProjectList
from results_api.observability import Metrics, ObservabilityMiddleware
from results_api.ratelimit import RateLimitMiddleware, TokenBucket
from results_api.security import RequestLimitsMiddleware, SecurityHeadersMiddleware
from results_api.settings import Settings, Tracing
from results_api.snapshot import SqlResults
from results_api.tracing import enable_console_tracing

PROJECTS_FILE = Path(__file__).parent / "data" / "projects.json"
SITE_ORIGIN = "https://zuhalsicimkaradavut.com"
LOCALHOST_ORIGINS = r"http://(localhost|127\.0\.0\.1)(:\d{1,5})?"  # any port, for the site's dev server
PREFLIGHT_CACHE_SECONDS = 600  # a browser asks again at most every ten minutes
DESCRIPTION = (
    "Read-only results of Zuhal Karadavut's projects. Every number on /v1/projects is computed "
    "from a committed result file at a pinned commit, and the sql-under-compression endpoints read "
    "a SHA-256-checked snapshot of its Hugging Face dataset."
)


class ResultsAPI(FastAPI):
    def openapi(self) -> dict[str, Any]:
        return problems.document_as_problems(super().openapi())


def create_app(settings: Settings | None = None, clock: Callable[[], float] = time.monotonic) -> FastAPI:
    """Build the app; the clock drives the rate limiter, so tests can control time."""
    settings = settings or Settings.from_env()
    catalog = ProjectList.model_validate_json(PROJECTS_FILE.read_bytes())
    results = SqlResults.load()
    metrics = Metrics()

    app = ResultsAPI(
        title="results-api",
        version=version("results-api"),
        description=DESCRIPTION,
        docs_url=None,  # replaced by results_api.docs, which works under a strict CSP
        redoc_url=None,
    )
    problems.install(app)
    app.include_router(create_router(catalog, results))
    app.include_router(docs.router)

    @app.get("/healthz", tags=["operations"])
    async def healthz() -> Health:
        return Health(status="ok")

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    # Starlette runs the middleware added last first: read this list from the bottom up.
    app.add_middleware(RequestLimitsMiddleware)
    app.add_middleware(
        RateLimitMiddleware,
        limiter=TokenBucket(clock),
        metrics=metrics,
        trusted_proxy_hops=settings.trusted_proxy_hops,
    )
    # Outside the rate limiter, so that a 429 still carries CORS headers and the site can read it.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[SITE_ORIGIN],
        allow_origin_regex=LOCALHOST_ORIGINS if settings.cors_allow_localhost else None,
        allow_methods=["GET"],
        expose_headers=["Retry-After", "X-Request-ID"],
        max_age=PREFLIGHT_CACHE_SECONDS,
    )
    app.add_middleware(ObservabilityMiddleware, metrics=metrics)
    app.add_middleware(SecurityHeadersMiddleware)
    if settings.tracing is Tracing.CONSOLE:
        enable_console_tracing(app)
    return app
