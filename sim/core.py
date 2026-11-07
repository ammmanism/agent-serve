"""Discrete-event simulator core (RFC 006).

The loop is a heapq of (timestamp, kind_order, sequence) events. Time advances
by event timestamp, never by wall clock: no sleeps, no threads, no I/O.

Routing cost is NOT implemented here. Strategies call the single
``agent_serve.score.score``; ``grep -rn "^def score" agent_serve/ sim/`` must
return exactly one hit, and CI fails otherwise.
"""

from __future__ import annotations

import heapq
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from agent_serve.prefix_index import PrefixIndex
from traces.schema import TurnRecord

EventKind = Literal["arrival", "completion", "eviction"]
StrategyFn = Callable[["SimState", "Request"], str]

# Lower kind order is processed first at equal timestamps: completions release
# capacity before new arrivals, matching the reference replay semantics.
_KIND_ORDER: dict[EventKind, int] = {"completion": 0, "arrival": 1, "eviction": 2}


class ManualClock:
    """Injected clock: advances only to event timestamps (queueing.py pattern)."""

    def __init__(self, start: float = 0.0) -> None:
        self._t = start

    def now(self) -> float:
        return self._t

    def advance_to(self, timestamp: float) -> None:
        if timestamp < self._t:
            raise ValueError(f"clock cannot go backwards: {timestamp} < {self._t}")
        self._t = timestamp


@dataclass(frozen=True)
class Request:
    """One arrival on the trace stream."""

    session_id: str
    turn: int
    token_ids: Sequence[int]
    timestamp: float


@dataclass(frozen=True)
class SimConfig:
    """Service-model parameters. No prices: those are data (docs/PRICES.md)."""

    instances: int = 4
    tokens_per_second: float = 2000.0
    output_tokens: int = 64
    load_weight: float = 1.0
    prefix_weight: float = 4.0
    # Whole-instance cache flush point (generation bump). PrefixIndex performs
    # LRU victim selection internally; this models an engine-level flush.
    eviction_tokens: int = 10**9
    token_budget: int = 10**6


@dataclass
class BackendState:
    """Shadow pool member: independent queue and prefix index per strategy."""

    backend_id: str
    free_at: float = 0.0
    inflight: int = 0
    index: PrefixIndex = field(default_factory=PrefixIndex)
    generation: int = 0
    inserted_since_evict: int = 0


@dataclass
class SimState:
    """Mutable routing state handed to strategies."""

    now: float
    backends: dict[str, BackendState]
    session_pin: dict[str, str]
    round_robin_cursor: int
    config: SimConfig
    evictions: int = 0


@dataclass(frozen=True)
class SimResult:
    """Deterministic aggregate for one strategy on one trace."""

    requests: int
    cache_hit_requests: int
    tokens_total: int
    tokens_skipped: int
    latencies_ms: list[float]
    timeline: list[tuple[float, int]]
    evictions: int

    @property
    def mean_latency_ms(self) -> float:
        return sum(self.latencies_ms) / self.requests if self.requests else 0.0


