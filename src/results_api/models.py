# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Response bodies. Every endpoint returns one of these, so the OpenAPI schema is exact."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

GITHUB_URL = r"^https://github\.com/zuhalsicim/"


class Frozen(BaseModel):
    # extra="forbid" makes a typo in projects.json a startup error instead of a silent drop.
    model_config = ConfigDict(frozen=True, extra="forbid")


class FigureInput(Frozen):
    name: str
    file: str = Field(description="Path of the result file in the project repository.")
    pointer: str = Field(description="RFC 6901 JSON pointer to the value inside that file.")
    value: int | float = Field(description="The value exactly as stored in the file.")
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    url: str = Field(pattern=GITHUB_URL, description="The file at the pinned commit.")


class Figure(Frozen):
    name: str
    value: int | float
    decimals: int = Field(ge=0, description="Decimals the value was rounded to.")
    unit: str
    expression: str = Field(description="How the value follows from the inputs (+ - * / only).")
    inputs: tuple[FigureInput, ...]


class Project(Frozen):
    slug: str
    title: str
    headline: str = Field(description="Every number in this sentence is one of the figures.")
    value: int | float = Field(description="The headline number.")
    unit: str
    repo_url: str = Field(pattern=GITHUB_URL)
    proof_url: str = Field(pattern=GITHUB_URL, description="Result file or folder at the pinned commit.")
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    figures: tuple[Figure, ...]


class ProjectList(Frozen):
    projects: tuple[Project, ...]


class Precision(StrEnum):
    F16 = "f16"
    Q8_0 = "q8_0"
    Q5_K_M = "q5_k_m"
    Q4_K_M = "q4_k_m"


class Outcome(StrEnum):
    CORRECT = "correct"
    WRONG = "wrong"
    LOST = "lost"
    GAINED = "gained"


class PrecisionResult(Frozen):
    precision: Precision
    correct: int
    accuracy_percent: float
    lost: int = Field(description="Questions the baseline answered correctly and this precision did not.")
    gained: int = Field(description="Questions this precision answered correctly and the baseline did not.")
    sign_test_p: float | None = Field(description="Exact two-sided sign test against the baseline.")


class Summary(Frozen):
    dataset: str
    revision: str
    source_url: str
    license: str
    questions: int
    baseline: Precision
    precisions: tuple[PrecisionResult, ...]


class Answer(Frozen):
    index: int = Field(description="Position of the question in the Spider development set.")
    db_id: str
    precision: Precision
    correct: bool
    correct_baseline: bool = Field(description="Whether f16 answered this question correctly.")
    predicted_sql: str = Field(description="Model output; render it as text, never as HTML.")
    generated_tokens: int
    seconds: float
    finish_reason: str


class AnswerPage(Frozen):
    items: tuple[Answer, ...]
    next_cursor: str | None = Field(description="Pass as `cursor` for the next page; null on the last page.")


class SampleResult(Frozen):
    lost: int
    gained: int
    p_value: float
    detects_loss: bool = Field(description="More lost than gained and p below alpha.")


class PowerResult(Frozen):
    precision: Precision
    baseline: Precision
    n: int
    seed: int
    alpha: float
    sample: SampleResult = Field(description="The one sample this seed draws.")
    sampling: Literal["without_replacement"] = Field(
        "without_replacement",
        description="n different questions of the 1,034. The dataset card's bootstrap draws with "
        "replacement, which gives 0.269 at n = 200 (27 % of its 20,000 runs) instead of 0.246.",
    )
    detection_probability: float = Field(
        description="Exact chance that n questions, drawn without replacement, detect the loss."
    )


class Health(Frozen):
    status: Literal["ok"]
