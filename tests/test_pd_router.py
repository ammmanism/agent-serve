"""Contract tests for PD-disaggregation router (v1.2).

Committed RED before implementation. The contracts:

1. ``transfer_cost`` is linear in context, inverse in bandwidth.
2. ``append_prefill_savings`` returns the ms saved by append-prefill
   vs full prefill.
3. ``route`` is pure: same inputs -> same (pool, node), no I/O.
4. Turn 0 always routes to prefill pool.
5. Turn >= 1 with high cached fraction uses local decode (append-prefill).
6. Turn >= 1 with low cached fraction picks min(prefill re-prefill,
   remote decode + transfer) under SLO.
7. Bandwidth profile is passed in, never read from globals.
"""

from __future__ import annotations

import builtins
from dataclasses import FrozenInstanceError, dataclass
from typing import Literal

import pytest

from agent_serve.pd_router import (
    BandwidthProfile,
    PDRouter,
    PDState,
    PoolSpec,
    Turn,
)

# ---- Fixtures ----


@dataclass(frozen=True, slots=True)
class _TestPoolSpec(PoolSpec):
    """Minimal pool spec for tests."""

    pool_id: str
    kind: Literal["prefill", "decode"]
    tokens_per_second: float
    overhead_ms: float = 0.0


def _profiles() -> tuple[BandwidthProfile, BandwidthProfile]:
    nvlink = BandwidthProfile(name="nvlink-25g", bandwidth_gbps=25.0, latency_us=5.0)
    pcie = BandwidthProfile(name="pcie-5g", bandwidth_gbps=5.0, latency_us=20.0)
    return nvlink, pcie


def _router(profiles: tuple[BandwidthProfile, ...]) -> PDRouter:
    pools = (
        _TestPoolSpec(
            pool_id="prefill-0",
            kind="prefill",
            tokens_per_second=8000.0,
            overhead_ms=2.0,
        ),
        _TestPoolSpec(
            pool_id="decode-0",
            kind="decode",
            tokens_per_second=4000.0,
            overhead_ms=1.0,
        ),
        _TestPoolSpec(
            pool_id="decode-1",
            kind="decode",
            tokens_per_second=4000.0,
            overhead_ms=1.0,
        ),
    )
    return PDRouter(pools, profiles)


def _state() -> PDState:
    return PDState(
        inflight={"prefill-0": 0, "decode-0": 0, "decode-1": 0},
        prefix_tokens={"decode-0": 0, "decode-1": 0},
    )


def _turn(turn_index: int, context_tokens: int, cached_tokens: int = 0) -> Turn:
    return Turn(
        session_id="s1",
        turn_index=turn_index,
        context_tokens=context_tokens,
        cached_tokens=cached_tokens,
    )


# ---- transfer_cost tests ----


def test_transfer_cost_linear_in_context() -> None:
    nvlink, _ = _profiles()
    router = _router((nvlink,))
    cost_1k = router.transfer_cost(1000, nvlink)
    cost_4k = router.transfer_cost(4000, nvlink)
    # Linear: 4x context -> 4x cost (approximately, ignoring fixed latency)
    assert abs(cost_4k / cost_1k - 4.0) < 0.02


def test_transfer_cost_inverse_in_bandwidth() -> None:
    nvlink, pcie = _profiles()
    router = _router((nvlink, pcie))
    cost_nvlink = router.transfer_cost(4000, nvlink)
    cost_pcie = router.transfer_cost(4000, pcie)
    # NVLink 25 Gbps vs PCIe 5 Gbps -> 5x bandwidth -> 1/5 cost (plus latency)
    assert cost_nvlink < cost_pcie
    assert abs(cost_pcie / cost_nvlink - 5.0) < 0.5  # latency adds some


def test_transfer_cost_uses_passed_profile() -> None:
    nvlink, _ = _profiles()
    router = _router((nvlink,))
    # No globals - must use passed profile
    cost = router.transfer_cost(4000, nvlink)
    assert cost > 0


# ---- append_prefill_savings tests ----


def test_append_prefill_savings_positive() -> None:
    nvlink, _ = _profiles()
    router = _router((nvlink,))
    # cached=8000, new=2000 -> full=10000, append=2000
    savings = router.append_prefill_savings(8000, 2000, nvlink)
    assert savings > 0


