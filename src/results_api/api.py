# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""The /v1 endpoints."""

from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field

from results_api import power
from results_api.models import (
    AnswerPage,
    Outcome,
    PowerResult,
    Precision,
    ProjectList,
    SampleResult,
    Summary,
)
from results_api.problems import RESPONSES, VALIDATION_RESPONSES
from results_api.snapshot import BASELINE, CANDIDATE, SPIDER_DEV_QUESTIONS, InvalidCursorError, SqlResults

DEFAULT_PAGE_SIZE = 20  # about one screen of a table
MAX_PAGE_SIZE = 100  # the largest such page is 38 kB of JSON
CURSOR_PATTERN = r"^[A-Za-z0-9_-]{1,32}$"  # base64url, the alphabet encode_cursor writes
DEFAULT_SEED = 42  # the seed sql-under-compression used to choose its first 200 questions
MAX_SEED = 2**32 - 1  # every 32-bit seed; longer ones would add nothing


class QuestionQuery(BaseModel):
    # An unknown or misspelt parameter is an error, not silently ignored.
    model_config = ConfigDict(extra="forbid")

    precision: Precision | None = None
    outcome: Outcome | None = Field(None, description="lost and gained compare with f16.")
    limit: int = Field(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    cursor: str | None = Field(None, pattern=CURSOR_PATTERN, description="next_cursor of the previous page.")


class PowerQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n: int = Field(ge=1, le=SPIDER_DEV_QUESTIONS, description="Questions in the sample.")
    seed: int = Field(DEFAULT_SEED, ge=0, le=MAX_SEED, description="Seed of the sample, as in the benchmark.")


def create_router(catalog: ProjectList, results: SqlResults) -> APIRouter:
    router = APIRouter(prefix="/v1", responses=RESPONSES)
    population = power.PairedCounts.of(results.candidate_changes)

    @router.get("/projects", tags=["projects"], summary="Headline result of each project, with its sources")
    async def projects() -> ProjectList:
        return catalog

    @router.get("/sql-under-compression/summary", tags=["sql-under-compression"])
    async def summary() -> Summary:
        return results.summary

    @router.get(
        "/sql-under-compression/questions",
        tags=["sql-under-compression"],
        summary="Answers, paginated",
        responses=VALIDATION_RESPONSES,
    )
    async def questions(query: Annotated[QuestionQuery, Query()]) -> AnswerPage:
        try:
            return results.page(query.precision, query.outcome, query.limit, query.cursor)
        except InvalidCursorError as error:
            raise RequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("query", "cursor"),
                        "msg": str(error),
                        "input": query.cursor,
                    }
                ]
            ) from error

    @router.get(
        "/sql-under-compression/power",
        tags=["sql-under-compression"],
        summary="Would an n-question sample detect the 4-bit loss?",
        responses=VALIDATION_RESPONSES,
    )
    async def sample_power(query: Annotated[PowerQuery, Query()]) -> PowerResult:
        drawn = power.sample(results.candidate_changes, query.n, query.seed)
        return PowerResult(
            precision=CANDIDATE,
            baseline=BASELINE,
            n=query.n,
            seed=query.seed,
            alpha=power.ALPHA,
            sample=SampleResult(
                lost=drawn.lost,
                gained=drawn.gained,
                p_value=power.sign_test_p(drawn.lost, drawn.gained),
                detects_loss=power.detects_loss(drawn.lost, drawn.gained),
            ),
            detection_probability=power.detection_probability(population, query.n),
        )

    return router
