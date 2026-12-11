"""Prefix-affinity routing: stickiness, spillover, remapping, accounting, e2e."""

from __future__ import annotations

import csv
import importlib.util
import re
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest

from agent_serve.routing.prefix_affinity import (
    PrefixAffinityRouter,
    SessionAffinityStore,
    WorkerHealth,
    normalize_prefix_key,
)

REPO = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _load_module(name: str, relative: str) -> Any:
    path = REPO / relative
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve cls.__module__ here
    spec.loader.exec_module(module)
    return module


def _router(workers: tuple[str, ...] = ("w0", "w1", "w2")) -> PrefixAffinityRouter:
    return PrefixAffinityRouter(list(workers))


def _pick_release(router: PrefixAffinityRouter, key: str, session_id: str | None = None) -> str:
    worker = router.pick(key, session_id=session_id)
    router.release(worker)
    return worker


# --- prefix key normalization ---------------------------------------------------


def test_prefix_key_determinism_and_tool_order_invariance() -> None:
    key_a = normalize_prefix_key("sys", ["tool-b", "tool-a"], "sess-1")
    key_b = normalize_prefix_key("sys", ["tool-a", "tool-b"], "sess-1")
    assert key_a == key_b  # tool schemas are sorted before hashing
    assert re.fullmatch(r"[0-9a-f]{64}", key_a)
    assert key_a != normalize_prefix_key("sys", ["tool-a", "tool-b"], "sess-2")
    assert key_a != normalize_prefix_key("other", ["tool-a", "tool-b"], "sess-1")


# --- stickiness -------------------------------------------------------------------


def test_sticky_determinism_across_consecutive_turns() -> None:
    router = _router()
    key = normalize_prefix_key("sys", ["tool-a"])
    picks = [_pick_release(router, key, session_id="s1") for _ in range(5)]
    assert len(set(picks)) == 1  # same session+prefix, same worker every turn
    assert all(count == 0 for count in router.loads().values())


def test_session_pin_survives_worker_addition() -> None:
    router = _router()
    key = normalize_prefix_key("sys", ["tool-a"])
    pinned = _pick_release(router, key, session_id="s1")
    router.add_worker("w3")
    assert _pick_release(router, key, session_id="s1") == pinned


# --- bounded-load spillover --------------------------------------------------------


def test_bounded_load_spillover_during_hotspot() -> None:
    router = _router()
    key = normalize_prefix_key("hotspot-sys", ["tool-a"])
    primary = router.route(key)
    with ExitStack() as stack:
        for _ in range(10):  # hotspot sessions saturate the primary worker
            stack.enter_context(router.lease_worker(primary))
        assert router.inflight(primary) == 10
        # bound = ceil(1.25 * 10 / 3) = 5; primary load 10 exceeds it
        spilled = router.route(key)
        assert spilled != primary
    assert all(count == 0 for count in router.loads().values())


def test_spillover_absent_when_load_balanced() -> None:
    router = _router()
    key = normalize_prefix_key("sys", ["tool-a"])
    primary = router.route(key)
    assert _pick_release(router, key) == primary  # no load -> primary wins


# --- membership transitions ----------------------------------------------------------


def test_minimal_remapping_on_worker_add() -> None:
    router = _router()
    keys = [f"key-{i}" for i in range(2000)]
    before = {key: router.route(key) for key in keys}
    router.add_worker("w3")
    after = {key: router.route(key) for key in keys}
    changed = sum(1 for key in keys if before[key] != after[key]) / len(keys)
    assert 0.0 < changed < 0.4  # consistent hashing: only the new arc remaps


def test_drain_remaps_only_drained_keys() -> None:
    router = _router()
    keys = [f"key-{i}" for i in range(2000)]
    before = {key: router.route(key) for key in keys}
    router.drain_worker("w1")
    assert router.health_of("w1") is WorkerHealth.DRAINING
    after = {key: router.route(key) for key in keys}
    assert "w1" not in set(after.values())  # no new assignments to draining worker
    for key in keys:
        if before[key] != "w1":
            assert after[key] == before[key]  # untouched arcs stay put


def test_draining_worker_keeps_existing_session_pins() -> None:
    router = _router()
    key = normalize_prefix_key("sys", ["tool-a"])
    pinned = _pick_release(router, key, session_id="s1")
    router.drain_worker(pinned)
    assert _pick_release(router, key, session_id="s1") == pinned  # graceful finish


def test_unhealthy_worker_drops_pins_and_gets_no_traffic() -> None:
    router = _router()
    key = normalize_prefix_key("sys", ["tool-a"])
    pinned = _pick_release(router, key, session_id="s1")
    router.mark_unhealthy(pinned)
    assert router.health_of(pinned) is WorkerHealth.UNHEALTHY
    assert _pick_release(router, key, session_id="s1") != pinned
    assert router.route(key) != pinned


# --- in-flight accounting --------------------------------------------------------------


def test_inflight_counters_recovered_after_exception_in_lease() -> None:
    router = _router()
    key = normalize_prefix_key("sys", ["tool-a"])
    with pytest.raises(RuntimeError, match="boom"), router.lease(key, session_id="s1"):
        raise RuntimeError("boom")
    assert all(count == 0 for count in router.loads().values())  # finally released


def test_release_never_drives_counter_negative() -> None:
    router = _router()
    router.release("w0")
    router.release("w0")
    assert router.inflight("w0") == 0
    assert all(count >= 0 for count in router.loads().values())


# --- bounded session store ---------------------------------------------------------------


def test_session_store_lru_eviction() -> None:
    clock = FakeClock()
    store = SessionAffinityStore(maxsize=2, ttl_s=100.0, clock=clock)
    store.put("a", "w0")
    store.put("b", "w1")
    assert store.get("a") == "w0"  # refresh recency
    store.put("c", "w2")  # evicts LRU ("b")
    assert store.get("b") is None
    assert store.get("a") == "w0"
    assert len(store) == 2


def test_session_store_ttl_expiry() -> None:
    clock = FakeClock()
    store = SessionAffinityStore(maxsize=8, ttl_s=30.0, clock=clock)
    store.put("a", "w0")
    clock.now = 29.0
    assert store.get("a") == "w0"
    clock.now = 31.0
    assert store.get("a") is None  # expired pin deleted, not served


# --- end-to-end simulator + plot -----------------------------------------------------------


def test_simulator_and_plot_end_to_end(tmp_path: Path) -> None:
    sim = _load_module("sim_prefix_affinity", "benchmarks/sim_prefix_affinity.py")
    out_csv = tmp_path / "results" / "prefix_affinity.csv"
    assert sim.main(["--sessions", "40", "--workers", "3", "--out", str(out_csv)]) == 0
    assert out_csv.is_file()

    with out_csv.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [row["policy"] for row in rows] == [
        "round_robin",
        "least_connections",
        "consistent_hash_unbounded",
        "agent_serve_prefix_affinity",
    ]
    for row in rows:
        assert 0.0 <= float(row["kv_prefix_hit_rate_pct"]) <= 100.0
        assert float(row["p95_worker_load_imbalance"]) >= 0.0
        assert float(row["estimated_ttft_ms"]) > 0.0

    plot = _load_module("plot_prefix_affinity", "scripts/plot_prefix_affinity.py")
    out_png = tmp_path / "assets" / "prefix_cache_hit_rate.png"
    assert plot.main(["--csv", str(out_csv), "--out", str(out_png)]) == 0
    assert out_png.is_file()
    assert out_png.stat().st_size > 1000
