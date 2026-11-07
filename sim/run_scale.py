"""100x scale replay on CPU (RFC 006).

Synthetic multiplication: every corpus session is replayed ``multiplier`` times
with a ``#k`` session suffix and a time offset, so all strategies race on the
same enlarged stream. Routing decisions need no GPU: prefill/decode are
modeled, not executed.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Support both `python sim/run_scale.py` and `python -m sim.run_scale`.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse  # noqa: E402
import csv  # noqa: E402
import time  # noqa: E402
from collections.abc import Sequence  # noqa: E402

from sim.core import SimConfig  # noqa: E402
from sim.prices import DEFAULT_PRICES  # noqa: E402
from sim.shadow import ShadowResult, shadow_race  # noqa: E402
from traces.corpus import load_jsonl  # noqa: E402
from traces.schema import TurnRecord  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
DEFAULT_OUT = REPO / "bench" / "data" / "scale_100x.csv"

SCALE_COLUMNS = (
    "strategy",
    "sessions",
    "turns",
    "tokens_skipped",
    "p50_latency_ms",
    "p99_latency_ms",
    "cpu_seconds",
)


def scale_records(records: Sequence[TurnRecord], multiplier: int) -> list[TurnRecord]:
    """Deterministically multiply a corpus with a time offset per copy."""
    if multiplier < 1:
        raise ValueError("multiplier must be >= 1")
    span = max((record.timestamp for record in records), default=0.0) + 1.0
    scaled: list[TurnRecord] = []
    for copy in range(multiplier):
        offset = copy * span
        for record in records:
            scaled.append(
                record.model_copy(
                    update={
                        "session_id": f"{record.session_id}#{copy}",
                        "timestamp": record.timestamp + offset,
                    }
                )
            )
    return scaled


def write_scale_csv(
    path: Path,
    results: Sequence[ShadowResult],
    records: Sequence[TurnRecord],
    cpu_seconds: float,
) -> None:
    """Write the scale CSV with LF endings."""
    sessions = len({record.session_id for record in records})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(SCALE_COLUMNS)
        for result in results:
            writer.writerow(
                [
                    result.strategy,
                    sessions,
                    len(records),
                    result.tokens_skipped,
                    f"{result.p50_latency_ms:.2f}",
                    f"{result.p99_latency_ms:.2f}",
                    f"{cpu_seconds:.3f}",
                ]
            )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay the corpus at Nx scale on CPU.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--prices", type=Path, default=DEFAULT_PRICES)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--multiplier", type=int, default=100)
    args = parser.parse_args(argv)

    base = load_jsonl(args.corpus)
    records = scale_records(base, args.multiplier)
    started = time.perf_counter()
    results = shadow_race(records, config=SimConfig(), prices_path=args.prices)
    cpu_seconds = time.perf_counter() - started
    write_scale_csv(args.out, results, records, cpu_seconds)
    print(
        f"scale: {len(records)} turns ({args.multiplier}x) x {len(results)} strategies "
        f"in {cpu_seconds:.1f}s CPU -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
