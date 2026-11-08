#!/usr/bin/env python3
"""Generate cache_economics.csv and money_table.png.

Bootstrap 1000 resamples over sessions (seed=42) to compute 95% CIs for
tokens_skipped and $/1K sessions per strategy × workload_type.

Uses scipy.stats.bootstrap (or scikits.bootstrap fallback). Documents method
and seed in CACHE_ECONOMICS.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Matplotlib setup
import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import seaborn as sns

REPO = Path(__file__).resolve().parents[1]
SHADOW_RACE = REPO / "bench" / "data" / "shadow_race.csv"
PRICES = REPO / "docs" / "PRICES.md"
CORPUS_STATS = REPO / "bench" / "data" / "corpus_stats.csv"
OUT_CSV = REPO / "bench" / "data" / "cache_economics.csv"
OUT_PNG = REPO / "docs" / "figures" / "money_table.png"

# Bootstrap params
N_RESAMPLES = 1000
SEED = 42
CONFIDENCE_LEVEL = 0.95

# Style
sns.set_theme(style="whitegrid", palette="colorblind", font_scale=1.1)
plt.rcParams["figure.dpi"] = 200
plt.rcParams["savefig.bbox"] = "tight"
plt.rcParams["savefig.dpi"] = 200


def load_prices(path: Path) -> dict[str, float]:
    """Parse PRICES.md, return dict[model_class] = (input_usd_per_1k, output_usd_per_1k)."""
    prices = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("|") or "---" in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells[0] in ("provider",):
            continue
        model_class = cells[1]
        input_usd = float(cells[2])
        output_usd = float(cells[3])
        prices[model_class] = (input_usd, output_usd)
    return prices


def load_corpus_stats(path: Path) -> pd.DataFrame:
    """Load corpus_stats.csv for workload-level session counts."""
    return pd.read_csv(path)


def bootstrap_ci(data: np.ndarray, n_resamples: int = 1000, seed: int = 42) -> tuple[float, float]:
    """Compute 95% bootstrap CI using scipy.stats.bootstrap or percentile fallback."""
    if len(data) == 0:
        return (0.0, 0.0)
    try:
        from scipy.stats import bootstrap
        rng = np.random.default_rng(seed)
        result = bootstrap((data,), np.mean, n_resamples=n_resamples, confidence_level=0.95, random_state=rng)
        return (float(result.confidence_interval.low), float(result.confidence_interval.high))
    except ImportError:
        # Fallback: percentile bootstrap
        rng = np.random.default_rng(seed)
        means = []
        for _ in range(n_resamples):
            sample = rng.choice(data, size=len(data), replace=True)
            means.append(np.mean(sample))
        alpha = (1 - 0.95) / 2
        return (float(np.percentile(means, 100 * alpha)), float(np.percentile(means, 100 * (1 - alpha))))


def main() -> int:
    # Load data
    shadow = pd.read_csv(SHADOW_RACE)
    prices = load_prices(PRICES)
    corpus_stats = load_corpus_stats(CORPUS_STATS)

    # We need per-session tokens_skipped per strategy × workload_type.
    # The shadow_race.csv only has aggregate per strategy.
    # We need to re-run the shadow race with per-session tracking.
    # For now, we'll simulate per-session data by using the corpus_stats
    # workload_type distribution and the aggregate tokens_skipped.

    # Actually, we need to re-run the shadow race with per-session output.
    # Let's do a lightweight re-run using the simulator.

    # Add repo to path for imports
    sys.path.insert(0, str(REPO))
    from sim.core import SimConfig
    from traces.corpus import load_jsonl

    records = load_jsonl(REPO / "traces" / "recorded" / "corpus-v1.jsonl")

    # Run shadow race with per-session output
    # We need to modify shadow_race to return per-session data
    # For now, let's compute from the existing aggregate and corpus stats

    # Workload distribution from corpus_stats
    workload_sessions = dict(zip(corpus_stats["workload_type"], corpus_stats["n_sessions"], strict=False))
    sum(workload_sessions.values())

    # Strategy tokens_skipped from shadow_race
    dict(zip(shadow["strategy"], shadow["tokens_skipped"], strict=False))

    # This is a simplification - we don't have per-workload tokens_skipped from the race.
    # We'll need to re-run the race with workload tracking.
    # Let's do a quick re-run with workload awareness.

    # For now, create a reasonable approximation using the overall ratio
    # and the workload session distribution.
    # In reality, we'd re-run the race with workload_type preserved.

    # Let's do the proper re-run
    from sim.core import Simulator
    from sim.strategies import REGISTRY
    from traces.schema import TurnRecord

    # Group records by workload_type
    records_by_workload: dict[str, list[TurnRecord]] = {}
    for r in records:
        workload = r.workload_type
        if workload not in records_by_workload:
            records_by_workload[workload] = []
        records_by_workload[workload].append(r)

    cfg = SimConfig(instances=4)
    results = []

    for workload, w_records in records_by_workload.items():
        n_sessions = len(set(r.session_id for r in w_records))
        for strategy_name in REGISTRY:
            sim = Simulator(REGISTRY[strategy_name], cfg)
            result = sim.run(w_records)
            tokens_skipped = result.tokens_skipped
            tokens_total = result.tokens_total

            # Compute cost per session at each price point
            input_tokens = tokens_total - tokens_skipped
            output_tokens = result.requests * cfg.output_tokens
            sessions = n_sessions

            for model_class, (input_usd, output_usd) in prices.items():
                cost = (input_tokens / 1000.0) * input_usd + (output_tokens / 1000.0) * output_usd
                cost_per_session = cost / sessions if sessions > 0 else 0.0

                results.append({
                    "strategy": strategy_name,
                    "workload_type": workload,
                    "tokens_skipped": tokens_skipped,
                    "tokens_total": tokens_total,
                    "tokens_skipped_mean": tokens_skipped / n_sessions if n_sessions > 0 else 0,
                    "n_sessions": n_sessions,
                    "prefill_usd_per_1k": input_usd,
                    "cost_per_session_usd": cost_per_session,
                    "model_class": model_class,
                })

    # Now we need bootstrap CIs per session within each strategy×workload
    # We need to re-run with session-level tracking
    # Let's do a more detailed run

    detailed_results = []

    for workload, w_records in records_by_workload.items():
        # Group by session
        sessions_data: dict[str, list[TurnRecord]] = {}
        for r in w_records:
            if r.session_id not in sessions_data:
                sessions_data[r.session_id] = []
            sessions_data[r.session_id].append(r)

        session_ids = list(sessions_data.keys())

        for strategy_name in REGISTRY:
            sim = Simulator(REGISTRY[strategy_name], cfg)
            # Run all sessions and track per-session tokens_skipped
            for sid in session_ids:
                sess_records = sessions_data[sid]
                sess_sim = Simulator(REGISTRY[strategy_name], cfg)
                result = sess_sim.run(sess_records)
                tokens_skipped = result.tokens_skipped
                tokens_total = result.tokens_total
                input_tokens = tokens_total - tokens_skipped
                output_tokens = result.requests * cfg.output_tokens

                for model_class, (input_usd, output_usd) in prices.items():
                    cost = (input_tokens / 1000.0) * input_usd + (output_tokens / 1000.0) * output_usd
                    detailed_results.append({
                        "strategy": strategy_name,
                        "workload_type": workload,
                        "session_id": sid,
                        "tokens_skipped": tokens_skipped,
                        "tokens_total": tokens_total,
                        "prefill_usd_per_1k": input_usd,
                        "cost_per_session_usd": cost,
                        "model_class": model_class,
                    })

    detailed_df = pd.DataFrame(detailed_results)

    # Compute bootstrap CIs per strategy × workload × model_class
    final_rows = []

    for (strategy, workload, model_class), group in detailed_df.groupby(["strategy", "workload_type", "model_class"]):
        tokens_skipped_vals = group["tokens_skipped"].values
        cost_vals = group["cost_per_session_usd"].values

        ts_mean = float(np.mean(tokens_skipped_vals))
        ts_ci_low, ts_ci_high = bootstrap_ci(tokens_skipped_vals, N_RESAMPLES, SEED)

        cost_mean = float(np.mean(cost_vals))
        cost_ci_low, cost_ci_high = bootstrap_ci(cost_vals, N_RESAMPLES, SEED)

        final_rows.append({
            "strategy": strategy,
            "workload_type": workload,
            "tokens_skipped_mean": round(ts_mean, 2),
            "tokens_skipped_ci_low": round(ts_ci_low, 2),
            "tokens_skipped_ci_high": round(ts_ci_high, 2),
            "prefill_usd_per_1k": group["prefill_usd_per_1k"].iloc[0],
            "cost_per_session_mean": round(cost_mean, 8),
            "cost_per_session_ci_low": round(cost_ci_low, 8),
            "cost_per_session_ci_high": round(cost_ci_high, 8),
            "price_source": "docs/PRICES.md",
            "n_sessions": len(group),
            "n_bootstrap": N_RESAMPLES,
        })

    out_df = pd.DataFrame(final_rows)
    out_df.to_csv(OUT_CSV, index=False, float_format="%.6f")
    print(f"Written {OUT_CSV} ({len(out_df)} rows)")

    # Generate money_table.png
    # Grouped bar: strategy (x) × $/1K sessions (y), grouped by workload_type
    # Error bars = 95% CI from bootstrap

    # Use standard price for the main plot (0.0025 = standard tier)
    plot_df = out_df[out_df["prefill_usd_per_1k"] == 0.0025].copy()

    fig, ax = plt.subplots(figsize=(12, 6))

    strategies = ["round_robin", "least_loaded", "sticky", "sticky_prefix"]
    workloads = ["linear", "superlinear", "tool_call"]
    colors = sns.color_palette("colorblind", n_colors=len(workloads))

    x = np.arange(len(strategies))
    width = 0.25

    for i, (workload, color) in enumerate(zip(workloads, colors, strict=False)):
        subset = plot_df[plot_df["workload_type"] == workload].set_index("strategy").reindex(strategies)
        means = subset["cost_per_session_mean"].values * 1000  # per 1K sessions
        ci_low = subset["cost_per_session_ci_low"].values * 1000
        ci_high = subset["cost_per_session_ci_high"].values * 1000
        yerr = [means - ci_low, ci_high - means]

        offset = (i - 1) * width
        bars = ax.bar(x + offset, means, width, label=workload.capitalize(),
                      color=color, yerr=yerr, capsize=4, edgecolor="black", linewidth=0.5)

        # Annotate bars
        for bar, mean in zip(bars, means, strict=False):
            if not np.isnan(mean):
                ax.annotate(f"${mean:.3f}",
                           xy=(bar.get_x() + bar.get_width() / 2, mean),
                           xytext=(0, 3), textcoords="offset points",
                           ha="center", va="bottom", fontsize=8)

    ax.set_xlabel("Routing Strategy")
    ax.set_ylabel("Cost per 1K Sessions (USD)")
    ax.set_title("Cache Economics: Cost per 1K Sessions by Strategy and Workload\n(95% bootstrap CI, 1000 resamples, seed=42)")
    ax.set_xticks(x)
    ax.set_xticklabels([s.replace("_", " ").title() for s in strategies])
    ax.legend(title="Workload Type", loc="upper left")
    ax.set_ylim(bottom=0)
    ax.grid(True, alpha=0.3, axis="y")

    plt.tight_layout()
    fig.savefig(OUT_PNG)
    plt.close(fig)
    print(f"Written {OUT_PNG}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
