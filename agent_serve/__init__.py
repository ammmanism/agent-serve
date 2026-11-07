"""agent-serve: the session-aware router layer above the miniserve engine.

The router consumes first-party KV events from the engine, so cache truth is
verified, not scraped.
"""

from agent_serve.backends import Backend, BackendStats, VLLMBackend
from agent_serve.exporters import MetricsExporter, create_exporter
from agent_serve.meter import CrossCheckResult, TokenMeter, create_meter
from agent_serve.otel import emit_routing_decision, routing_span, shutdown_tracer
from agent_serve.prefix_index import PrefixIndex, PrefixIndexEntry
from agent_serve.proxy import ProxyServer, Router
from agent_serve.queueing import Clock, EDFQueue, FakeClock, Request
from agent_serve.score import RouteCandidate, score

__all__ = [
    "Backend",
    "BackendStats",
    "VLLMBackend",
    "MetricsExporter",
    "create_exporter",
    "TokenMeter",
    "CrossCheckResult",
    "create_meter",
    "PrefixIndex",
    "PrefixIndexEntry",
    "EDFQueue",
    "Request",
    "Clock",
    "FakeClock",
    "RouteCandidate",
    "score",
    "ProxyServer",
    "Router",
    "emit_routing_decision",
    "routing_span",
    "shutdown_tracer",
]
