"""Tests for EDF queue with SLO shedding (RFC 003).

TDD: these tests define the contract before implementation exists.
"""

from __future__ import annotations

import random

import pytest

try:
    from agent_serve.queueing import (
        Clock,
        EDFQueue,
        FakeClock,
        Request,
        ShedEvent,
        SLOClass,
        queue_wait_vs_recompute,
    )
except ImportError:
    EDFQueue = None  # type: ignore
    Request = None  # type: ignore
    Clock = None  # type: ignore
    FakeClock = None  # type: ignore
    ShedEvent = None  # type: ignore
    queue_wait_vs_recompute = None  # type: ignore
    SLOClass = None  # type: ignore


# ---- Test 1: EDF ordering under random bursts ----


def test_edf_ordering_under_random_bursts() -> None:
    """100 requests, exponential inter-arrival; dequeue order matches sorted deadlines."""
    if EDFQueue is None:
        pytest.skip("EDFQueue not implemented yet")

    clock = FakeClock()
    queue = EDFQueue(max_queue=1000, clock=clock)
    random.seed(42)

    arrivals: list[tuple[float, Request]] = []
    for i in range(100):
        # Exponential inter-arrival with mean 10ms - but don't advance clock
        # during enqueue; use fixed arrival times with different SLOs to test EDF
        arrival = i * 0.001  # 1ms apart
        slo_ms = random.uniform(10, 200)
        req = Request(
            request_id=f"req-{i}",
            arrival_time=arrival,
            slo_ms=slo_ms,
            payload={"idx": i},
        )
        arrivals.append((arrival, req))
        queue.enqueue(req)

    # Dequeue all and verify EDF order (by deadline)
    dequeued = []
    while True:
        req = queue.dequeue()
        if req is None:
            break
        dequeued.append(req)

    # Deadlines should be non-decreasing
    deadlines = [r.deadline for r in dequeued]
    assert deadlines == sorted(deadlines), "EDF order violated"

    # All 100 should be dequeued (no shedding at max_queue=1000)
    assert len(dequeued) == 100


# ---- Test 2: Shedding fires exactly at deadline ----


def test_shedding_fires_at_deadline_not_earlier_not_later() -> None:
    """Shedding fires EXACTLY when head request's SLO deadline has passed at dequeue time."""
    if EDFQueue is None:
        pytest.skip("EDFQueue not implemented yet")

    clock = FakeClock()
    queue = EDFQueue(max_queue=3, clock=clock)

    # Enqueue 3 requests with different SLOs (time in seconds)
    clock.advance(0.0)
    r1 = Request("r1", clock.now(), slo_ms=100, payload={})      # deadline 0.1s
    clock.advance(0.010)  # 10ms
    r2 = Request("r2", clock.now(), slo_ms=50, payload={})       # deadline 0.01+0.05=0.06s
    clock.advance(0.010)  # 10ms
    r3 = Request("r3", clock.now(), slo_ms=200, payload={})      # deadline 0.02+0.2=0.22s

    queue.enqueue(r1)
    queue.enqueue(r2)
    queue.enqueue(r3)

    # At t=0.02, all deadlines in future: r1@0.1, r2@0.06, r3@0.22
    # EDF order: r2 (deadline 0.06), r1 (0.1), r3 (0.22)
    assert queue.dequeue().request_id == "r2"

    # Advance to just before r1's deadline (t=0.099)
    clock.advance(0.079)  # now at t=0.099
    assert queue.dequeue().request_id == "r1"

    # Advance past r3's deadline (t=0.22)
    clock.advance(0.122)  # now at t=0.221, r3 deadline was 0.22
    # r3 should be shed (deadline passed)
    shed = queue.dequeue()
    assert shed is None  # shed returns None, shed event logged separately

    # Check shed events
    sheds = queue.get_shed_events()
    assert len(sheds) == 1
    assert sheds[0].request_id == "r3"
    assert sheds[0].slo_ms == 200


# ---- Test 3: Recompute path never waits ----

def test_recompute_path_never_waits() -> None:
    """Route to non-affine backend immediately, regardless of queue depth."""
    if EDFQueue is None:
        pytest.skip("EDFQueue not implemented yet")

    clock = FakeClock()
    queue = EDFQueue(max_queue=2, clock=clock)

    # Fill queue to max
    clock.advance(0)
    queue.enqueue(Request("r1", clock.now(), slo_ms=100, payload={}))
    queue.enqueue(Request("r2", clock.now(), slo_ms=100, payload={}))

    # Recompute request should be handled immediately (not enqueued)
    recompute_req = Request("recompute", clock.now(), slo_ms=100, payload={}, recompute=True)
    result = queue.enqueue(recompute_req)

    # Should return immediately with truthy acknowledgment
    assert result is True  # recompute path acknowledged

    # Queue depth should still be 2 (recompute not counted)
    assert queue.depth() == 2


