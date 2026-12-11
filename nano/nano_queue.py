#!/usr/bin/env python3
"""nano/nano_queue.py — 100-line standalone EDF queue with burst demo.

Earliest-Deadline-First queue with SLO shedding.
Demonstrates burst handling and shed events.
"""

from __future__ import annotations

import heapq
import time
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float: ...


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self._t = start

    def now(self) -> float:
        return self._t

    def advance(self, dt: float) -> None:
        self._t += dt


class SystemClock:
    def now(self) -> float:
        return time.monotonic()


class SLOClass(Enum):
    FAST = "fast"
    NORMAL = "normal"
    RELAXED = "relaxed"

    @classmethod
    def from_ms(cls, slo_ms: float) -> SLOClass:
        if slo_ms < 50:
            return cls.FAST
        if slo_ms <= 200:
            return cls.NORMAL
        return cls.RELAXED


@dataclass
class ShedEvent:
    request_id: str
    slo_ms: float
    slo_class: SLOClass
    timestamp: float
    queue_depth: int


@dataclass
class Request:
    request_id: str
    arrival_time: float
    slo_ms: float
    payload: dict
    recompute: bool = False

    @property
    def deadline(self) -> float:
        return self.arrival_time + self.slo_ms / 1000.0

    def __lt__(self, other: Request) -> bool:
        return self.deadline < other.deadline


class EDFQueue:
    """EDF queue with SLO shedding."""

    def __init__(self, max_queue: int, clock: Clock) -> None:
        if max_queue <= 0:
            raise ValueError("max_queue must be positive")
        self.max_queue = max_queue
        self.clock = clock
        self._heap: list[Request] = []
        self._shed_events: list[ShedEvent] = []

    def enqueue(self, request: Request) -> bool | None:
        if request.recompute:
            return True
        if len(self._heap) >= self.max_queue:
            self._record_shed(request)
            return False
        heapq.heappush(self._heap, request)
        return True

    def dequeue(self) -> Request | None:
        while self._heap:
            head = self._heap[0]
            if head.deadline <= self.clock.now():
                shed_req = heapq.heappop(self._heap)
                self._record_shed(shed_req)
                continue
            return heapq.heappop(self._heap)
        return None

    def depth(self) -> int:
        return len(self._heap)

    def get_shed_events(self) -> list:
        return list(self._shed_events)

    def _record_shed(self, request: Request) -> None:
        event = ShedEvent(
            request_id=request.request_id,
            slo_ms=request.slo_ms,
            slo_class=SLOClass.from_ms(request.slo_ms),
            timestamp=self.clock.now(),
            queue_depth=len(self._heap) + 1,
        )
        self._shed_events.append(event)


def burst_demo() -> None:
    """Run a burst demo showing shed events."""
    print("=== EDF Queue Burst Demo ===\n")

    clock = FakeClock()
    queue = EDFQueue(max_queue=5, clock=clock)

    # Burst: 10 requests arrive at t=0 with varying SLOs
    print("--- Burst of 10 requests at t=0 (max_queue=5) ---")
    slos = [20, 30, 40, 50, 60, 100, 150, 200, 250, 300]
    for i, slo in enumerate(slos):
        req = Request(f"req-{i}", clock.now(), slo_ms=slo, payload={})
        result = queue.enqueue(req)
        status = "enqueued" if result else "SHED (429)"
        print(f"  req-{i}: slo={slo}ms -> {status}")

    print(f"\nQueue depth: {queue.depth()}")
    print(f"Shed events: {len(queue.get_shed_events())}")

    # Advance time and dequeue
    print("\n--- Dequeue with time advance ---")
    while queue.depth() > 0:
        next_req: Request | None = queue.dequeue()
        if next_req:
            waited = clock.now() - next_req.arrival_time
            print(
                f"  Dequeued: {next_req.request_id} (deadline={next_req.deadline:.3f}s, "
                f"waited={waited:.3f}s)"
            )
        else:
            print("  Shed (deadline passed)")
        clock.advance(0.01)  # simulate 10ms processing

    # Show shed events
    print("\n--- Shed Events ---")
    for e in queue.get_shed_events():
        print(
            f"  {e.request_id}: slo={e.slo_ms}ms, class={e.slo_class.value}, "
            f"time={e.timestamp:.3f}s, depth={e.queue_depth}"
        )


def slo_shed_demo() -> None:
    """Show SLO-aware shedding over time."""
    print("\n\n=== SLO-Aware Shedding Over Time ===\n")

    clock = FakeClock()
    queue = EDFQueue(max_queue=3, clock=clock)

    # Enqueue 3 with different SLOs
    clock.advance(0.0)
    queue.enqueue(Request("r1", clock.now(), 100, {}))
    clock.advance(0.010)
    queue.enqueue(Request("r2", clock.now(), 50, {}))  # deadline 0.06
    clock.advance(0.010)
    queue.enqueue(Request("r3", clock.now(), 200, {}))  # deadline 0.22

    deadlines = [f"{r.deadline:.3f}" for r in queue._heap]
    ids = [r.request_id for r in queue._heap]
    print(f"Initial queue: {ids} (deadlines: {deadlines})")

    # Dequeue r2 (earliest deadline)
    req = queue.dequeue()
    if req:
        print(f"Dequeued: {req.request_id} at t={clock.now():.3f}")

    # Advance past r1 deadline but before r3
    clock.advance(0.09)
    req = queue.dequeue()
    if req:
        print(f"Dequeued: {req.request_id} at t={clock.now():.3f}")

    # Advance past r3 deadline
    clock.advance(0.14)
    req = queue.dequeue()
    print(
        f"Dequeued at t={clock.now():.3f}: {req.request_id if req else 'SHED (r3 deadline passed)'}"
    )

    print("\nShed events:")
    for e in queue.get_shed_events():
        print(
            f"  {e.request_id}: slo={e.slo_ms}ms, "
            f"class={e.slo_class.value}, time={e.timestamp:.3f}s"
        )


if __name__ == "__main__":
    burst_demo()
    slo_shed_demo()
    print("\n=== Demo complete ===")
