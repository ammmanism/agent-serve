"""EDF queue with SLO shedding (RFC 003).

Earliest-Deadline-First is optimal for single-machine scheduling with
release times and deadlines (Horn's theorem). FIFO is optimal only for
equal deadlines; under SLO variance, EDF minimizes deadline misses.

Clock is injected (no real sleeps in tests). The queue tracks shed
events with SLO budget for metering.
"""

from __future__ import annotations

import csv
import heapq
import random
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol


class Clock(Protocol):
    """Injectable clock: now() returns monotonic seconds."""

    def now(self) -> float: ...


class FakeClock:
    """Test clock with manual time control."""

    def __init__(self, start: float = 0.0) -> None:
        self._t = start

    def now(self) -> float:
        return self._t

    def advance(self, dt: float) -> None:
        self._t += dt


class SystemClock:
    """Production clock using time.monotonic()."""

    def now(self) -> float:
        return time.monotonic()


class SLOClass(Enum):
    """SLO buckets for shed metering."""

    FAST = "fast"        # < 50ms
    NORMAL = "normal"    # 50-200ms
    RELAXED = "relaxed"  # > 200ms

    @classmethod
    def from_ms(cls, slo_ms: float) -> SLOClass:
        if slo_ms < 50:
            return cls.FAST
        if slo_ms <= 200:
            return cls.NORMAL
        return cls.RELAXED


@dataclass(frozen=True)
class ShedEvent:
    """Record of a shed request for metering."""

    request_id: str
    slo_ms: float
    slo_class: SLOClass
    timestamp: float  # monotonic seconds when shed occurred
    queue_depth: int  # depth at shed time


@dataclass
class Request:
    """Incoming request with deadline derived from SLO."""

    request_id: str
    arrival_time: float
    slo_ms: float
    payload: dict
    recompute: bool = False

    @property
    def deadline(self) -> float:
        return self.arrival_time + self.slo_ms / 1000.0  # convert ms to seconds

    def __lt__(self, other: Request) -> bool:
        """Heap order by deadline (earliest first)."""
        return self.deadline < other.deadline


class EDFQueue:
    """Earliest-Deadline-First queue with SLO-aware shedding.

    Attributes:
        max_queue: maximum queue depth (excluding recompute requests)
        clock: injectable clock for deterministic testing
    """

    def __init__(self, max_queue: int, clock: Clock) -> None:
        if max_queue <= 0:
            raise ValueError("max_queue must be positive")
        self.max_queue = max_queue
        self.clock = clock
        self._heap: list[Request] = []
        self._shed_events: list[ShedEvent] = []

    def enqueue(self, request: Request) -> bool | None:
        """Enqueue a request.

        Returns:
            True if enqueued, False if shed (429), True if recompute path.
        """
        # Recompute path never waits
        if request.recompute:
            return True

        # Shed if at capacity
        if len(self._heap) >= self.max_queue:
            self._record_shed(request)
            return False

        heapq.heappush(self._heap, request)
        return True

    def dequeue(self) -> Request | None:
        """Return the earliest-deadline request, or None if empty/shed."""
        # Shed any expired requests at head
        while self._heap:
            head = self._heap[0]
            if head.deadline <= self.clock.now():
                # Deadline passed: shed it
                shed_req = heapq.heappop(self._heap)
                self._record_shed(shed_req)
                continue
            return heapq.heappop(self._heap)
        return None

    def depth(self) -> int:
        """Current queue depth (excludes recompute)."""
        return len(self._heap)

    def get_shed_events(self) -> list[ShedEvent]:
        """Return all shed events recorded so far."""
        return list(self._shed_events)

    def _record_shed(self, request: Request) -> None:
        """Record a shed event with SLO classification."""
        event = ShedEvent(
            request_id=request.request_id,
            slo_ms=request.slo_ms,
            slo_class=SLOClass.from_ms(request.slo_ms),
            timestamp=self.clock.now(),
            queue_depth=len(self._heap) + 1,  # depth at shed time
        )
        self._shed_events.append(event)


