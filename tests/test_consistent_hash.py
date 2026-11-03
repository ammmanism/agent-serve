"""Property suite pinning CHBL semantics hypothesis-first (RFC 001 follow-up).

The four properties are the contract the extracted core must satisfy that the
nano demo only sampled: load bound, minimal movement under node removal,
determinism, and bounded-load survival under a skewed hot SET. The suite is
parametrized over ring targets so it runs against the frozen nano snapshot
BEFORE the core exists (TDD) and against the core afterwards.
"""

from __future__ import annotations

import math
import random

from hypothesis import given, settings
from hypothesis import strategies as st
import pytest

from nano.nano_router import ConsistentHashRing as NanoRing

TARGETS = ["nano"]
try:
    # TDD: the core lands mid-task; until then nano carries the failures.
    from agent_serve import consistent_hash as _core
    TARGETS.append("core")
except ImportError:
    _core = None


def make_ring(target: str, nodes: list[str]):
    if target == "nano":
        return NanoRing(list(nodes))
    return _core.ConsistentHashRing(list(nodes))


# Integers mapped to stable text keys: cheap to draw, natural duplicates.
_KEY = st.integers(0, 5_000_000).map(lambda i: f"sk-{i}")


@pytest.mark.parametrize("target", TARGETS)
@settings(max_examples=1000, deadline=None)
@given(
    n=st.integers(min_value=1, max_value=20),
    keys=st.lists(_KEY, min_size=10, max_size=10_000),
)
def test_load_bound(target: str, n: int, keys: list[str]) -> None:
    """P1: no node's load exceeds ceil(total/n) * 1.25 after any stream."""
    nodes = [f"node-{i}" for i in range(n)]
    load: dict[str, int] = dict.fromkeys(nodes, 0)
    ring = make_ring(target, nodes)
    for key in keys:
        ring.assign(key, load)
    bound = math.ceil(len(keys) / n) * 1.25
    assert max(load.values()) <= bound


@pytest.mark.parametrize("target", TARGETS)
@settings(max_examples=1000, deadline=None)
@given(
    n=st.integers(min_value=2, max_value=20),
    victim_index=st.integers(min_value=0, max_value=19),
    keys=st.lists(_KEY, min_size=200, max_size=2_000, unique=True),
)
def test_minimal_movement_under_node_removal(
    target: str, n: int, victim_index: int, keys: list[str]
) -> None:
    """P2: removing a node remaps only its own arc, not the whole ring.

    Consistent hashing's defining property: a key whose ring position
    survives keeps its hash mapping. Modulo hashing shifts node indexes and
    remaps nearly everything; a consistent ring cannot. The removed node's
    displaced count stays within two times its ideal share (plus multinomial
    noise headroom finite-sample hashing is owed).
    """
    keys = keys[: 2_000]
    nodes = [f"node-{i}" for i in range(n)]
    victim = nodes[victim_index % n]
    ring = make_ring(target, nodes)

    load: dict[str, int] = dict.fromkeys(nodes, 0)
    natural = {key: ring.route(key) for key in keys}
    owner = {key: ring.assign(key, load) for key in keys}

    # Displaced share: the removed node's own load, with the two-times ideal
    # allowance plus the multinomial noise the hash is owed on small streams.
    share = sum(1 for v in owner.values() if v == victim)
    assert share <= 2.5 * len(keys) / n + 6

    displaced = [key for key, node in owner.items() if node == victim]
    ring.remove_node(victim)  # nano snapshot lacks the primitive: first failure
    survivors = [node for node in nodes if node != victim]
    load2 = {node: load[node] for node in survivors}
    for key in displaced:
        ring.assign(key, load2)

    # Structural: keys whose natural owner was not the victim keep that
    # mapping exactly, without any rebinding from the caller.
    for key in keys:
        if natural[key] != victim:
            assert ring.route(key) == natural[key]


@pytest.mark.parametrize("target", TARGETS)
@settings(max_examples=1000, deadline=None)
@given(n=st.integers(min_value=1, max_value=20), keys=st.lists(_KEY, min_size=5, max_size=600))
def test_determinism(target: str, n: int, keys: list[str]) -> None:
    """P3: identical (nodes, keys) produce identical assignments, run to run.

    No PYTHONHASHSEED dependence: the digest is sha256 over the key text, so
    two processes hash the same key to the same ring position, unlike a
    built-in str hash, which salts per interpreter boot.
    """
    nodes = [f"node-{i}" for i in range(n)]
    owners_first = _assign_all(make_ring(target, nodes), nodes, keys)
    owners_second = _assign_all(make_ring(target, nodes), nodes, keys)
    assert owners_first == owners_second
    ring_two = make_ring(target, nodes)
    for key in keys:
        assert ring_two.route(key) == make_ring(target, nodes).route(key)


def _assign_all(ring, nodes: list[str], keys: list[str]) -> dict[str, str]:
    load: dict[str, int] = dict.fromkeys(nodes, 0)
    return {key: ring.assign(key, load) for key in keys}


@pytest.mark.parametrize("target", TARGETS)
@settings(max_examples=1000, deadline=None)
@given(
    n=st.integers(min_value=2, max_value=10),
    hot=st.integers(min_value=2, max_value=8),
    cold=st.integers(min_value=2, max_value=6),
    seed=st.integers(min_value=0, max_value=2**63 - 1),
    length=st.integers(min_value=100, max_value=3_000),
)
def test_bound_survives_skew(
    target: str, n: int, hot: int, cold: int, seed: int, length: int
) -> None:
    """P4: a workload with a skewed hot SET cannot breach the bound.

    A single hot key cannot be balanced by any hash scheme without
    rebinding, which defeats stickiness. The property tests a hot SET, which
    is where CHBL helps: hot keys dominate request share (8:1 against cold),
    but arrive as separate keys, so the bounded walk still distributes them.
    """
    nodes = [f"node-{i}" for i in range(n)]
    rng = random.Random(seed)  # seeded: the skew stream itself is reproducible
    hot_keys = [f"hot-{rng.randrange(1_000_000)}" for _ in range(hot)]
    cold_keys = [f"cold-{rng.randrange(1_000_000)}" for _ in range(cold)]
    weights = [8.0] * hot + [1.0] * cold
    requests = rng.choices(hot_keys + cold_keys, weights, k=length)

    load: dict[str, int] = dict.fromkeys(nodes, 0)
    ring = make_ring(target, nodes)
    for key in requests:
        ring.assign(key, load)
    bound = math.ceil(length / n) * 1.25
    assert max(load.values()) <= bound
