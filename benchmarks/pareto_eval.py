"""1,000-episode cost-vs-quality Pareto harness (deterministic, seeded).

A seeded generator (the fixture — no multi-MB JSON dump) builds identical
multi-turn episodes across three task categories. Five policies race the
*same* episodes with common random numbers per turn (one latent uniform
draw per turn, reused across policies), so differences come from routing,
compaction, and pricing — not sampling luck:

- ``always_frontier``: frontier every turn, no prefix-cache billing, no compaction.
- ``always_small``: small model every turn, no cache/compaction.
- ``naive_length_router``: static prompt-length threshold tiering, no cache/compaction.
- ``prefix_only_router``: frontier + prefix-affinity cache hits, no compaction/escalation.
- ``agent_serve``: prefix affinity + history compaction + tiered escalation.

Quality is a *simulated* rubric (per-turn success probabilities by tier,
complexity, and tool count; an episode succeeds when >=80% of its turns
succeed) — this harness compares policies under a stated model, it does
not measure a real engine. Prices are a transparent, configurable
simulator table (per-1M-token input / cached-input / output), overridable
via ``--pricing-json``. Latency is likewise modeled (queue-free service
time from per-tier overhead and prefill rate).

Exports ``benchmarks/results/pareto_cost_quality.csv`` including bootstrap
95% CIs on task success rate. ``prompt_tokens_saved_pct`` counts tokens
eliminated by compaction plus prefix-cache hits, relative to each
policy's raw (uncompacted, uncached) prompt tokens.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_serve.consistent_hash import ConsistentHashRing  # noqa: E402
from agent_serve.policy.compactor import HistoryBlock, compact_history  # noqa: E402
from agent_serve.policy.tiered_router import (  # noqa: E402
    FRONTIER,
    SMALL_FAST,
    EpisodeCostBreakdown,
    RoutingSignals,
    TieredRouter,
)
from agent_serve.prefix_index import PrefixIndex  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO / "benchmarks" / "results" / "pareto_cost_quality.csv"
DEFAULT_SEED = 20260728
DEFAULT_EPISODES = 1000
DEFAULT_WORKERS = 6
CATEGORIES = ("tool_use", "json_extraction", "code_debug")
SYSTEM_TOKENS = 384
TOOL_STATE_TOKENS = 128
SESSION_TOKENS = 96
KV_TOKEN_BUDGET = 250_000
EPISODE_SUCCESS_FRACTION = 0.8

POLICIES = (
    "always_frontier",
    "always_small",
    "naive_length_router",
    "prefix_only_router",
    "agent_serve",
)
COLUMNS = (
    "policy",
    "cost_per_1k_episodes_usd",
    "cost_savings_vs_frontier_pct",
    "prompt_tokens_saved_pct",
    "task_success_rate_pct",
    "success_ci95_low",
    "success_ci95_high",
    "avg_turns",
    "p95_episode_latency_ms",
)


@dataclass(frozen=True, slots=True)
class TierPricing:
    """Simulator prices per 1M tokens plus modeled service parameters."""

    input_per_1m: float
    cached_input_per_1m: float
    output_per_1m: float
    overhead_ms: float
    tokens_per_ms: float


@dataclass(frozen=True, slots=True)
class Pricing:
    small: TierPricing
    frontier: TierPricing


DEFAULT_PRICING = Pricing(
    small=TierPricing(
        input_per_1m=0.60,
        cached_input_per_1m=0.30,
        output_per_1m=2.40,
        overhead_ms=20.0,
        tokens_per_ms=3.0,
    ),
    frontier=TierPricing(
        input_per_1m=15.00,
        cached_input_per_1m=7.50,
        output_per_1m=75.00,
        overhead_ms=80.0,
        tokens_per_ms=6.0,
    ),
)


def turn_cost_usd(
    full_tokens: int, cached_tokens: int, output_tokens: int, pricing: TierPricing
) -> float:
    """Hand-checkable turn cost: full inputs + cached inputs + outputs, per 1M."""
    return (
        full_tokens * pricing.input_per_1m
        + cached_tokens * pricing.cached_input_per_1m
        + output_tokens * pricing.output_per_1m
    ) / 1_000_000.0


def effective_billed_tokens(full_tokens: int, cached_tokens: int, pricing: TierPricing) -> float:
    """Full-rate-equivalent billed input tokens (cached weighted by price ratio)."""
    if pricing.input_per_1m <= 0:
        raise ValueError("input price must be positive")
    return full_tokens + cached_tokens * (pricing.cached_input_per_1m / pricing.input_per_1m)


def load_pricing(path: Path | None) -> Pricing:
    """Default simulator pricing, or a JSON override with the same shape."""
    if path is None:
        return DEFAULT_PRICING

    def tier(raw: dict[str, Any]) -> TierPricing:
        return TierPricing(
            input_per_1m=float(raw["input_per_1m"]),
            cached_input_per_1m=float(raw["cached_input_per_1m"]),
            output_per_1m=float(raw["output_per_1m"]),
            overhead_ms=float(raw.get("overhead_ms", 0.0)),
            tokens_per_ms=float(raw.get("tokens_per_ms", 1.0)),
        )

    data = json.loads(path.read_text(encoding="utf-8"))
    return Pricing(small=tier(data["small"]), frontier=tier(data["frontier"]))


@dataclass(frozen=True, slots=True)
class TurnSpec:
    complexity: float
    uncertainty: float
    tool_schema_count: int
    user_tokens: tuple[int, ...]
    assistant_tokens: tuple[int, ...]
    tool_tokens: tuple[int, ...]
    output_tokens: int
    uniform_draw: float  # common random number, shared across policies


@dataclass(frozen=True, slots=True)
class Episode:
    episode_id: int
    category: str
    system_prefix: tuple[int, ...]
    tool_state: tuple[int, ...]
    turns: tuple[TurnSpec, ...]
    routing_key: str = ""


def _tokens(rng: random.Random, base: int, count: int) -> tuple[int, ...]:
    return tuple(rng.choices(range(base, base + 50_000), k=count))


def _complexity(rng: random.Random, category: str) -> float:
    if category == "tool_use":
        return rng.uniform(0.3, 0.8)
    if category == "json_extraction":
        return rng.uniform(0.1, 0.5)
    return rng.uniform(0.5, 0.95)


def _tool_count(rng: random.Random, category: str) -> int:
    if category == "tool_use":
        return rng.randint(12, 28)
    if category == "json_extraction":
        return rng.randint(2, 6)
    return rng.randint(6, 14)


def generate_episodes(seed: int, count: int) -> list[Episode]:
    """Seeded fixture: identical episodes for every policy, every run."""
    rng = random.Random(seed)
    category_prefixes: dict[str, tuple[tuple[int, ...], tuple[int, ...]]] = {}
    for index, category in enumerate(CATEGORIES):
        base = 100_000 + index * 200_000
        category_prefixes[category] = (
            _tokens(rng, base, SYSTEM_TOKENS),
            _tokens(rng, base + 60_000, TOOL_STATE_TOKENS),
        )
    episodes: list[Episode] = []
    for episode_id in range(count):
        category = CATEGORIES[rng.randrange(len(CATEGORIES))]
        system_tokens, tool_state = category_prefixes[category]
        session_tokens = _tokens(rng, 2_000_000 + episode_id * 100_000, SESSION_TOKENS)
        turns: list[TurnSpec] = []
        for turn_index in range(rng.randint(4, 10)):
            complexity = _complexity(rng, category)
            uncertainty = min(1.0, max(0.0, complexity + rng.uniform(-0.2, 0.2)))
            base = 5_000_000 + episode_id * 10_000 + turn_index * 1_000
            turns.append(
                TurnSpec(
                    complexity=complexity,
                    uncertainty=uncertainty,
                    tool_schema_count=_tool_count(rng, category),
                    user_tokens=_tokens(rng, base, rng.randint(24, 48)),
                    assistant_tokens=_tokens(rng, base + 300, rng.randint(40, 80)),
                    tool_tokens=_tokens(rng, base + 600, rng.randint(180, 320)),
                    output_tokens=rng.randint(80, 200),
                    uniform_draw=rng.random(),
                )
            )
        episodes.append(
            Episode(
                episode_id=episode_id,
                category=category,
                system_prefix=system_tokens + session_tokens,
                tool_state=tool_state,
                turns=tuple(turns),
                routing_key=hashlib.sha256(f"{category}:{episode_id}".encode()).hexdigest(),
            )
        )
    return episodes


def _success_probability(tier: str, spec: TurnSpec) -> float:
    # Simulator rubric (stated assumption, not a measurement): the small
    # tier is genuinely strong on low-complexity turns and degrades as
    # complexity and tool count grow; the frontier tier degrades slowly.
    if tier == FRONTIER:
        return min(0.999, max(0.02, 0.995 - 0.20 * spec.complexity))
    penalty = 0.05 if spec.tool_schema_count > 16 else 0.0
    return min(0.995, max(0.02, 0.99 - 0.35 * spec.complexity - penalty))


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * (pct / 100.0)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    fraction = rank - low
    return ordered[low] * (1.0 - fraction) + ordered[high] * fraction


def bootstrap_ci95(
    successes: list[int], *, seed: int, resamples: int = 1000
) -> tuple[float, float]:
    """Percentile bootstrap CI (percent scale) on the success-rate mean."""
    if not successes:
        return 0.0, 0.0
    n = len(successes)
    try:
        import numpy as np

        rng = np.random.default_rng(seed)
        values = np.asarray(successes, dtype=float)
        draws = rng.integers(0, n, size=(resamples, n))
        means_np = values[draws].mean(axis=1) * 100.0
        return float(np.percentile(means_np, 2.5)), float(np.percentile(means_np, 97.5))
    except ImportError:  # pragma: no cover - numpy ships with matplotlib in dev deps
        rng = random.Random(seed)
        means: list[float] = []
        for _ in range(resamples):
            chosen = rng.choices(range(n), k=n)
            means.append(sum(successes[i] for i in chosen) / n * 100.0)
        return _percentile(means, 2.5), _percentile(means, 97.5)


@dataclass(frozen=True, slots=True)
class PolicyOutcome:
    row: dict[str, Any]
    successes: list[int]
    breakdowns: list[EpisodeCostBreakdown]


def run_policy(
    policy: str,
    episodes: list[Episode],
    pricing: Pricing,
    *,
    workers: list[str],
    window: int = 3,
    naive_threshold: int = 1024,
    seed: int = DEFAULT_SEED,
    bootstrap_resamples: int = 1000,
) -> PolicyOutcome:
    """Race one policy over the identical episodes; returns metrics + accounting."""
    if policy not in POLICIES:
        raise ValueError(f"unknown policy: {policy}")
    index = PrefixIndex(token_budget=KV_TOKEN_BUDGET)
    ring = ConsistentHashRing(list(workers))
    tiered = TieredRouter()
    use_cache = policy in ("prefix_only_router", "agent_serve")
    use_compaction = policy == "agent_serve"
    successes: list[int] = []
    breakdowns: list[EpisodeCostBreakdown] = []
    latencies: list[float] = []
    total_turns = 0

    for episode in episodes:
        worker = ring.route(episode.routing_key)
        history: list[HistoryBlock] = []
        prior_failure = False
        successful_turns = 0
        raw_tokens = 0
        cached_tokens = 0
        compacted_tokens = 0
        effective_billed = 0.0
        usd_cost = 0.0
        output_tokens_total = 0
        episode_latency = 0.0
        for spec in episode.turns:
            user_block = HistoryBlock(kind="user", tokens=spec.user_tokens)
            prompt_blocks = [*history, user_block]
            raw_len = (
                len(episode.system_prefix)
                + len(episode.tool_state)
                + sum(len(block.tokens) for block in prompt_blocks)
            )
            if use_compaction:
                compacted = compact_history(
                    episode.system_prefix, episode.tool_state, prompt_blocks, window=window
                )
                prompt_tokens = compacted.tokens
            else:
                prompt_tokens = (
                    episode.system_prefix
                    + episode.tool_state
                    + tuple(token for block in prompt_blocks for token in block.tokens)
                )
            if policy in ("always_frontier", "prefix_only_router"):
                tier = FRONTIER
            elif policy == "always_small":
                tier = SMALL_FAST
            elif policy == "naive_length_router":
                tier = FRONTIER if raw_len >= naive_threshold else SMALL_FAST
            else:
                tier = tiered.decide(
                    RoutingSignals(
                        complexity_score=spec.complexity,
                        tool_schema_count=spec.tool_schema_count,
                        prior_failure=prior_failure,
                        uncertainty=spec.uncertainty,
                        prompt_tokens=len(prompt_tokens),
                    )
                ).tier
            tier_pricing = pricing.frontier if tier == FRONTIER else pricing.small
            cached = 0
            if use_cache:
                found = index.lookup(worker, 0, prompt_tokens)
                cached = min(int(found), len(prompt_tokens)) if isinstance(found, int) else 0
                index.insert(worker, 0, prompt_tokens, len(prompt_tokens))
            full = len(prompt_tokens) - cached
            usd_cost += turn_cost_usd(full, cached, spec.output_tokens, tier_pricing)
            effective_billed += effective_billed_tokens(full, cached, tier_pricing)
            episode_latency += tier_pricing.overhead_ms + full / tier_pricing.tokens_per_ms
            raw_tokens += raw_len
            cached_tokens += cached
            compacted_tokens += len(prompt_tokens)
            output_tokens_total += spec.output_tokens
            turn_success = spec.uniform_draw < _success_probability(tier, spec)
            successful_turns += int(turn_success)
            prior_failure = not turn_success
            history.append(user_block)
            history.append(HistoryBlock(kind="assistant", tokens=spec.assistant_tokens))
            history.append(
                HistoryBlock(kind="tool_output", tokens=spec.tool_tokens, superseded=True)
            )
        successes.append(
            int(successful_turns / len(episode.turns) >= EPISODE_SUCCESS_FRACTION)
            if episode.turns
            else 0
        )
        total_turns += len(episode.turns)
        latencies.append(episode_latency)
        breakdowns.append(
            EpisodeCostBreakdown(
                raw_prompt_tokens=raw_tokens,
                cached_prefix_tokens=cached_tokens,
                compacted_tokens=compacted_tokens,
                effective_billed_tokens=effective_billed,
                usd_cost=usd_cost,
                output_tokens=output_tokens_total,
                turns=len(episode.turns),
            )
        )

    count = len(episodes) or 1
    total_cost = sum(b.usd_cost for b in breakdowns)
    total_raw = sum(b.raw_prompt_tokens for b in breakdowns)
    total_compacted = sum(b.compacted_tokens for b in breakdowns)
    total_cached = sum(b.cached_prefix_tokens for b in breakdowns)
    saved_pct = 100.0 * (1.0 - (total_compacted - total_cached) / total_raw) if total_raw else 0.0
    success_rate = sum(successes) / count * 100.0
    ci_low, ci_high = bootstrap_ci95(
        successes, seed=seed + POLICIES.index(policy), resamples=bootstrap_resamples
    )
    row = {
        "policy": policy,
        "cost_per_1k_episodes_usd": total_cost / count * 1000.0,
        "cost_savings_vs_frontier_pct": 0.0,  # filled by main() against the baseline
        "prompt_tokens_saved_pct": saved_pct,
        "task_success_rate_pct": success_rate,
        "success_ci95_low": ci_low,
        "success_ci95_high": ci_high,
        "avg_turns": total_turns / count,
        "p95_episode_latency_ms": _percentile(latencies, 95),
    }
    return PolicyOutcome(row=row, successes=successes, breakdowns=breakdowns)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cost-vs-quality Pareto evaluation harness.")
    parser.add_argument("--episodes", type=int, default=DEFAULT_EPISODES)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--window", type=int, default=3)
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--pricing-json", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    pricing = load_pricing(args.pricing_json)
    workers = [f"worker-{i}" for i in range(args.workers)]
    episodes = generate_episodes(args.seed, args.episodes)
    outcomes = [
        run_policy(
            policy,
            episodes,
            pricing,
            workers=workers,
            window=args.window,
            seed=args.seed,
            bootstrap_resamples=args.bootstrap,
        )
        for policy in POLICIES
    ]
    frontier_cost = next(
        outcome.row["cost_per_1k_episodes_usd"]
        for outcome in outcomes
        if outcome.row["policy"] == "always_frontier"
    )
    for outcome in outcomes:
        outcome.row["cost_savings_vs_frontier_pct"] = (
            100.0 * (1.0 - outcome.row["cost_per_1k_episodes_usd"] / frontier_cost)
            if frontier_cost > 0
            else 0.0
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(COLUMNS), lineterminator="\n")
        writer.writeheader()
        for outcome in outcomes:
            writer.writerow(
                {
                    column: (
                        outcome.row[column] if column == "policy" else f"{outcome.row[column]:.4f}"
                    )
                    for column in COLUMNS
                }
            )
    for outcome in outcomes:
        row = outcome.row
        print(
            f"{row['policy']}: cost_per_1k=${row['cost_per_1k_episodes_usd']:.2f} "
            f"savings={row['cost_savings_vs_frontier_pct']:.2f}% "
            f"tokens_saved={row['prompt_tokens_saved_pct']:.2f}% "
            f"success={row['task_success_rate_pct']:.2f}% "
            f"CI95=[{row['success_ci95_low']:.2f},{row['success_ci95_high']:.2f}]"
        )
    print(f"pareto_eval: {len(episodes)} episodes x {len(POLICIES)} policies -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
