"""Metrics Exporter - the truth layer (RFC 004).

Polls backend /metrics on a configurable interval.
On cache eviction (hit rate drops below expected), calls prefix_index.bump().
The prefix index reflects MEASURED cache state, not our assumptions.

Race condition: The exporter metric can lag an eviction by up to one
scrape interval. The router treats a drop below the index's expected
rate as an invalidation trigger, so a stale entry lives at most one
scrape interval.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from agent_serve.backends.base import Backend, BackendStats

logger = logging.getLogger(__name__)


class MetricsExporter:
    """Polls backend metrics and invalidates prefix index on cache eviction.

    The exporter is the truth layer: it polls backend /metrics and
    invalidates the prefix index when measured hit rate drops below
    the index's expected rate for an instance.

    Race: The exporter metric can lag an eviction by up to one scrape
    interval. The router treats a drop below the index's expected rate
    as an invalidation trigger, so a stale entry lives at most one
    scrape interval.
    """

    def __init__(
        self,
        interval: float = 5.0,
        backends: list[Backend] | None = None,
        prefix_index_bump_fn: Callable[[str, int], None] | None = None,
        expected_hit_rate_fn: Callable[[str], float] | None = None,
    ) -> None:
        """Initialize the exporter.

        Args:
            interval: Polling interval in seconds.
            backends: List of backends to poll.
            prefix_index_bump_fn: Function to call on invalidation.
                Signature: bump(instance_id: str, generation: int) -> None
            expected_hit_rate_fn: Function returning expected hit rate for an instance.
                Signature: expected_rate(instance_id: str) -> float
        """
        self.interval = interval
        self.backends = backends or []
        self.bump_fn = prefix_index_bump_fn
        self.expected_rate_fn = expected_hit_rate_fn
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._last_stats: dict[str, BackendStats] = {}

    def add_backend(self, backend: Backend) -> None:
        """Add a backend to poll."""
        self.backends.append(backend)

    def start(self) -> None:
        """Start the polling thread."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        logger.info("MetricsExporter started with interval %.1fs", self.interval)

    def stop(self) -> None:
        """Stop the polling thread."""
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=self.interval + 1)
        logger.info("MetricsExporter stopped")

    def _run(self) -> None:
        """Main polling loop."""
        while not self._stop_event.is_set():
            self._poll_once()
            # Sleep in small increments to allow quick shutdown
            for _ in range(int(self.interval * 10)):
                if self._stop_event.is_set():
                    break
                time.sleep(0.1)

    def _poll_once(self) -> None:
        """Poll all backends once and check for eviction."""
        for backend in self.backends:
            try:
                stats = backend.stats()
                self._check_eviction(backend, stats)
                self._last_stats[backend.base_url] = stats
            except Exception as e:
                logger.warning("Failed to poll backend %s: %s", backend.base_url, e)

    def _check_eviction(self, backend: Backend, stats: BackendStats) -> None:
        """Check if hit rate dropped below expected threshold.

        If the measured hit rate drops below the expected rate for
        an instance, we treat it as an eviction and bump the generation.
        """
        if not self.bump_fn or not self.expected_rate_fn:
            return

        # We need an instance_id - use the backend URL as identifier
        instance_id = backend.base_url
        expected_rate = self.expected_rate_fn(instance_id)

        if stats.prefix_cache_hit_rate < expected_rate:
            # Hit rate dropped below expected - eviction likely occurred
            # Bump to next generation to invalidate stale entries
            # We use a simple incrementing generation based on time
            generation = int(time.time())
            logger.warning(
                "Cache eviction detected for %s: hit_rate=%.3f < expected=%.3f. "
                "Bumping generation to %d",
                instance_id,
                stats.prefix_cache_hit_rate,
                expected_rate,
                generation,
            )
            self.bump_fn(instance_id, generation)


def create_exporter(
    interval: float = 5.0,
    backends: list[Backend] | None = None,
    prefix_index_bump_fn: Callable[[str, int], None] | None = None,
    expected_hit_rate_fn: Callable[[str], float] | None = None,
) -> MetricsExporter:
    """Factory function to create a MetricsExporter."""
    return MetricsExporter(
        interval=interval,
        backends=backends,
        prefix_index_bump_fn=prefix_index_bump_fn,
        expected_hit_rate_fn=expected_hit_rate_fn,
    )
