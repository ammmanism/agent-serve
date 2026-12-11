"""Prometheus metrics for agent serving: affinity, spillover, MCP, loops, cost.

Names follow the existing ``agentserve_`` convention in
``agent_serve/meter.py``. One instance per registry (prometheus_client
rejects duplicate registration); pass a fresh ``CollectorRegistry`` in
tests for isolation. All recording methods are no-ops if
``prometheus_client`` is unavailable, matching ``TokenMeter``.
"""

from __future__ import annotations

from typing import Any

try:
    from prometheus_client import REGISTRY, Counter, Histogram, generate_latest
except ImportError:  # pragma: no cover - prometheus_client is a core dep
    REGISTRY = None  # type: ignore[assignment]
    Counter = None  # type: ignore[misc, assignment]
    Histogram = None  # type: ignore[misc, assignment]
    generate_latest = None  # type: ignore[assignment]


class AgentTelemetryMetrics:
    """Counters/histograms emitted on the ``/metrics`` exposition path."""

    def __init__(self, registry: Any = None) -> None:
        self.registry = registry if registry is not None else REGISTRY
        if Counter is None or Histogram is None:  # pragma: no cover
            self._affinity: Any = None
            self._spillover: Any = None
            self._mcp_latency: Any = None
            self._mcp_errors: Any = None
            self._loop_trips: Any = None
            self._cost_saved: Any = None
            return
        self._affinity = Counter(
            "agentserve_affinity_hits_total",
            "KV prefix-affinity routing outcomes",
            ["outcome"],
            registry=self.registry,
        )
        self._spillover = Counter(
            "agentserve_spillover_events_total",
            "Bounded-load spillovers away from the primary ring owner",
            registry=self.registry,
        )
        self._mcp_latency = Histogram(
            "agentserve_mcp_tool_latency_seconds",
            "MCP tool-call latency",
            ["method", "name"],
            registry=self.registry,
        )
        self._mcp_errors = Counter(
            "agentserve_mcp_tool_errors_total",
            "MCP tool-call errors by kind",
            ["method", "name", "error_kind"],
            registry=self.registry,
        )
        self._loop_trips = Counter(
            "agentserve_loop_breaker_trips_total",
            "Identical-tool-call loop-breaker trips",
            registry=self.registry,
        )
        self._cost_saved = Counter(
            "agentserve_cost_saved_usd_total",
            "Estimated USD saved by cache hits and tiering (simulator-priced)",
            registry=self.registry,
        )

    def record_affinity(self, hit: bool) -> None:
        """Record one prefix-affinity routing outcome."""
        if self._affinity is not None:
            self._affinity.labels(outcome="hit" if hit else "miss").inc()

    def record_spillover(self) -> None:
        """Record one bounded-load spillover away from the ring primary."""
        if self._spillover is not None:
            self._spillover.inc()

    def observe_mcp_latency(self, method: str, name: str, seconds: float) -> None:
        """Observe one MCP tool-call latency in seconds."""
        if self._mcp_latency is not None:
            self._mcp_latency.labels(method=method, name=name).observe(max(0.0, seconds))

    def record_mcp_error(self, method: str, name: str, error_kind: str) -> None:
        """Record one MCP tool-call error by kind (timeout, http_503, protocol, …)."""
        if self._mcp_errors is not None:
            self._mcp_errors.labels(method=method, name=name, error_kind=error_kind).inc()

    def record_loop_breaker_trip(self) -> None:
        """Record one identical-call loop-breaker trip."""
        if self._loop_trips is not None:
            self._loop_trips.inc()

    def record_cost_saved(self, usd: float) -> None:
        """Add estimated USD saved (negative amounts are clamped to zero)."""
        if self._cost_saved is not None and usd > 0:
            self._cost_saved.inc(usd)

    def render(self) -> bytes:
        """Prometheus exposition bytes for this metrics instance's registry."""
        if generate_latest is None:  # pragma: no cover
            return b""
        return generate_latest(self.registry)
