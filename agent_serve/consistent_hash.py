"""Production session-stable consistent hashing with bounded loads.

Extracted from nano/nano_router.py (RFC 001). Differences from the snapshot:
add_node and remove_node exist here, because a router lives through node-set
changes; the bounded-walk algorithm itself is byte-identical to the snapshot
(scripts/freeze_nano.py regenerates nano from the marked region below).
"""

from __future__ import annotations

import hashlib
import math
from bisect import bisect_right

# >>> freeze:nano_router — byte-copied into nano/nano_router.py by scripts/freeze_nano.py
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
# <<< freeze:nano_router
