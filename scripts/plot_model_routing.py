#!/usr/bin/env python3
"""Generate the cost-quality routing figures (v1.1).

Inputs (committed artifacts — this script never re-runs the race):
- bench/data/model_routing_matrix.csv  -> cost_quality_pareto.png
- bench/data/model_routing_decisions.csv -> routing_decision_heatmap.png

The heatmap's headline bar is computed from the matrix CSV with the SAME
rule as bench/run_model_matrix.py: the bar where quality_aware matches
always_strong's pass_rate within 1 point while cutting $/1K sessions the
most. One rule, two consumers, no duplicated headline logic.
"""

# mypy: ignore-missing-imports

from __future__ import annotations

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import seaborn as sns

REPO = Path(__file__).resolve().parents[1]
MATRIX = REPO / "bench" / "data" / "model_routing_matrix.csv"
DECISIONS = REPO / "bench" / "data" / "model_routing_decisions.csv"
OUT_PARETO = REPO / "docs" / "figures" / "cost_quality_pareto.png"
OUT_HEATMAP = REPO / "docs" / "figures" / "routing_decision_heatmap.png"

TIER_CODES = {"cheap": 0, "mid": 1, "strong": 2}
TIER_LABELS = {0: "cheap", 1: "mid", 2: "strong"}

sns.set_theme(style="whitegrid", palette="colorblind", font_scale=1.1)
plt.rcParams["figure.dpi"] = 200
plt.rcParams["savefig.bbox"] = "tight"
plt.rcParams["savefig.dpi"] = 200


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def headline_bar(matrix: list[dict[str, str]]) -> str:
    """Same rule as bench/run_model_matrix.main(): quality_aware within 1
    pass-rate point of always_strong at the largest $ saving."""
    strong = next(
        row for row in matrix if row["strategy"] == "always_strong"
    )
    strong_pass = float(strong["pass_rate"])
    strong_cost = float(strong["usd_per_1k_sessions"])
    candidates = [
        row
        for row in matrix
        if row["strategy"] == "quality_aware"
        and float(row["pass_rate"]) >= strong_pass - 0.01
    ]
    if not candidates:
        raise ValueError("no quality_aware row within 1 point of always_strong")
    return max(candidates, key=lambda row: strong_cost - float(row["usd_per_1k_sessions"]))[
        "quality_bar"
    ]


