"""Behavior pin for the nano layer (RFC 001): red before nano/ exists.

Covers the four gates that matter: cross-run determinism, the CHBL bound
under the demo's skew, purity of score(), and the externality ordering that
motivates the separate file. Line budgets are enforced here too, so a budget
violation is a red unit test, not a review comment.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from nano.nano_queue_externality import externality, routed_cost
from nano.nano_router import ConsistentHashRing, ScorerState, score

REPO = Path(__file__).resolve().parents[2]

NODES = ["a", "b", "c", "d"]
HOT_WEIGHT = 0.08
COLD_WEIGHT = 0.005
# Deterministic RNG: a reviewer rerunning the demo must see identical draws.
DEMO_SEED = 0


def _skewed_requests() -> list[str]:
    import random

    sessions = [f"session-{index}" for index in range(50)]
    weights = [HOT_WEIGHT] * 10 + [COLD_WEIGHT] * 40
    rng = random.Random(DEMO_SEED)
    return rng.choices(sessions, weights, k=500)


def test_chbl_bound_holds_under_demo_skew() -> None:
    ring = ConsistentHashRing(NODES)
    load: dict[str, int] = dict.fromkeys(NODES, 0)
    for session in _skewed_requests():
        current = ring.assign(session, load)
        assert load[current] > 0
    bound = math.ceil(500 / len(NODES)) * 1.25
    assert max(load.values()) <= bound


def test_assign_is_deterministic_across_runs() -> None:
    first = ConsistentHashRing(NODES).assign("session-3", dict.fromkeys(NODES, 0))
    second = ConsistentHashRing(NODES).assign("session-3", dict.fromkeys(NODES, 0))
    assert first == second


def test_score_is_pure_and_penalizes_queue_depth() -> None:
    state = ScorerState(cache_hit_tokens=100, queue_depth=4, kv_pressure=0.5)
    assert score(state) == score(state)
    assert score(state) > score(state, beta=2.0)
    assert score(state, beta=0.0) == pytest.approx(100 - 25.0)


def test_nonzero_start_is_not_rebalanced_by_hashing() -> None:
    """Pins the documented limitation: CHBL holds the bound from a zero-load
    start only; a pre-skewed map is the caller's state and no hash scheme
    can unwrap an existing sticky session without rebinding. Measured here
    so the limitation is a pinned fact, not a docstring promise."""
    ring = ConsistentHashRing(NODES)
    load = {"a": 400, "b": 0, "c": 0, "d": 0}
    for index in range(100):
        ring.assign(f"session-{index}", load)
    assert load["a"] == 400
    assert max(load.values()) > math.ceil(500 / len(NODES)) * 1.25


def test_routed_cost_flips_with_request_length() -> None:
    """The externality claim: which backend wins depends on request length.

    X = quietly-loaded slow engine (mu=12, lam=5), Y = deep fast engine
    (mu=100, lam=90). Naive backlog routing always picks X; a long request
    pays per unit of service demand and Y's rate wins despite its depth.
    """
    assert math.isinf(externality(10.0, 10.0))
    short_x = routed_cost(0.2, 12.0, 5.0)
    short_y = routed_cost(0.2, 100.0, 90.0)
    assert short_x < short_y  # short requests: X's low backlog wins
    long_x = routed_cost(4.0, 12.0, 5.0)
    long_y = routed_cost(4.0, 100.0, 90.0)
    assert long_x > long_y  # long requests: Y's service rate wins


def _budget_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "nano_budgets", REPO / "scripts" / "nano_budgets.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


BUDGETS = [
    ("nano_router.py", 200),
    ("nano_queue_externality.py", 120),
]


@pytest.mark.parametrize(("filename", "budget_literal"), BUDGETS)
def test_line_budget_matches_single_source(filename: str, budget_literal: int) -> None:
    """Budget used here equals scripts/nano_budgets.py (no divergent literals)."""
    budgets = _budget_module()
    assert budgets.max_for(filename) == budget_literal
    text = (REPO / "nano" / filename).read_text(encoding="utf-8")
    assert text.count("\n") < budgets.max_for(filename), f"{filename} budget blown"
