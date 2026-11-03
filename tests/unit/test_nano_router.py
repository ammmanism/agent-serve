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


def test_externality_blowup_and_routed_cost_ordering() -> None:
    assert math.isinf(externality(10.0, 10.0))
    cost_x = routed_cost(4.0, 10.0, 9.0)
    cost_y = routed_cost(4.0, 10.0, 5.0)
    assert cost_x > cost_y


@pytest.mark.parametrize(
    ("filename", "max_lines"),
    [("nano_router.py", 200), ("nano_queue_externality.py", 120)],
)
def test_line_budget(filename: str, max_lines: int) -> None:
    text = (REPO / "nano" / filename).read_text(encoding="utf-8")
    assert text.count("\n") < max_lines, f"{filename} budget blown"
