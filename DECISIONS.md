# Decisions

One entry per real choice: what I chose, why, and what I rejected.

## Stack

**FastAPI.** The routes, their query parameters and their responses are typed once and FastAPI turns them into validation and an OpenAPI document. Rejected: Flask, which needs separate libraries for validation and OpenAPI, and Django REST framework, which brings an ORM and an admin this read-only service does not need.

**Pydantic v2 for every response and every query.** Each endpoint returns a model, so the OpenAPI schema is exact and a wrong field fails a test instead of reaching the site. `extra="forbid"` makes a typo in `projects.json` a startup error and an unknown query parameter a 422. Rejected: returning plain dictionaries, which document nothing.

**uvicorn, one process.** The work per request is in-memory and takes milliseconds, so one process is enough for a results page. Rejected: gunicorn with several workers, which would multiply memory and split the rate limiter's state for no gain at this load.

**Python 3.12, uv, `pyproject.toml`, `uv.lock`.** 3.12 is the version the benchmark runs used (3.12.16). uv resolves and locks in one tool and installs from the lock in CI and in the image (`--frozen`). Rejected: `requirements.txt` as the source of truth, which has no lock of transitive dependencies with hashes.

**Dependencies.** fastapi (above), uvicorn (the server), prometheus-client (the metrics format Prometheus reads), opentelemetry-sdk and opentelemetry-instrumentation-fastapi (tracing, below). For development: pytest, pytest-cov, httpx2 (Starlette's test client requires it), ruff, mypy, vulture, pip-audit. Logging, CSV, hashing, the sign test and the HTTP client in the scripts use the standard library.

**Three environment settings, validated by a Pydantic model.** `RESULTS_API_*` variables are read once from `os.environ`; an invalid value, such as `RESULTS_API_TRACING=otlp`, stops the start. Rejected: pydantic-settings, a dependency for three variables.

## Data

**Project numbers are built from the result files, not typed in.** `scripts/build_data.py` reads each input with `git show <commit>:<path>` at a pinned commit, computes the figure, and stops unless it equals the published value. Headlines take numbers only from `{figure}` placeholders, and a digit typed into the text stops the build. Rejected: a hand-written JSON file, where a number can drift from its source without anyone noticing.

**Expressions are `+ - * /` over named inputs, evaluated by walking the syntax tree.** That covers every figure here (differences, ratios, percentages) and nothing else can run. Rejected: `eval`, which would execute any Python in the spec file.

**CI rebuilds the numbers from GitHub.** The `trace` job clones the source repositories blobless and runs the builder with `--check`. That proves the pinned commits are public and still give the same numbers. Rejected: trusting the local build alone.

**The Hugging Face dataset is bundled, with SHA-256 digests.** The files are 640 kB, the API starts without network access, and a digest mismatch stops the start. Rejected: downloading at startup, which makes the service depend on the Hub being up and lets the data change under a running version.

**Fail closed at startup.** The loader checks the digests, that every question has one answer per precision, and that the counts recomputed from the rows equal the published `summary.csv`. Rejected: loading whatever is there, which could serve numbers that contradict the published ones.

**Keyset cursor pagination, opaque, 20 per page by default, 100 at most.** The cursor encodes the last (question, precision) key; the next page starts right after it with a binary search. It stays correct when data changes and clients cannot depend on its format. The largest 100-row page is 38 kB of JSON. Rejected: `offset`, which skips or repeats rows when data changes and costs more for deep pages.

## The power endpoint

**Exact probability instead of simulation.** The chance that `n` random questions detect the loss is a sum over every possible (lost, gained) split, weighted by the multivariate hypergeometric probability. With 59 lost and 26 gained questions that is at most 60 x 27 terms for any `n`, so the answer is exact and the time is bounded. A test checks it against 4,000 simulated draws. Rejected: Monte Carlo, which is noisy and whose cost grows with the number of draws.

**Without replacement, and the response says so.** The question here is how likely a random subset of the 1,034 questions, such as my first run's 200, was to show the loss; that is drawing without replacement, and it keeps the sum bounded at 60 x 27 terms. The dataset card asks how often a new run of `n` questions would show it and draws with replacement; that gives 27 % at `n = 200` against 0.246 here, and a test computes both from the same data. Rejected: switching to with replacement, whose exact sum has about n^2 / 2 terms and takes five seconds at `n = 400` on my laptop.

**Bounds: `1 <= n <= 1034`, `0 <= seed < 2^32`.** `n` cannot exceed the questions that exist; any 32-bit seed reaches every sample that matters, and longer ones add only digits. Results are cached per `n` (at most 1,034 entries).

**The benchmark's own sampling rule.** `random.Random(seed).sample(range(1034), n)` is what sql-under-compression used, so `n=200&seed=42` gives the questions of its first run. Rejected: a new rule, which would make the endpoint's samples incomparable with the real runs.

**Detected means more lost than gained and p < 0.05.** A significant gain is not a detected loss. 0.05 is the level the benchmark README uses.

## Errors

**RFC 9457 problem details with `type: about:blank`.** One documented error format for every status, including those created in middleware (413, 414, 429, 500). `about:blank` says the status code is the whole meaning. Error bodies never repeat the rejected input. Rejected: FastAPI's default `{"detail": ...}` with the input echoed back.

**A last-resort handler.** An exception that escapes a route is logged with its traceback and the request id, and the client gets a plain 500 problem. Rejected: letting the server print a stack trace in a format nobody parses.

## Security

**Rate limit: token bucket, 60 at once, one per second, in memory.** A reader of the site needs a few requests per page and never notices the limit, while a script is held to 60 a minute. The bucket allows short bursts and is fair over time. Rejected: a fixed window, which allows double the rate at window edges, and Redis, which would add a service to keep state that one process can hold.

**Per-client keys from a fixed number of proxy hops.** Each proxy appends the address it saw to `X-Forwarded-For`, so the entry `n` from the right is written by my outermost trusted proxy; entries further left come from the client. All `X-Forwarded-For` lines are read, because a proxy may add its entry as a line of its own. The image sets one hop for the Hugging Face proxy, which the README shows how to check. IPv6 clients count per /64, because one host usually holds a whole /64. Rejected: uvicorn's `--proxy-headers --forwarded-allow-ips='*'`, which takes the left-most entry, so any client could pick its own key and bypass the limit.

**At most 10,000 tracked clients, longest idle dropped first.** About 4 MB in the worst case, measured. Rejected: an unbounded dictionary, which a client with many addresses could grow without limit.

**`/healthz` is exempt from the rate limit.** Probes must never get a 429 and restart a healthy pod.

**CORS allowlist.** Only my site may read responses in a browser (https://zuhalsicimkaradavut.com since 30 Nov 2026, when the site moved to its own domain; the old github.io address only redirects now, so it is no longer an origin any page loads from); localhost only when an environment variable says so, for development. GET only, no credentials. `Retry-After` is exposed so the site can tell a reader when to retry. CORS sits outside the rate limiter so a 429 still carries CORS headers. Rejected: `*`, which would let any page spend my rate budget from its readers' browsers. On the Hugging Face Space the platform's proxy overrides this and lets every origin read (seen on the first deploy, 29 Nov 2026). I accept that there: the data is public and read-only, no request carries credentials, and each reader's browser still has its own bucket.

**Security headers.** `nosniff` stops browsers from guessing a script out of JSON. `no-referrer` because nothing here needs to know where a request came from. The CSP for JSON is `default-src 'none'`, since nothing in a JSON response may load anything. `Permissions-Policy` denies camera, microphone and geolocation. HSTS for two years, the value hstspreload.org recommends. The `Server` header is off.

**An own Swagger UI page.** FastAPI's page runs an inline script and loads the CDN without integrity checks, so its CSP would need `'unsafe-inline'`. My page loads Swagger UI 5.36.0 pinned with SHA-256 subresource integrity and keeps its one line of script in a same-origin file. ReDoc is off; one docs page is enough.

**Request limits.** No endpoint reads a body, so any request body is a 413. Query strings over 512 bytes are a 414; the longest valid one is under 100 bytes. uvicorn answers 503 above 100 open connections instead of queueing without limit. uvicorn's h11 parser limits request headers to 16 KiB.

**Cache-Control.** `public, max-age=300` on successful `/v1` responses, since the data only changes with a deploy and five minutes keeps a redeploy visible soon. `no-store` on everything else, so errors are never cached.

**Structured logs without personal data.** JSON lines through the standard library, one per request: method, route template, status, duration, request id. No address, query string or user agent; uvicorn's own access log is off because it prints addresses. Rejected: structlog or loguru, which add a dependency for what a 15-line formatter does.

## Observability

**Prometheus metrics.** Request count by method, route and status, a latency histogram by route (the client's default buckets, 5 ms to 10 s, which cover this API), and a counter of rate-limit rejections. Labels use the route template; unknown paths and methods share one value, so random requests cannot create new series. Each app gets its own registry, so tests start from zero. `/metrics` is public because it holds only counts and timings. Rejected: a metrics library that wraps FastAPI, which adds a dependency for three metrics.

**OpenTelemetry tracing, off by default.** `RESULTS_API_TRACING=console` prints spans to stdout, which shows where a request spends its time during development. Rejected for now: an OTLP exporter, because there is no collector to send to; it replaces the console exporter in one line when there is.

## Container and deployment

**Docker image.** Two stages: uv installs the locked dependencies and the package into a virtual environment, and the final stage copies only that environment onto the same slim base. Both base images are pinned by digest. The app runs as user 1000 (the user Hugging Face Spaces run), compiles bytecode at build time so nothing is written at runtime, and works with a read-only root filesystem. The health check uses Python's urllib because the slim image has no curl. Port 7860 is the Spaces convention.

**Helm chart.** A Deployment with a non-root security context, read-only root filesystem, all capabilities dropped, the RuntimeDefault seccomp profile and no service account token; readiness and liveness probes on `/healthz`; requests of 50m CPU and 128 MiB (the process uses about 70 MB) and limits of 500m and 256 MiB. A NetworkPolicy allows traffic in on the API port and nothing out, since the API calls no other service. The HPA exists but is off, because the rate limit is per pod and N replicas allow N times the documented rate.

**kind in CI.** `helm lint --strict` and `kubeconform -strict` catch template and schema errors, but only an install shows that the probes, the security context and the image work together. CI installs the chart into a kind cluster with the image just built and runs the smoke test through a port-forward. Rejected: linting alone.

**docker-compose with Prometheus.** One command starts the API and a Prometheus that scrapes it every 15 seconds, so the metrics can be seen in use. Grafana is left out; Prometheus's own query page is enough to check them.

## Quality

**Tests.** Contract tests for every endpoint, every validation rule, the rate limiter with a controlled clock, CORS, headers, size limits, the error format, metrics and logs; known values for the power endpoint (the published p-values 1.000, 0.392 and 0.00045); a check that every number on `/v1/projects` follows from its recorded source values, and in CI from the source files themselves. Coverage must stay at 90 % or more and warnings are errors, so a deprecation shows up as a failure.

**Static checks.** ruff with pyflakes, pycodestyle, isort, pyupgrade, bugbear, simplify, comprehensions, return, unused arguments, commented-out code, print, pylint, ruff's own rules, complexity at most 10, pathlib and timezone-aware datetimes; `ruff format`; `mypy --strict`; vulture at 80 % confidence for dead code; `import-linter` to enforce the five-layer internal architecture (`main` -> `api`/`ratelimit`/`security` -> `observability`/`docs`/`tracing` -> `snapshot`/`problems` -> `models`/`power`/`settings`); `deptry` on `src/` to verify declared dependencies; `pip-audit` on the exported lock with hashes, plus `actions/dependency-review-action` on pull requests.

**Pinned automation.** GitHub Actions are pinned to commit SHAs with the version in a comment, and Dependabot proposes weekly updates for the Python lock, the base images, the compose file and the actions. New Python minor versions for the base image are ignored: the image must run the Python that the lock, the type checker and CI test, so that change is made by hand, everywhere at once.
