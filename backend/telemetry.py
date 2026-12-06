"""Service metrics and optional OTLP traces. Labels contain no user data or resource IDs."""

import os
import threading
import time
from contextlib import nullcontext

from fastapi import Response
from prometheus_client import CONTENT_TYPE_LATEST, Histogram, generate_latest

_duration = Histogram(
    "agentos_api_request_seconds", "Platform HTTP request duration", ["method", "route", "status"]
)
_lock = threading.Lock()
_tracer = None


def tracing(service):
    global _tracer
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return None
    with _lock:
        if _tracer is None:
            from opentelemetry import trace
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            provider = TracerProvider(
                resource=Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", service)})
            )
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
            trace.set_tracer_provider(provider)
            HTTPXClientInstrumentor().instrument(tracer_provider=provider)
            _tracer = provider.get_tracer("enterprise-agentos")
        return _tracer


def current_traceparent():
    if _tracer is None:
        return None
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    headers = {}
    TraceContextTextMapPropagator().inject(headers)
    return headers.get("traceparent")


def job_span(name, traceparent, run_id):
    tracer = tracing("agentos-worker")
    if tracer is None:
        return nullcontext()
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    parent = TraceContextTextMapPropagator().extract({"traceparent": traceparent} if traceparent else {})
    return tracer.start_as_current_span(name, context=parent, attributes={"agentos.run.id": run_id})


class RequestMetrics:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in {"/metrics", "/health"}:
            return await self.app(scope, receive, send)
        started = time.monotonic()
        status = 500

        async def send_message(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_message)
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            _duration.labels(scope["method"], route, str(status)).observe(time.monotonic() - started)


def configure_api(app, platform=False):
    if tracing("agentos-platform" if platform else "agentos-runtime"):
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    if platform:
        app.add_middleware(RequestMetrics)

        @app.get("/metrics", include_in_schema=False)
        def metrics():
            return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


class QueueMetrics:
    def describe(self):
        return []

    def collect(self):
        from prometheus_client.core import GaugeMetricFamily
        from sqlalchemy import func, select

        from .knowledge import Question, Version
        from .platform_core import WorkerSessionLocal
        from .vouchers import Voucher

        depth = GaugeMetricFamily(
            "agentos_queue_jobs", "Unfinished jobs in the shared database", labels=["queue", "state"]
        )
        with WorkerSessionLocal() as db:
            for name, model, waiting in [
                ("questions", Question, "pending"),
                ("indexes", Version, "pending"),
                ("vouchers", Voucher, "queued"),
            ]:
                rows = dict(
                    db.execute(
                        select(model.status, func.count())
                        .where(model.status.in_((waiting, "processing")))
                        .group_by(model.status)
                    ).all()
                )
                for state in (waiting, "processing"):
                    depth.add_metric([name, state], rows.get(state, 0))
        yield depth


def start_worker_metrics():
    if port := os.getenv("WORKER_METRICS_PORT"):
        from prometheus_client import CollectorRegistry, start_http_server

        registry = CollectorRegistry()
        registry.register(QueueMetrics())
        start_http_server(int(port), addr=os.getenv("WORKER_METRICS_HOST", "0.0.0.0"), registry=registry)
