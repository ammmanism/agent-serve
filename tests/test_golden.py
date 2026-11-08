"""Local gate: strategy matrix must match golden baseline exactly (RFC 006/009).

Integer fields: EXACT equality (0 tolerance).
Float fields: 1e-9 absolute tolerance.

This test runs in `make verify` so developers catch deviations locally before pushing.
"""

from __future__ import annotations

import csv
from pathlib import Path

from replay.matrix import build_matrix, write_matrix
from traces.corpus import load_jsonl

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
GOLDEN = REPO / "bench" / "baselines" / "strategy_matrix-golden.csv"

# Columns that must match exactly (integer fields)
EXACT_COLUMNS = (
    "strategy",
    "requests",
    "cache_hit_requests",
    "tokens_total",
    "tokens_skipped",
)

# Columns that allow 1e-9 absolute tolerance (float fields)
FLOAT_COLUMNS = (
    "skipped_token_pct",
    "mean_latency_ms",
    "p99_latency_ms",
)

FLOAT_TOLERANCE = 1e-9


def _read_matrix(path: Path) -> list[dict[str, str]]:
    """Read strategy matrix CSV as list of dicts."""
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _compare_rows(
    fresh: dict[str, str],
    golden: dict[str, str],
    row_num: int,
) -> list[str]:
    """Compare two rows, return list of error messages (empty if match)."""
    errors = []

    # Check exact columns
    for col in EXACT_COLUMNS:
        if fresh[col] != golden[col]:
            errors.append(
                f"Row {row_num} column '{col}': fresh={fresh[col]!r} "
                f"golden={golden[col]!r} (exact match required)"
            )

    # Check float columns with tolerance
    for col in FLOAT_COLUMNS:
        fresh_val = float(fresh[col])
        golden_val = float(golden[col])
        if abs(fresh_val - golden_val) > FLOAT_TOLERANCE:
            errors.append(
                f"Row {row_num} column '{col}': fresh={fresh_val} "
                f"golden={golden_val} diff={abs(fresh_val - golden_val):.2e} "
                f"(tolerance={FLOAT_TOLERANCE})"
            )

    return errors


def test_strategy_matrix_matches_golden_exact() -> None:
    """Replay corpus and compare strategy matrix against golden baseline.

    Integer fields must match exactly. Float fields must be within 1e-9.
    """
    records = load_jsonl(CORPUS)
    fresh_matrix = REPO / "bench" / "data" / "strategy_matrix.csv"
    write_matrix(fresh_matrix, build_matrix(records))

    fresh_rows = _read_matrix(fresh_matrix)
    golden_rows = _read_matrix(GOLDEN)

    if len(fresh_rows) != len(golden_rows):
        raise AssertionError(
            f"Row count mismatch: fresh={len(fresh_rows)} golden={len(golden_rows)}"
        )

    all_errors = []
    for i, (fresh, golden) in enumerate(zip(fresh_rows, golden_rows, strict=True), start=1):
        errors = _compare_rows(fresh, golden, i)
        all_errors.extend(errors)

    if all_errors:
        raise AssertionError(
            "Strategy matrix deviates from golden baseline:\n" + "\n".join(all_errors)
        )


def test_golden_file_is_valid_csv() -> None:
    """Sanity check: golden file has expected columns and 4 rows."""
    rows = _read_matrix(GOLDEN)
    assert len(rows) == 4, f"Expected 4 strategies, got {len(rows)}"
    expected_cols = set(EXACT_COLUMNS) | set(FLOAT_COLUMNS)
    actual_cols = set(rows[0].keys())
    assert actual_cols == expected_cols, f"Columns mismatch: {actual_cols} vs {expected_cols}"
    strategies = {row["strategy"] for row in rows}
    assert strategies == {"round_robin", "least_loaded", "sticky", "sticky_prefix"}
