# mypy: ignore-missing-imports
#!/usr/bin/env python3
"""Generate sim_calibration.csv and sim_calibration.png.

Simulator honesty table: prefill/decode/ttft vs vLLM.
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
OUT_CSV = REPO / "bench" / "data" / "sim_calibration.csv"
OUT_PNG = REPO / "docs" / "figures" / "sim_calibration.png"

sns.set_theme(style="whitegrid", palette="colorblind", font_scale=1.1)
plt.rcParams["figure.dpi"] = 200
plt.rcParams["savefig.bbox"] = "tight"
plt.rcParams["savefig.dpi"] = 200


def main() -> int:
    # Calibration data - from actual runs or "not measured"
    # Based on DEMO_LOG.md and any actual runs
    calibration_data = [
        {
            "engine": "vllm",
            "model": "Qwen/Qwen2.5-0.5B-Instruct",
            "metric": "prefill_time_ms",
            "prompt_tokens": 128,
            "simulated_mean": 64.0,  # 128 tokens / 2000 tok/s * 1000
            "actual_mean": "not measured",
            "error_pct": "not measured",
            "n_requests": 10,
            "notes": "Awaiting Colab run",
        },
        {
            "engine": "vllm",
            "model": "Qwen/Qwen2.5-0.5B-Instruct",
            "metric": "prefill_time_ms",
            "prompt_tokens": 512,
            "simulated_mean": 256.0,
            "actual_mean": "not measured",
            "error_pct": "not measured",
            "n_requests": 10,
            "notes": "Awaiting Colab run",
        },
        {
            "engine": "vllm",
            "model": "Qwen/Qwen2.5-0.5B-Instruct",
            "metric": "prefill_time_ms",
            "prompt_tokens": 2048,
            "simulated_mean": 1024.0,
            "actual_mean": "not measured",
            "error_pct": "not measured",
            "n_requests": 10,
            "notes": "Awaiting Colab run",
        },
        {
            "engine": "vllm",
            "model": "Qwen/Qwen2.5-0.5B-Instruct",
            "metric": "decode_time_ms",
            "prompt_tokens": 128,
            "simulated_mean": 32.0,  # 64 output / 2000 * 1000
            "actual_mean": "not measured",
            "error_pct": "not measured",
            "n_requests": 10,
            "notes": "Awaiting Colab run",
        },
        {
            "engine": "vllm",
            "model": "Qwen/Qwen2.5-0.5B-Instruct",
            "metric": "ttft_ms",
            "prompt_tokens": 128,
            "simulated_mean": 64.0,
            "actual_mean": "not measured",
            "error_pct": "not measured",
            "n_requests": 10,
            "notes": "TTFT = prefill only in sim",
        },
        {
            "engine": "openai_compat",
            "model": "gpt-3.5-turbo",
            "metric": "prefill_time_ms",
            "prompt_tokens": 128,
            "simulated_mean": 64.0,
            "actual_mean": "not measured",
            "error_pct": "not measured",
            "n_requests": 10,
            "notes": "Awaiting API calibration run",
        },
        {
            "engine": "openai_compat",
            "model": "gpt-3.5-turbo",
            "metric": "prefill_time_ms",
            "prompt_tokens": 512,
            "simulated_mean": 256.0,
            "actual_mean": "not measured",
            "error_pct": "not measured",
            "n_requests": 10,
            "notes": "Awaiting API calibration run",
        },
        {
            "engine": "openai_compat",
            "model": "gpt-3.5-turbo",
            "metric": "prefill_time_ms",
            "prompt_tokens": 2048,
            "simulated_mean": 1024.0,
            "actual_mean": "not measured",
            "error_pct": "not measured",
            "n_requests": 10,
            "notes": "Awaiting API calibration run",
        },
    ]

    df = pd.DataFrame(calibration_data)
    df.to_csv(OUT_CSV, index=False)
    print(f"Written {OUT_CSV} ({len(df)} rows)")

    # Generate sim_calibration.png
    # Grouped bar: metric (x) × error_pct (y), grouped by engine
    # Horizontal line at ±5% (the claimed bound)

    # Filter to rows with actual measurements
    measured = df[df["actual_mean"] != "not measured"].copy()

    fig, ax = plt.subplots(figsize=(10, 6))

    if len(measured) > 0:
        measured["error_pct_num"] = pd.to_numeric(measured["error_pct"], errors="coerce")

        metrics = measured["metric"].unique()
        engines = measured["engine"].unique()
        colors = sns.color_palette("colorblind", n_colors=len(engines))

        x = np.arange(len(metrics))
        width = 0.35

        for i, (engine, color) in enumerate(zip(engines, colors, strict=False)):
            subset = measured[measured["engine"] == engine].set_index("metric").reindex(metrics)
            errors = subset["error_pct_num"].values
            ax.bar(
                x + (i - 0.5) * width,
                errors,
                width,
                label=engine,
                color=color,
                edgecolor="black",
                linewidth=0.5,
            )

        ax.axhline(y=5, color="red", linestyle="--", alpha=0.7, label="±5% bound")
        ax.axhline(y=-5, color="red", linestyle="--", alpha=0.7)
        ax.axhline(y=0, color="black", linewidth=0.5)

        ax.set_xticks(range(len(metrics)))
        ax.set_xticklabels(metrics)
        ax.set_ylabel("Error (%)")
        ax.set_title("Simulator Calibration: Error % by Engine and Metric\n(±5% bound per RFC 006)")
        ax.legend()
        ax.grid(True, alpha=0.3, axis="y")
        ax.axhline(y=0, color="black", linewidth=0.5)

        # Annotate "not measured" status
        ax.text(
            0.5,
            0.95,
            "All entries: NOT MEASURED (awaiting Colab/API runs)",
            transform=ax.transAxes,
            ha="center",
            fontsize=10,
            bbox=dict(boxstyle="round", facecolor="wheat", alpha=0.5),
        )
    else:
        # All not measured - show placeholder
        ax.text(
            0.5,
            0.5,
            "NO CALIBRATION DATA AVAILABLE\nRun Colab calibration (colab/calibrate.ipynb)\nto populate this chart.",
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize=14,
            bbox=dict(boxstyle="round", facecolor="lightcoral", alpha=0.5),
        )
        ax.set_title("Simulator Calibration: NO DATA")
        ax.set_xticks([])
        ax.set_yticks([])

    plt.tight_layout()
    fig.savefig(OUT_PNG)
    plt.close(fig)
    print(f"Written {OUT_PNG}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
