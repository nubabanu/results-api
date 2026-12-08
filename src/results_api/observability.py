# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""JSON logs, Prometheus metrics and the last-resort error handler.

Log lines carry the method, the route template, the status and the duration. They
never carry a client address, a query string or a user agent.
"""

import json
import logging
import time
import uuid
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram
from starlette.datastructures import MutableHeaders
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from results_api.problems import problem_response

# Label values for anything outside a fixed set, so that requests to random paths or
# with made-up methods cannot create an unbounded number of time series.
UNMATCHED_ROUTE = "unmatched"
KNOWN_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"})
OTHER_METHOD = "other"
# Attributes every log record has; anything else came in through `extra`. uvicorn adds
# color_message, an ANSI-coloured copy of the message, which a JSON line does not need.
RECORD_FIELDS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "color_message"}

access_log = logging.getLogger("results_api.access")
error_log = logging.getLogger("results_api.error")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry.update((key, value) for key, value in vars(record).items() if key not in RECORD_FIELDS)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


# Passed to uvicorn, so its own messages come out as JSON lines too.
LOGGING_CONFIG: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": JsonFormatter}},
    "handlers": {
        "stdout": {"class": "logging.StreamHandler", "formatter": "json", "stream": "ext://sys.stdout"}
    },
    "root": {"handlers": ["stdout"], "level": "INFO"},
}


class Metrics:
    def __init__(self) -> None:
        # One registry per app instead of the global one, so each test app starts at zero.
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "http_requests", "HTTP requests.", ["method", "route", "status"], registry=self.registry
        )
        self.latency = Histogram(
            "http_request_duration_seconds",
            "Time until the response is sent.",
            ["method", "route"],
            registry=self.registry,
        )
        self.rate_limited = Counter(
            "rate_limit_rejections", "Requests answered with 429 by the rate limiter.", registry=self.registry
        )


class ObservabilityMiddleware:
    """Request id, access log line and metrics for every request.

    An exception that escapes the app is logged with its traceback and answered with
    a 500 problem, so a client never sees a stack trace.
    """

    def __init__(self, app: ASGIApp, metrics: Metrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex
        started = time.perf_counter()
        status = HTTPStatus.INTERNAL_SERVER_ERROR.value
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                MutableHeaders(scope=message)["x-request-id"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            error_log.exception("unhandled error", extra={"request_id": request_id})
            if response_started:
                raise
            await problem_response(HTTPStatus.INTERNAL_SERVER_ERROR)(scope, receive, send_with_id)
        finally:
            self.record(scope, status, time.perf_counter() - started, request_id)

    def record(self, scope: Scope, status: int, seconds: float, request_id: str) -> None:
        route = scope.get("route")
        template = route.path if isinstance(route, Route) else UNMATCHED_ROUTE
        method = scope["method"] if scope["method"] in KNOWN_METHODS else OTHER_METHOD
        self.metrics.requests.labels(method, template, str(status)).inc()
        self.metrics.latency.labels(method, template).observe(seconds)
        access_log.info(
            "request",
            extra={
                "request_id": request_id,
                "method": method,
                "route": template,
                "status": status,
                "duration_ms": round(seconds * 1000, 2),
            },
        )
