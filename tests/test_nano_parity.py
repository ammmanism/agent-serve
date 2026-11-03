"""Drift gate: the frozen nano snapshot must equal the core input-for-input.

Ten thousand seeded inputs must produce identical assignments on both rings.
This is behavioral parity; scripts/freeze_nano.py is the structural twin.
"""

from __future__ import annotations

import random

from agent_serve import consistent_hash
from nano.nano_router import ConsistentHashRing as NanoRing

SEED = 7
NODE_SCHEDULE = [1, 2, 4, 8, 16]
INPUTS = 10_000


def test_nano_matches_core_for_10k_seeded_inputs() -> None:
    """10k seeded inputs, identical assignments on every one."""
    rng = random.Random(SEED)
    per_schedule = INPUTS // len(NODE_SCHEDULE)
    for count in NODE_SCHEDULE:
        nodes = [f"node-{i}" for i in range(count)]
        ring_nano = NanoRing(nodes)
        ring_core = consistent_hash.ConsistentHashRing(nodes)
        stream = [f"key-{rng.randrange(1_000_000)}" for _ in range(per_schedule)]
        load_nano: dict[str, int] = dict.fromkeys(nodes, 0)
        load_core: dict[str, int] = dict.fromkeys(nodes, 0)
        for key in stream:
            assert ring_nano.assign(key, load_nano) == ring_core.assign(key, load_core)
            assert ring_nano.route(key) == ring_core.route(key)
        assert load_nano == load_core