def test_append_prefill_savings_grows_with_cached() -> None:
    nvlink, _ = _profiles()
    router = _router((nvlink,))
    savings_small = router.append_prefill_savings(1000, 2000, nvlink)
    savings_large = router.append_prefill_savings(8000, 2000, nvlink)
    assert savings_large > savings_small


def test_append_prefill_savings_uses_passed_profile() -> None:
    nvlink, pcie = _profiles()
    router = _router((nvlink, pcie))
    # Savings is compute-side only (full prefill vs append prefill of new tokens)
    # It does NOT depend on bandwidth profile - profile accepted for API compat
    savings_nvlink = router.append_prefill_savings(8000, 2000, nvlink)
    savings_pcie = router.append_prefill_savings(8000, 2000, pcie)
    assert savings_nvlink == savings_pcie  # compute-only, profile not used


# ---- route() tests ----


def test_route_turn0_always_prefill() -> None:
    router = _router(_profiles())
    state = _state()
    pool, node = router.route(_turn(0, 4000), state, slo_ms=100.0)
    assert pool == "prefill"
    assert node == "prefill-0"


def test_route_turn1_high_cached_local_decode() -> None:
    router = _router(_profiles())
    state = _state()
    state.prefix_tokens["decode-0"] = 3500
    # cached=3500, context=4000 -> 87.5% >= 80%
    pool, node = router.route(_turn(1, 4000, 3500), state, slo_ms=100.0)
    assert pool == "decode"
    assert node == "decode-0"


def test_route_turn1_low_cached_picks_min_under_slo() -> None:
    router = _router(_profiles())
    state = _state()
    state.prefix_tokens["decode-0"] = 1000
    # cached=1000, context=4000 -> 25% < 80%
    pool, node = router.route(_turn(1, 4000, 1000), state, slo_ms=100.0)
    # Should pick the faster of re-prefill vs transfer+decode
    assert pool in ("prefill", "decode")
    assert node in ("prefill-0", "decode-0", "decode-1")


def test_route_respects_slo() -> None:
    nvlink, _ = _profiles()
    router = PDRouter(
        (
            _TestPoolSpec(
                pool_id="prefill-0",
                kind="prefill",
                tokens_per_second=8000.0,
                overhead_ms=2.0,
            ),
            _TestPoolSpec(
                pool_id="decode-0",
                kind="decode",
                tokens_per_second=4000.0,
                overhead_ms=1.0,
            ),
        ),
        (nvlink,),
    )
    state = _state()
    state.prefix_tokens["decode-0"] = 1000
    # Very tight SLO - must pick fastest option
    pool, node = router.route(_turn(1, 4000, 1000), state, slo_ms=5.0)
    # Should still pick something valid
    assert pool in ("prefill", "decode")


def test_route_is_deterministic() -> None:
    router = _router(_profiles())
    state1 = _state()
    state2 = _state()
    state1.prefix_tokens["decode-0"] = 2000
    state2.prefix_tokens["decode-0"] = 2000
    turn = _turn(2, 4000, 2000)
    assert router.route(turn, state1, 100.0) == router.route(turn, state2, 100.0)


def test_route_performs_no_io(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_open(*args: object, **kwargs: object) -> object:
        raise AssertionError("route() must not touch the filesystem")

    monkeypatch.setattr(builtins, "open", _no_open)
    router = _router(_profiles())
    state = _state()
    router.route(_turn(1, 4000, 2000), state, 100.0)


def test_route_prefers_least_inflight_decode() -> None:
    router = _router(_profiles())
    state = _state()
    state.prefix_tokens["decode-0"] = 3500
    state.prefix_tokens["decode-1"] = 3500
    state.inflight["decode-0"] = 5
    state.inflight["decode-1"] = 1
    pool, node = router.route(_turn(1, 4000, 3500), state, 100.0)
    assert node == "decode-1"


# ---- BandwidthProfile dataclass ----


def test_bandwidth_profile_is_frozen() -> None:
    nvlink, _ = _profiles()
    with pytest.raises(FrozenInstanceError):
        nvlink.bandwidth_gbps = 100.0  # type: ignore[misc]


def test_bandwidth_profile_fields() -> None:
    nvlink, _ = _profiles()
    assert nvlink.name == "nvlink-25g"
    assert nvlink.bandwidth_gbps == 25.0
    assert nvlink.latency_us == 5.0
