"""Pure routing score (RFC 005).

score() is pure: no I/O, no globals, no hidden mutable state. The same inputs
produce the same score on every run, which is what makes the replay matrix
(corpus -> CSV) reproducible byte-for-byte.

Lower is better. A stale index entry scores +inf and is never routable.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RouteCandidate:
    """One routing candidate, fully described by immutable inputs.

    Attributes:
        instance_id: Stable instance identifier.
        inflight: Requests currently queued or running on the instance.
        prefix_match_tokens: Longest cached prefix the router believes exists.
        context_tokens: Prompt length in tokens for this request.
        stale: True when the exporter has invalidated the cached-prefix claim.
    """

    instance_id: str
    inflight: int
    prefix_match_tokens: int
    context_tokens: int
    stale: bool = False


def score(
    candidate: RouteCandidate,
    *,
    load_weight: float = 1.0,
    prefix_weight: float = 1.0,
) -> float:
    """Return the deterministic cost of routing to ``candidate``.

    ``load_weight * inflight - prefix_weight * hit_fraction``.

    The function is total: every finite input returns a finite float, and a
    stale candidate returns ``float("inf")`` so selection cannot pick it.
    """
    if candidate.stale:
        return float("inf")
    if candidate.context_tokens <= 0:
        hit_fraction = 0.0
    else:
        hit_fraction = candidate.prefix_match_tokens / candidate.context_tokens
    return load_weight * candidate.inflight - prefix_weight * hit_fraction
