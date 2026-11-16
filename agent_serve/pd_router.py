"""PD-disaggregation router (v1.2): transfer-cost-aware routing across prefill/decode pools.

Prefill is compute-bound; decode is memory-bandwidth-bound. PD disaggregation
separates them but introduces KV transfer costs that scale linearly with context.
This router models the crossover explicitly.

Profiles (docs/PD_PROFILES.md):
- nvlink-25g: 25 Gbps, 5 us latency (NVLink / NVSwitch)
- pcie-5g:  5 Gbps, 20 us latency (PCIe Gen5 x16)

Append-prefill insight (PPD): Turn 2+ with cached tokens uses append-prefill
which is ~2% as disruptive as full prefill, cutting Turn 2+ TTFT by ~68%.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# Token size: 2 bytes (fp16/bf16 KV). 1 token = 2 bytes per layer.
# For transfer we assume full KV (K+V) across all layers.
# But for simplicity and to match PPD's model, we use bytes per token = 4 KB
# (this is the effective per-token transfer size including metadata).
_BYTES_PER_TOKEN = 4096  # 4 KB per token (K+V, compressed)


@dataclass(frozen=True, slots=True)
class BandwidthProfile:
    """Network profile for KV transfer. Passed in, never global."""

    name: str
    bandwidth_gbps: float
    latency_us: float


@dataclass(frozen=True, slots=True)
class PoolSpec:
    """One pool in the PD system."""

    pool_id: str
    kind: Literal["prefill", "decode"]
    tokens_per_second: float
    overhead_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class Turn:
    """One routing decision input."""

    session_id: str
    turn_index: int
    context_tokens: int
    cached_tokens: int = 0


@dataclass
class PDState:
    """Caller-owned mutable routing state."""

    inflight: dict[str, int]
    prefix_tokens: dict[str, int]  # per decode node: cached prefix tokens


class PDRouter:
    """Transfer-cost-aware PD router. Pure function: route(turn, state, slo) -> (pool, node)."""

    def __init__(
        self,
        pools: tuple[PoolSpec, ...],
        profiles: tuple[BandwidthProfile, ...],
    ) -> None:
        self._pools = {p.pool_id: p for p in pools}
        self._prefill_pools = [p for p in pools if p.kind == "prefill"]
        self._decode_pools = [p for p in pools if p.kind == "decode"]
        self._profiles = {p.name: p for p in profiles}

        if not self._prefill_pools:
            raise ValueError("At least one prefill pool required")
        if not self._decode_pools:
            raise ValueError("At least one decode pool required")

    # ---- Cost model ----

    def transfer_cost(self, context_tokens: int, profile: BandwidthProfile) -> float:
        """Transfer cost in ms: linear in context, inverse in bandwidth.

        transfer_ms = (latency_us / 1000) + (context_tokens * _BYTES_PER_TOKEN
                    * 8) / (bandwidth_gbps * 1e9)
        """
        bytes_to_transfer = context_tokens * _BYTES_PER_TOKEN
        # bits / (Gbps * 1e9) = seconds; *1000 = ms
        transfer_ms = (bytes_to_transfer * 8) / (profile.bandwidth_gbps * 1e6)
        # Add latency
        transfer_ms += profile.latency_us / 1000.0
        return transfer_ms

    def prefill_time(self, tokens: int, pool: PoolSpec) -> float:
        """Full prefill time in ms."""
        return pool.overhead_ms + (tokens / pool.tokens_per_second) * 1000.0

    def append_prefill_time(self, new_tokens: int, pool: PoolSpec) -> float:
        """Append-prefill time in ms. PPD: ~2% overhead vs full prefill of new tokens only."""
        # Full prefill of just the new tokens
        base = self.prefill_time(new_tokens, pool)
        # 2% overhead for append (PPD measurement)
        return base * 1.02

    def append_prefill_savings(
        self, cached_tokens: int, new_tokens: int, profile: BandwidthProfile
    ) -> float:
        """Savings in ms: full_prefill(cached+new) - append_prefill(new).

        Note: profile is accepted for API compatibility; savings is compute-side only.
        """
        # Use prefill pool for the time calculation
        prefill_pool = self._prefill_pools[0]
        full = self.prefill_time(cached_tokens + new_tokens, prefill_pool)
        append = self.append_prefill_time(new_tokens, prefill_pool)
        return full - append

    def decode_time(self, tokens: int, pool: PoolSpec) -> float:
        """Decode time in ms (generate all output tokens)."""
        # Assume 64 output tokens per turn (SimConfig.OUTPUT_TOKENS)
        OUTPUT_TOKENS = 64
        return pool.overhead_ms + (tokens + OUTPUT_TOKENS) / pool.tokens_per_second * 1000.0

    # ---- Routing ----

    def route(
        self,
        turn: Turn,
        state: PDState,
        slo_ms: float,
        profile: BandwidthProfile | None = None,
    ) -> tuple[str, str]:
        """Return (pool_kind, node_id) for this turn.

        turn == 0: prefill pool.
        turn >= 1 and cached >= 0.8*context: local decode (append-prefill).
        else: min(prefill re-prefill, remote decode + transfer) under SLO.
        """
        if profile is None:
            profile = next(iter(self._profiles.values()))

        if turn.turn_index == 0:
            # Turn 0 always goes to prefill
            node = self._pick_least_loaded(self._prefill_pools, state)
            return "prefill", node

        cached_frac = turn.cached_tokens / max(turn.context_tokens, 1)
        if cached_frac >= 0.8:
            # High cache hit -> local decode with append-prefill
            node = self._pick_least_loaded(self._decode_pools, state)
            return "decode", node

        # Low cache hit -> pick min under SLO
        # Option A: Re-prefill at prefill pool
        prefill_pool = self._prefill_pools[0]
        t_prefill = self.prefill_time(turn.context_tokens, prefill_pool)

        # Option B: Remote decode + transfer
        decode_pool = self._pick_least_loaded(self._decode_pools, state)
        t_transfer = self.transfer_cost(turn.context_tokens, profile)
        t_decode = self.decode_time(turn.context_tokens, self._pools[decode_pool])
        t_remote = t_transfer + t_decode

        if t_prefill <= t_remote and t_prefill <= slo_ms:
            return "prefill", prefill_pool.pool_id
        if t_remote <= slo_ms:
            return "decode", decode_pool
        # Neither meets SLO -> pick the faster anyway
        if t_prefill <= t_remote:
            return "prefill", prefill_pool.pool_id
        return "decode", decode_pool

    def _pick_least_loaded(self, pools: list[PoolSpec], state: PDState) -> str:
        """Pick pool with minimum inflight."""
        return min(pools, key=lambda p: state.inflight.get(p.pool_id, 0)).pool_id


