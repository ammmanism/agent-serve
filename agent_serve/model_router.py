"""Multi-model cost-quality router (v1.1): the dimension ABOVE cache affinity.

Stage 1 (model): pick the cheapest tier whose PREDICTED pass rate clears
``quality_bar``; when no tier does, fall back to the strongest tier and
increment the explicit ``ModelState.quality_floor_misses`` counter.

Stage 2 (backend): inside the chosen model's pool, run the existing
sticky-prefix policy — minimum ``agent_serve.score.score`` with prefix
credit, load weight 1.0 and prefix weight 4.0 (the sim's emphasis). There is
no second scorer: importing anything else is a CI failure by rule.

The decision is pure: no I/O, no clock, no hidden globals. All mutable state
(prefix indexes, inflight counts, the miss counter) lives in the ModelState
the caller owns, so the same inputs produce the same (model, backend) on
every call. Stage 1 optimizes $/quality; stage 2 optimizes tokens_skipped.
They compose because model choice is per-turn and cache affinity is
per-session.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agent_serve.prefix_index import PrefixIndex
from agent_serve.quality_predictor import QualityPredictor, TurnFeatures
from agent_serve.score import RouteCandidate, score

_LOAD_WEIGHT = 1.0
_PREFIX_WEIGHT = 4.0  # matches the sim's prefix emphasis (SimConfig.prefix_weight)


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """One registered model. Prices are data (docs/PRICES.md); the harness
    attaches the parsed dollar values, the router never hardcodes them."""

    model_id: str
    tier: str
    usd_per_1k_output: float
    tokens_per_second: float
    overhead_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class Turn:
    """One routing decision: who is asking, and the routing-time features."""

    session_id: str
    features: TurnFeatures


@dataclass
class ModelState:
    """Caller-owned routing state. Explicit, never a module global."""

    tier_order: tuple[str, ...]
    pools: Mapping[str, Sequence[str]]
    indexes: dict[str, PrefixIndex]
    inflight: dict[str, int]
    quality_floor_misses: int = 0

    def __post_init__(self) -> None:
        missing = [tier for tier in self.tier_order if tier not in self.pools]
        if missing:
            raise ValueError(f"pools missing tiers {missing}")
        if len(set(self.tier_order)) != len(self.tier_order):
            raise ValueError("tier_order must be unique and cheapest-first")
        backends = {b for pool in self.pools.values() for b in pool}
        for backend_id in backends:
            if backend_id not in self.indexes or backend_id not in self.inflight:
                raise ValueError(f"backend {backend_id} lacks an index or inflight entry")


class ModelRouter:
    """Two-stage cost-quality routing over a registered model set."""

    def __init__(self, models: Sequence[ModelSpec], predictor: QualityPredictor) -> None:
        tiers = [model.tier for model in models]
        if len(set(tiers)) != len(tiers):
            raise ValueError(f"duplicate tiers in the model set: {tiers}")
        self._tier_to_model = {model.tier: model for model in models}
        self._predictor = predictor

    def route(self, turn: Turn, state: ModelState, quality_bar: float) -> tuple[str, str]:
        """Return (model_id, backend_id) for this turn. Deterministic."""
        if not 0.0 <= quality_bar <= 1.0:
            raise ValueError(f"quality_bar must be in [0, 1], got {quality_bar}")
        probabilities = self._predictor.predict(turn.features)
        chosen_tier: str | None = None
        for tier in state.tier_order:
            if probabilities.get(tier, 0.0) >= quality_bar:
                chosen_tier = tier
                break
        if chosen_tier is None:
            # Quality floor miss: nothing predicted to clear the bar, so the
            # strongest tier answers. The counter is the OOD tripwire.
            chosen_tier = state.tier_order[-1]
            state.quality_floor_misses += 1
        backend_id = self.pick_backend(turn, state, chosen_tier)
        return self._tier_to_model[chosen_tier].model_id, backend_id

    def pick_backend(self, turn: Turn, state: ModelState, tier: str) -> str:
        """Stage 2 standalone: sticky-prefix inside one tier's pool via score()."""
        """Sticky-prefix inside the tier's pool via the single score()."""
        context_tokens = len(turn.features.token_ids)
        best: tuple[float, str] | None = None
        for backend_id in state.pools[tier]:
            hit = state.indexes[backend_id].lookup(backend_id, 0, turn.features.token_ids)
            candidate = RouteCandidate(
                instance_id=backend_id,
                inflight=state.inflight.get(backend_id, 0),
                prefix_match_tokens=int(hit) if hit is not None else 0,
                context_tokens=context_tokens,
            )
            ranked = (
                score(candidate, load_weight=_LOAD_WEIGHT, prefix_weight=_PREFIX_WEIGHT),
                backend_id,
            )
            if best is None or ranked < best:
                best = ranked
        assert best is not None  # __post_init__ guarantees a non-empty pool
        return best[1]
