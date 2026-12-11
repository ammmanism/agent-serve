"""Explainable two-tier escalation router (``small_fast`` vs ``frontier``).

The existing ``agent_serve.model_router`` picks a tier from a *trained*
quality predictor. This router is its signal-only sibling for deployments
where the only routing-time evidence is explicit: turn complexity, tool
schema count, a prior-turn tool/schema failure flag, and a
confidence/uncertainty trigger. Every decision carries its reasons, in
rule order, so an escalation can always be explained after the fact.
``decide`` is pure: same signals in, same decision out.
"""

from __future__ import annotations

from dataclasses import dataclass

SMALL_FAST = "small_fast"
FRONTIER = "frontier"


@dataclass(frozen=True, slots=True)
class RoutingSignals:
    """Per-turn evidence available before dispatch."""

    complexity_score: float  # 0..1, higher = harder turn
    tool_schema_count: int
    prior_failure: bool = False  # previous turn's tool/schema call failed
    uncertainty: float = 0.0  # 0..1 confidence/uncertainty trigger
    prompt_tokens: int = 0


@dataclass(frozen=True, slots=True)
class TierDecision:
    """Chosen tier plus the explainable reasons that produced it."""

    tier: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EpisodeCostBreakdown:
    """Per-episode cost/token accounting across all of its turns.

    ``compacted_tokens`` is the summed prompt length after compaction
    (before prefix-cache hits); ``effective_billed_tokens`` is the
    full-rate-equivalent input tokens actually billed (cached-prefix
    tokens weighted by the cached/full price ratio of their tier).
    """

    raw_prompt_tokens: int
    cached_prefix_tokens: int
    compacted_tokens: int
    effective_billed_tokens: float
    usd_cost: float
    output_tokens: int = 0
    turns: int = 0


class TieredRouter:
    """Escalate to ``frontier`` when any explicit trigger fires, else stay small."""

    def __init__(
        self,
        *,
        complexity_threshold: float = 0.65,
        uncertainty_threshold: float = 0.7,
        max_tool_schemas_small: int = 16,
    ) -> None:
        self.complexity_threshold = complexity_threshold
        self.uncertainty_threshold = uncertainty_threshold
        self.max_tool_schemas_small = max_tool_schemas_small

    def decide(self, signals: RoutingSignals) -> TierDecision:
        """Pure routing decision with ordered, explainable reasons."""
        reasons: list[str] = []
        if signals.prior_failure:
            reasons.append("prior_failure_retry")
        if signals.uncertainty >= self.uncertainty_threshold:
            reasons.append("uncertainty_trigger")
        if signals.complexity_score >= self.complexity_threshold:
            reasons.append("complexity_trigger")
        if signals.tool_schema_count > self.max_tool_schemas_small:
            reasons.append("tool_schema_count")
        if reasons:
            return TierDecision(tier=FRONTIER, reasons=tuple(reasons))
        return TierDecision(tier=SMALL_FAST, reasons=("within_small_envelope",))
