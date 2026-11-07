"""Strategy matrix replay (RFC 005).

Reads ONLY the committed token-ID corpus and replays it under four routing
strategies. The output CSV is byte-reproducible: same corpus + same seed +
PYTHONHASHSEED=0 -> identical bytes.

This is the seed of the Prompt 7 event loop: it deliberately imports the
scoring function from ``agent_serve.score`` instead of re-implementing it.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from sim.sim import STRATEGIES, SimConfig, StrategyResult, run_strategy
from traces.corpus import load_jsonl
from traces.schema import TurnRecord

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
DEFAULT_OUT = REPO / "bench" / "data" / "strategy_matrix.csv"

MATRIX_COLUMNS = (
    "strategy",
    "requests",
    "cache_hit_requests",
    "skipped_token_pct",
    "tokens_total",
    "tokens_skipped",
    "mean_latency_ms",
    "p99_latency_ms",
)


def build_matrix(
    records: list[TurnRecord],
    config: SimConfig | None = None,
) -> list[StrategyResult]:
    """Replay the corpus once per strategy, in a fixed strategy order."""
    return [run_strategy(strategy, records, config) for strategy in STRATEGIES]


def _row(result: StrategyResult) -> dict[str, str]:
    skipped_pct = (
        100.0 * result.tokens_skipped / result.tokens_total if result.tokens_total else 0.0
    )
    return {
        "strategy": result.strategy,
        "requests": str(result.requests),
        "cache_hit_requests": str(result.cache_hit_requests),
        "skipped_token_pct": f"{skipped_pct:.2f}",
        "tokens_total": str(result.tokens_total),
        "tokens_skipped": str(result.tokens_skipped),
        "mean_latency_ms": f"{result.mean_latency_ms:.2f}",
        "p99_latency_ms": f"{result.p99_latency_ms:.2f}",
    }


def write_matrix(path: Path, results: Sequence[StrategyResult]) -> None:
    """Write the matrix CSV with LF endings (byte-stable across platforms)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(",".join(MATRIX_COLUMNS) + "\n")
        for result in results:
            row = _row(result)
            fh.write(",".join(row[column] for column in MATRIX_COLUMNS) + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay the committed corpus.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--instances", type=int, default=SimConfig().instances)
    args = parser.parse_args(argv)

    records = load_jsonl(args.corpus)
    results = build_matrix(records, SimConfig(instances=args.instances))
    write_matrix(args.out, results)
    print(f"replay: {len(records)} turns -> {args.out} ({len(results)} strategies)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
