"""Shadow racing on identical traffic (RFC 006).

N strategies race **concurrently on the same trace stream**. Each strategy gets
its own shadow backend pool (independent queue and prefix index), and every
strategy sees the exact same arrival timestamps. Fair comparison is therefore
structural, not a promise.

Costs come from `docs/PRICES.md` at run time. No price constants in code.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Support both `python sim/shadow.py` (task verification) and `python -m sim.shadow`.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse  # noqa: E402
import csv  # noqa: E402
from collections.abc import Iterable, Sequence  # noqa: E402
from dataclasses import dataclass  # noqa: E402

from sim.core import Request, SimConfig, Simulator, percentile, trace_order  # noqa: E402
from sim.prices import DEFAULT_PRICES, PRICE_CLASSES, Price, load_prices  # noqa: E402
from sim.strategies import REGISTRY  # noqa: E402
from traces.corpus import load_jsonl  # noqa: E402
from traces.schema import TurnRecord  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
DEFAULT_OUT = REPO / "bench" / "data" / "shadow_race.csv"

SHADOW_COLUMNS: tuple[str, ...] = (
    "strategy",
    "tokens_skipped",
    "p50_latency_ms",
    "p99_latency_ms",
    "cost_per_session_usd_budget",
    "cost_per_session_usd_standard",
    "cost_per_session_usd_premium",
)


@dataclass(frozen=True)
class ShadowResult:
    """One strategy's outcome on the shared trace."""

    strategy: str
    requests: int
    tokens_total: int
    tokens_skipped: int
    p50_latency_ms: float
    p99_latency_ms: float
    costs: dict[str, float]
    timeline: list[tuple[float, int]]


def _cost_per_session(
    input_tokens: int,
    output_tokens: int,
    price: Price,
    sessions: int,
) -> float:
    if sessions == 0:
        return 0.0
    cost = (input_tokens / 1000.0) * price.usd_per_1k_input
    cost += (output_tokens / 1000.0) * price.usd_per_1k_output
    return cost / sessions


def shadow_race(
    records: Iterable[TurnRecord],
    strategies: Sequence[str] | None = None,
    config: SimConfig | None = None,
    prices_path: str | Path | None = None,
) -> list[ShadowResult]:
    """Race every strategy in lockstep over the same ordered arrivals."""
    cfg = config or SimConfig()
    names = list(strategies or REGISTRY)
    sims = {name: Simulator(REGISTRY[name], cfg) for name in names}
    prices = load_prices(prices_path)

    ordered = trace_order(records)
    requests = [
        Request(
            session_id=record.session_id,
            turn=record.turn,
            token_ids=record.token_ids,
            timestamp=record.timestamp,
        )
        for record in ordered
    ]
    sessions = len({request.session_id for request in requests})

    for request in requests:
        for name in names:
            sims[name].handle(request)
    for name in names:
        sims[name].drain()

    results: list[ShadowResult] = []
    for name in names:
        outcome = sims[name].result()
        input_tokens = outcome.tokens_total - outcome.tokens_skipped
        output_tokens = outcome.requests * cfg.output_tokens
        costs = {
            model_class: _cost_per_session(
                input_tokens, output_tokens, prices[model_class], sessions
            )
            for model_class in PRICE_CLASSES
        }
        results.append(
            ShadowResult(
                strategy=name,
                requests=outcome.requests,
                tokens_total=outcome.tokens_total,
                tokens_skipped=outcome.tokens_skipped,
                p50_latency_ms=percentile(outcome.latencies_ms, 50),
                p99_latency_ms=percentile(outcome.latencies_ms, 99),
                costs=costs,
                timeline=outcome.timeline,
            )
        )
    return results


def write_shadow_csv(path: Path, results: Sequence[ShadowResult]) -> None:
    """Write the shadow race CSV with LF endings (byte-stable)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(SHADOW_COLUMNS)
        for result in results:
            writer.writerow(
                [
                    result.strategy,
                    result.tokens_skipped,
                    f"{result.p50_latency_ms:.2f}",
                    f"{result.p99_latency_ms:.2f}",
                    f"{result.costs['budget']:.8f}",
                    f"{result.costs['standard']:.8f}",
                    f"{result.costs['premium']:.8f}",
                ]
            )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Shadow-race strategies on one trace.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--prices", type=Path, default=DEFAULT_PRICES)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--instances", type=int, default=SimConfig().instances)
    args = parser.parse_args(argv)

    records = load_jsonl(args.corpus)
    results = shadow_race(
        records,
        config=SimConfig(instances=args.instances),
        prices_path=args.prices,
    )
    write_shadow_csv(args.out, results)
    print(f"shadow: {len(records)} arrivals x {len(results)} strategies -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
