"""Multi-model cost-quality routing matrix (v1.1).

Races three strategies over the SAME held-out traffic: ``always_cheap``,
``always_strong`` and ``quality_aware`` (stage 1 = cheapest model whose
predicted pass rate clears the bar, stage 2 = sticky_prefix inside that
model's pool via the single agent_serve.score.score).

Fairness and honesty notes:

- The predictor is fitted on 80% of sessions; the race runs over the held-out
  20% ONLY, so no strategy is scored on data the predictor saw.
- Ground truth is the committed rubric (traces/recorded/quality_labels-v1.jsonl)
  — SIMULATED outcomes, not engine measurements.
- Prices come from docs/PRICES.md at run time (section-scoped parse); no
  dollar constants in this file.
- Service parameters (tokens_per_second, overhead_ms, pool sizes) are
  simulator parameters, the same class of constant as SimConfig; they are
  emitted to bench/data/model_fleet.csv so docs can cite them as data.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse  # noqa: E402
import bisect  # noqa: E402
import csv  # noqa: E402
from collections.abc import Sequence  # noqa: E402

from agent_serve.model_router import ModelRouter, ModelSpec, ModelState, Turn  # noqa: E402
from agent_serve.prefix_index import PrefixIndex  # noqa: E402
from agent_serve.quality_predictor import QualityPredictor, TurnFeatures  # noqa: E402
from sim.core import percentile, trace_order  # noqa: E402
from traces.corpus import load_jsonl  # noqa: E402
from traces.quality_labels import MODEL_TIERS, QualityLabel, load_labels  # noqa: E402
from traces.schema import TurnRecord  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
DEFAULT_LABELS = REPO / "traces" / "recorded" / "quality_labels-v1.jsonl"
DEFAULT_PRICES = REPO / "docs" / "PRICES.md"
DEFAULT_OUT = REPO / "bench" / "data" / "model_routing_matrix.csv"
DEFAULT_DECISIONS = REPO / "bench" / "data" / "model_routing_decisions.csv"
DEFAULT_FLEET = REPO / "bench" / "data" / "model_fleet.csv"

MATRIX_COLUMNS = (
    "quality_bar",
    "strategy",
    "pass_rate",
    "usd_per_1k_sessions",
    "p99_ttft_ms",
    "model_mix",
    "quality_floor_misses",
)
DECISION_COLUMNS = (
    "quality_bar",
    "session_id",
    "turn",
    "workload_type",
    "model_chosen",
    "predicted_cheap",
    "predicted_mid",
    "predicted_strong",
)
FLEET_COLUMNS = (
    "tier",
    "model_id",
    "instances",
    "tokens_per_second",
    "overhead_ms",
    "usd_per_1k_input",
    "usd_per_1k_output",
)

QUALITY_BARS: tuple[float, ...] = (0.5, 0.7, 0.8, 0.9, 0.95)
STRATEGIES: tuple[str, ...] = ("always_cheap", "always_mid", "always_strong", "quality_aware")
OUTPUT_TOKENS = 64  # SimConfig parity
POOL_SIZES: dict[str, int] = {"cheap": 4, "mid": 2, "strong": 1}
# Simulator service parameters per tier (not prices, not benchmarks).
SERVICE: dict[str, tuple[float, float]] = {
    "cheap": (3000.0, 2.0),  # (tokens_per_second, overhead_ms)
    "mid": (1200.0, 5.0),
    "strong": (600.0, 120.0),
}
MODEL_IDS: dict[str, str] = {
    "cheap": "Qwen/Qwen2.5-0.5B-Instruct",
    "mid": "meta-llama/Llama-3.1-8B-Instruct",
    "strong": "gpt-4o-class",
}

_REQUIRED_MODEL_PRICE_COLUMNS = (
    "provider",
    "model_id",
    "tier",
    "$/1K_input_tokens",
    "$/1K_output_tokens",
    "source_url",
    "as_of_date",
)


def load_model_prices(path: str | Path) -> dict[str, tuple[float, float]]:
    """Parse the model-set price table, section-scoped. Fails closed."""
    source = Path(path)
    lines = source.read_text(encoding="utf-8").splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.strip().startswith("## Model set prices")),
        None,
    )
    if start is None:
        raise ValueError(f"{source}: missing '## Model set prices' section")
    section: list[str] = []
    for line in lines[start + 1 :]:
        if line.strip().startswith("## "):
            break
        section.append(line)
    prices: dict[str, tuple[float, float]] = {}
    header: list[str] | None = None
    for line in section:
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if header is None:
            header = cells
            missing = [c for c in _REQUIRED_MODEL_PRICE_COLUMNS if c not in header]
            if missing:
                raise ValueError(f"{source}: model price table missing columns {missing}")
            continue
        if all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        row = dict(zip(header, cells, strict=False))
        prices[row["tier"]] = (
            float(row["$/1K_input_tokens"]),
            float(row["$/1K_output_tokens"]),
        )
    missing_tiers = [tier for tier in MODEL_TIERS if tier not in prices]
    if missing_tiers:
        raise ValueError(f"{source}: model price table missing tiers {missing_tiers}")
    return prices


def build_fleet(
    prices: dict[str, tuple[float, float]],
) -> tuple[dict[str, ModelSpec], dict[str, tuple[str, ...]]]:
    """ModelSpec per tier plus its backend pool ids."""
    specs: dict[str, ModelSpec] = {}
    pools: dict[str, tuple[str, ...]] = {}
    for tier in MODEL_TIERS:
        tokens_per_second, overhead_ms = SERVICE[tier]
        specs[tier] = ModelSpec(
            model_id=MODEL_IDS[tier],
            tier=tier,
            usd_per_1k_output=prices[tier][1],
            tokens_per_second=tokens_per_second,
            overhead_ms=overhead_ms,
        )
        pools[tier] = tuple(f"{tier}-{i:02d}" for i in range(POOL_SIZES[tier]))
    return specs, pools


@dataclass
class RaceResult:
    """One strategy at one bar over the held-out traffic."""

    strategy: str
    quality_bar: float
    n_turns: int
    n_sessions: int
    passes: int
    usd_total: float
    latencies_ms: list[float] = field(default_factory=list)
    mix: dict[str, int] = field(default_factory=dict)
    misses: int = 0
    decisions: list[dict[str, object]] = field(default_factory=list)


def _features(label: QualityLabel, record: TurnRecord) -> TurnFeatures:
    return TurnFeatures(
        token_ids=list(record.token_ids),
        turn_index=label.turn,
        workload_type=label.workload_type,
        previous_signal=label.previous_signal,
        context_tokens=len(record.token_ids),
    )


def run_race(
    strategy: str,
    quality_bar: float,
    ordered: Sequence[tuple[QualityLabel, TurnRecord]],
    router: ModelRouter,
    predictor: QualityPredictor,
    specs: dict[str, ModelSpec],
    pools: dict[str, tuple[str, ...]],
    input_prices: dict[str, float],
) -> RaceResult:
    """Deterministic race: identical arrivals, identical pools, fair by
    construction (same shape as sim/shadow.py's lockstep driver)."""
    all_backends = [backend for pool in pools.values() for backend in pool]
    state = ModelState(
        tier_order=MODEL_TIERS,
        pools=pools,
        indexes={b: PrefixIndex() for b in all_backends},
        inflight={b: 0 for b in all_backends},
    )
    busy_until = dict.fromkeys(all_backends, 0.0)
    completions: dict[str, list[float]] = {b: [] for b in all_backends}
    result = RaceResult(
        strategy=strategy,
        quality_bar=quality_bar,
        n_turns=len(ordered),
        n_sessions=len({label.session_id for label, _ in ordered}),
        passes=0,
        usd_total=0.0,
        mix=dict.fromkeys(MODEL_TIERS, 0),
    )

    for label, record in ordered:
        now = record.timestamp
        for backend in all_backends:
            times = completions[backend]
            state.inflight[backend] = len(times) - bisect.bisect_right(times, now)
        features = _features(label, record)
        if strategy == "quality_aware":
            model_id, backend = router.route(Turn(label.session_id, features), state, quality_bar)
            tier = next(t for t in MODEL_TIERS if specs[t].model_id == model_id)
            predicted = predictor.predict(features)
            result.decisions.append(
                {
                    "quality_bar": f"{quality_bar:.2f}",
                    "session_id": label.session_id,
                    "turn": label.turn,
                    "workload_type": label.workload_type,
                    "model_chosen": tier,
                    "predicted_cheap": f"{predicted['cheap']:.4f}",
                    "predicted_mid": f"{predicted['mid']:.4f}",
                    "predicted_strong": f"{predicted['strong']:.4f}",
                }
            )
        else:
            tier = strategy.removeprefix("always_")
            backend = router.pick_backend(Turn(label.session_id, features), state, tier)
        spec = specs[tier]
        hit = state.indexes[backend].lookup(backend, 0, record.token_ids)
        skipped = int(hit) if hit is not None else 0
        context = len(record.token_ids)
        service = spec.overhead_ms / 1000.0 + (context + OUTPUT_TOKENS) / spec.tokens_per_second
        start = max(now, busy_until[backend])
        finish = start + service
        busy_until[backend] = finish
        bisect.insort(completions[backend], finish)
        result.latencies_ms.append((finish - now) * 1000.0)
        state.indexes[backend].insert(backend, 0, record.token_ids, context)
        result.usd_total += (context - skipped) / 1000.0 * input_prices[tier]
        result.usd_total += OUTPUT_TOKENS / 1000.0 * spec.usd_per_1k_output
        if label.model_pass[tier]:
            result.passes += 1
        result.mix[tier] += 1
    result.misses = state.quality_floor_misses
    return result


def matrix_row(result: RaceResult) -> list[str]:
    total = sum(result.mix.values()) or 1
    mix = ":".join(f"{result.mix[tier] / total:.2f}" for tier in MODEL_TIERS)
    return [
        f"{result.quality_bar:.2f}",
        result.strategy,
        f"{result.passes / result.n_turns:.4f}",
        f"{result.usd_total / result.n_sessions * 1000.0:.6f}",
        f"{percentile(result.latencies_ms, 99):.2f}",
        mix,
        str(result.misses),
    ]


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[Sequence[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Race cost-quality routing strategies.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--labels", type=Path, default=DEFAULT_LABELS)
    parser.add_argument("--prices", type=Path, default=DEFAULT_PRICES)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--decisions", type=Path, default=DEFAULT_DECISIONS)
    parser.add_argument("--fleet", type=Path, default=DEFAULT_FLEET)
    args = parser.parse_args(argv)

    corpus = load_jsonl(args.corpus)
    labels = load_labels(args.labels)
    prices = load_model_prices(args.prices)
    specs, pools = build_fleet(prices)

    predictor = QualityPredictor.fit(labels, MODEL_TIERS)
    router = ModelRouter([specs[tier] for tier in MODEL_TIERS], predictor)

    label_by_key = {(label.session_id, label.turn): label for label in labels}
    held_out = predictor.held_out_session_ids
    held_out_records = [record for record in corpus if record.session_id in held_out]
    ordered = [
        (label_by_key[(record.session_id, record.turn)], record)
        for record in trace_order(held_out_records)
    ]

    rows: list[list[str]] = []
    decisions_rows: list[list[str]] = []
    input_prices = {tier: prices[tier][0] for tier in MODEL_TIERS}
    for bar in QUALITY_BARS:
        for strategy in STRATEGIES:
            result = run_race(
                strategy, bar, ordered, router, predictor, specs, pools, input_prices
            )
            rows.append(matrix_row(result))
            if strategy == "quality_aware":
                decisions_rows.extend(list(row.values()) for row in result.decisions)
    _write_csv(args.out, MATRIX_COLUMNS, rows)
    # All bars in one file: the quality_bar column disambiguates rows for the
    # heatmap, which filters the headline bar at plot time.
    _write_csv(args.decisions, DECISION_COLUMNS, decisions_rows)

    fleet_rows = [
        [
            tier,
            specs[tier].model_id,
            str(POOL_SIZES[tier]),
            f"{SERVICE[tier][0]:.1f}",
            f"{SERVICE[tier][1]:.1f}",
            f"{prices[tier][0]:.6f}",
            f"{prices[tier][1]:.6f}",
        ]
        for tier in MODEL_TIERS
    ]
    _write_csv(args.fleet, FLEET_COLUMNS, fleet_rows)

    strong_cost = next(float(row[3]) for row in rows if row[1] == "always_strong")
    strong_pass = next(float(row[2]) for row in rows if row[1] == "always_strong")
    candidates = [
        row
        for row in rows
        if row[1] == "quality_aware" and float(row[2]) >= strong_pass - 0.01
    ]
    if candidates:
        headline = max(candidates, key=lambda row: strong_cost - float(row[3]))
        print(
            f"headline: bar={headline[0]} pass_rate={headline[2]} "
            f"usd_per_1k_sessions={headline[3]} (always_strong {strong_cost:.6f}) "
            f"misses={headline[6]}"
        )
    print(
        f"model-matrix: {len(ordered)} held-out turns x {len(STRATEGIES)} strategies "
        f"x {len(QUALITY_BARS)} bars -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