def plot_pareto(matrix: list[dict[str, str]]) -> None:
    strategies = ("always_cheap", "always_strong", "quality_aware")
    palette = sns.color_palette("colorblind", n_colors=len(strategies))
    colors = dict(zip(strategies, palette, strict=False))

    fig, ax = plt.subplots(figsize=(9, 6))
    points: list[tuple[float, float]] = []
    labels: list[str] = []

    for strategy in strategies:
        rows = [row for row in matrix if row["strategy"] == strategy]
        xs = [float(row["usd_per_1k_sessions"]) for row in rows]
        ys = [float(row["pass_rate"]) for row in rows]
        ax.scatter(
            xs,
            ys,
            s=70,
            color=colors[strategy],
            label=strategy,
            edgecolor="black",
            linewidth=0.5,
            zorder=3,
        )
        for row in rows:
            points.append((float(row["usd_per_1k_sessions"]), float(row["pass_rate"])))
            labels.append(
                row["quality_bar"] if strategy == "quality_aware" else strategy
            )

    # Pareto frontier: no other point dominates (both coordinates better).
    frontier = sorted(
        point
        for point in points
        if not any(
            other[0] <= point[0] and other[1] > point[1]
            or other[0] < point[0]
            and other[1] >= point[1]
            for other in points
        )
    )
    ax.plot(
        [x for x, _ in frontier],
        [y for _, y in frontier],
        color="black",
        linestyle="--",
        linewidth=1.2,
        label="Pareto frontier",
        zorder=2,
    )

    strong_cost = float(
        next(
            row["usd_per_1k_sessions"]
            for row in matrix
            if row["strategy"] == "always_strong"
        )
    )
    strong_pass = float(
        next(row["pass_rate"] for row in matrix if row["strategy"] == "always_strong")
    )
    ax.annotate(
        "always_strong baseline",
        xy=(strong_cost, strong_pass),
        xytext=(-140, -22),
        textcoords="offset points",
        arrowprops={"arrowstyle": "->", "color": "black"},
        fontsize=9,
    )

    # Label the quality_aware points with their bars (the frontier knob);
    # alternate offsets so adjacent bars (0.90/0.95) do not collide.
    for index, row in enumerate(
        row for row in matrix if row["strategy"] == "quality_aware"
    ):
        dy = 7 if index % 2 == 0 else -13
        ax.annotate(
            row["quality_bar"],
            xy=(float(row["usd_per_1k_sessions"]), float(row["pass_rate"])),
            xytext=(0, dy),
            textcoords="offset points",
            fontsize=8,
            color=colors["quality_aware"],
            ha="center",
        )

    ax.set_xscale("log")
    ax.set_xlabel("USD per 1K sessions (log scale) — bench/data/model_routing_matrix.csv")
    ax.set_ylabel("Rubric pass rate (simulated outcomes)")
    ax.set_title("Cost-quality Pareto frontier: multi-model routing (held-out turns)")
    ax.legend(loc="lower right", fontsize=9)
    ax.grid(True, alpha=0.3, which="both")

    plt.tight_layout()
    fig.savefig(OUT_PARETO)
    plt.close(fig)
    print(f"Written {OUT_PARETO}")


def plot_heatmap(decisions: list[dict[str, str]], bar: str) -> None:
    rows = [row for row in decisions if row["quality_bar"] == bar]
    if not rows:
        raise ValueError(f"decisions CSV has no rows for headline bar {bar}")
    workloads = ("linear", "superlinear", "tool_call")
    max_turn = max(int(row["turn"]) for row in rows)

    # Aggregate per (workload, turn) by majority vote over the 4 sessions
    from collections import Counter
    votes = {(w, t): Counter() for w in workloads for t in range(max_turn + 1)}
    for row in rows:
        wl = row["workload_type"]
        turn = int(row["turn"])
        votes[(wl, turn)][row["model_chosen"]] += 1

    grid = [[None] * (max_turn + 1) for _ in workloads]  # type: ignore[var-annotated]
    for wl_idx, wl in enumerate(workloads):
        for turn in range(max_turn + 1):
            if votes[(wl, turn)]:
                grid[wl_idx][turn] = TIER_CODES[votes[(wl, turn)].most_common(1)[0][0]]

    fig, ax = plt.subplots(figsize=(10, 3.6))
    cmap = matplotlib.colors.ListedColormap(
        sns.color_palette("colorblind", n_colors=3)
    )
    image = ax.imshow(
        grid,
        cmap=cmap,
        vmin=0,
        vmax=2,
        aspect="auto",
        interpolation="nearest",
    )
    ax.set_xticks(range(max_turn + 1))
    ax.set_xlabel("Turn index (0-based)")
    ax.set_yticks(range(len(workloads)))
    ax.set_yticklabels(workloads)
    cbar = fig.colorbar(image, ax=ax, ticks=[0, 1, 2], fraction=0.03)
    cbar.ax.set_yticklabels([TIER_LABELS[code] for code in (0, 1, 2)])
    ax.set_title(f"Routing decisions at headline bar {bar} — majority vote over 4 sessions")
    ax.grid(False)

    plt.tight_layout()
    fig.savefig(OUT_HEATMAP)
    plt.close(fig)
    print(f"Written {OUT_HEATMAP}")


def main() -> int:
    matrix = read_rows(MATRIX)
    decisions = read_rows(DECISIONS)
    plot_pareto(matrix)
    plot_heatmap(decisions, headline_bar(matrix))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
