# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Serve the API with uvicorn: `python -m results_api`. This is what the container runs."""

import uvicorn

from results_api.observability import LOGGING_CONFIG

HOST = "0.0.0.0"  # inside a container the port has to be reachable from outside it
PORT = 7860  # the port Hugging Face Spaces routes to (app_port in README.md)
MAX_CONCURRENT_CONNECTIONS = 100  # above this uvicorn answers 503 instead of queueing without bound


def main() -> None:
    uvicorn.run(
        "results_api.main:create_app",
        factory=True,
        host=HOST,
        port=PORT,
        log_config=LOGGING_CONFIG,
        access_log=False,  # uvicorn's access log prints client addresses; ours does not
        server_header=False,
        proxy_headers=False,  # X-Forwarded-For is read by the rate limiter, with a fixed hop count
        limit_concurrency=MAX_CONCURRENT_CONNECTIONS,
    )


if __name__ == "__main__":
    main()
