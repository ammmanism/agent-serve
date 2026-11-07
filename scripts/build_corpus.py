"""Build the committed corpus and its stats (RFC 005).

Run with ``uv run python -m scripts.build_corpus`` from the repo root. The
output is byte-stable: the determinism gate re-runs this and compares the
bytes with the committed artifacts.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from traces.corpus import stats_rows, write_jsonl, write_stats_csv
from traces.synth import SynthConfig, generate_corpus

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
DEFAULT_STATS = REPO / "bench" / "data" / "corpus_stats.csv"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Regenerate corpus-v1 and its stats.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--stats-out", type=Path, default=DEFAULT_STATS)
    parser.add_argument("--seed", type=int, default=SynthConfig().seed)
    args = parser.parse_args(argv)

    config = SynthConfig(seed=args.seed)
    records = generate_corpus(config)
    write_jsonl(args.out, records)
    write_stats_csv(args.stats_out, stats_rows(records))

    sessions = {(r.workload_type, r.session_id) for r in records}
    print(
        f"corpus: {len(sessions)} sessions, {len(records)} turns "
        f"-> {args.out} + {args.stats_out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
