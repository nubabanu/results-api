# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Errors as RFC 9457 problem details (application/problem+json)."""

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

MEDIA_TYPE = "application/problem+json"


class Problem(BaseModel):
    type: str = "about:blank"  # RFC 9457: the status code says it all and title is its phrase
    title: str
    status: int
    detail: str | None = None


class InvalidParameter(BaseModel):
    parameter: str
    detail: str


class ValidationProblem(Problem):
    errors: list[InvalidParameter]


# For the OpenAPI document: every /v1 route can answer 429, routes with parameters also 422.
RESPONSES: dict[int | str, dict[str, Any]] = {
    HTTPStatus.TOO_MANY_REQUESTS.value: {
        "model": Problem,
        "description": "Rate limit reached, see Retry-After.",
    }
}
VALIDATION_RESPONSES: dict[int | str, dict[str, Any]] = {
    HTTPStatus.UNPROCESSABLE_ENTITY.value: {"model": ValidationProblem, "description": "Invalid parameters."}
}


def problem_response(
    status: HTTPStatus, detail: str | None = None, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = Problem(title=status.phrase, status=status, detail=detail)
    return JSONResponse(
        body.model_dump(exclude_none=True), status_code=status, headers=headers, media_type=MEDIA_TYPE
    )


def install(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        status = HTTPStatus(error.status_code)
        detail = None if error.detail == status.phrase else error.detail
        return problem_response(status, detail, error.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
        # Pydantic's message only, never the rejected input: nothing a client sent is echoed back.
        errors = [
            InvalidParameter(parameter=".".join(str(part) for part in item["loc"][1:]), detail=item["msg"])
            for item in error.errors()
        ]
        status = HTTPStatus.UNPROCESSABLE_ENTITY
        body = ValidationProblem(
            title=status.phrase, status=status, detail="Invalid request parameters.", errors=errors
        )
        return JSONResponse(body.model_dump(), status_code=status, media_type=MEDIA_TYPE)


def document_as_problems(schema: dict[str, Any]) -> dict[str, Any]:
    """FastAPI documents every response as application/json; error bodies here are problem+json."""
    for operation in (operation for path in schema["paths"].values() for operation in path.values()):
        for status, response in operation["responses"].items():
            content = response.get("content", {})
            if status.startswith(("4", "5")) and "application/json" in content:
                response["content"] = {MEDIA_TYPE: content["application/json"]}
    return schema
