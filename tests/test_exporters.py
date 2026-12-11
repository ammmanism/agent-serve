"""CPU tests for exporters module."""

from __future__ import annotations

import pytest

try:
    from agent_serve.exporters import MetricsExporter
except ImportError:
    MetricsExporter = None  # type: ignore


def test_exporter_exists() -> None:
    """MetricsExporter class exists."""
    if MetricsExporter is None:
        pytest.skip("MetricsExporter not implemented yet")


def test_exporter_initialization() -> None:
    """Exporter can be initialized with interval and backends."""
    if MetricsExporter is None:
        pytest.skip("MetricsExporter not implemented yet")

    exporter = MetricsExporter(interval=5.0, backends=[])
    assert exporter.interval == 5.0


class _FakeBackend:
    """Minimal Backend double: exporter only needs base_url + stats()."""

    def __init__(self, hit_rate: float) -> None:
        self.base_url = "http://fake-backend:8000"
        self._hit_rate = hit_rate
        self.poll_count = 0

    def stats(self) -> object:
        from agent_serve.backends.base import BackendStats

        self.poll_count += 1
        return BackendStats(
            prefix_cache_hit_rate=self._hit_rate,
            prefix_cache_queries=100,
            requests_waiting=0,
            kv_cache_usage=0.5,
        )


def test_exporter_polls_metrics() -> None:
    """Exporter polls backend /metrics endpoint."""
    if MetricsExporter is None:
        pytest.skip("MetricsExporter not implemented yet")
    backend = _FakeBackend(hit_rate=0.8)
    exporter = MetricsExporter(interval=5.0, backends=[backend])  # type: ignore[arg-type]
    exporter._poll_once()
    assert backend.poll_count == 1
    last = exporter._last_stats[backend.base_url]
    assert last.prefix_cache_hit_rate == 0.8
    assert last.prefix_cache_queries == 100


def test_exporter_triggers_bump_on_hit_rate_drop() -> None:
    """Exporter calls prefix_index.bump when hit rate drops below threshold."""
    if MetricsExporter is None:
        pytest.skip("MetricsExporter not implemented yet")
    bumps: list[tuple[str, int]] = []
    backend = _FakeBackend(hit_rate=0.1)
    exporter = MetricsExporter(
        interval=5.0,
        backends=[backend],  # type: ignore[arg-type]
        prefix_index_bump_fn=lambda instance_id, generation: bumps.append(
            (instance_id, generation)
        ),
        expected_hit_rate_fn=lambda instance_id: 0.9,
    )
    exporter._poll_once()
    assert len(bumps) == 1
    assert bumps[0][0] == backend.base_url


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
