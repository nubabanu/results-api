# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

import json
import logging
import re
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from conftest import FakeClock
from results_api.observability import JsonFormatter
from results_api.ratelimit import BURST


def metric(text: str, name: str, **labels: str) -> float:
    selector = ",".join(f'{key}="{value}"' for key, value in sorted(labels.items()))
    series = f"{name}{{{selector}}}" if labels else name
    match = re.search(rf"^{re.escape(series)} (\S+)$", text, re.MULTILINE)
    assert match, f"{series} not in /metrics"
    return float(match.group(1))


def test_metrics_count_requests_by_route_template(client: TestClient) -> None:
    client.get("/v1/projects")
    client.get("/v1/sql-under-compression/power", params={"n": 10})
    client.get("/random/path")
    client.request("BREW", "/v1/projects")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    text = response.text
    assert metric(text, "http_requests_total", method="GET", route="/v1/projects", status="200") == 1
    assert metric(
        text, "http_requests_total", method="GET", route="/v1/sql-under-compression/power", status="200"
    )
    assert metric(text, "http_requests_total", method="GET", route="unmatched", status="404") == 1
    assert metric(text, "http_requests_total", method="other", route="/v1/projects", status="405") == 1
    count = "http_request_duration_seconds_count"
    assert metric(text, count, method="GET", route="/v1/projects") == 1
    assert "n=10" not in text


def test_metrics_count_rate_limit_rejections(client: TestClient, clock: FakeClock) -> None:
    for _ in range(BURST + 1):
        client.get("/v1/projects")
    clock.now += 1
    assert metric(client.get("/metrics").text, "rate_limit_rejections_total") == 1


def test_every_response_has_a_request_id(client: TestClient) -> None:
    first = client.get("/healthz").headers["x-request-id"]
    second = client.get("/nowhere").headers["x-request-id"]
    assert re.fullmatch("[0-9a-f]{32}", first)
    assert first != second


def test_access_log_has_no_client_details(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="results_api.access"):
        client.get("/v1/sql-under-compression/power", params={"n": 5}, headers={"user-agent": "probe/1.0"})
    line = JsonFormatter().format(caplog.records[-1])
    entry = json.loads(line)
    assert entry["message"] == "request"
    assert entry["route"] == "/v1/sql-under-compression/power"
    assert entry["status"] == 200
    assert entry["duration_ms"] >= 0
    assert entry["time"].endswith("+00:00")
    assert "testclient" not in line
    assert "probe" not in line
    assert "n=5" not in line


def test_unhandled_errors_become_a_logged_500(app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret detail")

    with TestClient(app) as client, caplog.at_level(logging.ERROR, logger="results_api.error"):
        response = client.get("/boom")
    assert response.status_code == 500
    assert response.json() == {"type": "about:blank", "title": "Internal Server Error", "status": 500}
    assert "secret" not in response.text
    assert response.headers["x-content-type-options"] == "nosniff"
    entry = json.loads(JsonFormatter().format(caplog.records[-1]))
    assert entry["request_id"] == response.headers["x-request-id"]
    assert "RuntimeError: secret detail" in entry["exception"]


def test_an_error_after_the_response_started_is_raised(app: FastAPI) -> None:
    def chunks() -> Iterator[bytes]:
        yield b"partial"
        raise RuntimeError("broken stream")

    @app.get("/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(chunks())

    with TestClient(app) as client, pytest.raises(RuntimeError, match="broken stream"):
        client.get("/stream")
