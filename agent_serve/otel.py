"""OpenTelemetry integration for routing decision spans (Part 8).

Every routing decision emits an OTel span with:
- session_id
- chosen_instance
- prefix_hit_tokens
- queue_depth_at_decision
- kv_pressure
- score
- strategy
- latency_ms
"""

# mypy: ignore-missing-imports

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from opentelemetry import trace  # type: ignore[import-not-found]  # noqa: F401
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
        OTLPSpanExporter,  # type: ignore[import-not-found]  # noqa: F401
    )
    from opentelemetry.sdk.resources import Resource  # type: ignore[import-not-found]  # noqa: F401
    from opentelemetry.sdk.trace import (
        TracerProvider,  # type: ignore[import-not-found]  # noqa: F401
    )
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,  # type: ignore[import-not-found]  # noqa: F401
    )

# Global tracer provider (initialized lazily)
_tracer: trace.Tracer | None = None
_tracer_provider: TracerProvider | None = None


def _init_tracer() -> trace.Tracer:
    """Initialize OTel tracer provider."""
    global _tracer, _tracer_provider

    if _tracer is not None:
        return _tracer

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        # Create resource with service name
        resource = Resource.create(
            {
                "service.name": "agent-serve-proxy",
                "service.version": "0.1.0",
            }
        )

        _tracer_provider = TracerProvider(resource=resource)

        # Configure OTLP exporter to Jaeger
        jaeger_endpoint = os.getenv("JAEGER_ENDPOINT", "http://jaeger:4317")
        otlp_exporter = OTLPSpanExporter(endpoint=jaeger_endpoint, insecure=True)
        _tracer_provider.add_span_processor(BatchSpanProcessor(otlp_exporter))

        trace.set_tracer_provider(_tracer_provider)
        _tracer = trace.get_tracer(__name__)

    except Exception:
        # OTel is optional - if not available, create no-op tracer
        class NoOpTracer:
            def start_span(self, *args: object, **kwargs: object) -> NoOpSpan:
                return NoOpSpan()

            def start_as_current_span(self, *args: object, **kwargs: object) -> NoOpContextManager:
                return NoOpContextManager()

        class NoOpSpan:
            def __enter__(self) -> NoOpSpan:
                return self

            def __exit__(self, *args: object) -> None:
                pass

            def set_attribute(self, *args: object) -> None:
                pass

            def add_event(self, *args: object) -> None:
                pass

        class NoOpContextManager:
            def __enter__(self) -> NoOpSpan:
                return NoOpSpan()

            def __exit__(self, *args: object) -> None:
                pass

        _tracer = NoOpTracer()

    return _tracer


@contextmanager
def routing_span(
    session_id: str,
    chosen_instance: str,
    prefix_hit_tokens: int,
    queue_depth: int,
    kv_pressure: float,
    score: float,
    strategy: str,
    latency_ms: float,
) -> Iterator[None]:
    """Context manager for routing decision span."""
    tracer = _init_tracer()

    with tracer.start_as_current_span("routing.decision") as span:
        # Set all required attributes
        span.set_attribute("session_id", session_id)
        span.set_attribute("chosen_instance", chosen_instance)
        span.set_attribute("prefix_hit_tokens", prefix_hit_tokens)
        span.set_attribute("queue_depth_at_decision", queue_depth)
        span.set_attribute("kv_pressure", kv_pressure)
        span.set_attribute("score", score)
        span.set_attribute("strategy", strategy)
        span.set_attribute("latency_ms", latency_ms)

        # Add timestamp event
        span.add_event(
            "routing.decision.made",
            {
                "session_id": session_id,
                "instance": chosen_instance,
                "strategy": strategy,
            },
        )

        yield span


def emit_routing_decision(
    session_id: str,
    chosen_instance: str,
    prefix_hit_tokens: int,
    queue_depth: int,
    kv_pressure: float,
    score: float,
    strategy: str,
    latency_ms: float,
) -> None:
    """Emit a routing decision span (fire-and-forget)."""
    tracer = _init_tracer()

    span = tracer.start_span("routing.decision")
    try:
        span.set_attribute("session_id", session_id)
        span.set_attribute("chosen_instance", chosen_instance)
        span.set_attribute("prefix_hit_tokens", prefix_hit_tokens)
        span.set_attribute("queue_depth_at_decision", queue_depth)
        span.set_attribute("kv_pressure", kv_pressure)
        span.set_attribute("score", score)
        span.set_attribute("strategy", strategy)
        span.set_attribute("latency_ms", latency_ms)
        span.add_event("routing.decision.made")
    finally:
        span.end()


def shutdown_tracer() -> None:
    """Shutdown the tracer provider."""
    global _tracer_provider
    if _tracer_provider:
        _tracer_provider.shutdown()
        _tracer_provider = None
