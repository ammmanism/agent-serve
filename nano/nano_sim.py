#!/usr/bin/env python3
"""nano/nano_sim.py — standalone discrete-event shadow race with a demo.

No wall clock, no sleeps: heapq events advance virtual time. Two strategies
(round-robin and sticky) race on the same arrivals with independent pools.
This is the idea-grade snapshot, not the importable core.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Arrival:
    session: str
    timestamp: float
    tokens: int


@dataclass
class Pool:
    name: str
    free_at: float = 0.0
    inflight: int = 0
    cached: dict[str, int] = field(default_factory=dict)


@dataclass
class Sim:
    strategy: str
    pools: dict[str, Pool]
    heap: list[tuple[float, int, str]]
    pin: dict[str, str] = field(default_factory=dict)
    cursor: int = 0
    skipped: int = 0
    total: int = 0
    latencies: list[float] = field(default_factory=list)

    def choose(self, arrival: Arrival) -> str:
        ids = sorted(self.pools)
        if self.strategy == "round_robin":
            choice = ids[self.cursor % len(ids)]
            self.cursor += 1
            return choice
        if arrival.session not in self.pin:
            self.pin[arrival.session] = ids[self.cursor % len(ids)]
            self.cursor += 1
        return self.pin[arrival.session]

    def advance(self, now: float) -> None:
        while self.heap and self.heap[0][0] <= now:
            _, _, name = heapq.heappop(self.heap)
            self.pools[name].inflight -= 1

    def handle(self, arrival: Arrival) -> None:
        self.advance(arrival.timestamp)
        name = self.choose(arrival)
        pool = self.pools[name]
        hit = pool.cached.get(arrival.session, 0)
        if hit:
            self.skipped += hit
        pool.cached[arrival.session] = arrival.tokens
        service = (arrival.tokens - hit + 64) / 2000.0
        start = max(arrival.timestamp, pool.free_at)
        pool.free_at = start + service
        pool.inflight += 1
        heapq.heappush(self.heap, (pool.free_at, len(self.heap), name))
        self.total += arrival.tokens
        self.latencies.append((pool.free_at - arrival.timestamp) * 1000.0)


def run(strategy: str, arrivals: list[Arrival], instances: int) -> Sim:
    pools = {f"i{i}": Pool(f"i{i}") for i in range(instances)}
    sim = Sim(strategy, pools, [])
    for arrival in arrivals:
        sim.handle(arrival)
    return sim


def demo() -> None:
    # Three sessions, cumulative context, on two instances. Round-robin moves
    # each session's next turn to the other pool, so the cached prefix misses;
    # sticky keeps the session on one pool and reuses it.
    arrivals = [
        Arrival("a", 0.00, 200),
        Arrival("b", 0.01, 200),
        Arrival("c", 0.02, 200),
        Arrival("a", 0.03, 400),
        Arrival("b", 0.04, 400),
        Arrival("c", 0.05, 400),
        Arrival("a", 0.06, 600),
        Arrival("b", 0.07, 600),
        Arrival("c", 0.08, 600),
    ]
    rr = run("round_robin", arrivals, 2)
    sticky = run("sticky", arrivals, 2)
    print(f"round_robin: skipped={rr.skipped}/{rr.total} tokens")
    print(f"sticky:      skipped={sticky.skipped}/{sticky.total} tokens")
    assert rr.total == sticky.total == sum(a.tokens for a in arrivals)
    assert sticky.skipped > rr.skipped, "affinity must beat round-robin here"
    assert all(x >= 0.0 for x in sticky.latencies)
    print("nano_sim: event loop deterministic, sticky wins on reuse")


if __name__ == "__main__":
    demo()
