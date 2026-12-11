"""Pareto policy suite: compaction invariants, escalation, pricing, e2e timing."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agent_serve.policy.compactor import (
    HistoryBlock,
    compact_history,
    system_prefix_hash,
)
from agent_serve.policy.tiered_router import (
    FRONTIER,
    SMALL_FAST,
    RoutingSignals,
    TieredRouter,
)

REPO = Path(__file__).resolve().parents[1]


def _load_module(name: str, relative: str) -> Any:
    path = REPO / relative
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve cls.__module__ here
    spec.loader.exec_module(module)
    return module


# --- compaction invariants -------------------------------------------------------


def test_compaction_never_mutates_system_prefix() -> None:
    system = (1, 2, 3, 4, 5)
    tool_state = (9, 9)
    history = [
        HistoryBlock(kind="user", tokens=(10, 11)),
        HistoryBlock(kind="tool_output", tokens=(20,) * 50, superseded=True),
        HistoryBlock(kind="assistant", tokens=(12,)),
        HistoryBlock(kind="tool_output", tokens=(21,) * 40, superseded=True),
        HistoryBlock(kind="user", tokens=(13,)),
    ]
    result = compact_history(system, tool_state, history, window=1)
    assert result.tokens[: len(system)] == system  # immutable prefix, verbatim
    assert system_prefix_hash(result.tokens[: len(system)]) == system_prefix_hash(system)
    assert hashlib.sha256(
        ",".join(map(str, result.tokens[: len(system)])).encode()
    ).hexdigest() == system_prefix_hash(system)
    assert result.tokens[len(system) : len(system) + len(tool_state)] == tool_state
    # both superseded verbose tool outputs beyond the window are pruned
    assert result.compacted_history_tokens < result.original_history_tokens
    assert len(result.pruned_blocks) == 2
    assert len(result.kept_blocks) == 3


def test_pinned_facts_and_recent_blocks_survive() -> None:
    system = (1,)
    pinned = HistoryBlock(kind="tool_output", tokens=(7,) * 30, pinned=True, superseded=True)
    old_tool = HistoryBlock(kind="tool_output", tokens=(8,) * 30, superseded=True)
    recent_tool = HistoryBlock(kind="tool_output", tokens=(9,) * 30, superseded=True)
    history = [pinned, old_tool, HistoryBlock(kind="user", tokens=(1,)), recent_tool]
    result = compact_history(system, (), history, window=1)
    assert pinned in result.kept_blocks  # pinned facts always survive
    assert recent_tool in result.kept_blocks  # inside sliding window
    assert old_tool in result.pruned_blocks  # superseded + beyond window


def test_compacted_tokens_equal_prefix_plus_kept_history() -> None:
    system = (1, 2)
    tool_state = (3,)
    history = [HistoryBlock(kind="user", tokens=(4, 5))]
    result = compact_history(system, tool_state, history, window=4)
    assert result.tokens == (1, 2, 3, 4, 5)
    assert result.original_history_tokens == 2
    assert result.compacted_history_tokens == 2


# --- escalation triggers ------------------------------------------------------------


def test_escalation_on_prior_tool_failure() -> None:
    decision = TieredRouter().decide(
        RoutingSignals(complexity_score=0.1, tool_schema_count=2, prior_failure=True)
    )
    assert decision.tier == FRONTIER
    assert "prior_failure_retry" in decision.reasons


def test_escalation_on_uncertainty_and_complexity_and_tool_count() -> None:
    router = TieredRouter()
    d_uncertainty = router.decide(
        RoutingSignals(complexity_score=0.1, tool_schema_count=2, uncertainty=0.9)
    )
    assert d_uncertainty.tier == FRONTIER
    assert "uncertainty_trigger" in d_uncertainty.reasons

    d_complex = router.decide(RoutingSignals(complexity_score=0.95, tool_schema_count=2))
    assert d_complex.tier == FRONTIER
    assert "complexity_trigger" in d_complex.reasons

    d_tools = router.decide(RoutingSignals(complexity_score=0.1, tool_schema_count=40))
    assert d_tools.tier == FRONTIER
    assert "tool_schema_count" in d_tools.reasons


def test_small_fast_when_no_trigger_fires() -> None:
    decision = TieredRouter().decide(
        RoutingSignals(complexity_score=0.2, tool_schema_count=4, uncertainty=0.2)
    )
    assert decision.tier == SMALL_FAST
    assert decision.reasons == ("within_small_envelope",)
    # pure decision: same signals, same outcome, every call
    assert (
        TieredRouter().decide(
            RoutingSignals(complexity_score=0.2, tool_schema_count=4, uncertainty=0.2)
        )
        == decision
    )


# --- pricing math (hand-calculated fixtures) ------------------------------------------


def test_pricing_math_hand_calculated() -> None:
    harness = _load_module("pareto_eval", "benchmarks/pareto_eval.py")
    frontier = harness.TierPricing(
        input_per_1m=10.0,
        cached_input_per_1m=5.0,
        output_per_1m=30.0,
        overhead_ms=0.0,
        tokens_per_ms=1.0,
    )
    # (500 full * $10 + 500 cached * $5 + 200 out * $30) / 1e6 = 0.0135
    assert harness.turn_cost_usd(500, 500, 200, frontier) == pytest.approx(0.0135)
    # effective billed: 500 + 500 * (5/10) = 750 full-rate-equivalent tokens
    assert harness.effective_billed_tokens(500, 500, frontier) == pytest.approx(750.0)
    small = harness.TierPricing(1.0, 0.5, 4.0, 0.0, 1.0)
    assert harness.turn_cost_usd(1000, 0, 1000, small) == pytest.approx(0.005)
    assert harness.turn_cost_usd(0, 1000, 0, small) == pytest.approx(0.0005)


def test_generator_is_deterministic() -> None:
    harness = _load_module("pareto_eval", "benchmarks/pareto_eval.py")
    first = harness.generate_episodes(7, 5)
    second = harness.generate_episodes(7, 5)
    assert first == second
    assert {episode.category for episode in first} <= set(harness.CATEGORIES)
    assert all(episode.turns for episode in first)


# --- full eval + plot (timed) ------------------------------------------------------------


def test_full_eval_and_plot_under_ten_seconds(tmp_path: Path) -> None:
    harness = _load_module("pareto_eval", "benchmarks/pareto_eval.py")
    out_csv = tmp_path / "results" / "pareto_cost_quality.csv"
    start = time.monotonic()
    assert harness.main(["--episodes", "1000", "--out", str(out_csv)]) == 0
    plot = _load_module("plot_pareto", "scripts/plot_pareto.py")
    out_png = tmp_path / "assets" / "cost_vs_quality_pareto.png"
    assert plot.main(["--csv", str(out_csv), "--out", str(out_png)]) == 0
    elapsed = time.monotonic() - start
    assert elapsed < 10.0, f"eval+plot took {elapsed:.2f}s (budget 10s)"

    with out_csv.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [row["policy"] for row in rows] == [
        "always_frontier",
        "always_small",
        "naive_length_router",
        "prefix_only_router",
        "agent_serve",
    ]
    for row in rows:
        low = float(row["success_ci95_low"])
        high = float(row["success_ci95_high"])
        rate = float(row["task_success_rate_pct"])
        assert 0.0 <= low <= rate <= high <= 100.0
        assert float(row["cost_per_1k_episodes_usd"]) > 0.0
    assert out_png.is_file()
    assert out_png.stat().st_size > 1000
