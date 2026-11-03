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
# 128 vnodes per node: below ~50 the ring is coarse and the overflow walk is
# biased by the few positions a small node set owns; above ~500 each lookup
# costs more than the balance it buys.
VNODES = 128

# 1.25: Google's empirical sweet spot for bounded-load hashing
# (Consistent Hashing with Bounded Loads, arXiv:1608.01350). Below 1.0 is
# impossible for a hash scheme under skew — a key's hash lands where it lands.
# At 1.25 the overflow walk fires rarely; above ~1.5 it fires so often that
# the ring degrades into round-robin and locality dies.
LOAD_FACTOR = 1.25


def _hash(value: str) -> int:
    # sha256, not crc32, for cross-run determinism: a reviewer rerunning the
    # demo must get the same assignment every time, on every platform, and a
    # digest keyed to the text form (not to hashing module internals) is the
    # only way to guarantee that.
    return int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big")


class ConsistentHashRing:
    """Consistent hash ring with Google-style bounded loads.

    Ring layout: each node contributes VNODES virtual positions derived from
    a sha256 digest of "<node>#<replica>", so a node-set change rewrites only
    that node's positions and every surviving key keeps its hash mapping.
    Bounded loads: assign() refuses a node whose post-increment count would
    exceed ceil((total+1)/n_nodes) * LOAD_FACTOR and walks clockwise to the
    first node with slack. Known limitation: an EXISTING sticky session that
    dominates one node cannot be rebalanced by any hash scheme without
    rebinding, which defeats stickiness; the bounded walk helps under a hot
    SET of keys, never a single hot key.
    """

    def __init__(self, nodes: list[str]) -> None:
        self._nodes = list(nodes)
        self._rebuild()

    def _rebuild(self) -> None:
        """Recompute ring positions and ownership from the current node set."""
        pairs = [
            (f"{node}#{replica}", node)
            for node in self._nodes
            for replica in range(VNODES)
        ]
        # Sorted by the portable digest: ring layout depends only on the node
        # set, never on insertion order or interpreter hash salt.
        self._ring: list[int] = sorted(_hash(name) for name, _ in pairs)
        self._owner: dict[int, str] = {_hash(name): node for name, node in pairs}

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

        Mutates load_map (the caller owns the counters) and returns the node.
        Bound is computed on the load INCLUDING this request (total + 1), so
        the check below tests the post-increment load against the
        instantaneous average ceil BEFORE the factor — integer loads then
        cannot cross the bound the demo asserts.
        """
        total = sum(load_map.values())
        bound = math.ceil((total + 1) / max(1, len(load_map))) * LOAD_FACTOR
        start = bisect_right(self._ring, _hash(key))
        for step in range(len(self._ring)):
            node = self._owner[self._ring[(start + step) % len(self._ring)]]
            if load_map[node] + 1 <= bound:
                load_map[node] += 1
                return node
        raise RuntimeError(f"bounded walk exhausted: all nodes at bound {bound}")
# <<< freeze:nano_router
