# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError

from conftest import FakeClock
from results_api import __main__ as entry
from results_api import docs, tracing
from results_api.main import create_app
from results_api.settings import Settings, Tracing


def test_health(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_openapi_documents_errors_as_problems(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    questions = schema["paths"]["/v1/sql-under-compression/questions"]["get"]
    assert list(questions["responses"]["422"]["content"]) == ["application/problem+json"]
    assert list(questions["responses"]["429"]["content"]) == ["application/problem+json"]
    parameters = {parameter["name"] for parameter in questions["parameters"]}
    assert parameters == {"precision", "outcome", "limit", "cursor"}
    assert "/metrics" not in schema["paths"]


def test_docs_page_needs_no_inline_script(client: TestClient) -> None:
    page = client.get("/docs")
    assert page.status_code == 200
    assert page.headers["content-security-policy"] == docs.CSP
    assert "'unsafe-inline'" not in docs.CSP
    assert f'integrity="{docs.SWAGGER_JS_SRI}"' in page.text
    assert "<script>" not in page.text
    script = client.get("/docs/init.js")
    assert script.headers["content-type"].startswith("text/javascript")
    assert "/openapi.json" in script.text


def test_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESULTS_API_CORS_ALLOW_LOCALHOST", "true")
    monkeypatch.setenv("RESULTS_API_TRUSTED_PROXY_HOPS", "1")
    monkeypatch.setenv("RESULTS_API_TRACING", "console")
    assert Settings.from_env() == Settings(
        cors_allow_localhost=True, trusted_proxy_hops=1, tracing=Tracing.CONSOLE
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("RESULTS_API_TRUSTED_PROXY_HOPS", "9"),
        ("RESULTS_API_TRACING", "otlp"),
        ("RESULTS_API_CORS_ALLOW_LOCALHOST", "x"),
    ],
)
def test_invalid_settings_stop_the_start(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        create_app()


def test_tracing_records_requests_but_not_probes(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    exporter = InMemorySpanExporter()
    monkeypatch.setattr(tracing, "ConsoleSpanExporter", lambda: exporter)
    app = create_app(Settings(tracing=Tracing.CONSOLE), clock=clock)
    with TestClient(app) as client:
        client.get("/v1/projects")
        client.get("/healthz")
    names = {span.name for span in exporter.get_finished_spans()}
    assert "GET /v1/projects" in names
    assert not any("healthz" in name for name in names)


def test_entry_point_runs_uvicorn_with_the_hardened_options(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr("uvicorn.run", lambda target, **options: calls.append({"target": target} | options))
    entry.main()
    [options] = calls
    assert options["target"] == "results_api.main:create_app"
    assert options["factory"] is True
    assert options["port"] == 7860
    assert options["access_log"] is False
    assert options["proxy_headers"] is False
