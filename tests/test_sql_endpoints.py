# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

import pytest
from fastapi.testclient import TestClient

from results_api.models import Answer, AnswerPage, PowerResult, Summary

QUESTIONS = "/v1/sql-under-compression/questions"
POWER = "/v1/sql-under-compression/power"


def test_summary_contract_and_published_counts(client: TestClient) -> None:
    response = client.get("/v1/sql-under-compression/summary")
    assert response.status_code == 200
    summary = Summary.model_validate(response.json())
    assert summary.questions == 1034
    assert summary.revision == "3f4a85fa1106850802e84dfce2946a255f623fa1"
    rows = {row.precision.value: row for row in summary.precisions}
    assert (rows["f16"].correct, rows["f16"].sign_test_p) == (647, None)
    assert (rows["q4_k_m"].correct, rows["q4_k_m"].lost, rows["q4_k_m"].gained) == (614, 59, 26)
    assert rows["q4_k_m"].accuracy_percent == 59.4


def walk(client: TestClient, params: dict[str, str | int]) -> list[Answer]:
    items: list[Answer] = []
    cursor = None
    while True:
        page = client.get(QUESTIONS, params=params | ({"cursor": cursor} if cursor else {}))
        assert page.status_code == 200
        body = AnswerPage.model_validate(page.json())
        items += body.items
        if body.next_cursor is None:
            return items
        cursor = body.next_cursor


def test_pages_cover_every_answer_once(client: TestClient) -> None:
    keys = [(answer.index, answer.precision) for answer in walk(client, {"limit": 100})]
    assert len(keys) == 4 * 1034
    assert len(set(keys)) == len(keys)


def test_lost_filter_returns_the_59_lost_questions(client: TestClient) -> None:
    lost = walk(client, {"precision": "q4_k_m", "outcome": "lost", "limit": 7})
    assert len(lost) == 59
    assert all(answer.correct_baseline and not answer.correct for answer in lost)
    assert [answer.index for answer in lost] == sorted(answer.index for answer in lost)


def test_gained_and_wrong_filters(client: TestClient) -> None:
    assert len(walk(client, {"precision": "q4_k_m", "outcome": "gained", "limit": 100})) == 26
    wrong = walk(client, {"precision": "f16", "outcome": "wrong", "limit": 100})
    assert len(wrong) == 1034 - 647


def test_first_page_shape(client: TestClient) -> None:
    body = client.get(QUESTIONS, params={"limit": 2, "outcome": "correct"}).json()
    assert len(body["items"]) == 2
    assert body["next_cursor"]
    assert set(body["items"][0]) == {
        "index",
        "db_id",
        "precision",
        "correct",
        "correct_baseline",
        "predicted_sql",
        "generated_tokens",
        "seconds",
        "finish_reason",
    }


@pytest.mark.parametrize(
    ("params", "parameter"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 101}, "limit"),
        ({"limit": "ten"}, "limit"),
        ({"precision": "q3"}, "precision"),
        ({"outcome": "maybe"}, "outcome"),
        ({"cursor": "not/base64"}, "cursor"),
        ({"cursor": "x" * 33}, "cursor"),
        ({"cursor": "OTk5OS4w"}, "cursor"),  # "9999.0": an index past the last question
        ({"cursor": "YWJj"}, "cursor"),  # "abc"
        ({"precison": "f16"}, "precison"),
    ],
)
def test_invalid_question_parameters(
    client: TestClient, params: dict[str, str | int], parameter: str
) -> None:
    response = client.get(QUESTIONS, params=params)
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["type"] == "about:blank"
    assert body["status"] == 422
    assert [error["parameter"] for error in body["errors"]] == [parameter]


def test_power_on_the_whole_set_is_the_published_result(client: TestClient) -> None:
    response = client.get(POWER, params={"n": 1034})
    assert response.status_code == 200
    result = PowerResult.model_validate(response.json())
    assert (result.sample.lost, result.sample.gained) == (59, 26)
    assert round(result.sample.p_value, 5) == 0.00045
    assert result.sample.detects_loss
    assert result.detection_probability == 1.0
    assert (result.precision.value, result.baseline.value, result.seed, result.alpha) == (
        "q4_k_m",
        "f16",
        42,
        0.05,
    )


def test_power_of_a_200_question_sample(client: TestClient) -> None:
    body = client.get(POWER, params={"n": 200, "seed": 42}).json()
    assert body["sampling"] == "without_replacement"
    result = PowerResult.model_validate(body)
    assert (result.sample.lost, result.sample.gained) == (10, 6)
    assert not result.sample.detects_loss
    assert round(result.detection_probability, 3) == 0.246


@pytest.mark.parametrize(
    "params",
    [{}, {"n": 0}, {"n": 1035}, {"n": 200, "seed": -1}, {"n": 200, "seed": 2**32}, {"n": 200, "alpha": 0.1}],
)
def test_invalid_power_parameters(client: TestClient, params: dict[str, str | int]) -> None:
    response = client.get(POWER, params=params)
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
