"""Golden gate: regenerate artifacts in a temp dir and compare bytes (RFC 005).

This is what makes ``make golden-compare`` real instead of a placeholder:

1. replay the committed corpus -> fresh strategy matrix
2. regenerate corpus-v1 + corpus stats from the pinned seed
3. byte-compare each fresh artifact with its committed copy

Any drift (floating-point formatting, iteration order, an edited golden file)
fails the gate.
"""

from __future__ import annotations

import filecmp
import tempfile
from pathlib import Path

from replay.matrix import build_matrix, write_matrix
from traces.corpus import load_jsonl, stats_rows, write_jsonl, write_stats_csv
from traces.synth import SynthConfig, generate_corpus

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
MATRIX = REPO / "bench" / "data" / "strategy_matrix.csv"
STATS = REPO / "bench" / "data" / "corpus_stats.csv"
GOLDEN = REPO / "bench" / "baselines" / "strategy_matrix-golden.csv"


def _first_diff(left: Path, right: Path) -> str:
    left_lines = left.read_text(encoding="utf-8").splitlines()
    right_lines = right.read_text(encoding="utf-8").splitlines()
    for number, (a, b) in enumerate(zip(left_lines, right_lines, strict=False), start=1):
        if a != b:
            return f"line {number}: fresh={a!r} committed={b!r}"
    return f"length differs: {len(left_lines)} vs {len(right_lines)} lines"


def _check(label: str, fresh: Path, committed: Path) -> bool:
    if filecmp.cmp(fresh, committed, shallow=False):
        print(f"golden-compare: {label} byte-identical")
        return True
    print(f"golden-compare: {label} DRIFTED")
    print(_first_diff(fresh, committed))
    return False


def main() -> int:
    records = load_jsonl(CORPUS)
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)

        fresh_matrix = tmpdir / "strategy_matrix.csv"
        write_matrix(fresh_matrix, build_matrix(records))
        ok &= _check("strategy_matrix vs golden", fresh_matrix, GOLDEN)
        ok &= _check("committed strategy_matrix vs golden", MATRIX, GOLDEN)

        fresh_corpus = tmpdir / "corpus-v1.jsonl"
        fresh_stats = tmpdir / "corpus_stats.csv"
        regenerated = generate_corpus(SynthConfig())
        write_jsonl(fresh_corpus, regenerated)
        write_stats_csv(fresh_stats, stats_rows(regenerated))
        ok &= _check("corpus-v1", fresh_corpus, CORPUS)
        ok &= _check("corpus_stats", fresh_stats, STATS)

    if not ok:
        return 1
    print("golden-compare: all artifacts byte-identical to committed baselines")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
