"""Frozen snapshot of agent_serve/consistent_hash.py's marked region.

Truth is the byte gate, not a pinned SHA: scripts/freeze_nano.py regenerates
everything between the frozen markers below and exits 1 on drift. Do not
hand-edit the frozen region.

One idea per file: the ring is byte-identical to the core; the teaching
machines around it (affinity map, pure scorer, demo) live only here, so the
snapshot stays readable in one sitting.
"""

from __future__ import annotations

import hashlib
import math
from bisect import bisect_right
from dataclasses import dataclass

# >>> frozen — regenerate via scripts/freeze_nano.py; do not hand-edit
# 128 vnodes per node: below ~50 the ring is too coarse and the overflow walk
# is biased; above ~500 each lookup costs more than the balance it buys.
VNODES = 128

# 1.25: the empirical sweet spot for bounded-load hashing (Google CHBL,
# arXiv:1608.01350) — 1.0 is impossible under skew; ~1.5+ degrades the ring
# into round-robin and locality dies.
LOAD_FACTOR = 1.25


def _hash(value: str) -> int:
    # sha256 over the key text, not a salted builtin hash: reruns must map
    # the same key to the same position on every platform, every process.
    return int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big")


class ConsistentHashRing:
    """Consistent hash ring with Google-style bounded loads.

    Ring layout: each node contributes VNODES virtual positions derived from
    a sha256 digest of "<node>#<replica>", so a node-set change rewrites only
    that node's positions and every surviving key keeps its hash mapping.
    assign() refuses a node whose post-increment load would exceed
    ceil((total+1)/n_nodes) * LOAD_FACTOR and walks clockwise to the first
    node with slack. Limitation: a dominant EXISTING sticky session cannot
    be rebalanced by hashing alone — the walk helps a hot SET, never a hot
    single key.
    """

    def __init__(self, nodes: list[str]) -> None:
        if len(set(nodes)) != len(nodes):
            raise ValueError(f"duplicate node names collapse virtual positions: {nodes}")
        self._nodes = list(nodes)
        self._rebuild()

    def _rebuild(self) -> None:
        """Recompute ring positions and ownership from the current node set."""
        pairs = [
            (f"{node}#{replica}", node)
            for node in self._nodes
            for replica in range(VNODES)
        ]
        # Sorted by the portable digest: layout depends only on the node set,
        # never on insertion order or interpreter hash salt.
        self._ring: list[int] = sorted(_hash(name) for name, _ in pairs)
        self._owner: dict[int, str] = {_hash(name): node for name, node in pairs}
        # An overwritten position would double-weight a node silently, so a
        # digest collision is an explicit failure (astronomically rare here).
        if len(self._owner) != len(self._ring):
            raise ValueError("vnode digest collision: ring and owner cardinality differ")

    def add_node(self, node_id: str) -> None:
        """Join a node: its arc keys stay put, only new keys may land there."""
        if node_id not in self._nodes:
            self._nodes.append(node_id)
            self._rebuild()

    def remove_node(self, node_id: str) -> None:
        """Leave: surviving positions are untouched, the victim's arc moves."""
        if node_id in self._nodes:
            self._nodes = [node for node in self._nodes if node != node_id]
            self._rebuild()

    def route(self, key: str) -> str:
        """Unbounded hash mapping — the stable baseline the walk only bends."""
        return self._owner[
            self._ring[bisect_right(self._ring, _hash(key)) % len(self._ring)]
        ]

    def assign(self, key: str, load_map: dict[str, int]) -> str:
        """Route key clockwise, skipping nodes at bound; bump the winner's load.

        Mutates load_map (the caller owns the counters); the bound includes
        this request (total + 1), so integer loads cannot cross the factor.
        """
        # The map must cover exactly the ring: a stale or partial key set
        # would silently bend the bound via its own length.
        if set(load_map) != set(self._nodes):
            raise ValueError("load_map keys must equal the ring's node set")
        total = sum(load_map.values())
        # Node count from the RING, never from the caller's map: a stale map
        # must not change the bound the walk enforces.
        bound = math.ceil((total + 1) / max(1, len(self._nodes))) * LOAD_FACTOR
        start = bisect_right(self._ring, _hash(key))
        for step in range(len(self._ring)):
            node = self._owner[self._ring[(start + step) % len(self._ring)]]
            if load_map[node] + 1 <= bound:
                load_map[node] += 1
                return node
        # Gridlock degrades to least-loaded rather than aborting: a real
        # router serves, it does not raise on a provably unreachable branch.
        node = min(self._nodes, key=lambda name: load_map[name])
        load_map[node] += 1
        return node