# ---- Queue wait vs recompute probe ----


def _run_sweep(
    threshold: float,
    arrival_rate: float,
    service_rate: float,
    max_queue: int,
    clock: FakeClock,
    rng: random.Random,
) -> tuple[float, float, float, int]:
    """Run one simulation at given admission threshold.

    Models: when queue is full, router can either shed (429) or recompute
    (route to non-affine backend). Recompute has token cost but zero wait.
    """
    queue = EDFQueue(max_queue=int(max_queue * threshold), clock=clock)
    wait_times: list[float] = []
    recompute_tokens = 0
    n_sheds = 0

    # Simulate for 10 seconds of virtual time
    sim_duration = 10.0
    next_arrival = 0.0
    in_service: Request | None = None
    service_end = 0.0

    while clock.now() < sim_duration:
        # Next event: arrival or service completion
        next_event = min(
            next_arrival,
            service_end if in_service else float("inf"),
        )
        if next_event > sim_duration:
            break
        clock.advance(next_event - clock.now())

        # Handle arrivals at this time
        while next_arrival <= clock.now() + 1e-9:
            slo_ms = rng.uniform(20, 300)
            req = Request(
                request_id=f"req-{len(wait_times)}",
                arrival_time=clock.now(),
                slo_ms=slo_ms,
                payload={},
            )
            result = queue.enqueue(req)
            if result is False:
                # Queue full: router chooses recompute (50% chance) vs shed
                if rng.random() < 0.5:
                    recompute_tokens += rng.randint(30, 80)  # token cost
                else:
                    n_sheds += 1
            next_arrival += rng.expovariate(arrival_rate)

        # Handle service completion
        if in_service and service_end <= clock.now() + 1e-9:
            wait_times.append((clock.now() - in_service.arrival_time) * 1000)
            in_service = None

        # Start next service if queue not empty
        if in_service is None:
            next_req = queue.dequeue()
            if next_req is not None:
                in_service = next_req
                service_time = rng.expovariate(service_rate)
                service_end = clock.now() + service_time
            else:
                # No work: advance to next arrival
                if next_arrival <= sim_duration:
                    clock.advance(next_arrival - clock.now())

    # Remaining items in queue are shed at end
    while queue.depth() > 0:
        next_req = queue.dequeue()
        if next_req is not None:
            n_sheds += 1

    # Compute percentiles
    wait_times.sort()
    p50 = wait_times[len(wait_times) // 2] if wait_times else 0.0
    p99_idx = int(0.99 * len(wait_times))
    p99 = wait_times[p99_idx] if wait_times else 0.0

    mean_recompute = recompute_tokens / max(1, (recompute_tokens // 50 + n_sheds))
    return p50, p99, mean_recompute, n_sheds


def queue_wait_vs_recompute() -> None:
    """Run sweep and write bench/data/queue_sweep.csv."""
    output_path = Path("bench/data/queue_sweep.csv")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Parameters: 2x oversubscription (arrival = 2 * service)
    service_rate = 100.0  # req/s
    arrival_rate = 200.0  # req/s
    max_queue = 20  # small enough to fill within 10s at 2x oversubscription

    thresholds = [0.5, 0.75, 0.9, 1.0]

    with output_path.open("w", newline="") as f:
        writer = csv.writer(f)
        cols = [
            "threshold",
            "p50_wait_ms",
            "p99_wait_ms",
            "mean_recompute_tokens",
            "n_sheds",
        ]
        writer.writerow(cols)

        for thresh in thresholds:
            clock = FakeClock()
            rng = random.Random(42)  # deterministic seed
            p50, p99, recompute_tokens, n_sheds = _run_sweep(
                thresh, arrival_rate, service_rate, max_queue, clock, rng
            )
            writer.writerow([thresh, f"{p50:.2f}", f"{p99:.2f}", recompute_tokens, n_sheds])


if __name__ == "__main__":
    queue_wait_vs_recompute()
    print("Wrote bench/data/queue_sweep.csv")
