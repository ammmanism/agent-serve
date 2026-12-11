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

# New subsystems (MCP layer, prefix-affinity routing) live under src/agent_serve/
# while this package stays at the repo root; extend __path__ so subpackages
# there (e.g. agent_serve.mcp) resolve alongside the root-level modules.
from pathlib import Path as _Path

_mcp_pkg_dir = _Path(__file__).resolve().parent.parent / "src" / "agent_serve"
if _mcp_pkg_dir.is_dir():
    __path__.append(str(_mcp_pkg_dir))
del _Path, _mcp_pkg_dir
