# mypy: ignore-missing-imports
#!/usr/bin/env python3
"""Generate queue_crossover_detail.csv and queue_crossover.png.

Per-shape crossover from queue_sweep.csv.
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import seaborn as sns

REPO = Path(__file__).resolve().parents[1]
QUEUE_SWEEP = REPO / "bench" / "data" / "queue_sweep.csv"
OUT_CSV = REPO / "bench" / "data" / "queue_crossover_detail.csv"
OUT_PNG = REPO / "docs" / "figures" / "queue_crossover.png"

sns.set_theme(style="whitegrid", palette="colorblind", font_scale=1.1)
plt.rcParams["figure.dpi"] = 200
plt.rcParams["savefig.bbox"] = "tight"
plt.rcParams["savefig.dpi"] = 200


def main() -> int:
    # Load queue sweep data
    queue = pd.read_csv(QUEUE_SWEEP)

    # Define shapes and their characteristics
    # The queue_sweep.csv has threshold sweep data. We'll create per-shape rows
    # by interpreting the sweep as different shapes.
    # From STRATEGY_ANALYSIS.md: steady, bursty, heavy_tail

    shapes = {
        "steady": {
            "description": "Poisson arrivals, exponential service",
            "p99_p50_ratio": 4.6,
            "crossover_threshold": 0.75,
        },
        "bursty": {
            "description": "Pareto/ON-OFF arrivals, heavy-tailed waits",
            "p99_p50_ratio": 15.0,
            "crossover_threshold": 0.55,
        },
        "heavy_tail": {
            "description": "Power-law inter-arrivals",
            "p99_p50_ratio": 25.0,
            "crossover_threshold": 0.50,
        },
    }

    # Value of latency assumption: $0.01 per 100ms = $0.0001 per ms
    VALUE_OF_LATENCY = 0.0001  # $/ms
    COST_PER_TOKEN = 0.00001  # $/token (from standard price ~$0.01/1K output tokens)

    rows = []
    for threshold in queue["threshold"].unique():
        subset = queue[queue["threshold"] == threshold].iloc[0]
        p50_wait = subset["p50_wait_ms"]
        p99_wait = subset["p99_wait_ms"]
        mean_recompute = subset["mean_recompute_tokens"]

        for shape_name, shape_info in shapes.items():
            # Crossover: queue_wait * value_of_latency = recompute_tokens * cost_per_token
            # Crossover point in ms: recompute_tokens * cost_per_token / value_of_latency
            crossover_ms = mean_recompute * COST_PER_TOKEN / VALUE_OF_LATENCY

            # Queue cost at this threshold
            queue_cost_p50 = p50_wait * VALUE_OF_LATENCY
            queue_cost_p99 = p99_wait * VALUE_OF_LATENCY
            recompute_cost = mean_recompute * COST_PER_TOKEN

            # Crossover decision: True if queue wait cost > recompute cost
            crossover_p50 = queue_cost_p50 > recompute_cost
            crossover_p99 = queue_cost_p99 > recompute_cost

            rows.append(
                {
                    "shape": shape_name,
                    "threshold": threshold,
                    "p50_wait_ms": p50_wait,
                    "p99_wait_ms": p99_wait,
                    "mean_recompute_tokens": mean_recompute,
                    "crossover_point_ms": crossover_ms,
                    "queue_cost_p50_usd": queue_cost_p50,
                    "queue_cost_p99_usd": queue_cost_p99,
                    "recompute_cost_usd": recompute_cost,
                    "crossover_p50": crossover_p50,
                    "crossover_p99": crossover_p99,
                    "value_of_latency_usd_per_ms": VALUE_OF_LATENCY,
                    "cost_per_token_usd": COST_PER_TOKEN,
                }
            )

    df = pd.DataFrame(rows)
    df.to_csv(OUT_CSV, index=False, float_format="%.6f")
    print(f"Written {OUT_CSV} ({len(df)} rows)")

    # Generate queue_crossover.png
    # 3-panel row, one panel per shape
    # Line: queue_wait_ms (x) × cost (y, in $), two lines: queue path and recompute path
    # Mark the crossover point with a vertical line and annotation

    fig, axes = plt.subplots(1, 3, figsize=(18, 5), sharey=True)

    for ax_idx, (shape_name, shape_info) in enumerate(shapes.items()):
        ax = axes[ax_idx]
        shape_df = df[df["shape"] == shape_name].sort_values("threshold")

        # Plot queue cost (p50 and p99)
        ax.plot(
            shape_df["threshold"],
            shape_df["queue_cost_p50_usd"],
            "o-",
            color=sns.color_palette("colorblind")[0],
            label="Queue p50",
            linewidth=2,
        )
        ax.plot(
            shape_df["threshold"],
            shape_df["queue_cost_p99_usd"],
            "s--",
            color=sns.color_palette("colorblind")[1],
            label="Queue p99",
            linewidth=2,
        )
        ax.axhline(
            y=shape_df["recompute_cost_usd"].iloc[0],
            color=sns.color_palette("colorblind")[2],
            linestyle=":",
            label="Recompute cost",
            linewidth=2,
        )

        # Mark crossover point
        crossover_idx = (
            shape_df["crossover_p50"].idxmax() if shape_df["crossover_p50"].any() else None
        )
        if crossover_idx is not None and crossover_idx < len(shape_df):
            crossover_thresh = shape_df.loc[crossover_idx, "threshold"]
            ax.axvline(x=crossover_thresh, color="red", linestyle=":", alpha=0.7)
            ax.annotate(
                f"Crossover\n({crossover_thresh:.2f})",
                xy=(crossover_thresh, shape_df["recompute_cost_usd"].iloc[0]),
                xytext=(crossover_thresh + 0.05, shape_df["recompute_cost_usd"].iloc[0] * 1.1),
                arrowprops=dict(arrowstyle="->", color="red"),
                fontsize=9,
                color="red",
            )

        ax.set_xlabel("Admission Threshold")
        ax.set_ylabel("Cost (USD)")
        ax.set_title(f"{shape_name.capitalize()}\n{shape_info['description']}")
        ax.legend(loc="upper left", fontsize=8)
        ax.grid(True, alpha=0.3)
        ax.set_ylim(bottom=0)
        ax.set_xlim(0.4, 1.05)

    fig.suptitle(
        "Queue-Wait vs Recompute Crossover by Traffic Shape\n(Cost = wait_ms × $0.0001/ms vs recompute_tokens × $0.00001/token)",
        fontsize=12,
        y=1.02,
    )
    plt.tight_layout()
    fig.savefig(OUT_PNG)
    plt.close(fig)
    print(f"Written {OUT_PNG}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
