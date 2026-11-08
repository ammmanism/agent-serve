# mypy: ignore-missing-imports
#!/usr/bin/env python3
"""Generate tokens_skipped_divergence.png from shadow race data.

Line: time (x) × cumulative tokens_skipped (y), one line per strategy.
This is the still version of the GIF's story.
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import seaborn as sns

REPO = Path(__file__).resolve().parents[1]
SHADOW_RACE = REPO / "bench" / "data" / "shadow_race.csv"
OUT_PNG = REPO / "docs" / "figures" / "tokens_skipped_divergence.png"

sns.set_theme(style="whitegrid", palette="colorblind", font_scale=1.1)
plt.rcParams["figure.dpi"] = 200
plt.rcParams["savefig.bbox"] = "tight"
plt.rcParams["savefig.dpi"] = 200


def main() -> int:
    # Re-run shadow race with timeline tracking
    sys.path.insert(0, str(REPO))
    from traces.corpus import load_jsonl
    from sim.strategies import REGISTRY
    from sim.core import Simulator, Request, SimConfig

    records = load_jsonl(REPO / "traces" / "recorded" / "corpus-v1.jsonl")

    cfg = SimConfig(instances=4)

    all_timelines = {}

    for strategy_name in REGISTRY:
        sim = Simulator(REGISTRY[strategy_name], cfg)
        result = sim.run(records)
        all_timelines[strategy_name] = result.timeline

    fig, ax = plt.subplots(figsize=(12, 6))

    strategies = ["round_robin", "least_loaded", "sticky", "sticky_prefix"]
    colors = sns.color_palette("colorblind", n_colors=4)

    for strategy, color in zip(strategies, sns.color_palette("colorblind", n_colors=4)):
        timeline = all_timelines[strategy]
        if not timeline:
            continue
        xs = [t for t, _ in timeline]
        ys = [s for _, s in timeline]
        ax.step(xs, ys, where="post", label=strategy.replace("_", " ").title(),
                color=color, linewidth=2)

    ax.set_xlabel("Virtual Time (s)")
    ax.set_ylabel("Cumulative Tokens Skipped")
    ax.set_title("Shadow Race: Cache Reuse Divergence Over Identical Traffic\n(Sticky affinity compounds reuse; Round-robin stays flat)")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper left")
    ax.set_ylim(bottom=0)

    # Annotate key divergence
    # Sticky final value
    sticky_final = all_timelines["sticky"][-1][1] if all_timelines["sticky"] else 0
    rr_final = all_timelines["round_robin"][-1][1] if all_timelines["round_robin"] else 0

    ax.annotate(f"Sticky: {sticky_final:,} tokens skipped\n({(sticky_final/rr_final - 1)*100:.0f}% more than RR)",
                xy=(all_timelines["sticky"][-1][0], sticky_final),
                xytext=(all_timelines["sticky"][-1][0] * 0.7, sticky_final * 0.8),
                arrowprops=dict(arrowstyle="->", color=sns.color_palette("colorblind")[2]),
                fontsize=10, ha="center",
                bbox=dict(boxstyle="round", facecolor="white", alpha=0.8))

    ax.annotate(f"Round-robin: {rr_final:,} tokens skipped",
                xy=(all_timelines["round_robin"][-1][0], rr_final),
                xytext=(all_timelines["round_robin"][-1][0] * 0.7, rr_final * 1.1),
                arrowprops=dict(arrowstyle="->", color=sns.color_palette("colorblind")[0]),
                fontsize=10, ha="center",
                bbox=dict(boxstyle="round", facecolor="white", alpha=0.8))

    plt.tight_layout()
    fig.savefig(OUT_PNG)
    plt.close(fig)
    print(f"Written {OUT_PNG}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
