"""Deterministic replay core (RFC 005 stub; the seed of the Prompt 7 sim).

Consumes committed token IDs only — never text, never a tokenizer. Routing
cost comes from ``agent_serve.score``; scoring logic is not duplicated here.

This is a stub event loop: one virtual clock, FIFO service per instance, and
prefix reuse measured with ``agent_serve.prefix_index.PrefixIndex``. It is
deterministic by construction: sorted iteration, no wall clock, no threads.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from agent_serve.prefix_index import PrefixIndex
from agent_serve.score import RouteCandidate, score
from traces.schema import TurnRecord

Strategy = Literal["round_robin", "least_loaded", "sticky", "sticky_prefix"]
STRATEGIES: tuple[Strategy, ...] = ("round_robin", "least_loaded", "sticky", "sticky_prefix")

INSTANCE_GENERATION = 0


@dataclass(frozen=True)
class SimConfig:
    """Stub simulation parameters."""

    instances: int = 4
    tokens_per_second: float = 2000.0
    output_tokens: int = 64
    load_weight: float = 1.0
    # A cached 2000-token prefix saves ~1s of prefill; one queued request
    # costs ~0.5s. Weight prefix reuse as the more valuable signal.
    prefix_weight: float = 4.0


@dataclass(frozen=True)
class StrategyResult:
    """Aggregate outcome of replaying the corpus under one strategy."""

    strategy: str
    requests: int
    cache_hit_requests: int
    tokens_total: int
    tokens_skipped: int
    mean_latency_ms: float
    p99_latency_ms: float


@dataclass
class _Instance:
    instance_id: str
    free_at: float = 0.0
    pending: list[float] = field(default_factory=list)
    index: PrefixIndex = field(default_factory=PrefixIndex)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, int(round(pct / 100.0 * len(ordered) + 0.5)) - 1)
    return ordered[min(rank, len(ordered) - 1)]


def _advance(instance: _Instance, now: float) -> None:
    while instance.pending and instance.pending[0] <= now:
        instance.pending.pop(0)


def _choose(
    instances: dict[str, _Instance],
    token_ids: list[int],
    config: SimConfig,
    *,
    use_prefix: bool,
) -> tuple[str, int]:
    candidates: list[tuple[float, str, int]] = []
    for instance_id in sorted(instances):
        instance = instances[instance_id]
        hit = instance.index.lookup(instance_id, INSTANCE_GENERATION, token_ids)
        # Measure reuse even for load-only strategies: ignoring affinity when
        # routing does not make the cache hit disappear, it makes it accidental.
        hit_tokens = int(hit) if hit is not None else 0
        candidate = RouteCandidate(
            instance_id=instance_id,
            inflight=len(instance.pending),
            prefix_match_tokens=hit_tokens if use_prefix else 0,
            context_tokens=len(token_ids),
        )
        candidates.append(
            (
                score(
                    candidate,
                    load_weight=config.load_weight,
                    prefix_weight=config.prefix_weight,
                ),
                instance_id,
                hit_tokens,
            )
        )
    _, instance_id, hit_tokens = min(candidates)
    return instance_id, hit_tokens


def run_strategy(
    strategy: Strategy,
    records: list[TurnRecord],
    config: SimConfig | None = None,
) -> StrategyResult:
    """Replay ``records`` under ``strategy`` with a fresh deterministic state."""
    cfg = config or SimConfig()
    instances = {
        f"inst-{index:02d}": _Instance(instance_id=f"inst-{index:02d}")
        for index in range(cfg.instances)
    }
    instance_ids = sorted(instances)
    session_pin: dict[str, str] = {}
    round_robin_cursor = 0
    latencies: list[float] = []
    cache_hit_requests = 0
    tokens_total = 0
    tokens_skipped = 0

    ordered = sorted(
        records,
        key=lambda r: (r.timestamp, r.workload_type, r.session_id, r.turn),
    )

    for record in ordered:
        now = record.timestamp
        for instance in instances.values():
            _advance(instance, now)

        token_ids = record.token_ids
        if strategy == "round_robin":
            instance_id = instance_ids[round_robin_cursor % len(instance_ids)]
            round_robin_cursor += 1
            hit = instances[instance_id].index.lookup(
                instance_id, INSTANCE_GENERATION, token_ids
            )
            hit_tokens = int(hit) if hit is not None else 0
        elif strategy == "least_loaded":
            instance_id, hit_tokens = _choose(instances, token_ids, cfg, use_prefix=False)
        elif strategy == "sticky":
            if record.session_id not in session_pin:
                session_pin[record.session_id] = instance_ids[
                    round_robin_cursor % len(instance_ids)
                ]
                round_robin_cursor += 1
            instance_id = session_pin[record.session_id]
            hit = instances[instance_id].index.lookup(
                instance_id, INSTANCE_GENERATION, token_ids
            )
            hit_tokens = int(hit) if hit is not None else 0
        else:
            instance_id, hit_tokens = _choose(instances, token_ids, cfg, use_prefix=True)

        instance = instances[instance_id]
        service = (len(token_ids) + cfg.output_tokens) / cfg.tokens_per_second
        start = max(now, instance.free_at)
        instance.free_at = start + service
        instance.pending.append(instance.free_at)
        latencies.append((instance.free_at - now) * 1000.0)

        tokens_total += len(token_ids)
        if hit_tokens > 0:
            cache_hit_requests += 1
            tokens_skipped += hit_tokens
        instance.index.insert(instance_id, INSTANCE_GENERATION, token_ids, len(token_ids))

    count = len(latencies)
    return StrategyResult(
        strategy=strategy,
        requests=count,
        cache_hit_requests=cache_hit_requests,
        tokens_total=tokens_total,
        tokens_skipped=tokens_skipped,
        mean_latency_ms=(sum(latencies) / count) if count else 0.0,
        p99_latency_ms=_percentile(latencies, 99),
    )