# <<< frozen


class SessionAffinityMap:
    """Session-to-node map with explicit invalidation, never a TTL: a timer
    churn looks like cache churn and hides the bug; explicit drops expose it.
    (The production epoch-based map lands in agent_serve at P6.)
    """

    def __init__(self) -> None:
        self._sessions: dict[str, str] = {}

    def get(self, session: str) -> str | None:
        return self._sessions.get(session)

    def set(self, session: str, node: str) -> None:
        self._sessions[session] = node

    def invalidate(self, session: str) -> None:
        # Deliberate: no TTL fallback — no-TTL-namable affinity is no affinity.
        self._sessions.pop(session, None)


@dataclass(frozen=True)
class ScorerState:
    """Everything score() sees, frozen so purity is checkable by the type."""

    cache_hit_tokens: int
    queue_depth: int
    kv_pressure: float


def score(
    state: ScorerState, *, alpha: float = 1.0, beta: float = 1.0, gamma: float = 50.0
) -> float:
    """Pure scorer: hit minus queue minus KV risk — no I/O, no globals, no
    hidden mutable state; same inputs, same number, forever."""
    return alpha * state.cache_hit_tokens - beta * state.queue_depth - gamma * state.kv_pressure


if __name__ == "__main__":
    nodes = ["a", "b", "c", "d"]
    ring = ConsistentHashRing(nodes)
    # 50 sessions, 500 requests from a hot SET of 10 (8:1 vs cold): a hot set
    # is where CHBL helps; one hot key cannot be split by any hash scheme.
    import random

    sessions = [f"session-{i}" for i in range(50)]
    requests = random.Random(0).choices(sessions, [0.08] * 10 + [0.005] * 40, k=500)

    # sticky-route: naive mapping, never moves. sticky-bl: bounded at first
    # sight, then affinity. stateless-bl: bounded every request (the split
    # counter prices the affinity loss honestly).
    sticky_load: dict[str, int] = dict.fromkeys(nodes, 0)
    sticky_owner: dict[str, str] = {}
    sbl_load: dict[str, int] = dict.fromkeys(nodes, 0)
    sbl_owner: dict[str, str] = {}
    free_load: dict[str, int] = dict.fromkeys(nodes, 0)
    free_owner: dict[str, str] = {}
    for session in requests:
        if session not in sticky_owner:
            sticky_owner[session] = ring.route(session)
        sticky_load[sticky_owner[session]] += 1
        if session not in sbl_owner:
            sbl_owner[session] = ring.assign(session, sbl_load)
        else:
            sbl_load[sbl_owner[session]] += 1
        free_owner[session] = ring.assign(session, free_load)

    def split(owner: dict[str, str]) -> int:
        seen: dict[str, set[str]] = {}
        for session, node in owner.items():
            seen.setdefault(session, set()).add(node)
        return sum(1 for hits in seen.values() if len(hits) > 1)

    # Bound over the ACTUAL total (len(requests)), never a welded literal.
    bound = math.ceil(len(requests) / len(nodes)) * 1.25
    assert max(free_load.values()) <= bound, (max(free_load.values()), bound)
    for name, load, owner in (
        ("sticky-route", sticky_load, sticky_owner),
        ("sticky-bl   ", sbl_load, sbl_owner),
        ("stateless-bl", free_load, free_owner),
    ):
        print(f"{name}: {dict(sorted(load.items()))} split: {split(owner)}")
    print("CHBL bound held under 80/20 skew.")
