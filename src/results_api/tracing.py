# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""OpenTelemetry tracing, switched on with RESULTS_API_TRACING=console.

Spans go to stdout. That is enough to see where a request spends its time during
development; sending them to a collector needs an OTLP exporter in place of the
console one, and there is no collector for this app yet.
"""

from fastapi import FastAPI
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

SERVICE_NAME = "results-api"
UNTRACED_PATHS = "healthz,metrics"  # probes and scrapes would drown the real requests


def enable_console_tracing(app: FastAPI) -> None:
    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
    # Simple, not batched: each span is printed when it ends, which is what one wants to watch locally.
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider, excluded_urls=UNTRACED_PATHS)
