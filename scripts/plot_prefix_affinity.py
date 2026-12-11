"""Plot prefix-affinity results strictly from the committed CSV.

Reads ``benchmarks/results/prefix_affinity.csv`` (never hardcodes values)
and renders a three-panel comparison — KV prefix cache hit rate (%),
prompt tokens recomputed (%), p95 worker load imbalance — across all
policies in the file to ``assets/prefix_cache_hit_rate.png``.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CSV = REPO / "benchmarks" / "results" / "prefix_affinity.csv"
DEFAULT_OUT = REPO / "assets" / "prefix_cache_hit_rate.png"

PANELS = (
    ("kv_prefix_hit_rate_pct", "KV Prefix Cache Hit Rate (%)"),
    ("prompt_tokens_recomputed_pct", "Prompt Tokens Recomputed (%)"),
    ("p95_worker_load_imbalance", "P95 Worker Load Imbalance"),
)


def load_rows(csv_path: Path) -> list[dict[str, str]]:
    with csv_path.open(encoding="utf-8", newline="") as fh:
        rows = [row for row in csv.DictReader(fh) if row.get("policy")]
    if not rows:
        raise ValueError(f"no policy rows in {csv_path}")
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plot prefix-affinity simulator results.")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = load_rows(args.csv)
    policies = [row["policy"] for row in rows]
    short_labels = [policy.replace("agent_serve_", "agent_serve\n") for policy in policies]

    fig, axes = plt.subplots(1, len(PANELS), figsize=(4.2 * len(PANELS), 4.2), squeeze=False)
    for ax, (column, title) in zip(axes[0], PANELS, strict=True):
        values = [float(row[column]) for row in rows]
        bars = ax.bar(short_labels, values)
        ax.set_title(title)
        ax.set_ylabel(title)
        ax.tick_params(axis="x", labelsize=8)
        for bar, value in zip(bars, values, strict=True):
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                value,
                f"{value:.2f}",
                ha="center",
                va="bottom",
                fontsize=8,
            )
        ax.set_ylim(0, max(values) * 1.15 if values else 1.0)
    fig.suptitle("Prefix-Affinity Routing: KV Cache Hit Rate & Load Balance")
    fig.tight_layout()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.out, dpi=200)
    plt.close(fig)
    print(f"plot_prefix_affinity: {len(rows)} policies from {args.csv} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
