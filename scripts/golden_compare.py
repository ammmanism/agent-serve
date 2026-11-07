"""Golden gate: regenerate artifacts in a temp dir and compare bytes (RFC 005).

This is what makes ``make golden-compare`` real instead of a placeholder:

1. replay the committed corpus -> fresh strategy matrix
2. regenerate corpus-v1 + corpus stats from the pinned seed
3. byte-compare each fresh artifact with its committed copy

Any drift (floating-point formatting, iteration order, an edited golden file)
fails the gate.
"""

from __future__ import annotations

import csv
import filecmp
import math
import tempfile
from pathlib import Path

from replay.matrix import build_matrix, write_matrix
from sim.shadow import shadow_race, write_shadow_csv
from traces.corpus import load_jsonl, stats_rows, write_jsonl, write_stats_csv
from traces.synth import SynthConfig, generate_corpus

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
MATRIX = REPO / "bench" / "data" / "strategy_matrix.csv"
STATS = REPO / "bench" / "data" / "corpus_stats.csv"
GOLDEN = REPO / "bench" / "baselines" / "strategy_matrix-golden.csv"
SHADOW = REPO / "bench" / "data" / "shadow_race.csv"
SHADOW_GOLDEN = REPO / "bench" / "baselines" / "shadow_race-golden.csv"
SHADOW_TOLERANCE = 0.02  # 2% max relative deviation, per bench-regression contract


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


def _check_within_tolerance(
    label: str,
    fresh: Path,
    committed: Path,
    tolerance: float = SHADOW_TOLERANCE,
) -> bool:
    """Numeric artifacts: key columns exact, every number within ``tolerance``."""
    keys = ("strategy",)
    with fresh.open(encoding="utf-8", newline="") as fh:
        fresh_reader = csv.DictReader(fh)
        fresh_fields = list(fresh_reader.fieldnames or [])
        fresh_rows = list(fresh_reader)
    with committed.open(encoding="utf-8", newline="") as fh:
        committed_reader = csv.DictReader(fh)
        committed_fields = list(committed_reader.fieldnames or [])
        committed_rows = list(committed_reader)
    if fresh_fields != committed_fields:
        print(
            f"golden-compare: {label} DRIFTED (columns fresh={fresh_fields} "
            f"committed={committed_fields})"
        )
        return False
    if len(fresh_rows) != len(committed_rows):
        print(
            f"golden-compare: {label} DRIFTED "
            f"({len(fresh_rows)} fresh rows vs {len(committed_rows)} committed)"
        )
        return False

    worst = 0.0
    for number, (a, b) in enumerate(zip(fresh_rows, committed_rows, strict=True), start=2):
        for key in keys:
            if a[key] != b[key]:
                print(
                    f"golden-compare: {label} DRIFTED line {number}: "
                    f"{key} fresh={a[key]!r} committed={b[key]!r}"
                )
                return False
        for column, committed_value in b.items():
            if column in keys:
                continue
            if a.get(column) is None:
                print(
                    f"golden-compare: {label} DRIFTED line {number} {column}: "
                    "missing value in fresh row"
                )
                return False
            fresh_value = float(a[column])
            base = float(committed_value)
            if not (math.isfinite(fresh_value) and math.isfinite(base)):
                print(
                    f"golden-compare: {label} DRIFTED line {number} {column}: "
                    f"non-finite value fresh={fresh_value} committed={base}"
                )
                return False
            deviation = abs(fresh_value - base) / max(abs(base), 1e-12)
            worst = max(worst, deviation)
            if deviation > tolerance:
                print(
                    f"golden-compare: {label} DRIFTED line {number} {column}: "
                    f"fresh={fresh_value} committed={base} deviation={deviation:.2%}"
                )
                return False
    print(
        f"golden-compare: {label} within {tolerance:.0%} of golden "
        f"(worst deviation {worst:.4%})"
    )
    return True


def main() -> int:
    records = load_jsonl(CORPUS)
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)

        fresh_matrix = tmpdir / "strategy_matrix.csv"
        write_matrix(fresh_matrix, build_matrix(records))
        ok &= _check("strategy_matrix vs golden", fresh_matrix, GOLDEN)
        ok &= _check("committed strategy_matrix vs golden", MATRIX, GOLDEN)

        fresh_shadow = tmpdir / "shadow_race.csv"
        write_shadow_csv(fresh_shadow, shadow_race(records))
        ok &= _check_within_tolerance("shadow_race", fresh_shadow, SHADOW_GOLDEN)
        ok &= _check_within_tolerance("committed shadow_race", SHADOW, SHADOW_GOLDEN)

        fresh_corpus = tmpdir / "corpus-v1.jsonl"
        fresh_stats = tmpdir / "corpus_stats.csv"
        regenerated = generate_corpus(SynthConfig())
        write_jsonl(fresh_corpus, regenerated)
        write_stats_csv(fresh_stats, stats_rows(regenerated))
        ok &= _check("corpus-v1", fresh_corpus, CORPUS)
        ok &= _check("corpus_stats", fresh_stats, STATS)

    if not ok:
        return 1
    print("golden-compare: all artifacts byte-identical or within 2% of committed baselines")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
