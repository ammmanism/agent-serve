"""Contract tests for the multi-model cost-quality router (v1.1).

Committed RED before implementation (AGENTS.md rule 5). The contracts:

1. ``route`` is a pure function: same inputs -> same (model, backend), and it
   performs no I/O (open() patched to raise still routes).
2. Stage 1 picks the cheapest tier whose predicted pass rate clears the bar;
   when none does it falls back to the strongest model and increments the
   explicit ``quality_floor_misses`` counter on the passed-in state.
3. Stage 2 picks a backend inside the chosen model's pool with the SINGLE
   ``agent_serve.score.score`` (imported, not reimplemented) and prefers the
   backend holding the session's cached prefix.
"""

from __future__ import annotations

import builtins
from pathlib import Path

import pytest

from agent_serve.model_router import ModelState, ModelRouter, ModelSpec, Turn
from agent_serve.quality_predictor import TurnFeatures

REPO = Path(__file__).resolve().parents[1]

MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        model_id="Qwen/Qwen2.5-0.5B-Instruct",
        tier="cheap",
        usd_per_1k_output=0.02,
        tokens_per_second=3000.0,
        overhead_ms=2.0,
    ),
    ModelSpec(
        model_id="meta-llama/Llama-3.1-8B-Instruct",
        tier="mid",
        usd_per_1k_output=0.15,
        tokens_per_second=1200.0,
        overhead_ms=5.0,
    ),
    ModelSpec(
        model_id="gpt-4o-class",
        tier="strong",
        usd_per_1k_output=10.0,
        tokens_per_second=600.0,
        overhead_ms=120.0,
    ),
)
POOLS: dict[str, tuple[str, ...]] = {
    "cheap": ("cheap-0", "cheap-1"),
    "mid": ("mid-0",),
    "strong": ("strong-0",),
}
TIER_ORDER: tuple[str, ...] = ("cheap", "mid", "strong")


class StubPredictor:
    """Deterministic stand-in with the QualityPredictor interface."""

    def predict(self, features: TurnFeatures) -> dict[str, float]:
        return {"cheap": 0.4, "mid": 0.6, "strong": 0.9}


def features(
    turn_index: int = 0,
    workload: str = "linear",
    prev: float | None = None,
    tokens: tuple[int, ...] = (11, 22, 33),
) -> TurnFeatures:
    return TurnFeatures(
        token_ids=list(tokens),
        turn_index=turn_index,
        workload_type=workload,
        previous_signal=prev,
    )


def fresh_router() -> tuple[ModelRouter, ModelState]:
    from agent_serve.prefix_index import PrefixIndex

    state = ModelState(
        tier_order=TIER_ORDER,
        pools=POOLS,
        indexes={b: PrefixIndex() for backends in POOLS.values() for b in backends},
        inflight={b: 0 for backends in POOLS.values() for b in backends},
        quality_floor_misses=0,
    )
    return ModelRouter(MODELS, StubPredictor()), state


# ---- stage 1: model choice by predicted quality ----


def test_bar_zero_routes_cheapest_tier() -> None:
    router, state = fresh_router()
    model_id, _ = router.route(Turn("s", features()), state, quality_bar=0.0)
    assert model_id == "Qwen/Qwen2.5-0.5B-Instruct"
    assert state.quality_floor_misses == 0


def test_bar_picks_cheapest_tier_that_clears_it() -> None:
    router, state = fresh_router()
    model_id, _ = router.route(Turn("s", features()), state, quality_bar=0.5)
    assert model_id == "meta-llama/Llama-3.1-8B-Instruct"


def test_no_model_clears_bar_falls_back_and_counts() -> None:
    router, state = fresh_router()
    model_id, _ = router.route(Turn("s", features()), state, quality_bar=0.95)
    assert model_id == "gpt-4o-class"
    assert state.quality_floor_misses == 1
    router.route(Turn("s", features()), state, quality_bar=0.95)
    assert state.quality_floor_misses == 2


def test_quality_bar_bounds_are_enforced() -> None:
    router, state = fresh_router()
    with pytest.raises(ValueError):
        router.route(Turn("s", features()), state, quality_bar=-0.1)
    with pytest.raises(ValueError):
        router.route(Turn("s", features()), state, quality_bar=1.1)


# ---- purity ----


def test_route_is_deterministic() -> None:
    router_a, state_a = fresh_router()
    router_b, state_b = fresh_router()
    turn = Turn("s", features(turn_index=3, prev=1.0))
    assert router_a.route(turn, state_a, 0.7) == router_b.route(turn, state_b, 0.7)


def test_route_performs_no_io(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_open(*args: object, **kwargs: object) -> object:
        raise AssertionError("route() must not touch the filesystem")

    monkeypatch.setattr(builtins, "open", _no_open)
    router, state = fresh_router()
    router.route(Turn("s", features()), state, quality_bar=0.7)


# ---- stage 2: sticky-prefix backend choice inside the model pool ----


def test_stage2_reuses_the_single_score_source() -> None:
    source = (REPO / "agent_serve" / "model_router.py").read_text(encoding="utf-8")
    assert "from agent_serve.score import" in source, (
        "stage 2 must reuse agent_serve.score.score; a second scorer is a CI failure"
    )


def test_stage2_prefers_the_backend_holding_the_prefix() -> None:
    router, state = fresh_router()
    tokens = [7, 7, 7, 7, 7]
    state.indexes["cheap-1"].insert("cheap-1", 0, tokens, len(tokens))
    _, backend = router.route(Turn("s", features(tokens=tuple(tokens))), state, 0.0)
    assert backend == "cheap-1"


def test_stage2_is_sticky_for_a_repeated_session() -> None:
    router, state = fresh_router()
    _, first = router.route(Turn("s", features()), state, 0.0)
    state.inflight[first] = 0
    _, second = router.route(Turn("s", features()), state, 0.0)
    assert second == first
