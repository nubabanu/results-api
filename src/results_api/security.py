# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Response headers and request size limits, as plain ASGI middleware."""

from http import HTTPStatus

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from results_api import docs
from results_api.problems import problem_response

# JSON needs no scripts, styles or frames; only the docs page loads anything.
API_CSP = "default-src 'none'; frame-ancestors 'none'"
HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
    # Two years, the value hstspreload.org recommends. Browsers ignore it on plain HTTP.
    "strict-transport-security": "max-age=63072000; includeSubDomains",
}
# The data only changes with a new deploy; five minutes keeps a redeploy visible soon.
DATA_CACHE = "public, max-age=300"
MAX_QUERY_BYTES = 512  # the longest valid query string here is under 100 bytes


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(HEADERS)
                headers["content-security-policy"] = docs.CSP if path.startswith("/docs") else API_CSP
                ok_data = message["status"] == HTTPStatus.OK and path.startswith("/v1/")
                headers["cache-control"] = DATA_CACHE if ok_data else "no-store"
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RequestLimitsMiddleware:
    """No endpoint reads a request body, so any body is refused before routing."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            if headers.get("content-length", "0") != "0" or "transfer-encoding" in headers:
                response = problem_response(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "This API takes no request body."
                )
                await response(scope, receive, send)
                return
            if len(scope["query_string"]) > MAX_QUERY_BYTES:
                response = problem_response(
                    HTTPStatus.REQUEST_URI_TOO_LONG, f"Query strings are limited to {MAX_QUERY_BYTES} bytes."
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
