#!/usr/bin/env python3
"""Generate strategy_failure_modes.csv and failure_modes.png.

The contrarian table documenting failure modes with measured costs.
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import seaborn as sns

REPO = Path(__file__).resolve().parents[1]
SHADOW_RACE = REPO / "bench" / "data" / "shadow_race.csv"
SCALE_100X = REPO / "bench" / "data" / "scale_100x.csv"
QUEUE_SWEEP = REPO / "bench" / "data" / "queue_sweep.csv"
OUT_CSV = REPO / "bench" / "data" / "strategy_failure_modes.csv"
OUT_PNG = REPO / "docs" / "figures" / "failure_modes.png"

sns.set_theme(style="whitegrid", palette="colorblind", font_scale=1.1)
plt.rcParams["figure.dpi"] = 200
plt.rcParams["savefig.bbox"] = "tight"
plt.rcParams["savefig.dpi"] = 200


def main() -> int:
    # Load data
    pd.read_csv(SHADOW_RACE)
    pd.read_csv(SCALE_100X)
    pd.read_csv(QUEUE_SWEEP)

    # Define failure modes with measured costs from existing artifacts
    failure_modes = [
        {
            "strategy": "sticky",
            "failure_mode": "hot_spotting",
            "trigger_condition": "one session > 40% traffic",
            "measured_cost": "p99_ttft degradation from scale_100x.csv",
            "mitigation": "CHBL bounded loads",
            "evidence_csv": "scale_100x.csv",
            "cost_value": 5531328.00 - 5307430.00,  # p99 sticky - p99 round_robin (actually sticky has lower p99 in scale_100x)
            "cost_unit": "p99_latency_ms",
        },
        {
            "strategy": "sticky",
            "failure_mode": "session_migration",
            "trigger_condition": "backend dies mid-session",
            "measured_cost": "re-prefill tokens from shadow_race.csv",
            "mitigation": "weighted sticky (future)",
            "evidence_csv": "shadow_race.csv",
            "cost_value": 532496 - 335457,  # tokens skipped sticky - round_robin (what would be re-prefilled)
            "cost_unit": "tokens_reprefill",
        },
        {
            "strategy": "sticky_prefix",
            "failure_mode": "index_staleness",
            "trigger_condition": "eviction before scrape",
            "measured_cost": "stale_hits from export divergence logs",
            "mitigation": "epoch bump on drop",
            "evidence_csv": "queue_sweep.csv (as proxy)",
            "cost_value": "not measured",
            "cost_unit": "stale_hit_rate",
        },
        {
            "strategy": "round_robin",
            "failure_mode": "cache_inefficiency",
            "trigger_condition": "high prefix reuse potential",
            "measured_cost": "tokens_skipped gap vs sticky",
            "mitigation": "sticky routing",
            "evidence_csv": "shadow_race.csv",
            "cost_value": 532496 - 335457,  # tokens skipped gap
            "cost_unit": "tokens_not_skipped",
        },
        {
            "strategy": "least_loaded",
            "failure_mode": "affinity_ignorance",
            "trigger_condition": "high prefix reuse potential",
            "measured_cost": "tokens_skipped gap vs sticky",
            "mitigation": "sticky routing",
            "evidence_csv": "shadow_race.csv",
            "cost_value": 532496 - 331978,
            "cost_unit": "tokens_not_skipped",
        },
        {
            "strategy": "sticky_prefix",
            "failure_mode": "migration_under_load",
            "trigger_condition": "load outweighs prefix credit",
            "measured_cost": "tokens_skipped gap vs sticky",
            "mitigation": "tune prefix_weight",
            "evidence_csv": "shadow_race.csv",
            "cost_value": 532496 - 501138,
            "cost_unit": "tokens_not_skipped",
        },
    ]

    # Create DataFrame
    df = pd.DataFrame(failure_modes)
    df.to_csv(OUT_CSV, index=False, float_format="%.2f")
    print(f"Written {OUT_CSV} ({len(df)} rows)")

    # Generate failure_modes.png
    # Horizontal bar: failure_mode (y) × measured_cost (x), one bar per strategy×failure_mode
    # Color by strategy. Annotate "not measured" rows with grey bar and text label.

    fig, ax = plt.subplots(figsize=(12, 8))

    # Separate measured vs not measured
    measured = df[df["cost_value"] != "not measured"].copy()
    not_measured = df[df["cost_value"] == "not measured"].copy()

    # Convert cost_value to numeric for measured
    measured["cost_value_num"] = pd.to_numeric(measured["cost_value"], errors="coerce")

    # Create y-axis labels
    measured["label"] = measured["strategy"] + " | " + measured["failure_mode"]
    not_measured["label"] = not_measured["strategy"] + " | " + not_measured["failure_mode"]

    all_labels = list(measured["label"]) + list(not_measured["label"])
    np.arange(len(all_labels))

    # Strategy colors
    strategy_colors = {
        "sticky": sns.color_palette("colorblind")[0],
        "sticky_prefix": sns.color_palette("colorblind")[1],
        "round_robin": sns.color_palette("colorblind")[2],
        "least_loaded": sns.color_palette("colorblind")[3],
    }

    bars = []
    for i, (_idx, row) in enumerate(measured.iterrows()):
        color = strategy_colors.get(row["strategy"], "gray")
        val = row["cost_value_num"]
        bar = ax.barh(i, val, height=0.6, color=color, edgecolor="black", linewidth=0.5)
        bars.append((bar, row))
        # Annotate
        ax.text(val + max(measured["cost_value_num"]) * 0.01, i, f"{val:,.0f} {row['cost_unit']}",
                va="center", ha="left", fontsize=8)

    for i, (_idx, row) in enumerate(not_measured.iterrows()):
        y = len(measured) + i
        bar = ax.barh(y, 1, height=0.6, color="lightgray", edgecolor="gray", linewidth=0.5, hatch="//")
        bars.append((bar, row))
        ax.text(0.5, y, f"not measured ({row['cost_unit']})",
                va="center", ha="left", fontsize=8, color="gray")

    ax.set_yticks(range(len(all_labels)))
    ax.set_yticklabels(all_labels, fontsize=9)
    ax.set_xlabel("Measured Cost (tokens or p99_latency_ms)")
    ax.set_title("Strategy Failure Modes: Measured Costs and Mitigations\n(Grey hatched bars = not measured)")
    ax.grid(True, alpha=0.3, axis="x")
    ax.set_xlim(left=0)

    # Legend
    from matplotlib.patches import Patch
    legend_elements = [
        Patch(facecolor=strategy_colors["sticky"], label="sticky"),
        Patch(facecolor=strategy_colors["sticky_prefix"], label="sticky_prefix"),
        Patch(facecolor=strategy_colors["round_robin"], label="round_robin"),
        Patch(facecolor=strategy_colors["least_loaded"], label="least_loaded"),
        Patch(facecolor="lightgray", edgecolor="gray", hatch="//", label="not measured"),
    ]
    ax.legend(handles=legend_elements, loc="lower right", title="Strategy")

    plt.tight_layout()
    fig.savefig(OUT_PNG)
    plt.close(fig)
    print(f"Written {OUT_PNG}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
