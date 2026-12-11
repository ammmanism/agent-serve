"""Deterministic prefix-affinity routing simulator (fixed seed).

Six workers, each with a bounded-LRU KV prefix cache (the production
``agent_serve.prefix_index.PrefixIndex``), serve identical multi-turn agent
trajectories under four routing strategies: ``round_robin``,
``least_connections``, ``consistent_hash_unbounded`` (the production
``ConsistentHashRing.route``), and ``agent_serve_prefix_affinity``
(``PrefixAffinityRouter``: prefix-key hashing + bounded-load spillover +
session pins). Traffic: shared system/tool prefixes per cohort, unique
session prefixes, cumulative conversation history, and a bursty hotspot
cohort. Turn completions release affinity leases at their finish times, so
in-flight load at each arrival is modeled, not assumed.

Outputs ``benchmarks/results/prefix_affinity.csv`` with per-policy KV
prefix hit rate, recomputed/saved prompt-token percentages, worker load
imbalance (p95 turns-per-worker / mean), and mean estimated TTFT
(queue wait + OVERHEAD_MS + recomputed/PREFILL_TOKENS_PER_MS). Service
constants are simulator parameters, not measurements.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import heapq
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_serve.consistent_hash import ConsistentHashRing
from agent_serve.prefix_index import PrefixIndex
from agent_serve.routing.prefix_affinity import (
    PrefixAffinityRouter,
    normalize_prefix_key,
)

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO / "benchmarks" / "results" / "prefix_affinity.csv"
DEFAULT_SEED = 20260728
DEFAULT_SESSIONS = 500
DEFAULT_WORKERS = 6
COHORTS = 8
HOTSPOT_COHORT = 0
HOTSPOT_FRACTION = 0.4
SYSTEM_TOKENS = 384
TOOL_TOKENS = 192
SESSION_TOKENS = 96
KV_TOKEN_BUDGET = 24_000
OVERHEAD_MS = 5.0
PREFILL_TOKENS_PER_MS = 2.0

POLICIES = (
    "round_robin",
    "least_connections",
    "consistent_hash_unbounded",
    "agent_serve_prefix_affinity",
)
COLUMNS = (
    "policy",
    "kv_prefix_hit_rate_pct",
    "prompt_tokens_recomputed_pct",
    "prompt_tokens_saved_pct",
    "p95_worker_load_imbalance",
    "estimated_ttft_ms",
)


@dataclass(frozen=True, slots=True)
class Turn:
    arrival_ms: float
    session_id: str
    prefix_key: str
    tokens: tuple[int, ...]


def _token_block(rng: random.Random, base: int, count: int) -> tuple[int, ...]:
    return tuple(rng.randrange(base, base + 50_000) for _ in range(count))


def generate_trajectories(seed: int, sessions: int) -> list[Turn]:
    """Fixed-seed workload: cohorts share system/tool prefixes; sessions unique."""
    rng = random.Random(seed)
    cohort_prefixes = []
    for cohort in range(COHORTS):
        base = 100_000 + cohort * 100_000
        system = _token_block(rng, base, SYSTEM_TOKENS)
        tools = _token_block(rng, base + 60_000, TOOL_TOKENS)
        cohort_prefixes.append((system, tools))
    turns: list[Turn] = []
    for index in range(sessions):
        session_id = f"session-{index:04d}"
        if rng.random() < HOTSPOT_FRACTION:
            cohort = HOTSPOT_COHORT
        else:
            cohort = rng.randrange(COHORTS)
        system, tools = cohort_prefixes[cohort]
        session_tokens = _token_block(rng, 1_000_000 + index * 100_000, SESSION_TOKENS)
        prefix_key = normalize_prefix_key(
            f"cohort-{cohort}-system",
            [f"tool-schema-{cohort}-{tool}" for tool in range(4)],
        )
        arrival = rng.uniform(0.0, 60_000.0)
        history: list[int] = []
        for _turn in range(rng.randint(6, 12)):
            new_tokens = _token_block(rng, 5_000_000, rng.randint(32, 80))
            history.extend(new_tokens)
            tokens = system + tools + session_tokens + tuple(history)
            turns.append(Turn(arrival, session_id, prefix_key, tokens))
            arrival += rng.uniform(800.0, 2_500.0)
    turns.sort(key=lambda turn: (turn.arrival_ms, turn.session_id, len(turn.tokens)))
    return turns


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * (pct / 100.0)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    fraction = rank - low
    return ordered[low] * (1.0 - fraction) + ordered[high] * fraction


@dataclass(slots=True)
class _PolicyState:
    index: PrefixIndex
    busy_until: dict[str, float]
    completions: dict[str, list[float]]
    turn_counts: dict[str, int]
    rr_counter: int = 0


def _active(state: _PolicyState, worker: str, arrival: float) -> int:
    times = state.completions[worker]
    return len(times) - bisect.bisect_right(times, arrival)


def run_policy(
    policy: str,
    turns: list[Turn],
    workers: list[str],
    *,
    kv_token_budget: int = KV_TOKEN_BUDGET,
) -> dict[str, Any]:
    """Race one strategy over identical turns; returns the CSV row metrics."""
    state = _PolicyState(
        index=PrefixIndex(token_budget=kv_token_budget),
        busy_until=dict.fromkeys(workers, 0.0),
        completions={worker: [] for worker in workers},
        turn_counts=dict.fromkeys(workers, 0),
    )
    ring = ConsistentHashRing(list(workers)) if policy == "consistent_hash_unbounded" else None
    router = (
        PrefixAffinityRouter(list(workers)) if policy == "agent_serve_prefix_affinity" else None
    )
    leases: list[tuple[float, str]] = []  # (finish_ms, worker) heap for the affinity router
    total_tokens = 0
    hit_tokens = 0
    ttfts: list[float] = []

    for turn in turns:
        if router is not None:
            while leases and leases[0][0] <= turn.arrival_ms:
                _finish, leased_worker = heapq.heappop(leases)
                router.release(leased_worker)
        if policy == "round_robin":
            worker = workers[state.rr_counter % len(workers)]
            state.rr_counter += 1
        elif policy == "least_connections":
            worker = min(workers, key=lambda w: (_active(state, w, turn.arrival_ms), w))
        elif policy == "consistent_hash_unbounded":
            assert ring is not None
            worker = ring.route(turn.prefix_key)
        elif policy == "agent_serve_prefix_affinity":
            assert router is not None
            worker = router.pick(turn.prefix_key, session_id=turn.session_id)
        else:
            raise ValueError(f"unknown policy: {policy}")

        cached = state.index.lookup(worker, 0, turn.tokens)
        hit = int(cached) if isinstance(cached, int) else 0
        hit = min(hit, len(turn.tokens))
        recomputed = len(turn.tokens) - hit
        start = max(turn.arrival_ms, state.busy_until[worker])
        service_ms = OVERHEAD_MS + recomputed / PREFILL_TOKENS_PER_MS
        finish = start + service_ms
        state.busy_until[worker] = finish
        bisect.insort(state.completions[worker], finish)
        state.turn_counts[worker] += 1
        ttfts.append(finish - turn.arrival_ms)
        total_tokens += len(turn.tokens)
        hit_tokens += hit
        state.index.insert(worker, 0, turn.tokens, len(turn.tokens))
        if router is not None:
            heapq.heappush(leases, (finish, worker))

    if router is not None:  # drain modeled leases; counters must return to zero
        while leases:
            _finish, leased_worker = heapq.heappop(leases)
            router.release(leased_worker)
        assert all(count == 0 for count in router.loads().values())

    saved_pct = hit_tokens / total_tokens * 100.0 if total_tokens else 0.0
    counts = [float(state.turn_counts[w]) for w in workers]
    mean_count = sum(counts) / len(counts) if counts else 0.0
    imbalance = _percentile(counts, 95) / mean_count if mean_count else 0.0
    return {
        "policy": policy,
        "kv_prefix_hit_rate_pct": saved_pct,
        "prompt_tokens_recomputed_pct": 100.0 - saved_pct,
        "prompt_tokens_saved_pct": saved_pct,
        "p95_worker_load_imbalance": imbalance,
        "estimated_ttft_ms": sum(ttfts) / len(ttfts) if ttfts else 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prefix-affinity routing simulator.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--sessions", type=int, default=DEFAULT_SESSIONS)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--kv-token-budget", type=int, default=KV_TOKEN_BUDGET)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    workers = [f"worker-{i}" for i in range(args.workers)]
    turns = generate_trajectories(args.seed, args.sessions)
    rows = [
        run_policy(policy, turns, workers, kv_token_budget=args.kv_token_budget)
        for policy in POLICIES
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(COLUMNS), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    column: (row[column] if column == "policy" else f"{row[column]:.4f}")
                    for column in COLUMNS
                }
            )
    for row in rows:
        print(
            f"{row['policy']}: kv_prefix_hit_rate_pct={row['kv_prefix_hit_rate_pct']:.2f} "
            f"recomputed_pct={row['prompt_tokens_recomputed_pct']:.2f} "
            f"imbalance={row['p95_worker_load_imbalance']:.4f} "
            f"estimated_ttft_ms={row['estimated_ttft_ms']:.2f}"
        )
    print(f"sim_prefix_affinity: {len(turns)} turns x {len(POLICIES)} policies -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
