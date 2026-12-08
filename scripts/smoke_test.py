# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Check a running instance from the outside: python scripts/smoke_test.py http://127.0.0.1:7860

CI runs this against the Docker container and against the Helm release in kind.
Standard library only, so it runs anywhere Python does.
"""

import json
import sys
import time
import urllib.error
import urllib.request
from email.message import Message
from http import HTTPStatus
from typing import Any

STARTUP_SECONDS = 60  # a cold container on a shared CI runner needs a few seconds
TIMEOUT_SECONDS = 5  # every endpoint answers in milliseconds
QUESTIONS = 1034  # the Spider development set
PAGE_SIZE = 5  # small enough that the 79 lost answers fill more than one page
GITHUB = "https://github.com/"


def get(base: str, path: str) -> tuple[int, Message, bytes]:
    """Status, headers (case-insensitive) and body; error statuses are returned, not raised."""
    try:
        with urllib.request.urlopen(base + path, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def wait_until_healthy(base: str) -> None:
    deadline = time.monotonic() + STARTUP_SECONDS
    while time.monotonic() < deadline:
        try:
            if get(base, "/healthz")[0] == HTTPStatus.OK:
                return
        except OSError:
            pass  # not listening yet
        time.sleep(1)
    sys.exit(f"{base} did not become healthy within {STARTUP_SECONDS} s")


def check(passed: bool, what: str) -> None:
    if not passed:
        sys.exit(f"FAILED: {what}")
    print(f"ok  {what}")


def json_of(base: str, path: str, status: HTTPStatus = HTTPStatus.OK) -> Any:
    code, headers, body = get(base, path)
    check(code == status, f"GET {path} answers {status.value} (got {code})")
    check(headers.get("X-Content-Type-Options") == "nosniff", f"GET {path} sends nosniff")
    return json.loads(body)


def main() -> None:
    base = sys.argv[1].rstrip("/")
    wait_until_healthy(base)
    projects = json_of(base, "/v1/projects")["projects"]
    proofs = [project["proof_url"] for project in projects]
    check(bool(proofs) and all(url.startswith(GITHUB) for url in proofs), "projects with proof")
    summary = json_of(base, "/v1/sql-under-compression/summary")
    check(summary["questions"] == QUESTIONS, "summary covers the whole dev set")
    page = json_of(base, f"/v1/sql-under-compression/questions?outcome=lost&limit={PAGE_SIZE}")
    check(len(page["items"]) == PAGE_SIZE and bool(page["next_cursor"]), "a page of answers with a cursor")
    full = json_of(base, f"/v1/sql-under-compression/power?n={QUESTIONS}")
    check(full["sample"]["detects_loss"] and full["detection_probability"] == 1, "power on all questions")
    json_of(base, "/v1/sql-under-compression/power?n=0", HTTPStatus.UNPROCESSABLE_ENTITY)
    code, _, metrics = get(base, "/metrics")
    check(code == HTTPStatus.OK and b"http_requests_total" in metrics, "Prometheus metrics")
    code, headers, _ = get(base, "/docs")
    policy = headers.get("Content-Security-Policy", "")
    check(code == HTTPStatus.OK and "script-src 'self'" in policy, "docs page with its own CSP")


if __name__ == "__main__":
    main()
