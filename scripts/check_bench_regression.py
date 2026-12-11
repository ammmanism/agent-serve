"""Compare a fresh strategy-matrix replay against the committed golden baseline.

Fails (exit 1) on row-count/strategy drift or >2% relative tokens_skipped
deviation. Called by .github/workflows/bench-regression.yml.
"""

import csv
import sys
from pathlib import Path

GOLDEN = Path("bench/baselines/strategy_matrix-golden.csv")
FRESH = Path("bench/data/strategy_matrix.csv")
TOLERANCE = 0.02


def main() -> int:
    with GOLDEN.open() as f:
        golden = list(csv.DictReader(f))
    with FRESH.open() as f:
        fresh = list(csv.DictReader(f))

    if len(golden) != len(fresh):
        print(f"Row count mismatch: golden={len(golden)} fresh={len(fresh)}")
        return 1

    failed = False
    for g, row in zip(golden, fresh, strict=False):
        if g["strategy"] != row["strategy"]:
            print(f"Strategy mismatch: golden={g['strategy']} fresh={row['strategy']}")
            failed = True
            continue
        g_skipped = int(g["tokens_skipped"])
        f_skipped = int(row["tokens_skipped"])
        if g_skipped == 0:
            deviation = 0.0 if f_skipped == 0 else 1.0
        else:
            deviation = abs(f_skipped - g_skipped) / g_skipped
        status = "OK" if deviation <= TOLERANCE else "FAIL"
        print(
            f"{status}: {g['strategy']} tokens_skipped deviation={deviation:.2%} "
            f"(golden={g_skipped}, fresh={f_skipped})"
        )
        if deviation > TOLERANCE:
            failed = True

    if failed:
        print("bench-regression: FAILED - tokens_skipped deviation >2%")
        return 1
    print("bench-regression: PASSED - all strategies within 2% tokens_skipped tolerance")
    return 0


if __name__ == "__main__":
    sys.exit(main())
