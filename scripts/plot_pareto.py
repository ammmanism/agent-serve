"""Render the cost-vs-quality Pareto frontier strictly from the CSV.

Reads ``benchmarks/results/pareto_cost_quality.csv`` (never hardcodes
values): x = dollar cost per 1,000 episodes, y = task success rate with
bootstrap 95% CI error bars, dashed Pareto frontier through the
non-dominated policies, and a callout annotating ``agent_serve``'s cost
reduction and prompt-token savings vs ``always_frontier`` — both computed
from the CSV rows at render time.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CSV = REPO / "benchmarks" / "results" / "pareto_cost_quality.csv"
DEFAULT_OUT = REPO / "assets" / "cost_vs_quality_pareto.png"


def load_rows(csv_path: Path) -> list[dict[str, str]]:
    with csv_path.open(encoding="utf-8", newline="") as fh:
        rows = [row for row in csv.DictReader(fh) if row.get("policy")]
    if not rows:
        raise ValueError(f"no policy rows in {csv_path}")
    return rows


def pareto_frontier(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Non-dominated policies (min cost, max success), sorted by cost ascending."""
    points = [
        (float(row["cost_per_1k_episodes_usd"]), float(row["task_success_rate_pct"]), row)
        for row in rows
    ]
    frontier: list[tuple[float, float, dict[str, str]]] = []
    best_success = -1.0
    for cost, success, row in sorted(points, key=lambda item: item[0]):
        if success > best_success:
            frontier.append((cost, success, row))
            best_success = success
    return [row for _cost, _success, row in frontier]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plot cost-vs-quality Pareto frontier.")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = load_rows(args.csv)
    by_policy = {row["policy"]: row for row in rows}

    fig, ax = plt.subplots(figsize=(9, 6))
    for row in rows:
        x = float(row["cost_per_1k_episodes_usd"])
        y = float(row["task_success_rate_pct"])
        yerr = [
            [y - float(row["success_ci95_low"])],
            [float(row["success_ci95_high"]) - y],
        ]
        ax.errorbar(x, y, yerr=yerr, fmt="o", capsize=4, markersize=7)
        ax.annotate(row["policy"], (x, y), textcoords="offset points", xytext=(6, 6), fontsize=9)

    frontier = pareto_frontier(rows)
    if len(frontier) >= 2:
        ax.plot(
            [float(row["cost_per_1k_episodes_usd"]) for row in frontier],
            [float(row["task_success_rate_pct"]) for row in frontier],
            linestyle="--",
            color="gray",
            label="Pareto frontier",
        )

    if "agent_serve" in by_policy and "always_frontier" in by_policy:
        agent = by_policy["agent_serve"]
        frontier_row = by_policy["always_frontier"]
        agent_cost = float(agent["cost_per_1k_episodes_usd"])
        frontier_cost = float(frontier_row["cost_per_1k_episodes_usd"])
        cost_reduction = 100.0 * (1.0 - agent_cost / frontier_cost) if frontier_cost > 0 else 0.0
        token_savings = float(agent["prompt_tokens_saved_pct"]) - float(
            frontier_row["prompt_tokens_saved_pct"]
        )
        ax.annotate(
            f"agent_serve: -{cost_reduction:.1f}% cost, "
            f"-{token_savings:.1f}% prompt tokens\nvs always_frontier",
            xy=(agent_cost, float(agent["task_success_rate_pct"])),
            xytext=(14, -46),
            textcoords="offset points",
            fontsize=10,
            bbox={"boxstyle": "round,pad=0.4", "facecolor": "lightyellow", "edgecolor": "gray"},
            arrowprops={"arrowstyle": "->", "color": "gray"},
        )

    ax.set_xlabel("Dollar Cost per 1,000 Episodes (USD)")
    ax.set_ylabel("Task Success Rate (%)")
    ax.set_title("Cost vs Quality Pareto Frontier (95% CI error bars)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    fig.tight_layout()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.out, dpi=200)
    plt.close(fig)
    print(f"plot_pareto: {len(rows)} policies from {args.csv} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