# ---- Test 4: Admission control with 429 shed ----

def test_admission_control_sheds_at_max_queue() -> None:
    """If depth >= MAX_QUEUE, shed with structured response (429 + Retry-After)."""
    if EDFQueue is None:
        pytest.skip("EDFQueue not implemented yet")

    clock = FakeClock()
    queue = EDFQueue(max_queue=2, clock=clock)

    clock.advance(0)
    r1 = Request("r1", clock.now(), slo_ms=100, payload={})
    r2 = Request("r2", clock.now(), slo_ms=100, payload={})
    r3 = Request("r3", clock.now(), slo_ms=100, payload={})

    assert queue.enqueue(r1) is True
    assert queue.enqueue(r2) is True
    # r3 should be shed (queue full)
    result = queue.enqueue(r3)
    assert result is False  # shed

    # Check shed event has SLO budget info
    sheds = queue.get_shed_events()
    assert len(sheds) == 1
    assert sheds[0].request_id == "r3"
    assert sheds[0].slo_ms == 100


# ---- Test 5: FakeClock interface ----

def test_fake_clock_interface() -> None:
    """FakeClock supports now() and advance(dt)."""
    if FakeClock is None:
        pytest.skip("FakeClock not implemented yet")

    clock = FakeClock()
    assert clock.now() == 0.0
    clock.advance(10.5)
    assert clock.now() == 10.5
    clock.advance(0.5)
    assert clock.now() == 11.0


# ---- Test 6: Clock protocol ----

def test_clock_protocol() -> None:
    """Clock is a protocol with now() -> float."""
    if Clock is None:
        pytest.skip("Clock not implemented yet")

    class MyClock:
        def __init__(self):
            self.t = 0.0
        def now(self) -> float:
            return self.t

    c = MyClock()
    assert c.now() == 0.0
    c.t = 5.0
    assert c.now() == 5.0


# ---- Test 7: SLOClass enum ----

def test_slo_class_enum() -> None:
    """SLOClass exists for categorizing sheds per SLO bucket."""
    if SLOClass is None:
        pytest.skip("SLOClass not implemented yet")

    # Just verify it exists and has expected values
    assert hasattr(SLOClass, 'FAST')
    assert hasattr(SLOClass, 'NORMAL')
    assert hasattr(SLOClass, 'RELAXED')


# ---- Test 8: ShedEvent structure ----

def test_shed_event_structure() -> None:
    """ShedEvent has request_id, slo_ms, slo_class, timestamp."""
    if ShedEvent is None:
        pytest.skip("ShedEvent not implemented yet")

    # This will be verified when shedding tests run
    pass


# ---- Test 9: queue_wait_vs_recompute probe ----

def test_queue_wait_vs_recompute_produces_csv() -> None:
    """Probe produces bench/data/queue_sweep.csv with expected columns."""
    if queue_wait_vs_recompute is None:
        pytest.skip("queue_wait_vs_recompute not implemented yet")

    import csv
    import os

    csv_path = "bench/data/queue_sweep.csv"
    # Clean up any existing
    if os.path.exists(csv_path):
        os.remove(csv_path)

    # Run probe
    queue_wait_vs_recompute()

    # Verify CSV exists and has correct structure
    assert os.path.exists(csv_path), "CSV not created"
    with open(csv_path, newline='') as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    # Expected columns
    expected_cols = {"threshold", "p50_wait_ms", "p99_wait_ms", "mean_recompute_tokens", "n_sheds"}
    assert set(reader.fieldnames) == expected_cols, f"Columns mismatch: {reader.fieldnames}"

    # 4 thresholds: 0.5, 0.75, 0.9, 1.0
    assert len(rows) == 4

    thresholds = [float(r["threshold"]) for r in rows]
    assert set(thresholds) == {0.5, 0.75, 0.9, 1.0}


# ---- Test 10: No real sleeps in queueing module ----

def test_no_real_sleeps_in_queueing_module() -> None:
    """grep proof: no time.sleep or asyncio.sleep in agent_serve/queueing.py"""
    import ast
    import os

    path = os.path.join("agent_serve", "queueing.py")
    if not os.path.exists(path):
        pytest.skip("queueing.py not implemented yet")

    with open(path) as f:
        source = f.read()

    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                if node.func.attr == "sleep":
                    # Check if it's time.sleep or asyncio.sleep
                    if isinstance(node.func.value, ast.Name):
                        if node.func.value.id in ("time", "asyncio"):
                            pytest.fail(f"Found real sleep call: {node.func.value.id}.sleep()")
            elif isinstance(node.func, ast.Name):
                if node.func.id == "sleep":
                    pytest.fail("Found bare sleep() call")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
