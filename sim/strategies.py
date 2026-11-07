"""Thin strategy wrappers (RFC 006).

Every function has the shape ``fn(state, request) -> backend_id``. There is no
scoring logic here: ``_choose`` builds a frozen ``RouteCandidate`` and calls
``agent_serve.score.score`` — the single source of truth. Duplicate ``score``
definitions fail CI (`grep -rn "^def score" agent_serve/ sim/`).
"""

from __future__ import annotations

from agent_serve.score import RouteCandidate, score
from sim.core import Request, SimState, StrategyFn


def _choose(state: SimState, request: Request, *, use_prefix: bool) -> str:
    candidates: list[tuple[float, str]] = []
    for backend_id in sorted(state.backends):
        backend = state.backends[backend_id]
        hit = backend.index.lookup(backend_id, backend.generation, request.token_ids)
        # Measure reuse even for load-only strategies: ignoring affinity when
        # routing does not make the cache hit disappear, it makes it accidental.
        hit_tokens = int(hit) if hit is not None else 0
        candidate = RouteCandidate(
            instance_id=backend_id,
            inflight=backend.inflight,
            prefix_match_tokens=hit_tokens if use_prefix else 0,
            context_tokens=len(request.token_ids),
        )
        candidates.append(
            (
                score(
                    candidate,
                    load_weight=state.config.load_weight,
                    prefix_weight=state.config.prefix_weight,
                ),
                backend_id,
            )
        )
    return min(candidates)[1]


def round_robin(state: SimState, request: Request) -> str:
    """Next instance in sorted order; affinity is accidental."""
    ids = sorted(state.backends)
    backend_id = ids[state.round_robin_cursor % len(ids)]
    state.round_robin_cursor += 1
    return backend_id


def least_loaded(state: SimState, request: Request) -> str:
    """Minimum score with zero prefix credit; ties break on instance id."""
    return _choose(state, request, use_prefix=False)


def sticky(state: SimState, request: Request) -> str:
    """Pin the whole session to one instance on its first turn."""
    if request.session_id not in state.session_pin:
        ids = sorted(state.backends)
        state.session_pin[request.session_id] = ids[
            state.round_robin_cursor % len(ids)
        ]
        state.round_robin_cursor += 1
    return state.session_pin[request.session_id]


def sticky_prefix(state: SimState, request: Request) -> str:
    """Minimum score with prefix credit; may migrate under load."""
    return _choose(state, request, use_prefix=True)


REGISTRY: dict[str, StrategyFn] = {}


def register(name: str, fn: StrategyFn) -> StrategyFn:
    """Register a strategy by name; returns the function for decorator use."""
    REGISTRY[name] = fn
    return fn


register("round_robin", round_robin)
register("least_loaded", least_loaded)
register("sticky", sticky)
register("sticky_prefix", sticky_prefix)

__all__ = [
    "REGISTRY",
    "least_loaded",
    "register",
    "round_robin",
    "sticky",
    "sticky_prefix",
]