def percentile(values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile; dependency-free and deterministic."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, int(round(pct / 100.0 * len(ordered) + 0.5)) - 1)
    return ordered[min(rank, len(ordered) - 1)]


def trace_order(records: Iterable[TurnRecord]) -> list[TurnRecord]:
    """Stable arrival order: time, then workload/session/turn."""
    return sorted(
        records,
        key=lambda r: (r.timestamp, r.workload_type, r.session_id, r.turn),
    )


@dataclass(frozen=True)
class _Event:
    timestamp: float
    kind: EventKind
    sequence: int
    backend_id: str = ""
    request: Request | None = None


class Simulator:
    """One strategy, one shadow backend pool, one event heap."""

    def __init__(
        self,
        strategy: StrategyFn,
        config: SimConfig | None = None,
        clock: ManualClock | None = None,
    ) -> None:
        self.strategy = strategy
        self.config = config or SimConfig()
        self.clock = clock or ManualClock()
        self.state = SimState(
            now=0.0,
            backends={
                f"inst-{index:02d}": BackendState(
                    backend_id=f"inst-{index:02d}",
                    index=PrefixIndex(token_budget=self.config.token_budget),
                )
                for index in range(self.config.instances)
            },
            session_pin={},
            round_robin_cursor=0,
            config=self.config,
        )
        self._heap: list[tuple[float, int, int, _Event]] = []
        self._sequence = 0
        self._latencies: list[float] = []
        self._timeline: list[tuple[float, int]] = []
        self._cache_hit_requests = 0
        self._tokens_total = 0
        self._tokens_skipped = 0

    # -- event queue -----------------------------------------------------
    def _push(self, event: _Event) -> None:
        heapq.heappush(
            self._heap,
            (event.timestamp, _KIND_ORDER[event.kind], event.sequence, event),
        )

    def advance_to(self, timestamp: float) -> None:
        """Process every queued event at or before ``timestamp``."""
        while self._heap and self._heap[0][0] <= timestamp:
            _, _, _, event = heapq.heappop(self._heap)
            self.clock.advance_to(event.timestamp)
            self.state.now = event.timestamp
            self._dispatch(event)
        self.clock.advance_to(timestamp)
        self.state.now = timestamp

    def _dispatch(self, event: _Event) -> None:
        if event.kind == "completion":
            backend = self.state.backends[event.backend_id]
            backend.inflight -= 1
        elif event.kind == "eviction":
            backend = self.state.backends[event.backend_id]
            backend.generation += 1
            backend.index.bump(backend.backend_id, backend.generation)
            backend.inserted_since_evict = 0
            self.state.evictions += 1
        else:
            assert event.request is not None
            self._route(event.request)

    # -- routing ---------------------------------------------------------
    def _route(self, request: Request) -> None:
        backend_id = self.strategy(self.state, request)
        backend = self.state.backends[backend_id]
        hit = backend.index.lookup(backend_id, backend.generation, request.token_ids)
        hit_tokens = int(hit) if hit is not None else 0

        service = (len(request.token_ids) + self.config.output_tokens) / (
            self.config.tokens_per_second
        )
        start = max(request.timestamp, backend.free_at)
        backend.free_at = start + service
        backend.inflight += 1
        self._sequence += 1
        self._push(
            _Event(
                timestamp=backend.free_at,
                kind="completion",
                sequence=self._sequence,
                backend_id=backend_id,
            )
        )
        self._latencies.append((backend.free_at - request.timestamp) * 1000.0)

        self._tokens_total += len(request.token_ids)
        if hit_tokens > 0:
            self._cache_hit_requests += 1
            self._tokens_skipped += hit_tokens
        self._timeline.append((request.timestamp, self._tokens_skipped))

        backend.index.insert(
            backend_id, backend.generation, request.token_ids, len(request.token_ids)
        )
        backend.inserted_since_evict += len(request.token_ids)
        if backend.inserted_since_evict > self.config.eviction_tokens:
            self._sequence += 1
            self._push(
                _Event(
                    timestamp=request.timestamp,
                    kind="eviction",
                    sequence=self._sequence,
                    backend_id=backend_id,
                )
            )

    # -- drivers ---------------------------------------------------------
    def handle(self, request: Request) -> None:
        """Stepwise driver: advance to the arrival, then route it."""
        self.advance_to(request.timestamp)
        self._route(request)

    def drain(self) -> None:
        """Process all remaining completion/eviction events."""
        while self._heap:
            _, _, _, event = heapq.heappop(self._heap)
            self.clock.advance_to(event.timestamp)
            self.state.now = event.timestamp
            self._dispatch(event)

    def run(self, records: Iterable[TurnRecord]) -> SimResult:
        """Full event-queue driver: arrivals are events too."""
        for sequence, record in enumerate(trace_order(records)):
            self._push(
                _Event(
                    timestamp=record.timestamp,
                    kind="arrival",
                    sequence=sequence,
                    request=Request(
                        session_id=record.session_id,
                        turn=record.turn,
                        token_ids=record.token_ids,
                        timestamp=record.timestamp,
                    ),
                )
            )
        self.drain()
        return self.result()

    def result(self) -> SimResult:
        return SimResult(
            requests=len(self._latencies),
            cache_hit_requests=self._cache_hit_requests,
            tokens_total=self._tokens_total,
            tokens_skipped=self._tokens_skipped,
            latencies_ms=list(self._latencies),
            timeline=list(self._timeline),
            evictions=self.state.evictions,
        )
