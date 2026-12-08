# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

from fastapi.testclient import TestClient

from conftest import FakeClock
from results_api.main import create_app
from results_api.security import API_CSP
from results_api.settings import Settings

SITE = "https://zuhalsicimkaradavut.com"


def test_security_headers_on_data(client: TestClient) -> None:
    headers = client.get("/v1/projects").headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
    assert headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"
    assert headers["content-security-policy"] == API_CSP
    assert headers["cache-control"] == "public, max-age=300"
    assert "server" not in headers


def test_errors_are_never_cached(client: TestClient) -> None:
    response = client.get("/v1/sql-under-compression/power")
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_unknown_paths_are_problems(client: TestClient) -> None:
    response = client.get("/nowhere")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {"type": "about:blank", "title": "Not Found", "status": 404}


def test_wrong_method_is_a_problem(client: TestClient) -> None:
    response = client.delete("/v1/projects")
    assert response.status_code == 405
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["allow"] == "GET"


def test_request_bodies_are_refused(client: TestClient) -> None:
    response = client.post("/v1/projects", content=b"x" * 10)
    assert response.status_code == 413
    assert response.json()["detail"] == "This API takes no request body."


def test_chunked_bodies_are_refused(client: TestClient) -> None:
    response = client.post("/v1/projects", content=iter([b"x"]))
    assert response.status_code == 413


def test_long_query_strings_are_refused(client: TestClient) -> None:
    response = client.get("/v1/projects", params={"x": "y" * 600})
    assert response.status_code == 414
    assert response.headers["content-type"] == "application/problem+json"


def test_cors_allows_the_site(client: TestClient) -> None:
    response = client.get("/v1/projects", headers={"origin": SITE})
    assert response.headers["access-control-allow-origin"] == SITE
    assert "retry-after" in response.headers["access-control-expose-headers"].lower()
    assert "access-control-allow-credentials" not in response.headers


def test_cors_ignores_other_sites(client: TestClient) -> None:
    for origin in [
        "https://example.com",
        "http://localhost:5173",
        "https://zuhalsicimkaradavut.com.evil.test",
        "https://zuhalsicim.github.io",
    ]:
        response = client.get("/v1/projects", headers={"origin": origin})
        assert "access-control-allow-origin" not in response.headers


def test_cors_preflight(client: TestClient) -> None:
    allowed = client.options("/v1/projects", headers={"origin": SITE, "access-control-request-method": "GET"})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-max-age"] == "600"
    refused = client.options(
        "/v1/projects", headers={"origin": SITE, "access-control-request-method": "DELETE"}
    )
    assert refused.status_code == 400


def test_localhost_only_when_enabled(clock: FakeClock) -> None:
    app = create_app(Settings(cors_allow_localhost=True), clock=clock)
    with TestClient(app) as client:
        for origin in ["http://localhost:5173", "http://127.0.0.1:4173", "http://localhost"]:
            response = client.get("/v1/projects", headers={"origin": origin})
            assert response.headers["access-control-allow-origin"] == origin
        refused = client.get("/v1/projects", headers={"origin": "http://localhost.evil.test"})
        assert "access-control-allow-origin" not in refused.headers
