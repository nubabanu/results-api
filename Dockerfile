# syntax=docker/dockerfile:1

# Both images are pinned by digest, so a rebuild uses exactly these bytes.
# Dependabot proposes new digests as pull requests.
FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first: this layer stays cached while only the code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
# Hugging Face Spaces run the container as user 1000.
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /app/.venv /app/.venv
# Bytecode is compiled at build time, so nothing is written at runtime and a read-only
# root filesystem works. The Space sits behind one proxy that appends to X-Forwarded-For.
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RESULTS_API_TRUSTED_PROXY_HOPS=1
USER 1000
EXPOSE 7860
# Docker's default interval and retries. /healthz answers in milliseconds, so 3 s is a hung
# process; the start takes about 2 s, so a failure in the first 10 s does not count.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/healthz', timeout=2)"]
CMD ["python", "-m", "results_api"]
