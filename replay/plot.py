"""Tokens-skipped divergence chart (RFC 006).

One line per strategy, same traffic, cumulative tokens skipped over virtual
time. Output is the README's second asset after the demo GIF.

    uv run python -m replay.plot
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402

from sim.shadow import ShadowResult, shadow_race  # noqa: E402
from traces.corpus import load_jsonl  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
DEFAULT_OUT = REPO / "docs" / "assets" / "shadow_race_tokens.png"


def plot_timelines(results: Sequence[ShadowResult], out_path: Path) -> None:
    """Render cumulative tokens skipped per strategy on one figure."""
    fig, ax = plt.subplots(figsize=(10, 5))
    for result in results:
        xs = [timestamp for timestamp, _ in result.timeline]
        ys = [skipped for _, skipped in result.timeline]
        ax.step(xs, ys, where="post", label=result.strategy, linewidth=1.6)
    ax.set_xlabel("virtual time (s)")
    ax.set_ylabel("cumulative tokens skipped")
    ax.set_title("Shadow race on corpus-v1: cache reuse over identical traffic")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper left", frameon=False)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plot shadow-race divergence.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    results = shadow_race(load_jsonl(args.corpus))
    plot_timelines(results, args.out)
    print(f"plot: {len(results)} strategies -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
